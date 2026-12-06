"""Package exported PlayLatch Godot rooms into lightweight WebGL GLBs + calibrated routes."""
from __future__ import annotations

import argparse
from io import BytesIO
import json
from pathlib import Path
import re

import numpy as np
from PIL import Image

from playlatch.core import glb


def _parse_route_tres(route_path: Path) -> dict:
    text = route_path.read_text(encoding="utf-8")
    size_m = re.search(r"metadata/source_size\s*=\s*Vector2i\(\s*(\d+)\s*,\s*(\d+)\s*\)", text)
    width, height = (int(size_m.group(1)), int(size_m.group(2))) if size_m else (640, 480)
    pattern = re.compile(
        r"\[\s*([-+eE0-9.]+)\s*,\s*Transform3D\(([^)]+)\)\s*,\s*Vector4\(([^)]+)\)\s*\]"
    )

    def _to_frame(t_s: str, tf_s: str, k_s: str) -> dict:
        vals = [float(v.strip()) for v in tf_s.split(",")]
        fx, fy, cx, cy = [float(v.strip()) for v in k_s.split(",")]
        basis = np.array(vals[:9], dtype=float).reshape(3, 3)
        pos = vals[9:12]
        fwd = (-basis[:, 2]).tolist()
        up = basis[:, 1].tolist()
        fov_deg = float(np.degrees(2.0 * np.arctan(height / (2.0 * max(fy, 1.0)))))
        return dict(
            t=round(float(t_s), 4),
            pos=[round(v, 4) for v in pos],
            fwd=[round(v, 5) for v in fwd],
            up=[round(v, 5) for v in up],
            fov=round(fov_deg, 2),
        )

    frames_block = text.split("metadata/part_views")[0]
    frames = [_to_frame(t_s, tf_s, k_s) for t_s, tf_s, k_s in pattern.findall(frames_block)]
    hero_view = None
    hero_m = re.search(r"metadata/tabletop_view\s*=\s*" + pattern.pattern, text)
    if hero_m:
        hero_view = _to_frame(hero_m.group(1), hero_m.group(2), hero_m.group(3))
    return dict(size=[width, height], frames=frames, hero_view=hero_view)


def _repack_glb_for_web(src_glb: Path, dst_glb: Path, *, jpeg_quality: int = 88, aux_max_px: int = 1024) -> dict:
    """Re-encode baseColor as quality-88 JPEG and cap ORM/Normal PNGs to aux_max_px for fast WebGL load."""
    doc, binary = glb.load_glb(src_glb)
    base_color_images: set[int] = set()
    textures = doc.get("textures", [])
    for mat in doc.get("materials", []):
        bct = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if isinstance(bct, dict) and "index" in bct:
            tex = textures[bct["index"]]
            if "source" in tex:
                base_color_images.add(int(tex["source"]))

    new_binary = bytearray()
    old_views = doc.get("bufferViews", [])
    image_views = {img["bufferView"]: idx for idx, img in enumerate(doc.get("images", [])) if "bufferView" in img}

    new_views = []
    for bv_idx, bv in enumerate(old_views):
        start = bv.get("byteOffset", 0)
        chunk = bytes(binary[start : start + bv["byteLength"]])
        new_bv = dict(bv)
        if bv_idx in image_views:
            img_idx = image_views[bv_idx]
            img_meta = doc["images"][img_idx]
            if img_meta.get("mimeType") == "image/png":
                with Image.open(BytesIO(chunk)) as im:
                    buf = BytesIO()
                    if img_idx in base_color_images:
                        im.convert("RGB").save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
                        img_meta["mimeType"] = "image/jpeg"
                    else:
                        rgb = im.convert("RGB")
                        if max(rgb.size) > aux_max_px:
                            rgb = rgb.resize((aux_max_px, aux_max_px), Image.Resampling.BILINEAR)
                        rgb.save(buf, format="PNG", optimize=True)
                    chunk = buf.getvalue()
        while len(new_binary) % 4:
            new_binary.append(0)
        new_bv["byteOffset"] = len(new_binary)
        new_bv["byteLength"] = len(chunk)
        new_binary.extend(chunk)
        new_views.append(new_bv)

    doc["bufferViews"] = new_views
    if doc.get("buffers"):
        doc["buffers"][0]["byteLength"] = len(new_binary)
    dst_glb.parent.mkdir(parents=True, exist_ok=True)
    glb.save_glb(dst_glb, doc, new_binary)

    # Extract bounding box + part names for the web UI
    parts = []
    lo = np.array([np.inf, np.inf, np.inf])
    hi = np.array([-np.inf, -np.inf, -np.inf])
    for node in doc.get("nodes", []):
        if "mesh" not in node:
            continue
        mesh = doc["meshes"][node["mesh"]]
        tris = 0
        for prim in mesh.get("primitives", []):
            acc = doc["accessors"][prim["attributes"]["POSITION"]]
            tris += acc["count"] // 3
            if "min" in acc and "max" in acc:
                lo = np.minimum(lo, acc["min"])
                hi = np.maximum(hi, acc["max"])
        extras = node.get("extras", {}) if isinstance(node.get("extras"), dict) else {}
        parts.append(
            dict(
                name=node.get("name", "Part"),
                part_id=extras.get("part_id", node.get("name", "Part")),
                visual_only=bool(extras.get("visual_only", False)),
                triangles=int(tris),
            )
        )

    return dict(
        src_bytes=src_glb.stat().st_size,
        web_bytes=dst_glb.stat().st_size,
        bounds_min=[round(float(v), 4) for v in lo],
        bounds_max=[round(float(v), 4) for v in hi],
        parts=parts,
    )


def package_room(room_dir: Path, out_assets: Path, slug: str, label: str, subtitle: str,
                 *, start_frame: int = 0, jpeg_quality: int = 88) -> dict:
    gen = room_dir / "generated"
    layout = (gen / "layout.tscn").read_text(encoding="utf-8")
    glb_m = re.search(r'path="(room-[0-9a-f]+\.glb)"', layout)
    route_m = re.search(r'path="(route-[0-9a-f]+\.tres)"', layout)
    if not glb_m or not route_m:
        raise ValueError(f"Expected PlayLatch layout.tscn in {gen}")
    glb_stats = _repack_glb_for_web(gen / glb_m.group(1), out_assets / f"{slug}.glb", jpeg_quality=jpeg_quality)
    route = _parse_route_tres(gen / route_m.group(1))
    # Subsample long routes cleanly to <= 75 smooth keyframes for lightweight JSON
    frames = route["frames"]
    if len(frames) > 74:
        idx = np.linspace(0, len(frames) - 1, 74, dtype=int)
        frames = [frames[i] for i in idx]
    if route.get("hero_view") is not None:
        frames = [route["hero_view"], *frames]
    return dict(
        slug=slug,
        label=label,
        subtitle=subtitle,
        glb=f"assets/{slug}.glb",
        start_frame=min(start_frame, max(0, len(frames) - 1)),
        frames=frames,
        **glb_stats,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build lightweight PlayLatch Web Demo assets.")
    parser.add_argument("--out", type=Path, default=Path("docs/demo/assets"))
    parser.add_argument("--replica-room", type=Path, default=Path("/tmp/playlatch-pbr-demo/replica-room0"))
    parser.add_argument("--arkit-room", type=Path, default=Path("/tmp/playlatch-pbr-demo/arkit-41069021"))
    args = parser.parse_args()

    scenes = []
    if (args.replica_room / "generated/layout.tscn").is_file():
        scenes.append(
            package_room(
                args.replica_room,
                args.out,
                "replica_room0",
                "Replica room0 · 2048² HD PBR",
                "24k triangles · 97.5% photo coverage · Voxel AO + Roughness + Normal",
                start_frame=8,
                jpeg_quality=88,
            )
        )
    if (args.arkit_room / "generated/layout.tscn").is_file():
        scenes.append(
            package_room(
                args.arkit_room,
                args.out,
                "arkit_41069021",
                "ARKit 41069021 · Interactive Kitchen",
                "Editable DiningTabletop + ObservedScreen patch · Click / Toss / Material Override",
                start_frame=0,
                jpeg_quality=86,
            )
        )
    if not scenes:
        raise SystemExit("No exported PlayLatch rooms found to package.")

    manifest = args.out / "scenes.json"
    manifest.write_text(json.dumps(dict(scenes=scenes), indent=2) + "\n", encoding="utf-8")
    for s in scenes:
        print(f"{s['slug']}: {s['src_bytes']/1e6:.2f} MB -> {s['web_bytes']/1e6:.2f} MB ({len(s['frames'])} frames, {len(s['parts'])} parts)")


if __name__ == "__main__":
    main()

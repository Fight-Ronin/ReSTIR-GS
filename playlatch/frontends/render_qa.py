"""Calibrated multi-view textured before/after render QA (Real Photo | v1 Scan | v2 Upgraded).

Renders any PlayLatch GLB (with embedded PBR baseColorTextures, vertex colors, and optional
room.tscn node translations) directly onto calibrated capture camera views using exact
barycentric UV sampling + Lambertian shading, producing pixel-aligned 3-column comparison
sheets in ~1-2 seconds without requiring a GUI window server.
"""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import re

import numpy as np
from PIL import Image, ImageDraw

from playlatch.core import glb
from playlatch.core.capture import CaptureSource
from playlatch.core.reconstruct import depth_buffer
from playlatch.core.scene_transfer import _transform, mesh_nodes
from playlatch.core.scene_upgrade import _sample_observing_views


def _parse_tscn_positions(room_tscn: Path | None) -> dict[str, np.ndarray]:
    """Parse top-level node position overrides from room.tscn (glTF coordinates)."""
    if room_tscn is None or not Path(room_tscn).is_file():
        return {}
    offsets: dict[str, np.ndarray] = {}
    cur_name: str | None = None
    for line in Path(room_tscn).read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s.startswith("[node "):
            m = re.search(r'name="([^"]+)"', s)
            pm = re.search(r'parent="([^"]+)"', s)
            parent = pm.group(1) if pm else ""
            cur_name = m.group(1) if (m and parent == "RoomGeometry") else None
        elif cur_name and s.startswith("position"):
            m = re.search(r"Vector3\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)", s)
            if m:
                offsets[cur_name] = np.array([float(m.group(1)), float(m.group(2)), float(m.group(3))], float)
    return offsets


def _decode_glb_textures(doc: dict, binary: bytes) -> dict[int, np.ndarray]:
    """Decode embedded glTF images to uint8 RGB arrays indexed by image index."""
    decoded: dict[int, np.ndarray] = {}
    for idx, im in enumerate(doc.get("images", [])):
        if "bufferView" not in im:
            continue
        bv = doc["bufferViews"][im["bufferView"]]
        start = bv.get("byteOffset", 0)
        raw = binary[start:start + bv["byteLength"]]
        decoded[idx] = np.asarray(Image.open(BytesIO(raw)).convert("RGB"))
    return decoded


def _material_albedo_image(doc: dict, mat_idx: int | None) -> tuple[int | None, np.ndarray]:
    factor = np.array([220.0, 220.0, 220.0], np.float32)
    if mat_idx is None or not (0 <= mat_idx < len(doc.get("materials", []))):
        return None, factor
    pbr = doc["materials"][mat_idx].get("pbrMetallicRoughness", {})
    if "baseColorFactor" in pbr:
        bc = np.asarray(pbr["baseColorFactor"][:3], np.float32)
        factor = np.clip(np.power(np.clip(bc, 0.0, 1.0), 1.0 / 2.2) * 255.0, 0.0, 255.0)
    tex_info = pbr.get("baseColorTexture")
    if isinstance(tex_info, dict) and "index" in tex_info:
        tex = doc.get("textures", [])[tex_info["index"]]
        if "source" in tex:
            return int(tex["source"]), factor
    return None, factor


def _extract_render_scene(
    glb_path: Path,
    capture_to_gltf: np.ndarray,
    *,
    node_offsets_gltf: dict[str, np.ndarray] | None = None,
) -> dict:
    """Flatten a GLB into capture-world triangles + per-triangle UVs, colors, and textures."""
    doc, binary = glb.load_glb(glb_path)
    tf = np.asarray(capture_to_gltf, float)
    inv_tf = np.linalg.inv(tf)
    textures = _decode_glb_textures(doc, binary)
    offsets = node_offsets_gltf or {}

    world_mats: dict[int, np.ndarray] = {}

    def _walk(idx: int, parent: np.ndarray):
        mat = _transform(doc["nodes"][idx])
        name = doc["nodes"][idx].get("name", "")
        if name in offsets:
            mat = mat.copy()
            mat[:3, 3] = mat[:3, 3] + offsets[name]
        w_m = parent @ mat
        world_mats[idx] = w_m
        for ch in doc["nodes"][idx].get("children", []):
            _walk(ch, w_m)

    for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
        _walk(root, np.eye(4))

    all_tris = []
    all_uvs = []
    all_vcols = []
    all_img_id = []
    all_flat = []

    for n_idx, node in enumerate(doc.get("nodes", [])):
        if "mesh" not in node or n_idx not in world_mats:
            continue
        to_cap = inv_tf @ world_mats[n_idx]
        for prim in doc["meshes"][node["mesh"]].get("primitives", []):
            if prim.get("mode", 4) != 4 or "POSITION" not in prim.get("attributes", {}):
                continue
            pos = glb.array(doc, binary, prim["attributes"]["POSITION"]).astype(float)
            pos_cap = pos @ to_cap[:3, :3].T + to_cap[:3, 3]
            if "indices" in prim:
                faces = glb.array(doc, binary, prim["indices"]).ravel().astype(np.int64).reshape(-1, 3)
            else:
                faces = np.arange(len(pos_cap), dtype=np.int64).reshape(-1, 3)
            if not len(faces):
                continue
            n_f = len(faces)
            all_tris.append(pos_cap[faces])

            img_id, flat_rgb = _material_albedo_image(doc, prim.get("material"))
            if img_id is not None and "TEXCOORD_0" in prim["attributes"] and img_id in textures:
                uv = glb.array(doc, binary, prim["attributes"]["TEXCOORD_0"]).astype(np.float32)
                all_uvs.append(uv[faces])
                all_img_id.append(np.full(n_f, img_id, dtype=np.int32))
            else:
                all_uvs.append(np.zeros((n_f, 3, 2), dtype=np.float32))
                all_img_id.append(np.full(n_f, -1, dtype=np.int32))

            if "COLOR_0" in prim["attributes"]:
                col = glb.array(doc, binary, prim["attributes"]["COLOR_0"]).astype(np.float32)[:, :3]
                if col.max() <= 1.01:
                    col = np.clip(np.power(np.clip(col, 0.0, 1.0), 1.0 / 2.2) * 255.0, 0.0, 255.0)
                all_vcols.append(col[faces].mean(axis=1))
            else:
                all_vcols.append(np.tile(flat_rgb, (n_f, 1)))
            all_flat.append(np.tile(flat_rgb, (n_f, 1)))

    if not all_tris:
        raise ValueError(f"GLB {glb_path} contains no triangle geometry")
    tris = np.vstack(all_tris)
    verts = tris.reshape(-1, 3)
    faces_idx = np.arange(len(verts), dtype=np.int64).reshape(-1, 3)
    fn = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    fn = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    return dict(
        vertices=verts,
        faces=faces_idx,
        tris=tris,
        normals=fn,
        uvs=np.vstack(all_uvs),
        vcols=np.vstack(all_vcols),
        img_id=np.concatenate(all_img_id),
        textures=textures,
    )


def render_glb_from_view(scene: dict, obs, *, bg_rgb=(32, 38, 46)) -> np.ndarray:
    """Render a flattened textured GLB from a calibrated ViewObservation."""
    w, h = obs.size
    rot = obs.world_to_cam[:3, :3]
    eye = -rot.T @ obs.world_to_cam[:3, 3]
    depth, owner = depth_buffer(scene["vertices"], scene["faces"], rot, eye, obs.k, obs.size, 0.05)

    out = np.empty((h, w, 3), dtype=np.uint8)
    out[:] = bg_rgb
    hit = owner >= 0
    if not hit.any():
        return out

    ys, xs = np.nonzero(hit)
    f_ids = owner[ys, xs]
    z = depth[ys, xs]

    # Backproject hit pixels to capture-world 3D to compute exact barycentric coordinates.
    fx, fy, cx, cy = float(obs.k[0, 0]), float(obs.k[1, 1]), float(obs.k[0, 2]), float(obs.k[1, 2])
    pts_c = np.column_stack(((xs - cx) * z / fx, (ys - cy) * z / fy, z))
    pts_w = pts_c @ rot + eye

    tris = scene["tris"][f_ids]
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    v0, v1, v2 = b - a, c - a, pts_w - a
    d00 = np.einsum("ij,ij->i", v0, v0)
    d01 = np.einsum("ij,ij->i", v0, v1)
    d11 = np.einsum("ij,ij->i", v1, v1)
    d20 = np.einsum("ij,ij->i", v2, v0)
    d21 = np.einsum("ij,ij->i", v2, v1)
    denom = np.maximum(d00 * d11 - d01 * d01, 1e-12)
    bw = np.clip((d11 * d20 - d01 * d21) / denom, 0.0, 1.0)
    bv = np.clip((d00 * d21 - d01 * d20) / denom, 0.0, 1.0)
    bu = np.clip(1.0 - bw - bv, 0.0, 1.0)

    rgb = scene["vcols"][f_ids].copy()
    img_ids = scene["img_id"][f_ids]
    uvs = scene["uvs"][f_ids]
    uv_hit = bu[:, None] * uvs[:, 0] + bw[:, None] * uvs[:, 1] + bv[:, None] * uvs[:, 2]

    for iid in np.unique(img_ids):
        if iid < 0:
            continue
        tex = scene["textures"][int(iid)]
        th, tw = tex.shape[:2]
        m = img_ids == iid
        # glTF UV wrap repeat for tiled UVs while keeping [0, 1] atlas edges unclamped
        u = uv_hit[m, 0]
        v = uv_hit[m, 1]
        u_mod = np.where((u < 0.0) | (u > 1.0), np.mod(u, 1.0), u)
        v_mod = np.where((v < 0.0) | (v > 1.0), np.mod(v, 1.0), v)
        tx = np.clip(np.rint(u_mod * (tw - 1)).astype(np.int32), 0, tw - 1)
        ty = np.clip(np.rint(v_mod * (th - 1)).astype(np.int32), 0, th - 1)
        rgb[m] = tex[ty, tx]

    # Subtle view-aligned headlight shading (90% albedo + 10% diffuse cue) so 3D form reads cleanly.
    view_dir = eye[None, :] - pts_w
    view_dir /= np.maximum(np.linalg.norm(view_dir, axis=1, keepdims=True), 1e-12)
    ndotv = np.abs(np.einsum("ij,ij->i", scene["normals"][f_ids], view_dir))
    shade = (0.86 + 0.14 * ndotv)[:, None]
    out[ys, xs] = np.clip(np.rint(rgb * shade), 0, 255).astype(np.uint8)
    return out


def render_qa(
    v1_glb: str | Path,
    v2_glb: str | Path,
    source: CaptureSource,
    output_png: str | Path,
    *,
    selection: dict | str | Path | None = None,
    room_tscn: str | Path | None = None,
    max_views: int = 3,
    part_names: list[str] | None = None,
) -> dict:
    """Render a pixel-aligned 3-column Before/After QA sheet (Real Photo | v1 Scan | v2 Upgraded)."""
    v1_path, v2_path, out_png = Path(v1_glb), Path(v2_glb), Path(output_png)
    tf = source.capture_to_gltf
    offsets = _parse_tscn_positions(None if room_tscn is None else Path(room_tscn))

    scene_v1 = _extract_render_scene(v1_path, tf)
    scene_v2 = _extract_render_scene(v2_path, tf, node_offsets_gltf=offsets)

    # Pick observing views targeting selected parts (or evenly spaced across the capture).
    stamps_to_render: list[tuple[str, float]] = []
    if selection is not None:
        sel = json.loads(Path(selection).read_text()) if isinstance(selection, (str, Path)) else selection
        nodes_v2 = {n.name: n for n in mesh_nodes(*glb.load_glb(v2_path), tf)}
        for part in sel.get("parts", []):
            name = part.get("name")
            if part.get("visual_only") or (part_names and name not in part_names):
                continue
            if name in nodes_v2:
                center = nodes_v2[name].triangles.mean(axis=(0, 1))
                obs_v = _sample_observing_views(source, part["fit_stamp"], center, max_views=2)
                for st, _ in obs_v:
                    if not any(abs(st - old) < 1e-6 for _, old in stamps_to_render):
                        stamps_to_render.append((name, float(st)))
            if len(stamps_to_render) >= max_views:
                break
    if not stamps_to_render:
        reg = list(source.registered_stamps())
        idxs = np.unique(np.linspace(0, len(reg) - 1, min(max_views, len(reg)), dtype=int))
        stamps_to_render = [("Room", float(reg[int(i)])) for i in idxs]
    stamps_to_render = stamps_to_render[:max_views]

    rows = []
    for label, st in stamps_to_render:
        obs = source.observation(st)
        r_v1 = render_glb_from_view(scene_v1, obs)
        r_v2 = render_glb_from_view(scene_v2, obs)
        h, w = obs.rgb.shape[:2]
        row = Image.new("RGB", (w * 3, h + 24), (20, 24, 32))
        row.paste(Image.fromarray(obs.rgb), (0, 24))
        row.paste(Image.fromarray(r_v1), (w, 24))
        row.paste(Image.fromarray(r_v2), (w * 2, 24))
        draw = ImageDraw.Draw(row)
        draw.text((8, 5), f"1. Real Capture ({label}, t={st:.2f}s)", fill=(245, 235, 140))
        draw.text((w + 8, 5), "2. v1 Scan Render", fill=(150, 215, 255))
        moved_tag = " + moved" if offsets else ""
        draw.text((w * 2 + 8, 5), f"3. v2 Upgraded Render{moved_tag}", fill=(140, 245, 165))
        rows.append(row)

    total_w = max(r.width for r in rows)
    total_h = sum(r.height for r in rows)
    sheet = Image.new("RGB", (total_w, total_h), (20, 24, 32))
    yy = 0
    for r in rows:
        sheet.paste(r, (0, yy))
        yy += r.height
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png)
    return dict(
        output_png=str(out_png),
        views_rendered=[{"label": lbl, "stamp": st} for lbl, st in stamps_to_render],
        moved_nodes=sorted(offsets.keys()),
        size=list(sheet.size),
    )

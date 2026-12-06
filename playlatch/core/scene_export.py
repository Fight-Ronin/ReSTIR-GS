"""Select visible parts, fit measured planar patches and publish an editable room."""
from dataclasses import dataclass
from io import BytesIO
import json
from pathlib import Path
import re
import shlex
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .capture import CaptureSource, backproject
from .glb import append_array, append_bytes, digest, load_glb, save_glb, srgb_to_linear
from .scene_package import publish_scene
from .scene_transfer import match_scene
from .visibility import depth_buffer


CAMERA_AXES = np.diag([1, -1, -1, 1])


def fit_frame(source: CaptureSource, stamp, allowed):
    if stamp not in allowed:
        raise ValueError(f"Selection refers to a non-fit exposure: {stamp}")
    view = source.observation(stamp)
    return view.world_to_cam, view.k, view.rgb, view.depth_m


def polygon(value):
    points = np.asarray(value)
    if (points.ndim != 2 or points.shape[1] != 2 or len(points) < 3 or points.dtype.kind not in "fiu"
            or not np.isfinite(points).all() or points.min() < -2**31 or points.max() > 2**31-1):
        raise ValueError("Expected a polygon with at least three finite pixel pairs")
    pixels = np.rint(points).astype(np.int32)
    if cv2.contourArea(pixels) == 0:
        raise ValueError("Expected a polygon with nonzero pixel area")
    return pixels


def number(value):
    return type(value) in (int, float) and np.isfinite(value)


def normalize_part(mark):
    name = mark["name"]
    if mark.setdefault("physics_mode", "static") not in ("static", "dynamic"):
        raise ValueError(f"{name}: physics_mode must be 'static' or 'dynamic'")
    if not number(mark.get("fit_stamp")):
        raise ValueError(f"{name}: expected a numeric fit_stamp")
    mark["outline"] = polygon(mark.get("outline"))
    holes = mark.get("exclude", [])
    if not isinstance(holes, list):
        raise ValueError(f"{name}: expected an exclusion polygon or list of polygons")
    if holes and isinstance(holes[0], list) and holes[0] and number(holes[0][0]):
        holes = [holes]
    mark["exclude"] = [polygon(hole) for hole in holes]
    filt = mark.get("normal_filter")
    if filt is not None:
        axis = np.asarray(filt.get("axis") if isinstance(filt, dict) else None)
        if (axis.shape != (3,) or axis.dtype.kind not in "fiu" or not np.isfinite(axis).all()
                or not np.linalg.norm(axis) > 0):
            raise ValueError(f"{name}: expected a finite nonzero normal_filter.axis")
        cutoff = filt.get("min_abs_dot")
        if not number(cutoff) or not 0 <= cutoff <= 1:
            raise ValueError(f"{name}: min_abs_dot must be in [0, 1]")
        mark["normal_filter"] = dict(axis=axis / np.linalg.norm(axis), min_abs_dot=cutoff)


def normalize_patch(mark):
    name = mark["name"]
    stamps = mark.get("fit_stamps")
    if (not isinstance(stamps, list) or not stamps or not all(number(t) for t in stamps)
            or len(set(stamps)) != len(stamps)):
        raise ValueError(f"{name}: expected distinct numeric fit_stamps")
    if ("boxes_xyxy" in mark) == ("polygons" in mark):
        raise ValueError(f"{name}: provide boxes_xyxy or polygons")
    boxes = "boxes_xyxy" in mark
    regions = mark["boxes_xyxy" if boxes else "polygons"]
    if not isinstance(regions, list) or len(regions) != len(stamps):
        raise ValueError(f"{name}: expected one region per fit stamp")
    if boxes:
        for box in regions:
            if (not isinstance(box, list) or len(box) != 4 or not all(type(v) is int for v in box)
                    or box[0] >= box[2] or box[1] >= box[3]):
                raise ValueError(f"{name}: expected a nonempty integer xyxy box")
    else:
        mark["polygons"] = [polygon(region) for region in regions]
    for bound in ("min_rgb", "max_rgb"):
        if bound in mark and (not number(mark[bound]) or not 0 <= mark[bound] <= 255):
            raise ValueError(f"{name}: {bound} must be in [0, 255]")


def normalize_selection(config):
    """Validate the ordered selections before reading any fit frames."""
    if not isinstance(config, dict) or not isinstance(config.get("capture"), str) or not config["capture"].strip():
        raise ValueError("Expected a selection with a capture ID")
    parts, patches = config.get("parts", []), config.get("patches", [])
    names = {"RoomShell"}
    result = dict(capture=config["capture"], parts=[], patches=[])
    for key, entries, flag, normalize in (("parts", parts, "editable_material", normalize_part),
                                           ("patches", patches, "visual_only", normalize_patch)):
        if not isinstance(entries, list):
            raise ValueError(f"{key} must be a list")
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError(f"Expected a nonempty, unique part or patch name, got {name!r}")
            if any(c in '.:@/"%\\' or not c.isprintable() for c in name):
                raise ValueError(f"Invalid Godot node name: {name!r}")
            names.add(name)
            mark = dict(entry)
            if not isinstance(mark.setdefault(flag, True), bool):
                raise ValueError(f"{name}: {flag} must be a boolean")
            normalize(mark)
            result[key].append(mark)
    return result


def selection_mask(shape, mark):
    mask = np.zeros(shape, "u1")
    cv2.fillPoly(mask, [mark["outline"]], 1)
    for hole in mark["exclude"]:
        cv2.fillPoly(mask, [hole], 0)
    return mask.astype(bool)


def overlay_row(rgb, mark, mask, visible, face_count):
    sketch = rgb.copy()
    cv2.polylines(sketch, [mark["outline"]], True, (255, 198, 40), 1)
    for hole in mark["exclude"]:
        cv2.polylines(sketch, [hole], True, (255, 87, 164), 1)
    painted = rgb.copy()
    painted[visible] = 0.45 * rgb[visible] + 0.55 * np.array([36, 220, 92])
    inside = np.count_nonzero(visible & mask)
    coverage = inside / np.count_nonzero(mask)
    visible_pixels = np.count_nonzero(visible)
    containment = f"{inside / visible_pixels:.2%}" if visible_pixels else "n/a"
    h, w = mask.shape
    width = max(w, 320)
    height = round(h * width / w)
    row = Image.new("RGB", (2 * width, height + 48), "#233039")
    draw = ImageDraw.Draw(row)
    for i, (pixels, label) in enumerate((
        (sketch, f"{mark['name']}  |  fit {mark['fit_stamp']}"),
        (painted, f"{face_count} triangles  |  {coverage:.1%} of selection covered"),
    )):
        row.paste(Image.fromarray(pixels).resize((width, height)), (i * width, 48))
        draw.text((i * width + 8, 8), label, fill="white")
    draw.text((8, 27), "Gold outline  /  pink exclusions", fill="white")
    draw.text((width + 8, 27), f"Inside / visible: {inside} / {visible_pixels} pixels ({containment})", fill="white")
    return row


def save_overlay(rows, path):
    if rows:
        board = Image.new("RGB", (max(row.width for row in rows), sum(row.height for row in rows)), "#233039")
        y = 0
        for row in rows:
            board.paste(row, (0, y))
            y += row.height
    else:
        board = Image.new("RGB", (320, 30), "#233039")
        ImageDraw.Draw(board).text((8, 8), "RoomShell has no fit-selected parts", fill="white")
    board.save(path, quality=95)


def selected_faces(mesh, frame, mark, *, depth_margin=None):
    pose, k, _, z = frame
    mask = selection_mask(z.shape, mark)
    rot = pose[:3, :3]
    mesh_z, owner = depth_buffer(mesh["vertices"], mesh["faces"], rot, -rot.T @ pose[:3, 3],
                                 k, z.shape[::-1], 0.015)
    hit = owner >= 0
    valid_obs = hit & mask & (z > 0)
    diff = np.abs(z - mesh_z)
    if depth_margin is not None:
        margin = depth_margin
    elif mark.get("depth_margin") is not None:
        margin = float(mark["depth_margin"])
    else:
        # Preserve crisp 5 cm agreement for LiDAR/RGB-D sensors; automatically relax to the
        # distance-adaptive tolerance when noisy monocular depth sits > 5 cm off the fused mesh.
        obs_px = int(valid_obs.sum())
        strict_ok = int((valid_obs & (diff <= 0.05)).sum())
        if obs_px > 0 and strict_ok < 0.50 * obs_px:
            margin = np.maximum(0.08, 0.03 * np.maximum(z, 0.0))
        else:
            margin = 0.05
    agree = valid_obs & (diff <= margin)
    count = len(mesh["faces"])
    seen = np.bincount(owner[hit], minlength=count)
    inside = np.bincount(owner[agree], minlength=count)
    selected = (inside >= 2) & (inside > seen * 0.5)
    filt = mark.get("normal_filter")
    if filt is not None:
        selected &= abs(mesh["normals"] @ filt["axis"]) > filt["min_abs_dot"]
    return selected


def fit_patch(source: CaptureSource, allowed, marks):
    points, samples = [], []
    for i, stamp in enumerate(marks["fit_stamps"]):
        pose, k, rgb, z = fit_frame(source, stamp, allowed)
        region = np.zeros(z.shape, "u1")
        if "boxes_xyxy" in marks:
            x0, y0, x1, y1 = marks["boxes_xyxy"][i]
            region[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = 1
        else:
            cv2.fillPoly(region, [marks["polygons"][i]], 1)
        mask = (region > 0) & (z > 0)
        if "max_rgb" in marks:
            mask &= rgb.max(axis=2) < marks["max_rgb"]
        if "min_rgb" in marks:
            mask &= rgb.min(axis=2) >= marks["min_rgb"]
        y, x = np.nonzero(mask)
        points.append(backproject(np.column_stack([x, y]), z[y, x], k, pose))
        samples.append((pose, k, mask, z, rgb))
    cloud = np.concatenate(points)
    if len(cloud) < 3:
        raise ValueError(f"{marks['name']}: no valid depth in the marked fit regions")
    # Trim outlying depths before plane fitting. The center and both tangent axes
    # remain in the registered world frame for the multi-view footprint test.
    keep = cloud
    for _ in range(4):
        center = np.median(keep, axis=0)
        _, lengths, axes = np.linalg.svd(keep - center, full_matrices=False)
        if lengths[1] <= np.finfo(float).eps * max(keep.shape) * lengths[0]:
            raise ValueError(f"{marks['name']}: collinear depth samples cannot define a plane")
        residual = abs((cloud - center) @ axes[2])
        keep = cloud[residual <= 0.025]
        if len(keep) < 3:
            raise ValueError(f"{marks['name']}: no consistent plane in the fit depth")
    plane = (keep - center) @ axes[:2].T
    spacing = 0.015
    lo = np.floor(plane.min(axis=0) / spacing)
    hi = np.ceil(plane.max(axis=0) / spacing)
    a, b = np.meshgrid(np.arange(lo[0], hi[0] + 1), np.arange(lo[1], hi[1] + 1))
    world = center + (np.stack([a, b], axis=-1).reshape(-1, 2) * spacing) @ axes[:2]
    votes = np.zeros(len(world), int)
    colors = []
    for pose, k, mask, z, rgb in samples:
        cam = world @ pose[:3, :3].T + pose[:3, 3]
        u, v = np.rint(cam[:, :2] / np.maximum(cam[:, 2:], 1e-6) * k.diagonal()[:2] + k[:2, 2]).astype(int).T
        ids = np.flatnonzero((cam[:, 2] > 0) & (u >= 0) & (v >= 0) & (u < z.shape[1]) & (v < z.shape[0]))
        ids = ids[mask[v[ids], u[ids]] & (abs(z[v[ids], u[ids]] - cam[ids, 2]) <= 0.03)]
        votes[ids] += 1
        colors.extend(rgb[v[ids], u[ids]])
    grid = np.arange(len(world)).reshape(a.shape)
    a0, a1, b0, b1 = [x.ravel() for x in (grid[:-1, :-1], grid[:-1, 1:], grid[1:, :-1], grid[1:, 1:])]
    first = np.column_stack([a0, a1, b1])
    second = np.column_stack([a0, b1, b0])
    required_views = min(2, len(samples))
    valid_a, valid_b = [(votes[tri] >= required_views).all(axis=1) for tri in (first, second)]
    # Merge contiguous coplanar cells within each row, keeping the voted boundary exact.
    faces = [*first[valid_a & ~valid_b], *second[valid_b & ~valid_a]]
    for row, full in enumerate((valid_a & valid_b).reshape(a.shape[0]-1, a.shape[1]-1)):
        bounds = np.flatnonzero(np.diff(np.r_[False, full, False]))
        for left, right in bounds.reshape(-1, 2):
            tl, tr = grid[row, [left, right]]
            bl, br = grid[row+1, [left, right]]
            faces.extend([[tl, tr, br], [tl, br, bl]])
    faces = np.asarray(faces, dtype=np.int32)
    if not len(faces):
        raise ValueError(f"{marks['name']}: no supported planar footprint")
    eye = np.linalg.inv(samples[0][0])[:3, 3]
    tri = world[faces[0]]
    if np.cross(tri[1]-tri[0], tri[2]-tri[0]) @ (eye-tri[0]) < 0:
        faces = faces[:, [0, 2, 1]]
    color = np.tile(np.median(colors, axis=0).astype("u1"), (len(faces), 1))
    return world, faces, color


@dataclass
class MeshPart:
    name: str
    vertices: np.ndarray
    faces: np.ndarray
    normals: np.ndarray
    colors: np.ndarray
    editable_material: bool = False
    visual_only: bool = False
    physics_mode: str = "static"


def split_parts(mesh, source: CaptureSource, allowed, marks):
    remaining = np.ones(len(mesh["faces"]), dtype=bool)
    views = {}
    parts = []

    def subset(name, mask, editable=False, physics_mode="static"):
        return MeshPart(name, mesh["vertices"], mesh["faces"][mask], mesh["normals"][mask],
                        mesh["colors"][mask], editable_material=editable, physics_mode=physics_mode)

    for mark in marks:
        name = mark["name"]
        fit = fit_frame(source, mark["fit_stamp"], allowed)
        # Rasterize the full source so earlier selections still occlude faces behind them.
        selected = remaining & selected_faces(mesh, fit, mark)
        if not selected.any():
            raise ValueError(f"{name}: no unassigned faces in the fit selection")
        parts.append(subset(name, selected, mark["editable_material"], mark.get("physics_mode", "static")))
        remaining[selected] = False
        views[name] = camera_frame(mark["fit_stamp"], *fit[:2], source.capture_to_gltf)
    return [subset("RoomShell", remaining), *parts], views


def room_overlay(parts, marks, source: CaptureSource, allowed, *, draw_row=overlay_row):
    """Render the exported float32 triangles together so shells and patches occlude parts."""
    if not marks:
        return []
    vertices = np.concatenate([part.vertices[part.faces.ravel()] for part in parts]).astype(np.float32)
    faces = np.arange(len(vertices)).reshape(-1, 3)
    face_ends = np.cumsum([len(part.faces) for part in parts])
    rows = []
    for index, mark in enumerate(marks, start=1):  # The first exported node is the shell.
        pose, k, rgb, z = fit_frame(source, mark["fit_stamp"], allowed)
        rot = pose[:3, :3]
        _, owner = depth_buffer(vertices, faces, rot, -rot.T @ pose[:3, 3], k, z.shape[::-1], 0.015)
        visible = (face_ends[index - 1] <= owner) & (owner < face_ends[index])
        rows.append(draw_row(rgb, mark, selection_mask(z.shape, mark), visible, len(parts[index].faces)))
    return rows


def smooth_corner_normals(vertices, faces, face_normals, *, crease_deg=50.0):
    """Return area-weighted normals in face-corner order, preserving sharp creases."""
    tri = vertices[faces]
    area2 = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
    length = np.linalg.norm(face_normals, axis=1, keepdims=True)
    unit = face_normals / np.maximum(length, 1e-30)
    weighted = unit * area2[:, None]

    # Corners at the same vertex form a contiguous incidence list. Visit one
    # neighbor per active corner per iteration without building a dense matrix.
    vertex = faces.ravel()
    ordered = np.argsort(vertex, kind="stable")
    count = np.bincount(vertex, minlength=len(vertices))
    first = (count.cumsum() - count)[vertex]
    degree = count[vertex]
    corner = np.arange(len(vertex))
    summed = np.zeros((len(corner), 3), dtype=float)
    cutoff = np.cos(np.deg2rad(crease_deg))
    for offset in range(degree.max(initial=0)):
        corner = corner[degree[corner] > offset]
        neighbor = ordered[first[corner] + offset] // 3
        blend = np.einsum("ij,ij->i", unit[corner // 3], unit[neighbor]) >= cutoff
        summed[corner[blend]] += weighted[neighbor[blend]]
    length = np.linalg.norm(summed, axis=1, keepdims=True)
    return np.divide(summed, length, out=np.repeat(unit, 3, axis=0), where=length > 1e-15).reshape(-1, 3, 3)


def write_mesh(path, parts, capture_to_gltf, *, atlas_rgb=None, uv_per_part=None, orm_rgb=None, normal_rgb=None):
    if atlas_rgb is None and (orm_rgb is not None or normal_rgb is not None):
        raise ValueError("PBR surface maps require atlas_rgb")
    doc = dict(asset={"version": "2.0", "generator": "PlayLatch"}, scene=0, scenes=[dict(nodes=[0])],
               nodes=[dict(name="RoomGeometry", children=[], extras={})], meshes=[], buffers=[{}], bufferViews=[], accessors=[],
               materials=[dict(name="Captured finish", doubleSided=True,
                               pbrMetallicRoughness=dict(metallicFactor=0, roughnessFactor=1))])
    linear = capture_to_gltf[:3, :3]
    normal_transform = np.linalg.inv(linear)
    reverse_winding = np.linalg.det(linear) < 0
    binary = bytearray()
    if atlas_rgb is not None:
        if uv_per_part is None or len(uv_per_part) != len(parts):
            raise ValueError("Expected corner UVs for each textured part")
        doc["images"] = []
        doc["samplers"] = [dict(magFilter=9729, minFilter=9987, wrapS=33071, wrapT=33071)]
        doc["textures"] = []

        def embed(rgb):
            png = BytesIO()
            Image.fromarray(rgb).save(png, format="PNG")
            index = len(doc["images"])
            doc["images"].append(dict(bufferView=append_bytes(doc, binary, png.getvalue()), mimeType="image/png"))
            doc["textures"].append(dict(source=index, sampler=0))
            return index

        material = doc["materials"][0]
        pbr = material["pbrMetallicRoughness"]
        pbr["baseColorTexture"] = dict(index=embed(atlas_rgb))
        if orm_rgb is not None:
            orm = embed(orm_rgb)
            material["occlusionTexture"] = dict(index=orm, strength=0.85)
            pbr["metallicRoughnessTexture"] = dict(index=orm)
        if normal_rgb is not None:
            from .texture_bake import compute_corner_tangents

            material["normalTexture"] = dict(index=embed(normal_rgb), scale=0.65)
    for i, part in enumerate(parts):
        extras = {"part_id": part.name}
        if part.visual_only:
            extras["visual_only"] = True
        if part.physics_mode != "static":
            extras["physics_mode"] = part.physics_mode
        node = dict(name=part.name, extras=extras)
        doc["nodes"][0]["children"].append(len(doc["nodes"]))
        doc["nodes"].append(node)
        if not len(part.faces):
            continue  # Keep RoomShell at child index 0 even when parts consume all source faces.
        faces = part.faces[:, ::-1] if reverse_winding else part.faces
        tri = (part.vertices[faces.ravel()] @ linear.T + capture_to_gltf[:3, 3]).astype("<f4")
        if atlas_rgb is None:
            source_normals = part.normals
        else:
            corners = smooth_corner_normals(part.vertices, part.faces, part.normals)
            if reverse_winding:
                corners = corners[:, ::-1]
            source_normals = corners.reshape(-1, 3)
        normals = source_normals @ normal_transform
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-15)
        normal = (np.repeat(normals, 3, axis=0) if atlas_rgb is None else normals).astype("<f4")
        attrs = {semantic: append_array(doc, binary, data, "VEC3", 5126, 34962)
                 for semantic, data in (("POSITION", tri), ("NORMAL", normal))}
        if atlas_rgb is None:
            color = np.repeat(srgb_to_linear(part.colors), 3, axis=0).astype("<f4")
            attrs["COLOR_0"] = append_array(doc, binary, color, "VEC3", 5126, 34962)
        else:
            uv = np.asarray(uv_per_part[i], dtype="<f4").reshape(len(faces), 3, 2)
            if reverse_winding:
                uv = uv[:, ::-1]
            attrs["TEXCOORD_0"] = append_array(doc, binary, uv.reshape(-1, 2), "VEC2", 5126, 34962)
            if normal_rgb is not None:
                tangent = compute_corner_tangents(tri, normal, uv.reshape(-1, 2))
                attrs["TANGENT"] = append_array(doc, binary, tangent, "VEC4", 5126, 34962)
        doc["accessors"][attrs["POSITION"]].update(min=tri.min(axis=0).tolist(), max=tri.max(axis=0).tolist())
        node["mesh"] = len(doc["meshes"])
        doc["meshes"].append(dict(name=part.name, primitives=[dict(attributes=attrs, material=0)]))
    save_glb(path, doc, binary)


def numbers(values):
    return ", ".join(f"{n:.12g}" for n in values)


def camera_frame(t, e, k, capture_to_gltf):
    m = capture_to_gltf @ np.linalg.inv(e) @ CAMERA_AXES
    return (f"[{t:.9f}, Transform3D({numbers([*m[:3, :3].flat, *m[:3, 3]])}), "
            f"Vector4({numbers([k[0, 0], k[1, 1], k[0, 2], k[1, 2]])})]")


def versioned(path):
    target = path.with_name(f"{path.stem}-{digest(path)[:20]}{path.suffix}")
    path.rename(target)
    return target.name


def part_bounds(part, capture_to_gltf):
    corners = part.vertices[part.faces.ravel()]
    gltf = (corners @ capture_to_gltf[:3, :3].T + capture_to_gltf[:3, 3]).astype("<f4").astype(float)
    low, high = gltf.min(axis=0), gltf.max(axis=0)
    world_size = np.ptp(corners, axis=0)
    gltf_size = high - low
    min_m, max_m = low.round(4).tolist(), high.round(4).tolist()
    return dict(min=min_m, max=max_m, min_m=min_m, max_m=max_m, size_m=(high - low).round(4).tolist(),
                y_span_m=round(high[1]-low[1], 4),
                world_size_xyz_m=world_size.tolist(), gltf_size_xyz_m=gltf_size.tolist(),
                z_span_m=float(world_size[2]))


def room_readme(marks, repair, material_note, parts, command=(), room_label="PlayLatch room"):
    def names(entries):
        return ", ".join(f"`{entry['name']}`" for entry in entries) or "none"

    included = marks["patches"] if repair else []
    lines = [
        f"# {room_label} {marks['capture']}",
        "",
        "Open `project.godot` in Godot 4.7.2. Wait for the mesh to import, then press F5 to run the preview.",
        "Space plays or pauses the recorded route. Left and Right step through frames. R restarts playback.",
        "Press F for the free camera or P to walk. Use WASD to move and hold the right mouse button to look around.",
        "In free camera mode, Q/E lowers or raises the camera. Press F or P again to return from that mode.",
        "",
        "## Exported geometry",
        "",
        f"- Captured shell: `RoomShell`. Extracted parts: {names(marks['parts'])}.",
        f"- Planar repair is {'enabled' if repair else 'disabled'}. Configured patches: {names(marks['patches'])}.",
        f"- Included patches: {names(included)}.",
    ]
    lines.extend(["", "| Exported node | visual_only |", "| --- | --- |"])
    lines.extend(f"| `{part.name}` | `{str(part.visual_only).lower()}` |" for part in parts if len(part.faces))
    if material_note:
        lines.extend(["", material_note])
    if marks["parts"] or any(not patch["visual_only"] for patch in included):
        lines.extend(["", "In Walk mode, aim at a solid part and press E to move it and its collider 1.5 metres.",
                      "Press E again to restore it. Leaving Walk also restores the part."])
    lines.extend([
        "",
        "## Install and edit",
        "",
        "To install in a host game, copy the package into its own folder inside the project. Remove the copied",
        "`project.godot` and any `.godot/` cache, then instance `room.tscn` in your level.",
        "Save permanent part transforms and material overrides in `room.tscn`. Re-export to the same folder",
        "to refresh the geometry in `generated/`. Keep part names stable so authored overrides still apply.",
    ])
    if command:
        lines.extend(["", "Run this command from the original export working directory to reproduce the package.",
                      "", "```sh", shlex.join(command), "```"])
    return "\n".join(lines) + "\n"


def export(mesh, route, source: CaptureSource, selection, output, *, template, repair=False,
           overlay=None, room_prefix=None, command=(), seed_material=None, view_aliases=None,
           room_label="PlayLatch room", textured=False, texture_size=2048, pbr_maps=False,
           exposure_align=False, inpaint_unbaked=False, uv_packer="ortho"):
    """Publish an in-memory mesh and calibrated route using caller-supplied Godot templates.

    route contains time, world_to_cam, k, size and fit_stamps. Only fit_stamps
    may supply selection evidence. selection is the declarative JSON mapping.
    Baking PBR maps also enables textured export.
    """
    started = perf_counter()
    textured = textured or pbr_maps
    output, template = Path(output), Path(template)
    marks = normalize_selection(selection)
    transform = source.capture_to_gltf
    sizes, intrinsics = np.asarray(route["size"]), np.asarray(route["k"])
    if len(sizes) == 0 or len(sizes) != len(route["time"]):
        raise ValueError("Expected an image size for each recorded camera")
    if not np.all(sizes == sizes[0]) or not np.allclose(intrinsics[:, 0, 0], intrinsics[:, 1, 1]):
        raise ValueError("This viewer requires one recording size and square camera pixels")
    allowed = set(route["fit_stamps"])
    parts, views = split_parts(mesh, source, allowed, marks["parts"])
    if repair:
        for patch in marks["patches"]:
            v, f, c = fit_patch(source, allowed, patch)
            tri = v[f]
            n = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])
            parts.append(MeshPart(patch["name"], v, f, n/np.linalg.norm(n, axis=1, keepdims=True),
                                  c, visual_only=patch["visual_only"]))
    overlay_rows = None if overlay is None else room_overlay(parts, marks["parts"], source, allowed)
    output = output.resolve()
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent, prefix=".route-room-") as tmp:
        staged = Path(tmp) / "package"
        gen = staged / "generated"
        gen.mkdir(parents=True)
        shutil.copyfile(template / "project.godot.in", staged / "project.godot")
        addon = Path("addons/playlatch")
        if (template / addon).is_dir():
            shutil.copytree(template / addon, staged / addon)
            project = staged / "project.godot"
            if not re.search(r"^\s*\[editor_plugins\]\s*(?:;.*)?$", project.read_text(), re.M):
                with project.open("a") as config:
                    config.write('\n[editor_plugins]\nenabled=PackedStringArray("res://addons/playlatch/plugin.cfg")\n')
        shutil.copyfile(template / "review.gd", staged / "review.gd")
        preview = (template / "review.tscn").read_bytes()
        if not textured:
            # Omit opt-in preview properties while preserving the authored scene's bytes.
            preview = re.sub(rb"(?m)^; PlayLatch textured preview\r?\n[^\r\n]*\r?\n", b"", preview)
        (staged / "review.tscn").write_bytes(preview)
        for name in ("room_style.gd", "room_postprocess.gdshader"):
            if (template / name).is_file():
                shutil.copyfile(template / name, staged / name)
        wrapper = ('[gd_scene format=3]\n\n[ext_resource type="PackedScene" path="generated/layout.tscn"'
                   ' id="layout"]\n\n[node name="Room" instance=ExtResource("layout")]\n')
        (staged / "room.tscn").write_text(wrapper)
        material_note = seed_material(staged, output, parts) if seed_material else None
        readme = staged / "README.md"
        readme.write_text(room_readme(marks, repair, material_note, parts, command, room_label))
        bake_stats = None
        atlas = uvs = orm = normal_map = None
        if textured:
            from .texture_bake import _rasterize, bake_atlas, bake_pbr_maps, pack_uv_atlas

            uvs, packing = pack_uv_atlas(parts, texture_size=texture_size, method=uv_packer)
            raster = _rasterize(parts, uvs, texture_size) if pbr_maps else None
            atlas, bake_stats = bake_atlas(
                parts, uvs, source, route["fit_stamps"],
                texture_size=texture_size, packing=packing,
                linear_blend=exposure_align, exposure_compensation=exposure_align,
                inpaint_unbaked=inpaint_unbaked, raster=raster,
            )
            if pbr_maps:
                orm, normal_map, bake_stats["pbr_maps"] = bake_pbr_maps(
                    parts, uvs, atlas, texture_size=texture_size, raster=raster)
        write_mesh(gen / "room.glb", parts, transform, atlas_rgb=atlas, uv_per_part=uvs,
                   orm_rgb=orm, normal_rgb=normal_map)
        model = versioned(gen / "room.glb")
        shutil.copyfile(template / "room_collision.gd", gen / "collision.gd")
        collision = versioned(gen / "collision.gd")
        cameras_on_route = zip(route["time"], route["world_to_cam"], intrinsics, strict=True)
        rows = [camera_frame(t, e, k, transform) for t, e, k in cameras_on_route]
        w, h = sizes[0]
        view_meta = ""
        if views:
            entries = ",\n".join(f"{json.dumps(name, ensure_ascii=False)}: {frame}" for name, frame in views.items())
            view_meta += f"metadata/part_views = {{\n{entries}\n}}\n"
        for alias, name in (view_aliases or {}).items():
            if name in views:
                view_meta += f"metadata/{alias} = {views[name]}\n"
        (gen / "route.tres").write_text('[gd_resource type="Resource" format=3]\n\n[resource]\n'
            + f'metadata/source_size = Vector2i({w}, {h})\nmetadata/frames = [\n'
            + ",\n".join(rows) + '\n]\n' + view_meta)
        cameras = versioned(gen / "route.tres")
        sync_meta = ""
        if (template / "room_sync.gd").is_file():
            shutil.copyfile(template / "room_sync.gd", gen / "sync.gd")
            sync_name = versioned(gen / "sync.gd")
            sync_meta = f'metadata/playlatch_sync = "{sync_name}"\n'
        finishes = "".join(f'\n[node name="{part.name}" parent="RoomGeometry" index="{i}"]\n'
                           'material_override = SubResource("captured")\n'
                           for i, part in enumerate(parts)
                           if not textured and len(part.faces) and not part.editable_material)
        captured = '' if textured else '''[sub_resource type="StandardMaterial3D" id="captured"]
cull_mode = 2
vertex_color_use_as_albedo = true
roughness = 1.0

'''
        room_id = f"{room_prefix}-{marks['capture']}" if room_prefix else "playlatch-room"
        (gen / "layout.tscn").write_text(f'''[gd_scene format=3]
[ext_resource type="PackedScene" path="{model}" id="mesh"]
[ext_resource type="Resource" path="{cameras}" id="route"]
[ext_resource type="Script" path="{collision}" id="collision"]

{captured}[node name="RoomGeometry" instance=ExtResource("mesh")]
script = ExtResource("collision")
metadata/playlatch_room = {json.dumps(room_id, ensure_ascii=False)}
metadata/playlatch_capture = {json.dumps(marks["capture"])}
{sync_meta}metadata/route = ExtResource("route")
{finishes}''')
        if overlay_rows is not None:
            overlay = Path(overlay)
            preview = Path(tmp) / ("preview" + overlay.suffix)
            save_overlay(overlay_rows, preview)
        publish_scene(staged, output, room_id)
        if readme.exists():  # Re-export publishes generated assets into an existing package.
            readme.replace(output / "README.md")
        if overlay_rows is not None:
            overlay.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(preview, overlay)
    result = dict(glb=model, frames=len(rows),
                  faces={part.name: len(part.faces) for part in parts},
                  part_bounds={part.name: part_bounds(part, transform) for part in parts if len(part.faces)},
                  export_s=round(perf_counter()-started, 3))
    if textured:
        result["texture_bake"] = bake_stats
    return result


def _layout_string(layout, field):
    match = re.search(rf'^{re.escape(field)} = (".*")$', layout, re.MULTILINE)
    return json.loads(match[1]) if match else None


def _package_asset(generated, name, prefix, suffix):
    """Only follow immutable, local resources produced by the package exporter."""
    if not name or not re.fullmatch(rf"{prefix}-[0-9a-f]{{20}}\.{suffix}", name):
        raise ValueError(f"Expected a versioned {prefix} asset in {generated}")
    path = generated / name
    if not path.is_file() or path.stem != f"{prefix}-{digest(path)[:20]}":
        raise ValueError(f"Missing or modified package asset: {path}")
    return path


def _resource_name(layout, resource_id):
    match = re.search(rf'^\[ext_resource type="\w+" path="([^"]+)" id="{resource_id}"\]$', layout, re.M)
    return match[1] if match else None


def _validate_edits(edits):
    if edits is not None and not isinstance(edits, dict):
        raise ValueError("Expected edits keyed by source part name")
    for name, edit in (edits or {}).items():
        if not isinstance(edit, dict) or set(edit) - {"material_path", "material_rgba", "translation_world_m"}:
            raise ValueError(f"{name}: unsupported edit")
        for key, size in (("translation_world_m", 3), ("material_rgba", 4)):
            if key in edit:
                values = edit[key]
                if not isinstance(values, list) or len(values) != size or not all(number(n) for n in values):
                    raise ValueError(f"{name}: expected {size} finite numbers for {key}")
        if "material_path" in edit and not (isinstance(edit["material_path"], str) and edit["material_path"]):
            raise ValueError(f"{name}: expected a material resource path")


def revise_room(room_dir, v2_glb, selection, source: CaptureSource, edits=None, *, allow_blocked=False,
                repair_store_path=None, template=None, room_prefix=None):
    """Match against the installed author's original GLB, and commit via one layout rename."""
    room = Path(room_dir).resolve()
    generated = room / "generated"
    layout_path = generated / "layout.tscn"
    if not layout_path.is_file() or not (room / "room.tscn").is_file():
        raise ValueError(f"Expected an installed PlayLatch room: {room}")
    layout = layout_path.read_text()
    room_id = _layout_string(layout, "metadata/playlatch_room")
    capture = _layout_string(layout, "metadata/playlatch_capture")
    if isinstance(selection, (str, Path)):
        selection = json.loads(Path(selection).read_text())
    if (not room_id or (capture and capture != selection["capture"])
            or (room_prefix and room_id != f'{room_prefix}-{selection["capture"]}')):
        raise ValueError("Room marker or capture does not match the selection")
    original = _layout_string(layout, "metadata/playlatch_reference") or _resource_name(layout, "mesh")
    reference = _package_asset(generated, original, "room", "glb")
    route = _package_asset(generated, _resource_name(layout, "route"), "route", "tres")
    collision_name = _resource_name(layout, "collision")
    collision = _package_asset(generated, collision_name, "collision", "gd") if collision_name else None
    _validate_edits(edits)
    with TemporaryDirectory(dir=room.parent, prefix=".room-revision-") as tmp:
        staged = Path(tmp)
        gen = staged / "generated"
        gen.mkdir()
        model = gen / "room.glb"
        shutil.copyfile(v2_glb, model)
        manifest = match_scene(model, selection, source, edits, v1_glb=reference)
        blocked = [p["name"] for p in manifest["parts"] if p["source_backed"]["blocked"]]
        manifest["room_id"] = room_id
        manifest_path = gen / "transfer.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        report = versioned(manifest_path)
        result = dict(published=False, blocked=blocked, manifest=f"generated/{report}",
                      v2_sha256=manifest["v2_sha256"])
        if blocked and not allow_blocked:
            (gen / report).replace(generated / report)
            return result

        model_name = versioned(model)
        if template:
            sync_source = Path(template) / "room_sync.gd"
        else:
            sync_source = _package_asset(generated, _layout_string(layout, "metadata/playlatch_sync"), "sync", "gd")
        shutil.copyfile(sync_source, gen / "sync.gd")
        sync = versioned(gen / "sync.gd")
        if collision is None:  # Early standalone exports predate the collision resource.
            if template is None:
                raise ValueError("Supply a template with room_collision.gd for this legacy package")
            shutil.copyfile(Path(template) / "room_collision.gd", gen / "collision.gd")
            collision_name = versioned(gen / "collision.gd")

        # The authored scene inherits v1 node paths. Empty edit anchors receive its
        # overrides, so Godot can never attach a stale override to a reordered v2 mesh.
        doc, _ = load_glb(reference)
        root, = doc["scenes"][doc.get("scene", 0)]["nodes"]
        geometry = doc["nodes"][root]
        parent = json.dumps(geometry["name"], ensure_ascii=False)
        anchors = [f'[node name={parent} type="Node3D" parent="."]']
        for index in geometry["children"]:
            node = doc["nodes"][index]
            name = json.dumps(node["name"], ensure_ascii=False)
            anchors.append(f'[node name={name} type="MeshInstance3D" parent={parent}]')
        store = _layout_string(layout, "repair_store_path") or ""
        if repair_store_path is not None:
            store = str(repair_store_path)
        updated = f'''[gd_scene format=3]
[ext_resource type="PackedScene" path="{model_name}" id="mesh"]
[ext_resource type="Resource" path="{route.name}" id="route"]
[ext_resource type="Script" path="{collision_name}" id="collision"]
[ext_resource type="Script" path="{sync}" id="sync"]

[node name="Room" type="Node3D"]
script = ExtResource("sync")
manifest_name = "{report}"
repair_store_path = {json.dumps(store)}
metadata/playlatch_room = {json.dumps(room_id, ensure_ascii=False)}
metadata/playlatch_capture = {json.dumps(selection["capture"])}
metadata/playlatch_reference = "{reference.name}"
metadata/playlatch_sync = "{sync}"
metadata/route = ExtResource("route")

''' + "\n\n".join(anchors) + '''

[node name="Geometry" type="Node3D" parent="."]
script = ExtResource("collision")

[node name="Revision" parent="Geometry" instance=ExtResource("mesh")]
'''
        # publish_room reuses installed immutable assets. Verify reused bytes
        # before switching away from a working layout.
        for asset in gen.iterdir():
            installed = generated / asset.name
            if installed.exists() and digest(installed) != digest(asset):
                raise ValueError(f"Conflicting installed revision asset: {installed}")
        (gen / "layout.tscn").write_text(updated)
        publish_scene(staged, room, room_id)
        return dict(result, published=True, glb=model_name)


revise_scene = revise_room
scene_readme = room_readme
scene_overlay = room_overlay

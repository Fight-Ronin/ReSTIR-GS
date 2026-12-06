"""Training-free low-poly asset upgrader with calibrated multi-view scoring and floor healing.

Upgrades rough selected v1 scan parts into clean, watertight, base-pivoted low-poly v2
GLB assets while verifying every candidate against calibrated RGB-D observations and
PlayLatch's cross-topology room_transfer gate. External/agentic or neural candidate
meshes can be supplied via extra_candidates and ranked with the exact same verifier.
"""
import copy
from dataclasses import dataclass, replace
from functools import cache
import json
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

from .capture import CaptureSource, backproject
from .glb import append_array, append_bytes, digest, load_glb, save_glb, srgb_to_linear
from .scene_transfer import (
    _reference,
    _sample_observing_views,
    _transform,
    _verify_completion_freespace,
    decide_part,
    mesh_nodes,
    project_scene,
)


@dataclass
class UpgradeCandidate:
    recipe: str
    triangles: np.ndarray  # (F, 3, 3) capture-world metres
    rgb: tuple[int, int, int] | np.ndarray  # (3,) or (F, 3) uint8 sRGB
    is_floor_standing: bool = False
    is_completed_3d: bool = False
    metadata: dict | None = None


def _srgb_bytes(linear):
    linear = np.clip(linear, 0.0, 1.0)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    return np.rint(srgb * 255).astype(np.uint8)


def _accessor_rows(doc, binary, accessor, count, width, dtype):
    view = doc["bufferViews"][accessor["bufferView"]]
    return np.ndarray((count, width), dtype, buffer=binary,
                      offset=view.get("byteOffset", 0) + accessor.get("byteOffset", 0),
                      strides=(view.get("byteStride", width * dtype.itemsize), dtype.itemsize))


def _candidate_array(doc, binary, index):
    """Read a mesh accessor, including interleaved base data and sparse overrides."""
    acc = doc["accessors"][index]
    dtype = np.dtype({5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2",
                      5125: "<u4", 5126: "<f4"}[acc["componentType"]])
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    if "bufferView" in acc:
        values = _accessor_rows(doc, binary, acc, acc["count"], width, dtype)
    else:
        values = np.zeros((acc["count"], width), dtype)
    if "sparse" in acc:
        sparse = acc["sparse"]
        indices = sparse["indices"]
        index_type = np.dtype({5121: "u1", 5123: "<u2", 5125: "<u4"}[indices["componentType"]])
        rows = _accessor_rows(doc, binary, indices, sparse["count"], 1, index_type).ravel()
        values = values.copy()
        values[rows] = _accessor_rows(doc, binary, sparse["values"], sparse["count"], width, dtype)
    if acc.get("normalized"):
        values = np.maximum(values.astype(float) / np.iinfo(dtype).max, -1.)
    return values


def _candidate_primitives(doc, binary):
    """Use mesh_nodes' active-scene, physical-node and node-index ordering for both passes."""
    instances = []

    def visit(index, parent):
        node = doc["nodes"][index]
        extras = node.get("extras")
        if isinstance(extras, dict) and extras.get("visual_only") is True:
            return
        world = parent @ _transform(node)
        if "mesh" in node:
            instances.append((index, world, node["mesh"]))
        for child in node.get("children", []):
            visit(child, world)

    for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
        visit(root, np.eye(4))
    for _, world, mesh in sorted(instances, key=lambda item: item[0]):
        for prim in doc["meshes"][mesh]["primitives"]:
            mode = prim.get("mode", 4)
            if mode < 4:
                continue
            positions = _candidate_array(doc, binary, prim["attributes"]["POSITION"])
            indices = (_candidate_array(doc, binary, prim["indices"]).ravel()
                       if "indices" in prim else np.arange(len(positions)))
            if mode == 4:
                faces = indices.reshape(-1, 3)
            elif mode == 5:
                faces = np.column_stack((indices[:-2], indices[1:-1], indices[2:]))
                faces[1::2] = faces[1::2, [1, 0, 2]]
            elif mode == 6:
                faces = np.column_stack((np.full_like(indices[2:], indices[0]), indices[1:-1], indices[2:]))
            else:
                raise ValueError(f"Unsupported primitive mode {mode}")
            if len(faces):
                yield world, prim, positions, faces


def _primitive_colors(doc, binary, prim, faces, default_rgb):
    attrs = prim["attributes"]
    if "COLOR_0" in attrs:
        colors = _candidate_array(doc, binary, attrs["COLOR_0"])
        if colors.dtype.kind != "f":
            raise ValueError("Integer vertex colors must be normalized")
        return _srgb_bytes(colors[faces, :3].mean(axis=1))

    rgb = default_rgb
    if "material" in prim:
        mat = doc["materials"][prim["material"]]
        factor = mat.get("pbrMetallicRoughness", {}).get("baseColorFactor")
        if factor is not None:
            rgb = _srgb_bytes(factor[:3])
    return np.tile(np.asarray(rgb, np.uint8), (len(faces), 1))


def load_candidate_glb(path, capture_to_gltf, *, recipe=None, default_rgb=(205, 198, 188),
                       is_floor_standing=True, is_completed_3d=True):
    """Load an external GLB (from Blender bpy, an agent, or a 3D model) as an UpgradeCandidate."""
    path = Path(path)
    doc, binary = load_glb(path)
    tris, colors = [], []
    to_capture = np.linalg.inv(capture_to_gltf)
    for world, prim, positions, faces in _candidate_primitives(doc, binary):
        transform = to_capture @ world
        vertices = positions @ transform[:3, :3].T + transform[:3, 3]
        tris.append(vertices[faces])
        colors.append(_primitive_colors(doc, binary, prim, faces, default_rgb))
    if not tris:
        raise ValueError(f"External candidate GLB contains no physical triangles: {path}")
    return UpgradeCandidate(
        recipe=recipe or f"external:{path.stem}",
        triangles=np.concatenate(tris),
        rgb=np.concatenate(colors),
        is_floor_standing=is_floor_standing,
        is_completed_3d=is_completed_3d,
        metadata=dict(source_glb=str(path)),
    )


def _up_basis(capture_to_gltf):
    """Build an orthonormal (u, v, up) basis in capture-world where up maps to glTF +Y."""
    to_capture = np.linalg.inv(np.asarray(capture_to_gltf, float))[:3, :3]
    up = to_capture @ np.array([0.0, 1.0, 0.0])
    up = up / np.linalg.norm(up)
    ref = np.array([1.0, 0.0, 0.0]) if abs(up[0]) < 0.9 else np.array([0.0, 0.0, 1.0])
    u = np.cross(ref, up)
    u = u / np.linalg.norm(u)
    v = np.cross(up, u)
    v = v / np.linalg.norm(v)
    return np.stack([u, v, up], axis=0)  # rows are capture-world unit vectors


def _to_local(points, basis):
    return np.asarray(points, float) @ basis.T


def _to_world(points_local, basis):
    return np.asarray(points_local, float) @ basis


def _fit_circle_2d(xy):
    a = np.column_stack([2.0 * xy[:, 0], 2.0 * xy[:, 1], np.ones(len(xy))])
    b = (xy[:, 0] ** 2) + (xy[:, 1] ** 2)
    sol, *_ = np.linalg.lstsq(a, b, rcond=None)
    cx, cy, c = sol
    r = float(np.sqrt(max(1e-6, c + cx * cx + cy * cy)))
    return float(cx), float(cy), r


def _fit_obb_2d(xy, trim_pct=2.0):
    """Minimum-area 2D oriented bounding box with optional percentile trimming against scan outliers."""
    pts = np.asarray(xy, np.float32).reshape(-1, 1, 2)
    (cx, cy), (w, h), angle_deg = cv2.minAreaRect(pts)
    rad = np.deg2rad(angle_deg)
    c, s = float(np.cos(rad)), float(np.sin(rad))
    axis_x = np.array([c, s], float)
    axis_y = np.array([-s, c], float)
    if w < h:
        w, h = h, w
        axis_x, axis_y = axis_y, -axis_x
    if trim_pct > 0 and len(xy) >= 24:
        proj_x = xy @ axis_x
        proj_y = xy @ axis_y
        x0, x1 = np.percentile(proj_x, [trim_pct, 100.0 - trim_pct])
        y0, y1 = np.percentile(proj_y, [trim_pct, 100.0 - trim_pct])
        w = max(float(x1 - x0), 1e-3)
        h = max(float(y1 - y0), 1e-3)
        center = 0.5 * (x0 + x1) * axis_x + 0.5 * (y0 + y1) * axis_y
        return center, w, h, axis_x, axis_y
    return np.array([cx, cy], float), float(max(w, 1e-3)), float(max(h, 1e-3)), axis_x, axis_y


def _orient_outward(tris):
    """Ensure closed/convex-ish triangle soup has consistent outward winding from its centroid."""
    center = tris.reshape(-1, 3).mean(axis=0)
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    normals = np.cross(b - a, c - a)
    mids = tris.mean(axis=1) - center
    flip = (normals * mids).sum(axis=1) < 0
    out = tris.copy()
    out[flip] = out[flip, ::-1]
    return out


def _make_frustum_local(cx, cy, z0, z1, r0, r1, segments=28, cap_bottom=True, cap_top=True):
    """Outward-facing vertical cylinder/frustum in (u, v, up) local coordinates."""
    angles = np.linspace(0.0, 2.0 * np.pi, segments, endpoint=False)
    cos_a, sin_a = np.cos(angles), np.sin(angles)
    bot = np.column_stack([cx + r0 * cos_a, cy + r0 * sin_a, np.full(segments, z0)])
    top = np.column_stack([cx + r1 * cos_a, cy + r1 * sin_a, np.full(segments, z1)])
    verts = [bot, top]
    faces = []
    for i in range(segments):
        j = (i + 1) % segments
        faces.append([i, j, segments + j])
        faces.append([i, segments + j, segments + i])
    offset = 2 * segments
    if cap_bottom:
        verts.append(np.array([[cx, cy, z0]]))
        for i in range(segments):
            j = (i + 1) % segments
            faces.append([offset, j, i])
        offset += 1
    if cap_top:
        verts.append(np.array([[cx, cy, z1]]))
        for i in range(segments):
            j = (i + 1) % segments
            faces.append([offset, segments + i, segments + j])
    return np.vstack(verts)[np.asarray(faces, np.int32)]


def _make_box_local(center_xy, w, h, axis_x, axis_y, z0, z1, taper_top=1.0):
    """Outward-facing oriented rectangular box or tapered frustum in (u, v, up) coords."""
    signs = np.array([[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]])
    bot_xy = center_xy + signs[:, 0:1] * w * axis_x + signs[:, 1:2] * h * axis_y
    top_xy = center_xy + signs[:, 0:1] * (w * taper_top) * axis_x + signs[:, 1:2] * (h * taper_top) * axis_y
    v = np.vstack([
        np.column_stack([bot_xy, np.full(4, z0)]),
        np.column_stack([top_xy, np.full(4, z1)]),
    ])
    faces = np.array([
        [0, 3, 2], [0, 2, 1],  # bottom (-z)
        [4, 5, 6], [4, 6, 7],  # top (+z)
        [0, 1, 5], [0, 5, 4],  # -y side
        [1, 2, 6], [1, 6, 5],  # +x side
        [2, 3, 7], [2, 7, 6],  # +y side
        [3, 0, 4], [3, 4, 7],  # -x side
    ], np.int32)
    return v[faces]


def _make_hollow_bin_local(center_xy, w, h, axis_x, axis_y, z0, z1, wall=0.028, bottom_t=0.025,
                           bot_w=None, bot_h=None, bot_center_xy=None):
    """Watertight open-top tapered rectangular basket/bin in (u, v, up) coords."""
    signs = np.array([[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]])
    ow_top, oh_top = w, h
    ow_bot = w * 0.85 if bot_w is None else bot_w
    oh_bot = h * 0.85 if bot_h is None else bot_h
    c_bot = center_xy if bot_center_xy is None else bot_center_xy
    iw_top, ih_top = max(0.04, ow_top - 2 * wall), max(0.04, oh_top - 2 * wall)
    iw_bot, ih_bot = max(0.04, ow_bot - 2 * wall), max(0.04, oh_bot - 2 * wall)
    z_in = min(z0 + bottom_t, z1 - 0.02)

    def ring(c_xy, rw, rh, z):
        xy = c_xy + signs[:, 0:1] * rw * axis_x + signs[:, 1:2] * rh * axis_y
        return np.column_stack([xy, np.full(4, z)])

    ob = ring(c_bot, ow_bot, oh_bot, z0)    # 0..3
    ot = ring(center_xy, ow_top, oh_top, z1)    # 4..7
    it = ring(center_xy, iw_top, ih_top, z1)    # 8..11
    ib = ring(c_bot, iw_bot, ih_bot, z_in)  # 12..15
    v = np.vstack([ob, ot, it, ib])
    faces = [
        [0, 3, 2], [0, 2, 1],        # outer bottom (-z)
        [12, 13, 14], [12, 14, 15],  # inner bottom (+z)
    ]
    for i in range(4):
        j = (i + 1) % 4
        # Outer walls (facing outward)
        faces.extend([[i, j, 4 + j], [i, 4 + j, 4 + i]])
        # Top rim (facing +z)
        faces.extend([[4 + i, 4 + j, 8 + j], [4 + i, 8 + j, 8 + i]])
        # Inner walls (facing inward)
        faces.extend([[8 + i, 8 + j, 12 + j], [8 + i, 12 + j, 12 + i]])
    return v[np.asarray(faces, np.int32)]


def _estimate_local_floor(shell_local, center_xy, lateral_span, z_low, *, allow_contact=False):
    """Estimate the local supporting floor height beneath a part from RoomShell vertices."""
    if not len(shell_local):
        return None
    dist = np.linalg.norm(shell_local[:, :2] - center_xy, axis=1)
    nearby = dist < max(0.9, 0.9 * lateral_span)
    if allow_contact:
        # Volumetric references may already include or hover slightly above the base (e.g.
        # partial-leg furniture scans). Pick the dominant (largest-area) horizontal shell
        # plane in [z_low - 0.35, z_low + 0.08] so leftover rim fragments cannot override
        # the surrounding floor plane.
        tris = shell_local.reshape(-1, 3, 3)
        a, b, c = tris.transpose(1, 0, 2)
        normals = np.cross(b - a, c - a)
        areas = 0.5 * np.linalg.norm(normals, axis=1)
        horizontal = (areas > 1e-6) & (np.abs(normals[:, 2]) > 0.9 * (2.0 * areas))
        tri_center = tris.mean(axis=1)
        tri_near = np.linalg.norm(tri_center[:, :2] - center_xy, axis=1) < max(1.1, 1.1 * lateral_span)
        band = horizontal & tri_near & (tri_center[:, 2] >= z_low - 0.35) & (tri_center[:, 2] <= z_low + 0.08)
        if band.any():
            bz = tri_center[band, 2]
            ba = areas[band]
            # If a substantial horizontal supporting plane (>= 0.25 m^2, e.g. a real floor or
            # tabletop) already exists right at z_low, prefer it so small objects on low tables
            # do not snap down to the floor below. Otherwise pick the largest-area plane in band
            # so tiny leftover furniture-rim fragments cannot override the surrounding floor.
            at_z_low = np.abs(bz - z_low) <= 0.05
            if at_z_low.any() and float(ba[at_z_low].sum()) >= 0.25:
                return float(np.median(bz[at_z_low]))
            best_z, best_area = float(bz[0]), -1.0
            for zc in np.unique(np.round(bz, 2)):
                in_plane = np.abs(bz - zc) <= 0.035
                a_sum = float(ba[in_plane].sum())
                if a_sum > best_area:
                    best_area = a_sum
                    best_z = float(np.median(bz[in_plane]))
            return best_z
    near = shell_local[nearby]
    below = near[(near[:, 2] < z_low - 0.35) & (near[:, 2] > z_low - 1.25)]
    if len(below) < 25:
        below = shell_local[(shell_local[:, 2] < z_low - 0.35) & (shell_local[:, 2] > z_low - 1.25)]
    if len(below) < 25:
        return None
    return float(np.percentile(below[:, 2], 15))


def _yaw_matrix(angle):
    c, s = np.cos(angle), np.sin(angle)
    return np.array([[c, -s], [s, c]])


def _refine_horizontal(tree, measured, yaw, scale, shift):
    """Fit measured points to the candidate surface without pulling unseen supports toward the scan."""
    rotation = _yaw_matrix(yaw)
    for _ in range(10):
        query = (measured - shift) / scale
        query[:, :2] = query[:, :2] @ rotation
        distance, index = tree.query(query)
        keep = distance <= np.percentile(distance, 80)
        source = tree.data[index[keep], :2] * scale
        target = measured[keep, :2]
        a = source - source.mean(axis=0)
        b = target - target.mean(axis=0)
        dot = (a * b).sum()
        cross = (a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum()
        if abs(dot) + abs(cross) < 1e-12:
            break
        new_yaw = np.arctan2(cross, dot)
        rotation = _yaw_matrix(new_yaw)
        new_xy = target.mean(axis=0) - source.mean(axis=0) @ rotation.T
        converged = np.linalg.norm(new_xy - shift[:2]) < 1e-5 and abs(new_yaw - yaw) < 1e-5
        yaw, shift[:2] = new_yaw, new_xy
        if converged:
            break
    return yaw, shift


def align_external_candidate(candidate, v1_node, shell_node, part, capture_to_gltf) -> list[UpgradeCandidate]:
    """Register an upright asset against a partial observation in capture-world metres."""
    basis = _up_basis(capture_to_gltf)
    ref = v1_node.triangles.reshape(-1, 3)
    src = candidate.triangles.reshape(-1, 3)
    ref_diag = np.linalg.norm(np.ptp(ref, axis=0))
    src_diag = np.linalg.norm(np.ptp(src, axis=0))
    delta = (src.min(0) + src.max(0) - ref.min(0) - ref.max(0)) / 2
    measured = _to_local(ref, basis)
    local = _to_local(src, basis)
    center, w, h, axis, _ = _fit_obb_2d(measured[:, :2])
    origin, sw, sh, src_axis, _ = _fit_obb_2d(local[:, :2], trim_pct=0)
    z0, top = np.percentile(measured[:, 2], [4, 96])
    bottom = local[:, 2].min()
    height = np.ptp(local[:, 2])
    floor = None
    if shell_node is not None and candidate.is_floor_standing:
        shell = _to_local(shell_node.triangles.reshape(-1, 3), basis)
        floor = _estimate_local_floor(shell, center, w, z0, allow_contact=(top - z0 >= .25 * w))

    candidates = []
    transforms = []
    if ref_diag > 0 and 0.45 <= src_diag / ref_diag <= 2.2 and np.linalg.norm(delta) <= 0.6 * ref_diag:
        orig_grounded = bool(candidate.is_floor_standing and floor is not None and abs(bottom - floor) <= 0.12)
        identity = dict(mode="original", scale=1., yaw_deg=0., translation_m=[0., 0., 0.],
                        grounded=orig_grounded, M_gltf=np.eye(4).tolist())
        candidates.append(replace(
            candidate, is_floor_standing=orig_grounded,
            metadata={**(candidate.metadata or {}), "alignment": identity},
        ))
        transforms.append(np.array([1., 1., 0., 0., 0., 0.]))
    footprint_scale = np.hypot(w, h) / np.hypot(sw, sh)
    # A tabletop-only asset should stay at the observed top even if a floor is visible below.
    grounded = floor is not None and height * footprint_scale >= 0.5 * (top - floor)
    scales = [("footprint", footprint_scale)]
    target_height = top - (floor if grounded else z0)
    if height > 1e-6 and target_height > 1e-6:
        height_scale = target_height / height
        if not np.isclose(height_scale, footprint_scale, rtol=0.01):
            scales.append(("height", height_scale))

    # Bound nearest-neighbor work independently of mesh resolution. Include face
    # interiors and edge midpoints so coarse assets also offer correspondence points.
    triangles = local.reshape(-1, 3, 3)
    triangles = triangles[::max(1, int(np.ceil(len(triangles) / 2048)))]
    samples = np.vstack((triangles.reshape(-1, 3), triangles.mean(axis=1),
                         ((triangles + np.roll(triangles, 1, axis=1)) / 2).reshape(-1, 3)))
    tree = cKDTree(samples)
    measured = measured[::max(1, int(np.ceil(len(measured) / 2048)))]
    base_yaw = np.arctan2(axis[1], axis[0]) - np.arctan2(src_axis[1], src_axis[0])
    for quarter in range(4):
        initial = base_yaw + quarter * np.pi / 2
        for fit, scale in scales:
            xy = center - origin @ _yaw_matrix(initial).T * scale
            dz = floor - bottom * scale if grounded else top - local[:, 2].max() * scale
            yaw, shift = _refine_horizontal(tree, measured, initial, scale, np.array([*xy, dz]))
            key = np.array([scale, np.cos(yaw), np.sin(yaw), *shift])
            if any(np.allclose(key, old, rtol=0, atol=1e-5) for old in transforms):
                continue
            transforms.append(key)
            local_rotation = np.eye(3)
            local_rotation[:2, :2] = _yaw_matrix(yaw)
            sim3 = np.eye(4)
            sim3[:3, :3] = basis.T @ local_rotation @ basis * scale
            sim3[:3, 3] = _to_world(shift, basis)
            world = candidate.triangles @ sim3[:3, :3].T + sim3[:3, 3]
            aligned_gltf = capture_to_gltf @ sim3 @ np.linalg.inv(capture_to_gltf)
            alignment = dict(mode="auto_sim3", scale=float(scale), yaw_deg=float(np.rad2deg(yaw)),
                             translation_m=sim3[:3, 3].tolist(), grounded=bool(grounded),
                             M_gltf=aligned_gltf.tolist())
            candidates.append(replace(candidate, recipe=f"{candidate.recipe}@yaw{quarter * 90}-{fit}",
                                      triangles=world, is_floor_standing=grounded,
                                      metadata={**(candidate.metadata or {}), "alignment": alignment}))
    return candidates


def _sample_part_color(node, part, source: CaptureSource):
    """Sample median sRGB color of a v1 part from its primary calibrated RGB-D view."""
    obs = source.observation(part["fit_stamp"])
    depth, face, owners = project_scene([node], obs.k, obs.world_to_cam, obs.depth_m.shape)
    z = obs.depth_m
    valid = (face >= 0) & (z > 0) & (np.abs(z - depth) <= 0.08)
    if valid.sum() < 16:
        valid = face >= 0
    if valid.sum() == 0:
        return (215, 212, 206)
    median = np.median(obs.rgb[valid], axis=0)
    return tuple(int(np.clip(round(c), 0, 255)) for c in median)


def generate_parametric_candidates(v1_node, shell_node, part, source: CaptureSource, capture_to_gltf):
    """Generate clean, scene-agnostic low-poly geometric candidates for a selected v1 part."""
    basis = _up_basis(capture_to_gltf)
    pts_local = _to_local(v1_node.triangles.reshape(-1, 3), basis)
    shell_local = _to_local(shell_node.triangles.reshape(-1, 3), basis) if shell_node is not None else np.empty((0, 3))

    rgb = _sample_part_color(v1_node, part, source)
    xy = pts_local[:, :2]
    z_min = float(np.percentile(pts_local[:, 2], 5))
    z_top = float(np.percentile(pts_local[:, 2], 80))
    z_extent = float(pts_local[:, 2].max() - pts_local[:, 2].min())

    obb_center, obb_w, obb_h, ax_x, ax_y = _fit_obb_2d(xy)
    lateral_span = max(obb_w, obb_h)

    # Outer rim circle fit
    c0 = 0.5 * (xy.min(axis=0) + xy.max(axis=0))
    d0 = np.linalg.norm(xy - c0, axis=1)
    rim = xy[d0 >= np.percentile(d0, 65)]
    cx, cy, _ = _fit_circle_2d(rim if len(rim) >= 6 else xy)
    radius = float(np.percentile(np.linalg.norm(xy - np.array([cx, cy]), axis=1), 98))

    candidates = []
    is_thin_surface = z_extent < 0.25 * lateral_span

    if is_thin_surface:
        slab_t = float(np.clip(max(z_extent, 0.032), 0.030, 0.055))
        z_bot = z_top - slab_t
        z_floor = _estimate_local_floor(shell_local, obb_center, lateral_span, z_bot)

        # 1. Clean circular slab
        round_slab = _make_frustum_local(cx, cy, z_bot, z_top, radius, radius, segments=32)
        candidates.append(UpgradeCandidate(
            recipe="round_slab",
            triangles=_to_world(round_slab, basis),
            rgb=rgb,
            is_floor_standing=False,
            is_completed_3d=False,
            metadata=dict(shape="round", radius_m=round(radius, 4), thickness_m=round(slab_t, 4)),
        ))

        # 2. Clean rectangular slab
        rect_slab = _make_box_local(obb_center, obb_w, obb_h, ax_x, ax_y, z_bot, z_top)
        candidates.append(UpgradeCandidate(
            recipe="rect_slab",
            triangles=_to_world(rect_slab, basis),
            rgb=rgb,
            is_floor_standing=False,
            is_completed_3d=False,
            metadata=dict(shape="rect", width_m=round(obb_w, 4), length_m=round(obb_h, 4), thickness_m=round(slab_t, 4)),
        ))

        if z_floor is not None and (z_bot - z_floor) >= 0.35:
            height = z_top - z_floor
            # 3. Completed round pedestal table
            r_col = float(np.clip(0.095 * radius, 0.032, 0.065))
            r_base = float(np.clip(0.55 * radius, 0.16, 0.30))
            ped_parts = [
                round_slab,
                _make_frustum_local(cx, cy, z_bot - 0.025, z_bot, r_col * 2.2, r_col * 3.4, segments=16, cap_top=False),
                _make_frustum_local(cx, cy, z_floor + 0.08, z_bot - 0.025, r_col, r_col, segments=16, cap_top=False, cap_bottom=False),
                _make_frustum_local(cx, cy, z_floor + 0.02, z_floor + 0.08, r_base * 0.95, r_col * 1.4, segments=24, cap_top=False, cap_bottom=False),
                _make_frustum_local(cx, cy, z_floor, z_floor + 0.02, r_base, r_base * 0.95, segments=24, cap_top=False),
            ]
            candidates.append(UpgradeCandidate(
                recipe="round_pedestal_table",
                triangles=_to_world(np.concatenate(ped_parts), basis),
                rgb=rgb,
                is_floor_standing=True,
                is_completed_3d=True,
                metadata=dict(shape="round_pedestal", radius_m=round(radius, 4), height_m=round(height, 4), z_floor=round(z_floor, 4)),
            ))

            # 4. Completed rectangular 4-legged table (slab + recessed apron + 4 tapered legs)
            inset_x = min(0.11, 0.14 * obb_w)
            inset_y = min(0.11, 0.14 * obb_h)
            apron_h = min(0.065, 0.10 * height)
            leg_w = float(np.clip(0.055 * min(obb_w, obb_h), 0.04, 0.065))
            apron = _make_box_local(
                obb_center, max(0.1, obb_w - 1.6 * inset_x), max(0.1, obb_h - 1.6 * inset_y),
                ax_x, ax_y, z_bot - apron_h, z_bot,
            )
            legs = []
            for sx in (-1.0, 1.0):
                for sy in (-1.0, 1.0):
                    leg_xy = obb_center + sx * (0.5 * obb_w - inset_x) * ax_x + sy * (0.5 * obb_h - inset_y) * ax_y
                    legs.append(_make_box_local(leg_xy, leg_w * 0.85, leg_w * 0.85, ax_x, ax_y, z_floor, z_bot, taper_top=1.18))
            candidates.append(UpgradeCandidate(
                recipe="rect_four_leg_table",
                triangles=_to_world(np.concatenate([rect_slab, apron, *legs]), basis),
                rgb=rgb,
                is_floor_standing=True,
                is_completed_3d=True,
                metadata=dict(shape="rect_four_leg", width_m=round(obb_w, 4), length_m=round(obb_h, 4),
                              height_m=round(height, 4), z_floor=round(z_floor, 4)),
            ))
    else:
        # Volumetric 3D part (basket, bin, cabinet, ottoman, etc.)
        z0 = float(np.percentile(pts_local[:, 2], 4))
        z1 = float(np.percentile(pts_local[:, 2], 96))
        z_mid = 0.5 * (z0 + z1)
        upper = pts_local[pts_local[:, 2] >= z_mid, :2]
        lower = pts_local[pts_local[:, 2] < z_mid, :2]
        if len(upper) >= 16 and len(lower) >= 16:
            ux, uy = upper @ ax_x, upper @ ax_y
            lx, ly = lower @ ax_x, lower @ ax_y
            ux0, ux1 = np.percentile(ux, [4, 96])
            uy0, uy1 = np.percentile(uy, [4, 96])
            lx0, lx1 = np.percentile(lx, [4, 96])
            ly0, ly1 = np.percentile(ly, [4, 96])
            top_w, top_h = max(0.08, float(ux1 - ux0)), max(0.08, float(uy1 - uy0))
            bot_w, bot_h = max(0.06, float(lx1 - lx0)), max(0.06, float(ly1 - ly0))
            top_c = 0.5 * (ux0 + ux1) * ax_x + 0.5 * (uy0 + uy1) * ax_y
            bot_c = 0.5 * (lx0 + lx1) * ax_x + 0.5 * (ly0 + ly1) * ax_y
        else:
            top_w, top_h, top_c = obb_w, obb_h, obb_center
            bot_w, bot_h, bot_c = obb_w * 0.85, obb_h * 0.85, obb_center
        # 1. Open-top hollow tapered rectangular bin/basket
        hollow = _make_hollow_bin_local(top_c, top_w, top_h, ax_x, ax_y, z0, z1,
                                        bot_w=bot_w, bot_h=bot_h, bot_center_xy=bot_c)
        candidates.append(UpgradeCandidate(
            recipe="hollow_tapered_bin",
            triangles=_to_world(hollow, basis),
            rgb=rgb,
            is_floor_standing=False,
            is_completed_3d=True,
            metadata=dict(shape="hollow_bin", width_m=round(top_w, 4), length_m=round(top_h, 4),
                          bot_width_m=round(bot_w, 4), bot_length_m=round(bot_h, 4), height_m=round(z1 - z0, 4)),
        ))
        # 2. Solid oriented box
        box = _make_box_local(obb_center, obb_w, obb_h, ax_x, ax_y, z0, z1)
        candidates.append(UpgradeCandidate(
            recipe="oriented_box",
            triangles=_to_world(box, basis),
            rgb=rgb,
            is_floor_standing=False,
            is_completed_3d=True,
            metadata=dict(shape="box", width_m=round(obb_w, 4), length_m=round(obb_h, 4), height_m=round(z1 - z0, 4)),
        ))
        # 3. Tapered cylinder
        cyl = _make_frustum_local(cx, cy, z0, z1, radius * 0.88, radius, segments=24)
        candidates.append(UpgradeCandidate(
            recipe="tapered_cylinder",
            triangles=_to_world(cyl, basis),
            rgb=rgb,
            is_floor_standing=False,
            is_completed_3d=True,
            metadata=dict(shape="cylinder", radius_m=round(radius, 4), height_m=round(z1 - z0, 4)),
        ))

    return candidates


def _score_candidate(candidate: UpgradeCandidate, v1_nodes, target_idx, part, reference, obs_views,
                     capture_to_gltf=None, depth_margin=0.08):
    """Score one candidate against multi-view calibrated RGB-D observations and room_transfer."""
    test_nodes = list(v1_nodes)
    orig = v1_nodes[target_idx]
    test_nodes[target_idx] = type(orig)(orig.index, orig.name, orig.part_id, candidate.triangles,
                                        orig.path_indices, orig.local_bounds)

    view_projs = []
    for _, obs in obs_views:
        proj = project_scene(test_nodes, obs.k, obs.world_to_cam, obs.depth_m.shape)
        view_projs.append((obs.depth_m, proj))

    z0, proj0 = view_projs[0]
    decision = decide_part(test_nodes, part, z0, proj0, reference,
                           extra_views=view_projs if len(view_projs) >= 2 else None,
                           capture_to_gltf=capture_to_gltf)
    metric = decision["metrics"][target_idx]
    fs = _verify_completion_freespace(test_nodes, target_idx, reference, view_projs, depth_margin=depth_margin)

    # Multi-view overall depth agreement across all observing views
    tot_seen = tot_ok = 0
    for z, (depth, face, owners) in view_projs:
        hit = face >= 0
        is_target = np.zeros(face.shape, bool)
        is_target[hit] = owners[face[hit]] == target_idx
        valid = is_target & (z > 0)
        tot_seen += int(valid.sum())
        tot_ok += int((valid & (np.abs(depth - z) <= depth_margin)).sum())
    depth_agree = float(tot_ok / max(1, tot_seen))

    # Primary-view silhouette IoU against selection mask (recall & precision F1/IoU proxy)
    recall = float(metric["recall"])
    precision = float(metric["precision"])
    iou = float((recall * precision) / max(1e-9, recall + precision - recall * precision)) if (recall > 0 and precision > 0) else 0.0

    accepted = decision["status"] == "matched_unique" and not decision["blocked"]
    reason = decision["reason"]
    if accepted and decision["recipients"] != [orig.index]:
        accepted = False
        reason = "Transfer matched a different node than the proposed replacement."
    if accepted and (candidate.metadata or {}).get("source_glb") and not fs["verified"]:
        accepted = False
        reason = (f"External asset failed multi-view free-space verification across "
                  f"{fs['views_with_depth']} views with measured depth.")
    # Composite ranking score: prioritize accepted, high depth agreement & silhouette IoU,
    # low free-space violation, plus a modest bonus for verified full 3D completion over thin slabs.
    completion_bonus = 0.08 if (accepted and candidate.is_completed_3d and fs["tot_fs_violation_ratio"] <= 0.12) else 0.0
    score = (
        (1.0 if accepted else 0.0)
        + 0.45 * depth_agree
        + 0.45 * iou
        - 0.80 * fs["tot_fs_violation_ratio"]
        + completion_bonus
    )
    return dict(
        recipe=candidate.recipe,
        faces=int(len(candidate.triangles)),
        accepted=accepted,
        status=decision["status"],
        reason=reason,
        completion_verified=bool(metric.get("completion_verified", False)),
        recall=round(recall, 4),
        precision=round(precision, 4),
        silhouette_iou=round(iou, 4),
        depth_agree_ratio=round(depth_agree, 4),
        tot_fs_violation_ratio=round(fs["tot_fs_violation_ratio"], 4),
        ext_fs_violation_ratio=round(fs["ext_fs_violation_ratio"], 4),
        views_with_depth=int(fs["views_with_depth"]),
        score=round(float(score), 4),
        metadata=candidate.metadata or {},
    )


def _bottom_center(triangles):
    lo, hi = triangles.min(axis=(0, 1)), triangles.max(axis=(0, 1))
    return np.array([(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2])


def _triangles_to_gltf_buffers(tris_capture, rgb_u8, capture_to_gltf, pivot_gltf=None):
    """Convert capture-world (F, 3, 3) triangles into glTF flat-shaded buffers + optional local pivot."""
    tf = np.asarray(capture_to_gltf, float)
    rot, trans = tf[:3, :3], tf[:3, 3]
    tris_gltf = tris_capture @ rot.T + trans
    if pivot_gltf is None:
        pivot_gltf = _bottom_center(tris_gltf)
    local_tris = tris_gltf - pivot_gltf
    a, b, c = local_tris[:, 0], local_tris[:, 1], local_tris[:, 2]
    normals = np.cross(b - a, c - a)
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, np.maximum(lens, 1e-12))
    pos = local_tris.reshape(-1, 3).astype("<f4")
    norm = np.repeat(normals, 3, axis=0).astype("<f4")
    rgb_arr = np.asarray(rgb_u8, dtype=np.uint8)
    if rgb_arr.ndim == 2 and len(rgb_arr) == len(local_tris):
        lin = srgb_to_linear(rgb_arr)
        rgba = np.column_stack([lin, np.ones(len(lin), dtype=float)]).astype("<f4")
        col = np.repeat(rgba, 3, axis=0)
    else:
        lin = srgb_to_linear(rgb_arr.reshape(3))
        col = np.tile(np.append(lin, 1.0).astype("<f4"), (len(pos), 1))
    idx = np.arange(len(pos), dtype="<u4")
    return pos, norm, col, idx, pivot_gltf


def _carve_shell_leftovers(out_doc, out_binary, shell_node, upgraded_3d_tris, capture_to_gltf):
    """Remove occluded back-shell fragments of upgraded 3D parts left inside RoomShell.

    Preserves all floor triangles, all neighboring geometry, and all existing vertex/UV/material
    buffers on RoomShell by filtering only primitive triangle indices.
    """
    if not upgraded_3d_tris or shell_node is None:
        return 0
    basis = _up_basis(capture_to_gltf)
    tf = np.asarray(capture_to_gltf, float)
    inv_tf = np.linalg.inv(tf)

    # Precompute KD-trees and local Z bounds for each upgraded 3D candidate.
    carvers = []
    for cand_tris in upgraded_3d_tris:
        pts_cap = cand_tris.reshape(-1, 3)
        centers_cap = cand_tris.mean(axis=1)
        mids_cap = 0.5 * (cand_tris + np.roll(cand_tris, -1, axis=1)).reshape(-1, 3)
        samples = np.vstack((pts_cap, centers_cap, mids_cap))
        loc = _to_local(pts_cap, basis)
        z_bot = float(loc[:, 2].min())
        z_top = float(loc[:, 2].max())
        xy_lo = loc[:, :2].min(axis=0) - 0.14
        xy_hi = loc[:, :2].max(axis=0) + 0.14
        carvers.append((cKDTree(samples), z_bot, z_top, xy_lo, xy_hi))

    shell_mesh_idx = out_doc["nodes"][shell_node.index]["mesh"]
    # Compute RoomShell's world transform in glTF space.
    world_mats = {}

    def _walk(idx, parent):
        w = parent @ _transform(out_doc["nodes"][idx])
        world_mats[idx] = w
        for ch in out_doc["nodes"][idx].get("children", []):
            _walk(ch, w)

    for root in out_doc["scenes"][out_doc.get("scene", 0)].get("nodes", []):
        _walk(root, np.eye(4))
    shell_to_cap = inv_tf @ world_mats[shell_node.index]

    carved_total = 0
    for prim in out_doc["meshes"][shell_mesh_idx]["primitives"]:
        mode = prim.get("mode", 4)
        if mode != 4 or "POSITION" not in prim.get("attributes", {}):
            continue
        pos_local = _candidate_array(out_doc, out_binary, prim["attributes"]["POSITION"])
        pos_cap = pos_local @ shell_to_cap[:3, :3].T + shell_to_cap[:3, 3]
        if "indices" in prim:
            faces = _candidate_array(out_doc, out_binary, prim["indices"]).ravel().astype(np.int64).reshape(-1, 3)
        else:
            faces = np.arange(len(pos_cap), dtype=np.int64).reshape(-1, 3)
        if not len(faces):
            continue
        tris_cap = pos_cap[faces]
        cent_cap = tris_cap.mean(axis=1)
        cent_loc = _to_local(cent_cap, basis)
        fn_raw = np.cross(tris_cap[:, 1] - tris_cap[:, 0], tris_cap[:, 2] - tris_cap[:, 0])
        fn_norm = np.linalg.norm(fn_raw, axis=1, keepdims=True)
        areas = 0.5 * fn_norm[:, 0]
        fn_cap = fn_raw / np.maximum(fn_norm, 1e-20)
        fn_loc = _to_local(fn_cap, basis)
        fn_z = np.abs(fn_loc[:, 2])
        is_vert = fn_z <= 0.25
        n_xy = fn_loc[:, :2] / np.maximum(np.hypot(fn_loc[:, 0], fn_loc[:, 1])[:, None], 1e-20)
        # Canonicalize horizontal normal sign so opposite-facing wall triangles cluster together.
        flip_xy = (n_xy[:, 0] < -1e-6) | ((np.abs(n_xy[:, 0]) <= 1e-6) & (n_xy[:, 1] < 0))
        n_xy = np.where(flip_xy[:, None], -n_xy, n_xy)
        d_xy = np.sum(cent_loc[:, :2] * n_xy, axis=1)

        drop = np.zeros(len(faces), bool)
        for tree, z_bot, z_top, xy_lo, xy_hi in carvers:
            cand_mask = (
                (cent_loc[:, 2] > z_bot + 0.035)
                & (cent_loc[:, 2] < z_top + 0.08)
                & (cent_loc[:, 0] >= xy_lo[0]) & (cent_loc[:, 0] <= xy_hi[0])
                & (cent_loc[:, 1] >= xy_lo[1]) & (cent_loc[:, 1] <= xy_hi[1])
                & ~((cent_loc[:, 2] <= z_bot + 0.06) & (fn_z >= 0.80))
            )
            ids = np.flatnonzero(cand_mask)
            if not len(ids):
                continue
            dists, _ = tree.query(cent_cap[ids])
            hit_ids = ids[dists <= 0.14]
            if not len(hit_ids):
                continue
            # Protect continuous architectural walls (>= 0.6 m^2 of coplanar vertical surface
            # extending outside this part's footprint or above its top) from being carved.
            vert_hits = hit_ids[is_vert[hit_ids]]
            if len(vert_hits):
                outside_vert = np.flatnonzero(
                    is_vert & (
                        (cent_loc[:, 0] < xy_lo[0]) | (cent_loc[:, 0] > xy_hi[0])
                        | (cent_loc[:, 1] < xy_lo[1]) | (cent_loc[:, 1] > xy_hi[1])
                        | (cent_loc[:, 2] > z_top + 0.15)
                    )
                )
                if len(outside_vert) and float(areas[outside_vert].sum()) >= 0.6:
                    ov_n = n_xy[outside_vert]
                    ov_xy = cent_loc[outside_vert, :2]
                    ov_a = areas[outside_vert]
                    wall_protected = set()
                    bins = {}
                    for hi in vert_hits:
                        ang = float(np.arctan2(n_xy[hi, 1], n_xy[hi, 0]))
                        key = (int(np.rint(ang / 0.15)), int(np.rint(d_xy[hi] / 0.10)))
                        bins.setdefault(key, []).append(hi)
                    for group in bins.values():
                        ref_n = n_xy[group[0]]
                        ref_d = float(np.median(d_xy[group]))
                        coplanar = (np.abs(ov_n @ ref_n) >= 0.92) & (np.abs(ov_xy @ ref_n - ref_d) <= 0.08)
                        if float(ov_a[coplanar].sum()) >= 0.6:
                            wall_protected.update(group)
                    if wall_protected:
                        hit_ids = np.array([hi for hi in hit_ids if hi not in wall_protected], dtype=np.intp)
            if len(hit_ids):
                drop[hit_ids] = True
        n_drop = int(drop.sum())
        if n_drop and n_drop < len(faces):
            kept = faces[~drop].ravel().astype("<u4")
            prim["indices"] = append_array(out_doc, out_binary, kept, "SCALAR", 5125, 34963)
            carved_total += n_drop
    return carved_total


def _heal_footprint_shadows(out_doc, out_binary, shell_node, floor_standing_tris, capture_to_gltf):
    """Lift baked dark contact shadows inside carved furniture footprints on RoomShell's UV atlas.

    Uses multiplicative low-frequency luminance normalization against the surrounding floor ring
    so real carpet/wood grain is preserved while dark ghost shadows disappear when parts move.
    """
    if not floor_standing_tris or shell_node is None:
        return 0
    shell_mesh_idx = out_doc["nodes"][shell_node.index]["mesh"]
    prim = out_doc["meshes"][shell_mesh_idx]["primitives"][0]
    mat_idx = prim.get("material")
    if mat_idx is None or "TEXCOORD_0" not in prim.get("attributes", {}):
        return 0
    pbr = out_doc.get("materials", [])[mat_idx].get("pbrMetallicRoughness", {})
    tex_info = pbr.get("baseColorTexture")
    if not tex_info:
        return 0
    img_idx = out_doc["textures"][tex_info["index"]]["source"]
    img_meta = out_doc["images"][img_idx]
    if "bufferView" not in img_meta:
        return 0
    bv = out_doc["bufferViews"][img_meta["bufferView"]]
    raw_img = bytes(out_binary[bv.get("byteOffset", 0):bv.get("byteOffset", 0) + bv["byteLength"]])
    from io import BytesIO
    atlas = np.asarray(Image.open(BytesIO(raw_img)).convert("RGB"))
    h, w = atlas.shape[:2]

    basis = _up_basis(capture_to_gltf)
    tf = np.asarray(capture_to_gltf, float)
    inv_tf = np.linalg.inv(tf)
    world_mats = {}

    def _walk(idx, parent):
        w_m = parent @ _transform(out_doc["nodes"][idx])
        world_mats[idx] = w_m
        for ch in out_doc["nodes"][idx].get("children", []):
            _walk(ch, w_m)

    for root in out_doc["scenes"][out_doc.get("scene", 0)].get("nodes", []):
        _walk(root, np.eye(4))
    shell_to_cap = inv_tf @ world_mats[shell_node.index]

    pos_local = _candidate_array(out_doc, out_binary, prim["attributes"]["POSITION"])
    uv_all = _candidate_array(out_doc, out_binary, prim["attributes"]["TEXCOORD_0"])
    pos_cap = pos_local @ shell_to_cap[:3, :3].T + shell_to_cap[:3, 3]
    if "indices" in prim:
        faces = _candidate_array(out_doc, out_binary, prim["indices"]).ravel().astype(np.int64).reshape(-1, 3)
    else:
        faces = np.arange(len(pos_cap), dtype=np.int64).reshape(-1, 3)
    if not len(faces):
        return 0

    tris_cap = pos_cap[faces]
    cent_loc = _to_local(tris_cap.mean(axis=1), basis)
    fn_cap = np.cross(tris_cap[:, 1] - tris_cap[:, 0], tris_cap[:, 2] - tris_cap[:, 0])
    fn_cap /= np.maximum(np.linalg.norm(fn_cap, axis=1, keepdims=True), 1e-20)
    is_horiz = np.abs(fn_cap @ basis[2]) >= 0.80
    uv_px = np.stack((
        np.clip(np.rint(uv_all[faces, 0] * (w - 1)), 0, w - 1),
        np.clip(np.rint(uv_all[faces, 1] * (h - 1)), 0, h - 1),
    ), axis=-1).astype(np.int32)

    lin = srgb_to_linear(atlas).astype(np.float32)
    lum = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
    healed_px = 0
    sigma_low = max(4.0, h / 160.0)
    sigma_edge = max(3.0, h / 256.0)

    for cand_tris in floor_standing_tris:
        c_loc = _to_local(cand_tris.reshape(-1, 3), basis)
        z_floor = float(c_loc[:, 2].min())
        obb_c, obb_w, obb_h, ax_x, ax_y = _fit_obb_2d(c_loc[:, :2])
        floor_mask = is_horiz & (np.abs(cent_loc[:, 2] - z_floor) <= 0.06)
        f_ids = np.flatnonzero(floor_mask)
        if len(f_ids) < 8:
            continue
        rel = cent_loc[f_ids, :2] - obb_c
        u = np.abs(rel @ ax_x)
        v = np.abs(rel @ ax_y)
        in_shadow = (u <= 0.5 * obb_w + 0.08) & (v <= 0.5 * obb_h + 0.08)
        in_ring = ((u <= 0.5 * obb_w + 0.45) & (v <= 0.5 * obb_h + 0.45)
                   & ~((u <= 0.5 * obb_w + 0.12) & (v <= 0.5 * obb_h + 0.12)))
        if not in_shadow.any() or not in_ring.any():
            continue
        sh_mask = np.zeros((h, w), np.uint8)
        rf_mask = np.zeros((h, w), np.uint8)
        for fi in f_ids[in_shadow]:
            cv2.fillPoly(sh_mask, [uv_px[fi]], 1)
        for fi in f_ids[in_ring]:
            cv2.fillPoly(rf_mask, [uv_px[fi]], 1)
        sh_bool = sh_mask > 0
        rf_bool = (rf_mask > 0) & ~sh_bool
        if int(sh_bool.sum()) < 20 or int(rf_bool.sum()) < 40:
            continue
        # Normalized convolution restricted to floor charts so dark adjacent charts/gutters
        # never bleed into y_low near UV seams.
        valid_floor = (sh_bool | rf_bool).astype(np.float32)
        num = cv2.GaussianBlur(lum * valid_floor, (0, 0), sigmaX=sigma_low)
        den = cv2.GaussianBlur(valid_floor, (0, 0), sigmaX=sigma_low)
        y_low = np.where(den > 1e-4, num / np.maximum(den, 1e-4), lum)

        # Match each shadow pixel only against surrounding ring pixels of the same floor
        # material (similar normalized RGB chromaticity), preventing false brightening on
        # multi-material floors (e.g. a light rug bordering dark charcoal carpet).
        chroma = lin / np.maximum(lin.sum(axis=-1, keepdims=True), 1e-4)
        rf_ys, rf_xs = np.nonzero(rf_bool)
        step_r = max(1, len(rf_ys) // 512)
        c_ring = chroma[rf_ys[::step_r], rf_xs[::step_r]]
        y_ring = lum[rf_ys[::step_r], rf_xs[::step_r]]
        sh_ys, sh_xs = np.nonzero(sh_bool)
        y_ref_map = np.zeros((h, w), np.float32)
        chunk = 4096
        for start in range(0, len(sh_ys), chunk):
            cy = sh_ys[start:start + chunk]
            cx = sh_xs[start:start + chunk]
            c_sh = chroma[cy, cx]
            dist = np.abs(c_sh[:, None, :] - c_ring[None, :, :]).sum(axis=-1)
            matched = dist <= 0.06
            counts = matched.sum(axis=1)
            good = counts >= 8
            if good.any():
                # Masked 40th percentile via sorted ring luminances (vectorized, conservative).
                order = np.argsort(y_ring)
                y_sorted = y_ring[order]
                m_sorted = matched[good][:, order]
                ranks = np.maximum(0, (counts[good] * 0.40).astype(int))
                csum = np.cumsum(m_sorted, axis=1)
                pick_col = np.argmax(csum > ranks[:, None], axis=1)
                y_ref_map[cy[good], cx[good]] = y_sorted[pick_col]

        darker = sh_bool & (y_ref_map > 0.03) & (y_low < 0.94 * y_ref_map)
        if not darker.any():
            continue
        raw_gain = np.where(darker, np.clip(y_ref_map / np.maximum(y_low, 0.04), 1.0, 2.5), 1.0).astype(np.float32)
        # Strictly zero-at-boundary feathering: blur(sh_mask) is ~0.5 on the outer edge, so
        # remapping [0.5, 1.0] -> [0.0, 1.0] guarantees C1-smooth zero step at triangle boundaries.
        blurred_m = cv2.GaussianBlur(sh_mask.astype(np.float32), (0, 0), sigmaX=sigma_edge)
        alpha = np.clip((blurred_m - 0.5) * 2.0, 0.0, 1.0) * sh_bool
        gain = 1.0 + alpha * (raw_gain - 1.0)
        lin = np.clip(lin * gain[..., None], 0.0, 1.0)
        lum = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
        healed_px += int((darker & (alpha > 0.05)).sum())

    if healed_px == 0:
        return 0
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(np.clip(lin, 0.0, 1.0), 1.0 / 2.4) - 0.055)
    out_img = np.rint(np.clip(srgb, 0.0, 1.0) * 255.0).astype(np.uint8)
    buf = BytesIO()
    Image.fromarray(out_img, mode="RGB").save(buf, format="PNG")
    new_bv = append_bytes(out_doc, out_binary, buf.getvalue())
    out_doc["images"][img_idx]["bufferView"] = new_bv
    out_doc["images"][img_idx]["mimeType"] = "image/png"
    return healed_px


def _heal_floor_under_part(shell_node, upgraded_tris_capture, capture_to_gltf):
    """Build a small flat floor patch directly beneath a floor-standing upgraded part."""
    basis = _up_basis(capture_to_gltf)
    up_local = _to_local(upgraded_tris_capture.reshape(-1, 3), basis)
    z_floor = float(up_local[:, 2].min())
    xy = up_local[:, :2]
    obb_center, obb_w, obb_h, ax_x, ax_y = _fit_obb_2d(xy)

    # Check whether RoomShell already has continuous floor geometry across the footprint
    # (e.g. from convex envelope sealing); if so, tuck the safety backstop 15 mm beneath it
    # so existing high-res textured carpet/floor shows cleanly without Z-fighting.
    top_offset = 0.002
    if shell_node is not None and len(shell_node.triangles):
        sh_cent = _to_local(shell_node.triangles.mean(axis=1), basis)
        near_fl = sh_cent[np.abs(sh_cent[:, 2] - z_floor) <= 0.05]
        if len(near_fl) >= 16:
            rel = near_fl[:, :2] - obb_center
            u = rel @ ax_x
            v = rel @ ax_y
            hw, hh = 0.5 * obb_w, 0.5 * obb_h
            in_fp = (np.abs(u) <= hw) & (np.abs(v) <= hh)
            if int(in_fp.sum()) >= 12:
                gu = np.clip(((u[in_fp] + hw) / max(obb_w, 1e-6) * 4).astype(int), 0, 3)
                gv = np.clip(((v[in_fp] + hh) / max(obb_h, 1e-6) * 4).astype(int), 0, 3)
                if len(set(zip(gu.tolist(), gv.tolist()))) >= 12:
                    top_offset = 0.015

    # Expand footprint slightly by 6 cm to seal scan seams around pedestal/legs.
    patch_local = _make_box_local(
        obb_center, obb_w + 0.12, obb_h + 0.12, ax_x, ax_y,
        z_floor - 0.025, z_floor - top_offset,
    )
    # Keep only the top two upward-facing triangles so it adds 2 clean walkable faces
    top_tris = patch_local[2:4]
    return _to_world(top_tris, basis)


def _sample_floor_color(patch_tris, shell_node, obs_views, fallback=(165, 148, 126)):
    """Project a five-centimetre band around the rectangular patch onto registered RGB-D."""
    corners = np.vstack((patch_tris[0], patch_tris[1, 2]))
    edges = np.roll(corners, -1, axis=0) - corners
    outward = _unit_vectors(np.cross(edges, np.cross(edges[0], edges[1])))
    outer = corners + .05 * (outward + np.roll(outward, 1, axis=0))
    following = np.roll(corners, -1, axis=0)
    outer_following = np.roll(outer, -1, axis=0)
    ring = np.concatenate((np.stack((corners, following, outer_following), axis=1),
                           np.stack((corners, outer_following, outer), axis=1)))
    ring_node = replace(shell_node, triangles=ring)
    samples = []
    for _, obs in obs_views:
        depth, face, _ = project_scene([ring_node], obs.k, obs.world_to_cam, obs.depth_m.shape)
        valid = (face >= 0) & (obs.depth_m > 0) & (np.abs(depth - obs.depth_m) <= .10)
        if valid.any():
            samples.append(obs.rgb[valid])
    if not samples:
        return fallback
    return tuple(int(round(c)) for c in np.median(np.concatenate(samples), axis=0))


def _vertex_color_material(doc, preferred_idx):
    """Return preferred_idx if untextured, else reuse/create a matte vertex-color material."""
    materials = doc.setdefault("materials", [])
    if preferred_idx is not None and 0 <= preferred_idx < len(materials):
        pbr = materials[preferred_idx].get("pbrMetallicRoughness", {})
        if "baseColorTexture" not in pbr:
            return preferred_idx
    for idx, mat in enumerate(materials):
        if mat.get("name") == "PlayLatchVertexColor":
            return idx
    materials.append(dict(
        name="PlayLatchVertexColor",
        pbrMetallicRoughness=dict(baseColorFactor=[1.0, 1.0, 1.0, 1.0], metallicFactor=0.0, roughnessFactor=0.82),
        doubleSided=True,
    ))
    return len(materials) - 1


def _append_primitive(doc, binary, pos, norm, col, idx, material_idx):
    p_acc = append_array(doc, binary, pos, "VEC3", 5126, 34962)
    doc["accessors"][p_acc]["min"] = pos.min(axis=0).tolist()
    doc["accessors"][p_acc]["max"] = pos.max(axis=0).tolist()
    n_acc = append_array(doc, binary, norm, "VEC3", 5126, 34962)
    c_acc = append_array(doc, binary, col, "VEC4", 5126, 34962)
    i_acc = append_array(doc, binary, idx, "SCALAR", 5125, 34963)
    prim = dict(attributes=dict(POSITION=p_acc, NORMAL=n_acc, COLOR_0=c_acc), indices=i_acc)
    if material_idx is not None:
        prim["material"] = material_idx
    return prim


def _base_color_image_indices(src):
    """Return source image indices referenced exclusively as baseColorTexture."""
    base_imgs, other_imgs = set(), set()
    textures = src.get("textures", [])

    def _tex_img(tex_idx):
        if tex_idx is None or not (0 <= tex_idx < len(textures)):
            return None
        tex = textures[tex_idx]
        if "source" in tex:
            return tex["source"]
        for ext in tex.get("extensions", {}).values():
            if isinstance(ext, dict) and "source" in ext:
                return ext["source"]
        return None

    for mat in src.get("materials", []):
        pbr = mat.get("pbrMetallicRoughness", {})
        bc = pbr.get("baseColorTexture")
        if isinstance(bc, dict) and "index" in bc:
            img = _tex_img(bc["index"])
            if img is not None:
                base_imgs.add(img)
        for tex_key in ("metallicRoughnessTexture",):
            ti = pbr.get(tex_key)
            if isinstance(ti, dict) and "index" in ti:
                img = _tex_img(ti["index"])
                if img is not None:
                    other_imgs.add(img)
        for tex_key in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            ti = mat.get(tex_key)
            if isinstance(ti, dict) and "index" in ti:
                img = _tex_img(ti["index"])
                if img is not None:
                    other_imgs.add(img)
    return base_imgs - other_imgs


def _compute_scene_lighting_gain(src, src_bin, candidate, v1_nodes, target_idx, obs_views):
    """Estimate a gentle linear-RGB ambient gain harmonizing an external PBR albedo to the real room."""
    bc_imgs = _base_color_image_indices(src)
    if not bc_imgs or not obs_views:
        return None
    from io import BytesIO

    src_samples = []
    for img_idx in sorted(bc_imgs):
        im_meta = src.get("images", [])[img_idx]
        if "bufferView" not in im_meta:
            continue
        bv = src["bufferViews"][im_meta["bufferView"]]
        start = bv.get("byteOffset", 0)
        raw = bytes(src_bin[start:start + bv["byteLength"]])
        rgb = np.asarray(Image.open(BytesIO(raw)).convert("RGB"))
        step = max(1, min(rgb.shape[0], rgb.shape[1]) // 64)
        sub = rgb[::step, ::step].reshape(-1, 3)
        lin = srgb_to_linear(sub)
        lum = 0.2126 * lin[:, 0] + 0.7152 * lin[:, 1] + 0.0722 * lin[:, 2]
        valid = lum > 0.02
        if valid.any():
            src_samples.append(lin[valid])
    if not src_samples:
        return None
    src_lin = np.median(np.vstack(src_samples), axis=0)

    test_nodes = list(v1_nodes)
    orig = v1_nodes[target_idx]
    test_nodes[target_idx] = replace(orig, triangles=candidate.triangles)
    real_samples = []
    for _, obs in obs_views[:4]:
        depth, face, owners = project_scene(test_nodes, obs.k, obs.world_to_cam, obs.depth_m.shape)
        hit = face >= 0
        is_part = np.zeros(face.shape, bool)
        is_part[hit] = owners[face[hit]] == target_idx
        z = obs.depth_m
        agree = is_part & (z > 0) & (np.abs(z - depth) <= 0.10)
        if int(agree.sum()) >= 32:
            real_samples.append(srgb_to_linear(obs.rgb[agree]))
    if not real_samples:
        return None
    real_lin = np.median(np.vstack(real_samples), axis=0)
    raw_gain = np.clip(real_lin / np.maximum(src_lin, 0.03), 0.72, 1.38)
    return (1.0 + 0.65 * (raw_gain - 1.0)).astype(np.float32)


def _copy_candidate_materials(src, src_bin, dst, dst_bin, *, max_texture_size=None, base_color_gain=None):
    """Return a material importer with one resource map per source GLB."""
    bc_imgs = _base_color_image_indices(src) if base_color_gain is not None else set()

    def declare_extensions(obj):
        for name in obj.get("extensions", {}):
            for key in ("extensionsUsed", "extensionsRequired"):
                if name in src.get(key, []) and name not in dst.setdefault(key, []):
                    dst[key].append(name)

    @cache
    def resource(kind, index):
        obj = copy.deepcopy(src[kind][index])
        declare_extensions(obj)
        if kind == "images" and "bufferView" in obj:
            view = src["bufferViews"][obj["bufferView"]]
            start = view.get("byteOffset", 0)
            raw_bytes = bytes(src_bin[start:start + view["byteLength"]])
            need_tint = base_color_gain is not None and index in bc_imgs
            need_resize = max_texture_size is not None and max_texture_size > 0
            if need_tint or need_resize:
                from io import BytesIO
                pil = Image.open(BytesIO(raw_bytes))
                changed = False
                if need_resize and max(pil.size) > max_texture_size:
                    scale = max_texture_size / float(max(pil.size))
                    nw = max(1, int(round(pil.size[0] * scale)))
                    nh = max(1, int(round(pil.size[1] * scale)))
                    pil = pil.resize((nw, nh), Image.Resampling.LANCZOS)
                    changed = True
                if need_tint:
                    has_alpha = pil.mode in ("RGBA", "LA")
                    rgba = np.asarray(pil.convert("RGBA" if has_alpha else "RGB"))
                    lin = srgb_to_linear(rgba[..., :3]).astype(np.float32)
                    lin = np.clip(lin * base_color_gain[None, None, :], 0.0, 1.0)
                    srgb = np.where(lin <= 0.0031308, 12.92 * lin,
                                    1.055 * np.power(np.clip(lin, 0.0, 1.0), 1.0 / 2.4) - 0.055)
                    out_rgb = np.rint(np.clip(srgb, 0.0, 1.0) * 255.0).astype(np.uint8)
                    if has_alpha:
                        out_arr = np.dstack((out_rgb, rgba[..., 3]))
                        pil = Image.fromarray(out_arr, mode="RGBA")
                    else:
                        pil = Image.fromarray(out_rgb, mode="RGB")
                    changed = True
                if changed:
                    buf = BytesIO()
                    pil.save(buf, format="PNG")
                    raw_bytes = buf.getvalue()
                    obj["mimeType"] = "image/png"
            obj["bufferView"] = append_bytes(dst, dst_bin, raw_bytes)
        elif kind == "textures":
            for source in (obj, *obj.get("extensions", {}).values()):
                if "source" in source:
                    source["source"] = resource("images", source["source"])
            if "sampler" in obj:
                obj["sampler"] = resource("samplers", obj["sampler"])
        elif kind == "materials":
            remap_texture_info(obj)
        entries = dst.setdefault(kind, [])
        entries.append(obj)
        return len(entries) - 1

    def remap_texture_info(obj):
        declare_extensions(obj)
        for key, value in obj.items():
            if key == "extras" or not isinstance(value, dict):
                continue
            if key.endswith("Texture") and "index" in value:
                value["index"] = resource("textures", value["index"])
            remap_texture_info(value)

    return lambda index: resource("materials", index)


def _unit_vectors(values, fallback=(0., 1., 0.)):
    lengths = np.linalg.norm(values, axis=1, keepdims=True)
    unit = values / np.where(lengths > 0, lengths, 1.)
    unit[lengths[:, 0] == 0] = fallback
    return unit


def _merge_candidate(doc, binary, candidate, pivot, orig_mat, *, max_texture_size=None,
                     match_scene_lighting=False, v1_nodes=None, target_idx=None, obs_views=None):
    src, src_bin = load_glb(Path(candidate.metadata["source_glb"]))
    alignment = np.array(candidate.metadata["alignment"]["M_gltf"])
    alignment[:3, 3] -= pivot
    gain = None
    if match_scene_lighting and v1_nodes is not None and target_idx is not None and obs_views:
        gain = _compute_scene_lighting_gain(src, src_bin, candidate, v1_nodes, target_idx, obs_views)
    import_material = _copy_candidate_materials(
        src, src_bin, doc, binary, max_texture_size=max_texture_size, base_color_gain=gain
    )
    primitives = []
    for world, source, positions, faces in _candidate_primitives(src, src_bin):
        transform = alignment @ world
        linear = transform[:3, :3]
        determinant = np.linalg.det(linear)
        mirrored = determinant < 0
        if mirrored:
            faces = faces[:, [0, 2, 1]]
        attributes = {"POSITION": positions @ linear.T + transform[:3, 3]}
        for name, index in source["attributes"].items():
            if name == "NORMAL":
                normals = _candidate_array(src, src_bin, index)
                if determinant:
                    normals = normals @ np.linalg.inv(linear)
                else:
                    # For zero scale the cofactor matrix still maps oriented surface areas.
                    cofactors = np.cross(linear[[1, 2, 0]], linear[[2, 0, 1]])
                    normals = normals @ cofactors.T
                attributes[name] = _unit_vectors(normals)
            elif name == "TANGENT":
                tangent = _candidate_array(src, src_bin, index)
                xyz = _unit_vectors(tangent[:, :3] @ linear.T, fallback=(1., 0., 0.))
                attributes[name] = np.column_stack((xyz, -tangent[:, 3] if mirrored else tangent[:, 3]))
            elif name.startswith(("TEXCOORD_", "COLOR_")):
                attributes[name] = _candidate_array(src, src_bin, index)
        if "NORMAL" not in attributes:
            # Discontinuous face normals require a separate vertex at each corner.
            attributes = {k: v[faces.ravel()] for k, v in attributes.items()}
            a, b, c = attributes["POSITION"].reshape(-1, 3, 3).transpose(1, 0, 2)
            attributes["NORMAL"] = np.repeat(_unit_vectors(np.cross(b - a, c - a)), 3, axis=0)
            faces = np.arange(faces.size)
        prim = dict(attributes={}, mode=4)
        for name, values in attributes.items():
            values = values.astype("<f4", copy=False)
            index = append_array(doc, binary, values, f"VEC{values.shape[1]}", 5126, 34962)
            prim["attributes"][name] = index
            if name == "POSITION":
                doc["accessors"][index].update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        prim["indices"] = append_array(doc, binary, faces.ravel().astype("<u4"), "SCALAR", 5125, 34963)
        if "material" in source:
            prim["material"] = import_material(source["material"])
        elif "COLOR_0" in attributes:
            prim["material"] = _vertex_color_material(doc, orig_mat)
        primitives.append(prim)
    return primitives


def _render_upgrade_overlay(v2_glb, selection, source: CaptureSource, upgraded_names, out_png, capture_to_gltf):
    """Render side-by-side source RGB vs upgraded low-poly depth/free-space verification overlay."""
    nodes = mesh_nodes(*load_glb(v2_glb), capture_to_gltf)
    rows = []
    for part in selection.get("parts", []):
        if part.get("visual_only") or part["name"] not in upgraded_names:
            continue
        idx = next((i for i, n in enumerate(nodes) if n.name == part["name"]), None)
        if idx is None:
            continue
        center = nodes[idx].triangles.mean(axis=(0, 1))
        obs_views = _sample_observing_views(source, part["fit_stamp"], center, max_views=3)
        tiles = []
        for t, obs in obs_views:
            depth, face, owners = project_scene(nodes, obs.k, obs.world_to_cam, obs.depth_m.shape)
            hit = face >= 0
            is_part = np.zeros(face.shape, bool)
            is_part[hit] = owners[face[hit]] == idx
            z = obs.depth_m
            agree = is_part & (z > 0) & (np.abs(z - depth) <= 0.08)
            fs = is_part & (z > 0) & (depth < z - 0.08)
            other = is_part & ~agree & ~fs
            vis = obs.rgb.astype(float).copy()
            vis[agree] = 0.5 * vis[agree] + 0.5 * np.array([40, 225, 95])
            vis[other] = 0.5 * vis[other] + 0.5 * np.array([70, 175, 255])
            vis[fs] = 0.4 * vis[fs] + 0.6 * np.array([255, 50, 50])
            im = Image.fromarray(np.clip(vis, 0, 255).astype(np.uint8))
            ImageDraw.Draw(im).text(
                (6, 6),
                f"{part['name']} t={t:.2f} ok={int(agree.sum())} fs={int(fs.sum())}",
                fill=(255, 255, 0),
            )
            tiles.append(im)
        if tiles:
            w, h = tiles[0].size
            row = Image.new("RGB", (w * len(tiles), h))
            for i, tile in enumerate(tiles):
                row.paste(tile, (i * w, 0))
            rows.append(row)
    if rows:
        width = max(r.width for r in rows)
        height = sum(r.height for r in rows)
        canvas = Image.new("RGB", (width, height), (35, 48, 57))
        y = 0
        for r in rows:
            canvas.paste(r, (0, y))
            y += r.height
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_png)


def _safe_slug(text):
    return "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(text)).strip("_") or "candidate"


def _diagnose_candidate_views(candidate: UpgradeCandidate, v1_nodes, target_idx, part, obs_views,
                              capture_to_gltf, out_png=None, depth_margin=0.08):
    """Compute per-view free-space diagnostics, 3D violation centroid, and optional visual strip."""
    test_nodes = list(v1_nodes)
    orig = v1_nodes[target_idx]
    test_nodes[target_idx] = type(orig)(orig.index, orig.name, orig.part_id, candidate.triangles,
                                        orig.path_indices, orig.local_bounds)
    basis = _up_basis(capture_to_gltf)
    center_world = orig.triangles.reshape(-1, 3).mean(axis=0)
    center_local = _to_local(center_world[None, :], basis)[0]

    per_view = []
    fs_points_world = []
    tiles = []
    for view_i, (t, obs) in enumerate(obs_views):
        depth, face, owners = project_scene(test_nodes, obs.k, obs.world_to_cam, obs.depth_m.shape)
        hit = face >= 0
        is_part = np.zeros(face.shape, bool)
        is_part[hit] = owners[face[hit]] == target_idx
        z = obs.depth_m
        valid = is_part & (z > 0)
        agree = valid & (np.abs(z - depth) <= depth_margin)
        fs = valid & (depth < z - depth_margin)
        other = is_part & ~agree & ~fs
        seen = int(valid.sum())
        ok_n = int(agree.sum())
        fs_n = int(fs.sum())
        per_view.append(dict(
            stamp=round(float(t), 3),
            seen_px=seen,
            ok_px=ok_n,
            fs_violation_px=fs_n,
            fs_violation_ratio=round(float(fs_n / max(1, seen)), 4),
        ))
        if fs_n > 0:
            ys, xs = np.nonzero(fs)
            step = max(1, len(xs) // 400)
            pts_w = backproject(np.column_stack((xs[::step], ys[::step])), depth[ys[::step], xs[::step]],
                                obs.k, obs.world_to_cam)
            fs_points_world.append(pts_w)
        if out_png is not None and view_i < 4:
            vis = obs.rgb.astype(float).copy()
            vis[agree] = 0.5 * vis[agree] + 0.5 * np.array([40, 225, 95])
            vis[other] = 0.5 * vis[other] + 0.5 * np.array([70, 175, 255])
            vis[fs] = 0.4 * vis[fs] + 0.6 * np.array([255, 50, 50])
            im = Image.fromarray(np.clip(vis, 0, 255).astype(np.uint8))
            ImageDraw.Draw(im).text(
                (6, 6),
                f"{candidate.recipe} t={t:.2f} ok={ok_n} fs={fs_n}",
                fill=(255, 255, 0),
            )
            tiles.append(im)

    if out_png is not None and tiles:
        w, h = tiles[0].size
        strip = Image.new("RGB", (w * len(tiles), h))
        for i, tile in enumerate(tiles):
            strip.paste(tile, (i * w, 0))
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        strip.save(out_png)

    fs_centroid_local = None
    if fs_points_world:
        all_fs = np.vstack(fs_points_world)
        delta_local = _to_local(all_fs, basis) - center_local
        fs_centroid_local = [round(float(v), 4) for v in delta_local.mean(axis=0)]

    worst = max(per_view, key=lambda v: v["fs_violation_ratio"]) if per_view else None
    result = dict(
        worst_view_stamp=worst["stamp"] if worst else None,
        worst_view_fs_ratio=worst["fs_violation_ratio"] if worst else 0.0,
        fs_violation_centroid_local=fs_centroid_local,
        per_view=per_view,
    )
    if out_png is not None and tiles:
        result["overlay_path"] = str(out_png)
    return result


def build_part_brief(v1_glb, selection, source: CaptureSource, output_dir, *, part_names=None, capture_to_gltf=None):
    """Export structured 3D metric briefs and multi-view contact sheets for agentic/external modeling."""
    t0 = perf_counter()
    if isinstance(selection, (str, Path)):
        selection = json.loads(Path(selection).read_text())
    v1_glb, output_dir = Path(v1_glb), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    transform = source.capture_to_gltf if capture_to_gltf is None else np.asarray(capture_to_gltf, float)
    basis = _up_basis(transform)

    doc, binary = load_glb(v1_glb)
    v1_nodes = mesh_nodes(doc, binary, transform)
    shell_node = next((n for n in v1_nodes if n.name in ("SceneShell", "RoomShell")), None)
    shell_local = _to_local(shell_node.triangles.reshape(-1, 3), basis) if shell_node is not None else np.empty((0, 3))

    selected_parts = [p for p in selection.get("parts", []) if not p.get("visual_only")]
    if part_names is not None:
        wanted = set(part_names)
        unknown = wanted - {p["name"] for p in selected_parts}
        if unknown:
            raise ValueError(f"Unknown brief parts: {sorted(unknown)}")
        selected_parts = [p for p in selected_parts if p["name"] in wanted]

    briefs = []
    for part in selected_parts:
        name = part["name"]
        target_idx = next((i for i, n in enumerate(v1_nodes) if n.name == name), None)
        if target_idx is None:
            raise ValueError(f"Selection part {name!r} not found in {v1_glb}")
        v1_node = v1_nodes[target_idx]
        reference = _reference(v1_node)
        pts_world = v1_node.triangles.reshape(-1, 3)
        pts_local = _to_local(pts_world, basis)
        xy = pts_local[:, :2]
        obb_center, obb_w, obb_h, ax_x, ax_y = _fit_obb_2d(xy)
        lateral_span = max(obb_w, obb_h)

        c0 = 0.5 * (xy.min(axis=0) + xy.max(axis=0))
        d0 = np.linalg.norm(xy - c0, axis=1)
        rim = xy[d0 >= np.percentile(d0, 65)]
        cx, cy, _ = _fit_circle_2d(rim if len(rim) >= 6 else xy)
        radius = float(np.percentile(np.linalg.norm(xy - np.array([cx, cy]), axis=1), 98))

        z_min_loc = float(pts_local[:, 2].min())
        z_max_loc = float(pts_local[:, 2].max())
        z_floor = _estimate_local_floor(shell_local, obb_center, lateral_span, z_min_loc)
        median_rgb = _sample_part_color(v1_node, part, source)

        # Surface-normal decomposition in gravity-aligned local (u, v, up) frame
        tri_loc = _to_local(v1_node.triangles.reshape(-1, 3), basis).reshape(-1, 3, 3)
        fn = np.cross(tri_loc[:, 1] - tri_loc[:, 0], tri_loc[:, 2] - tri_loc[:, 0])
        unit_n = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
        centroids = tri_loc.mean(axis=1)
        horiz_mask = np.abs(unit_n[:, 2]) > 0.70
        vert_mask = np.abs(unit_n[:, 2]) < 0.55

        normal_decomp = dict(
            horizontal_faces=int(horiz_mask.sum()),
            vertical_faces=int(vert_mask.sum()),
        )
        if horiz_mask.any():
            h_pts = tri_loc[horiz_mask].reshape(-1, 3)
            z_horiz = float(np.median(h_pts[:, 2]))
            normal_decomp["horizontal_z_median"] = round(z_horiz, 4)
            upper_vert_mask = vert_mask & (centroids[:, 2] > z_horiz + 0.06)
            normal_decomp["upper_vertical_faces"] = int(upper_vert_mask.sum())
            if int(upper_vert_mask.sum()) >= 6:
                v_pts = tri_loc[upper_vert_mask].reshape(-1, 3)
                vxy = v_pts[:, :2]
                vmean = vxy.mean(axis=0)
                _, _, vt = np.linalg.svd(vxy - vmean, full_matrices=False)
                width_dir = vt[0]
                fwd_uv = np.array([-width_dir[1], width_dir[0]])
                if np.dot(fwd_uv, h_pts[:, :2].mean(axis=0) - vmean) < 0:
                    fwd_uv = -fwd_uv
                fwd_uv /= np.linalg.norm(fwd_uv)
                right_uv = np.array([fwd_uv[1], -fwd_uv[0]])
                origin_uv = h_pts[:, :2].mean(axis=0)

                def _proj_f(p3):
                    d = p3[:, :2] - origin_uv
                    return np.column_stack([d @ right_uv, d @ fwd_uv, p3[:, 2]])

                hl = _proj_f(h_pts)
                vl = _proj_f(v_pts)
                m_v, b_v = np.polyfit(vl[:, 2], vl[:, 1], 1) if np.ptp(vl[:, 2]) > 0.03 else (0.0, float(np.median(vl[:, 1])))
                v_top_z = float(np.percentile(vl[:, 2], 98))
                normal_decomp["facing_frame"] = dict(
                    origin_uv=[round(float(x), 4) for x in origin_uv],
                    origin_world=[round(float(x), 4) for x in _to_world(np.array([[origin_uv[0], origin_uv[1], z_horiz]]), basis)[0]],
                    fwd_uv=[round(float(x), 4) for x in fwd_uv],
                    right_uv=[round(float(x), 4) for x in right_uv],
                    fwd_world=[round(float(x), 4) for x in _to_world(np.array([[fwd_uv[0], fwd_uv[1], 0.0]]), basis)[0]],
                    right_world=[round(float(x), 4) for x in _to_world(np.array([[right_uv[0], right_uv[1], 0.0]]), basis)[0]],
                    horizontal_x_range=[round(float(x), 4) for x in np.percentile(hl[:, 0], [2, 98])],
                    horizontal_y_range=[round(float(x), 4) for x in np.percentile(hl[:, 1], [2, 98])],
                    vertical_x_range=[round(float(x), 4) for x in np.percentile(vl[:, 0], [2, 98])],
                    vertical_y_range=[round(float(x), 4) for x in np.percentile(vl[:, 1], [2, 98])],
                    vertical_z_range=[round(float(x), 4) for x in np.percentile(vl[:, 2], [2, 98])],
                    vertical_recline_deg=round(float(np.rad2deg(np.arctan(-m_v))), 2),
                    vertical_y_at_horizontal_z=round(float(m_v * z_horiz + b_v), 4),
                    vertical_y_at_top_z=round(float(m_v * v_top_z + b_v), 4),
                )

        # Observe multi-view calibrated frames and evaluate parametric baseline (pin primary fit_stamp at index 0)
        center_w = 0.5 * (np.array(reference["bbox_min"], float) + np.array(reference["bbox_max"], float))
        fit_st = float(part["fit_stamp"])
        obs_views = _sample_observing_views(source, fit_st, center_w, max_views=6)
        if not obs_views or abs(obs_views[0][0] - fit_st) > 1e-6:
            obs_views = [(fit_st, source.observation(fit_st))] + [
                (t, o) for t, o in obs_views if abs(t - fit_st) > 1e-6
            ][:5]

        param_cands = generate_parametric_candidates(v1_node, shell_node, part, source, transform)
        param_scores = sorted(
            (_score_candidate(c, v1_nodes, target_idx, part, reference, obs_views, capture_to_gltf=transform)
             for c in param_cands),
            key=lambda e: e["score"],
            reverse=True,
        )

        # Save multi-view RGB contact sheet with primary selection polygon drawn in gold
        tiles = []
        for idx_v, (t, obs) in enumerate(obs_views[:6]):
            vis = obs.rgb.copy()
            if idx_v == 0 and part.get("outline"):
                cv2.polylines(vis, [np.asarray(part["outline"], np.int32)], True, (255, 200, 40), 1)
                for hole in part.get("exclude", []):
                    cv2.polylines(vis, [np.asarray(hole, np.int32)], True, (255, 85, 165), 1)
            cam = obs.world_to_cam[:3, :3] @ center_w + obs.world_to_cam[:3, 3]
            im = Image.fromarray(vis)
            ImageDraw.Draw(im).text(
                (6, 6),
                f"{name} t={t:.2f} d={float(cam[2]):.2f}m",
                fill=(255, 255, 0),
            )
            tiles.append(im)
        views_path = output_dir / f"{_safe_slug(name)}_views.png"
        if tiles:
            cols = min(3, len(tiles))
            rows_n = (len(tiles) + cols - 1) // cols
            w, h = tiles[0].size
            grid = Image.new("RGB", (w * cols, h * rows_n), (35, 48, 57))
            for idx_t, tile in enumerate(tiles):
                grid.paste(tile, ((idx_t % cols) * w, (idx_t // cols) * h))
            grid.save(views_path)

        brief = dict(
            schema_version=1,
            capture=selection.get("capture"),
            part=name,
            fit_stamp=part["fit_stamp"],
            v1_faces=int(len(v1_node.triangles)),
            median_srgb=list(median_rgb),
            capture_to_gltf=np.asarray(transform, float).tolist(),
            up_basis=dict(u=basis[0].tolist(), v=basis[1].tolist(), up=basis[2].tolist()),
            bbox_world=dict(
                min=[round(float(x), 4) for x in reference["bbox_min"]],
                max=[round(float(x), 4) for x in reference["bbox_max"]],
                size=[round(float(b - a), 4) for a, b in zip(reference["bbox_min"], reference["bbox_max"])],
            ),
            local_z_range=[round(z_min_loc, 4), round(z_max_loc, 4)],
            z_floor=round(z_floor, 4) if z_floor is not None else None,
            height_above_floor_m=round(z_max_loc - z_floor, 4) if z_floor is not None else None,
            obb_2d=dict(
                center_uv=[round(float(x), 4) for x in obb_center],
                center_world=[round(float(x), 4) for x in _to_world(np.array([[obb_center[0], obb_center[1], 0.5 * (z_min_loc + z_max_loc)]]), basis)[0]],
                width_m=round(obb_w, 4),
                length_m=round(obb_h, 4),
                axis_x_uv=[round(float(x), 4) for x in ax_x],
                axis_y_uv=[round(float(x), 4) for x in ax_y],
                axis_x_world=[round(float(x), 4) for x in _to_world(np.array([[ax_x[0], ax_x[1], 0.0]]), basis)[0]],
                axis_y_world=[round(float(x), 4) for x in _to_world(np.array([[ax_y[0], ax_y[1], 0.0]]), basis)[0]],
            ),
            circle_2d=dict(center_uv=[round(cx, 4), round(cy, 4)], radius_m=round(radius, 4)),
            normal_decomposition=normal_decomp,
            observing_views=[round(float(t), 3) for t, _ in obs_views],
            views_image=str(views_path) if tiles else None,
            parametric_baseline=dict(
                any_accepted=any(e["accepted"] for e in param_scores),
                top_recipe=param_scores[0]["recipe"] if param_scores else None,
                top_score=param_scores[0]["score"] if param_scores else None,
                candidates=param_scores,
            ),
        )
        brief_path = output_dir / f"{_safe_slug(name)}_brief.json"
        brief_path.write_text(json.dumps(brief, indent=2, allow_nan=False) + "\n")
        brief["brief_path"] = str(brief_path)
        briefs.append(brief)

    summary = dict(
        schema_version=1,
        capture=selection.get("capture"),
        v1_glb=str(v1_glb),
        output_dir=str(output_dir),
        elapsed_s=round(perf_counter() - t0, 3),
        parts=[dict(name=b["part"], brief_path=b["brief_path"], views_image=b["views_image"],
                    parametric_accepted=b["parametric_baseline"]["any_accepted"],
                    top_parametric=b["parametric_baseline"]["top_recipe"]) for b in briefs],
    )
    (output_dir / "index.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    return summary


def upgrade_room(
    v1_glb,
    selection,
    source: CaptureSource,
    output_glb,
    *,
    part_names=None,
    heal_floor=False,
    heal_shadows=False,
    max_part_texture=None,
    match_scene_lighting=False,
    extra_candidates=None,
    prefer_external_parts=None,
    capture_to_gltf=None,
    overlay=None,
    diagnose_dir=None,
):
    """Upgrade selected rough v1 scan parts into verified clean low-poly v2 meshes.

    Parameters
    ----------
    v1_glb : Path
        Source PlayLatch v1 room GLB.
    selection : dict | Path
        Declarative selection manifest matching v1_glb.
    source : CaptureSource
        Calibrated RGB-D capture source for multi-view scoring & free-space verification.
    output_glb : Path
        Destination path for the upgraded v2 GLB.
    part_names : Sequence[str] | None
        Optional subset of part names to upgrade (default: all physical parts).
    heal_floor : bool
        If True, add a flat walkable floor patch in RoomShell beneath floor-standing upgrades.
    extra_candidates : dict[str, Sequence[UpgradeCandidate | Path | str]] | None
        Optional externally generated candidates (e.g. from a VLM/Blender agent or neural model)
        keyed by part name, evaluated through the same calibrated multi-view verifier.
    """
    t0 = perf_counter()
    if isinstance(selection, (str, Path)):
        selection = json.loads(Path(selection).read_text())
    v1_glb, output_glb = Path(v1_glb), Path(output_glb)
    transform = source.capture_to_gltf if capture_to_gltf is None else np.asarray(capture_to_gltf, float)

    doc, binary = load_glb(v1_glb)
    v1_nodes = mesh_nodes(doc, binary, transform)
    shell_node = next((n for n in v1_nodes if n.name in ("SceneShell", "RoomShell")), None)

    out_doc = copy.deepcopy(doc)
    out_binary = bytearray(binary)

    world_mats = {}
    parent_mats = {}

    def _collect_mats(idx, parent):
        parent_mats[idx] = parent
        w = parent @ _transform(out_doc["nodes"][idx])
        world_mats[idx] = w
        for ch in out_doc["nodes"][idx].get("children", []):
            _collect_mats(ch, w)

    for root in out_doc["scenes"][out_doc.get("scene", 0)].get("nodes", []):
        _collect_mats(root, np.eye(4))

    selected_parts = [p for p in selection.get("parts", []) if not p.get("visual_only")]
    if part_names is not None:
        wanted = set(part_names)
        unknown = wanted - {p["name"] for p in selected_parts}
        if unknown:
            raise ValueError(f"Unknown upgrade parts: {sorted(unknown)}")
        selected_parts = [p for p in selected_parts if p["name"] in wanted]

    part_reports = []
    upgraded_names = set()
    upgraded_3d_tris = []
    floor_standing_tris = []
    floor_patches_tris = []
    floor_colors = []

    for part in selected_parts:
        name = part["name"]
        target_idx = next((i for i, n in enumerate(v1_nodes) if n.name == name), None)
        if target_idx is None:
            raise ValueError(f"Selection part {name!r} not found in {v1_glb}")
        v1_node = v1_nodes[target_idx]
        reference = _reference(v1_node)
        center = 0.5 * (np.array(reference["bbox_min"], float) + np.array(reference["bbox_max"], float))
        fit_st = float(part["fit_stamp"])
        obs_views = _sample_observing_views(source, fit_st, center, max_views=6)
        if not obs_views or abs(obs_views[0][0] - fit_st) > 1e-6:
            obs_views = [(fit_st, source.observation(fit_st))] + [
                (t, o) for t, o in obs_views if abs(t - fit_st) > 1e-6
            ][:5]

        candidates = generate_parametric_candidates(v1_node, shell_node, part, source, transform)
        if extra_candidates and name in extra_candidates:
            for item in extra_candidates[name]:
                if isinstance(item, (str, Path)):
                    item = load_candidate_glb(item, transform)
                if (item.metadata or {}).get("source_glb"):
                    candidates.extend(align_external_candidate(item, v1_node, shell_node, part, transform))
                else:
                    candidates.append(item)

        scored = []
        for cand in candidates:
            entry = _score_candidate(cand, v1_nodes, target_idx, part, reference, obs_views, capture_to_gltf=transform)
            scored.append((entry, cand))
        scored.sort(key=lambda pair: pair[0]["score"], reverse=True)

        if diagnose_dir is not None and scored:
            diag_root = Path(diagnose_dir)
            to_diag = [scored[0]]
            best_ext = next((pair for pair in scored if pair[0]["recipe"].startswith("external:")), None)
            if best_ext is not None and best_ext is not scored[0]:
                to_diag.append(best_ext)
            for entry, cand in to_diag:
                png_path = diag_root / f"{_safe_slug(name)}__{_safe_slug(entry['recipe'])}.png"
                entry["diagnostics"] = _diagnose_candidate_views(
                    cand, v1_nodes, target_idx, part, obs_views, transform, out_png=png_path
                )

        if prefer_external_parts and name in prefer_external_parts:
            winner_entry, winner_cand = next(
                ((e, c) for e, c in scored if e["accepted"] and e["recipe"].startswith("external:")),
                (None, None),
            )
            if winner_cand is None:
                winner_entry, winner_cand = next(((e, c) for e, c in scored if e["accepted"]), (None, None))
        else:
            winner_entry, winner_cand = next(((e, c) for e, c in scored if e["accepted"]), (None, None))
        if winner_cand is not None:
            node_idx = v1_node.index
            orig_mesh_idx = out_doc["nodes"][node_idx]["mesh"]
            orig_mat = out_doc["meshes"][orig_mesh_idx]["primitives"][0].get("material")
            source_glb = (winner_cand.metadata or {}).get("source_glb")
            if source_glb and Path(source_glb).is_file():
                aligned = winner_cand.triangles @ transform[:3, :3].T + transform[:3, 3]
                pivot_gltf = _bottom_center(aligned)
                primitives = _merge_candidate(
                    out_doc, out_binary, winner_cand, pivot_gltf, orig_mat,
                    max_texture_size=max_part_texture,
                    match_scene_lighting=match_scene_lighting,
                    v1_nodes=v1_nodes, target_idx=target_idx, obs_views=obs_views,
                )
            else:
                mat_idx = _vertex_color_material(out_doc, orig_mat)
                pos, norm, col, idx, pivot_gltf = _triangles_to_gltf_buffers(
                    winner_cand.triangles, winner_cand.rgb, transform
                )
                primitives = [_append_primitive(out_doc, out_binary, pos, norm, col, idx, mat_idx)]
            new_mesh_idx = len(out_doc["meshes"])
            out_doc["meshes"].append(dict(name=f"{name}_{winner_cand.recipe}", primitives=primitives))
            out_doc["nodes"][node_idx]["mesh"] = new_mesh_idx
            # Place clean base-center local pivot (compensating for any non-identity ancestor transform)
            parent_tf = parent_mats.get(node_idx, np.eye(4))
            out_doc["nodes"][node_idx].pop("matrix", None)
            out_doc["nodes"][node_idx].pop("rotation", None)
            out_doc["nodes"][node_idx].pop("scale", None)
            if np.allclose(parent_tf, np.eye(4)):
                out_doc["nodes"][node_idx]["translation"] = pivot_gltf.tolist()
            else:
                local_tf = np.linalg.inv(parent_tf)
                world_goal = np.eye(4)
                world_goal[:3, 3] = pivot_gltf
                rel_tf = local_tf @ world_goal
                if np.allclose(rel_tf[:3, :3], np.eye(3), atol=1e-6):
                    out_doc["nodes"][node_idx]["translation"] = rel_tf[:3, 3].tolist()
                else:
                    out_doc["nodes"][node_idx].pop("translation", None)
                    out_doc["nodes"][node_idx]["matrix"] = rel_tf.T.ravel().tolist()
            upgraded_names.add(name)
            if winner_cand.is_completed_3d:
                upgraded_3d_tris.append(winner_cand.triangles)
            if winner_cand.is_floor_standing:
                floor_standing_tris.append(winner_cand.triangles)
            if heal_floor and winner_cand.is_floor_standing and shell_node is not None:
                patch = _heal_floor_under_part(shell_node, winner_cand.triangles, transform)
                floor_patches_tris.append(patch)
                floor_colors.extend([_sample_floor_color(patch, shell_node, obs_views)] * len(patch))

        part_reports.append(dict(
            name=name,
            v1_faces=int(len(v1_node.triangles)),
            upgraded=winner_cand is not None,
            selected_recipe=winner_entry["recipe"] if winner_entry else None,
            v2_faces=winner_entry["faces"] if winner_entry else int(len(v1_node.triangles)),
            observing_views=[round(float(t), 3) for t, _ in obs_views],
            candidates=[e for e, _ in scored],
        ))

    carved_shell_faces = _carve_shell_leftovers(
        out_doc, out_binary, shell_node, upgraded_3d_tris, transform
    )
    healed_shadow_texels = (
        _heal_footprint_shadows(out_doc, out_binary, shell_node, floor_standing_tris, transform)
        if heal_shadows else 0
    )

    healed_floor_faces = 0
    if floor_patches_tris and shell_node is not None:
        shell_gltf_idx = shell_node.index
        shell_mesh_idx = out_doc["nodes"][shell_gltf_idx]["mesh"]
        shell_mat = _vertex_color_material(out_doc, out_doc["meshes"][shell_mesh_idx]["primitives"][0].get("material"))
        patch_tris = np.concatenate(floor_patches_tris)
        # Keep RoomShell's existing origin (compensating for any non-identity RoomShell world transform)
        shell_world = world_mats.get(shell_gltf_idx, np.eye(4))
        shell_tf = transform if np.allclose(shell_world, np.eye(4)) else np.linalg.inv(shell_world) @ transform
        pos, norm, col, idx, _ = _triangles_to_gltf_buffers(
            patch_tris, floor_colors, shell_tf, pivot_gltf=np.zeros(3)
        )
        prim = _append_primitive(out_doc, out_binary, pos, norm, col, idx, shell_mat)
        out_doc["meshes"][shell_mesh_idx]["primitives"].append(prim)
        healed_floor_faces = int(len(patch_tris))

    output_glb.parent.mkdir(parents=True, exist_ok=True)
    save_glb(output_glb, out_doc, out_binary)

    if overlay is not None:
        _render_upgrade_overlay(output_glb, selection, source, upgraded_names, overlay, transform)

    return dict(
        schema_version=1,
        capture=selection.get("capture"),
        v1_glb=str(v1_glb),
        v2_glb=str(output_glb),
        v2_sha256=digest(output_glb),
        upgraded_parts=sorted(upgraded_names),
        carved_shell_faces=carved_shell_faces,
        healed_shadow_texels=healed_shadow_texels,
        healed_floor_faces=healed_floor_faces,
        elapsed_s=round(perf_counter() - t0, 3),
        parts=part_reports,
    )


upgrade_scene = upgrade_room

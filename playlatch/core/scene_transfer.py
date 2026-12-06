"""Match edited glTF nodes using calibrated source pixels and reference geometry."""
from dataclasses import dataclass
import json
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation
from trimesh.transformations import quaternion_matrix

from .capture import CaptureSource
from .glb import digest, load_glb
from .visibility import depth_buffer


@dataclass
class MeshNode:
    index: int
    name: str
    part_id: str | None
    triangles: np.ndarray  # (faces, 3, 3), capture-world metres

    path_indices: tuple = ()
    local_bounds: tuple = ()

    @property
    def area_vectors(self):
        a, b, c = self.triangles.transpose(1, 0, 2)
        return np.cross(b - a, c - a) * 0.5


def _accessor(doc, binary, index):
    acc = doc["accessors"][index]
    dtype = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[acc["componentType"]]
    width = {"SCALAR": 1, "VEC3": 3}[acc["type"]]
    if "sparse" in acc:
        raise ValueError("Sparse mesh accessors are unsupported")
    view = doc["bufferViews"][acc["bufferView"]]
    step = np.dtype(dtype).itemsize
    return np.ndarray((acc["count"], width), dtype, buffer=binary,
                      offset=view.get("byteOffset", 0) + acc.get("byteOffset", 0),
                      strides=(view.get("byteStride", step * width), step))


def _transform(node):
    if "matrix" in node:
        return np.asarray(node["matrix"]).reshape(4, 4).T
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    matrix = quaternion_matrix([w, x, y, z])
    matrix[:3, :3] *= node.get("scale", (1, 1, 1))
    matrix[:3, 3] = node.get("translation", (0, 0, 0))
    return matrix


def mesh_nodes(doc, binary, capture_to_gltf):
    """Keep glTF node indices even for repeated mesh instances and duplicate names."""
    result = []
    to_capture = np.linalg.inv(capture_to_gltf)

    def visit(index, parent, visual, path):
        node = doc["nodes"][index]
        world = parent @ _transform(node)
        extras = node.get("extras")
        extras = extras if isinstance(extras, dict) else {}
        visual = visual or extras.get("visual_only") is True
        if "mesh" in node and not visual:
            chunks = []
            bounds = []
            for primitive in doc["meshes"][node["mesh"]]["primitives"]:
                mode = primitive.get("mode", 4)
                if mode in (0, 1, 2, 3):
                    continue
                positions = _accessor(doc, binary, primitive["attributes"]["POSITION"])
                vertices = positions @ world[:3, :3].T + world[:3, 3]
                capture = vertices @ to_capture[:3, :3].T + to_capture[:3, 3]
                indices = (_accessor(doc, binary, primitive["indices"]).ravel()
                           if "indices" in primitive else np.arange(len(vertices)))
                if mode == 4:
                    faces = indices.reshape(-1, 3)
                elif mode == 5:
                    faces = np.column_stack((indices[:-2], indices[1:-1], indices[2:]))
                    faces[1::2, :2] = faces[1::2, 1::-1].copy()
                elif mode == 6:
                    faces = np.column_stack((np.full_like(indices[2:], indices[0]),
                                             indices[1:-1], indices[2:]))
                else:
                    raise ValueError(f"Unsupported primitive mode {mode}")
                if len(faces):
                    chunks.append(capture[faces])
                    bounds.extend((positions.min(axis=0), positions.max(axis=0)))
            if chunks:
                local_bounds = (np.min(bounds, axis=0).tolist(), np.max(bounds, axis=0).tolist())
                result.append(MeshNode(index, node.get("name", ""), extras.get("part_id"),
                                       np.concatenate(chunks), path, local_bounds))
        for slot, child in enumerate(node.get("children", [])):
            visit(child, world, visual, (*path, slot))

    roots = doc["scenes"][doc.get("scene", 0)].get("nodes", [])
    single = "GODOT_single_root" in doc.get("extensionsUsed", [])
    for slot, root in enumerate(roots):
        visit(root, np.eye(4), False, () if single else (slot,))
    return sorted(result, key=lambda n: n.index)


def _mask(part, shape):
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.asarray(part["outline"], np.int32)], 1)
    polygons = part.get("exclude", [])
    if polygons and polygons[0] and np.isscalar(polygons[0][0]):
        polygons = [polygons]
    for polygon in polygons:
        if polygon:
            cv2.fillPoly(mask, [np.asarray(polygon, np.int32)], 0)
    return mask.astype(bool)


def _reference(node):
    return dict(bbox_min=node.triangles.min(axis=(0, 1)).tolist(),
                bbox_max=node.triangles.max(axis=(0, 1)).tolist(),
                surface_area_m2=float(np.linalg.norm(node.area_vectors, axis=1).sum()))


def _classify(metrics):
    # Reject a competing over-wide recipient before accepting individual pieces.
    for m in metrics:
        if m["inside_px"] >= 25 and m["recall"] >= 0.30 and (m["precision"] < 0.50 or m["outside_reference"]):
            check = m.get("completion_check")
            if check and not check["verified"]:
                reason = (f'Node {m["node"]} failed multi-view free-space completion check '
                          f'(total fs violation {check["tot_fs_violation_ratio"]:.3f}, '
                          f'extension fs violation {check["ext_fs_violation_ratio"]:.3f}, '
                          f'views {check["views_with_depth"]}).')
            else:
                reason = (f'Node {m["node"]} exceeds scope (image spill {1 - m["precision"]:.3f}, '
                          f'bbox area spill {m["bbox_spillover_ratio"]}, excess metres {m["bbox_excess_m"]}).')
            return "rejected_overscope", [], reason

    pieces = [m for m in metrics if m["inside_px"] >= 25 and m["precision"] >= 0.70
              and not m["outside_reference"]]
    recipients = [m["node"] for m in pieces]
    coverage = sum(m["recall"] for m in pieces)  # z-buffer winners are disjoint
    ambiguous = any(m["recall"] >= 0.12 for m in metrics if m["node"] not in recipients)
    if coverage >= 0.55 and not ambiguous:
        if len(pieces) == 1:
            if pieces[0].get("completion_verified"):
                return "matched_unique", recipients, "One pure node covers the selection (completion verified across fit views)."
            return "matched_unique", recipients, "One pure node covers the selection."
        if len(pieces) >= 2:
            return "matched_split", recipients, "Pure pieces jointly cover the selection."
    return "unresolved", [], "Insufficient or ambiguous compatible coverage."


def _within_completion_envelope(node, reference, capture_to_gltf=None):
    """Bound legitimate 3D completion of a partial surface while blocking distant merges."""
    low = np.array(reference["bbox_min"], float)
    high = np.array(reference["bbox_max"], float)
    extent = high - low
    span = float(np.max(extent))
    if span <= 1e-6:
        return False
    node_lo = node.triangles.min(axis=(0, 1))
    node_hi = node.triangles.max(axis=(0, 1))
    low_over = np.maximum(0.0, low - node_lo)
    high_over = np.maximum(0.0, node_hi - high)
    # Identify vertical support axis (downward toward floor in glTF -Y) if capture_to_gltf is given.
    down_axis = None
    down_sign = 0
    if capture_to_gltf is not None:
        up = np.linalg.inv(np.asarray(capture_to_gltf, float))[:3, :3] @ np.array([0.0, 1.0, 0.0])
        axis = int(np.argmax(np.abs(up)))
        if abs(up[axis]) >= 0.9:
            down_axis = axis
            down_sign = -1 if up[axis] > 0 else 1
    for axis in range(3):
        is_thin = extent[axis] < 0.25 * span
        lat_limit = max(0.15, 0.25 * span)
        comp_limit = max(1.0, 1.5 * span)
        low_lim = comp_limit if (is_thin or (axis == down_axis and down_sign < 0)) else lat_limit
        high_lim = comp_limit if (is_thin or (axis == down_axis and down_sign > 0)) else lat_limit
        if low_over[axis] > low_lim or high_over[axis] > high_lim:
            return False
    return True


def _depth_margin(z, base_margin=0.08):
    """Distance-adaptive depth tolerance: base_margin nearby, scaling linearly at range."""
    return np.maximum(base_margin, 0.03 * np.asarray(z, float))


def _min_neighbor_depth(z):
    """Minimum valid observed depth in each pixel's 3x3 neighborhood (1px silhouette tolerance)."""
    z = np.asarray(z, float)
    valid = z > 0
    if not valid.any():
        return np.full(z.shape, np.inf)
    z_lo = np.where(valid, z, np.inf)
    pad = np.pad(z_lo, 1, mode="constant", constant_values=np.inf)
    nb_lo = np.full(z.shape, np.inf)
    for dy in range(3):
        for dx in range(3):
            nb_lo = np.minimum(nb_lo, pad[dy:dy + z.shape[0], dx:dx + z.shape[1]])
    return nb_lo


def _verify_completion_freespace(nodes, node_idx, reference, view_projections, *, depth_margin=0.08):
    """Check across calibrated views that completed geometry does not intrude into observed free space."""
    low = np.array(reference["bbox_min"], float)
    high = np.array(reference["bbox_max"], float)
    node = nodes[node_idx]
    outside_tri = ((node.triangles < low - 0.08) | (node.triangles > high + 0.08)).any(axis=(1, 2))
    face_offset = sum(len(n.triangles) for n in nodes[:node_idx])
    tot_seen = tot_fs = ext_seen = ext_fs = ext_ok = views_with_depth = 0
    per_view_rows = []
    for z, (depth, face, owners) in view_projections:
        hit = face >= 0
        is_node = np.zeros(face.shape, bool)
        is_node[hit] = owners[face[hit]] == node_idx
        valid = is_node & np.isfinite(z) & (z > 0)
        margin = _depth_margin(np.where(valid, z, 0.0), depth_margin)
        nb_lo = _min_neighbor_depth(np.where(np.isfinite(z), z, 0.0))
        nb_margin = _depth_margin(np.where(np.isfinite(nb_lo), nb_lo, 0.0), depth_margin)
        # A true free-space intrusion must sit strictly in front of observed depth even after
        # 1-pixel silhouette tolerance (excusing low-res depth-edge halos on thin rails/legs).
        fs_mask = valid & (depth < z - margin) & (depth < nb_lo - nb_margin)
        seen = int(valid.sum())
        fs_v = int(fs_mask.sum())
        ext_s = ext_f = ext_o = 0
        if outside_tri.any() and is_node.any():
            local_face = np.where(is_node, face - face_offset, -1)
            is_ext = np.zeros(face.shape, bool)
            is_ext[is_node] = outside_tri[local_face[is_node]]
            ext_valid = is_ext & (z > 0)
            ext_s = int(ext_valid.sum())
            ext_f = int((ext_valid & fs_mask).sum())
            ext_o = int((ext_valid & (np.abs(depth - z) <= margin)).sum())
        per_view_rows.append((seen, fs_v, ext_s, ext_f, ext_o))

    # Guard against a single drifted monocular/SfM frame vetoing an otherwise well-aligned asset:
    # only drop 1 isolated outlier view when >= 4 substantial views exist, the worst view has
    # severe (>= 45%) violation >= 2.5x the median, AND all remaining >= 3 views stay <= 25%.
    dropped_outlier_views = 0
    subst = [(idx, fs_v / seen) for idx, (seen, fs_v, _, _, _) in enumerate(per_view_rows) if seen >= 40]
    active_indices = set(range(len(per_view_rows)))
    if len(subst) >= 4:
        ratios_sorted = sorted(subst, key=lambda x: x[1])
        med_fs = float(np.median([r for _, r in ratios_sorted]))
        worst_idx, worst_r = ratios_sorted[-1]
        second_worst_r = ratios_sorted[-2][1]
        if worst_r >= 0.45 and worst_r >= 2.5 * max(med_fs, 1e-4) and second_worst_r <= 0.25:
            active_indices.remove(worst_idx)
            dropped_outlier_views = 1

    per_view_fs_ratios = []
    for idx, (seen, fs_v, ext_s, ext_f, ext_o) in enumerate(per_view_rows):
        if idx not in active_indices:
            continue
        if seen >= 25:
            views_with_depth += 1
        if seen >= 40:
            per_view_fs_ratios.append(float(fs_v / seen))
        tot_seen += seen
        tot_fs += fs_v
        ext_seen += ext_s
        ext_fs += ext_f
        ext_ok += ext_o
    tot_ratio = float(tot_fs / max(1, tot_seen))
    ext_ratio = float(ext_fs / ext_seen) if ext_seen > 0 else 0.0
    ext_share_of_total = float(ext_fs / max(1, tot_seen))
    mean_view_fs = float(np.mean(per_view_fs_ratios)) if per_view_fs_ratios else tot_ratio
    median_view_fs = float(np.median(per_view_fs_ratios)) if per_view_fs_ratios else tot_ratio
    worst_view_fs = float(np.max(per_view_fs_ratios)) if per_view_fs_ratios else tot_ratio
    ext_ok_gate = ext_ratio <= 0.20 or ext_share_of_total <= 0.06
    view_balanced_gate = len(per_view_fs_ratios) < 2 or mean_view_fs <= 0.15
    tot_fs_gate = tot_ratio <= 0.12 or (views_with_depth >= 3 and tot_ratio <= 0.14 and median_view_fs <= 0.11)
    verified = bool(views_with_depth >= 2 and tot_fs_gate and ext_ok_gate and view_balanced_gate)
    return dict(
        views_checked=len(view_projections),
        views_with_depth=views_with_depth,
        dropped_outlier_views=dropped_outlier_views,
        tot_seen_px=tot_seen,
        tot_fs_violation_px=tot_fs,
        tot_fs_violation_ratio=tot_ratio,
        mean_view_fs_ratio=mean_view_fs,
        median_view_fs_ratio=median_view_fs,
        worst_view_fs_ratio=worst_view_fs,
        ext_seen_px=ext_seen,
        ext_fs_violation_px=ext_fs,
        ext_fs_violation_ratio=ext_ratio,
        ext_supported_px=ext_ok,
        verified=verified,
    )


def _sample_observing_views(source: CaptureSource, primary_stamp, center, max_views=6, *, allowed_stamps=None):
    """Select angularly diverse calibrated views observing center, starting from primary_stamp."""
    stamps = np.asarray(source.registered_stamps() if allowed_stamps is None else allowed_stamps, float)
    if len(stamps) <= 45:
        cand_stamps = sorted(set([float(primary_stamp), *stamps.tolist()]))
    else:
        local = stamps[np.abs(stamps - primary_stamp) <= 15.0]
        local_sub = local[np.linspace(0, len(local) - 1, min(25, len(local)), dtype=int)] if len(local) else []
        glob_sub = stamps[np.linspace(0, len(stamps) - 1, min(25, len(stamps)), dtype=int)]
        cand_stamps = sorted(set([float(primary_stamp), *local_sub.tolist(), *glob_sub.tolist()]))
    candidates = []
    for t in cand_stamps:
        try:
            obs = source.observation(float(t))
        except (ValueError, KeyError):
            continue
        cam = obs.world_to_cam[:3, :3] @ center + obs.world_to_cam[:3, 3]
        if cam[2] <= 0.25:
            continue
        uv = obs.k[:2, :2] @ (cam[:2] / cam[2]) + obs.k[:2, 2]
        if 0 <= uv[0] < obs.size[0] and 0 <= uv[1] < obs.size[1]:
            eye = -obs.world_to_cam[:3, :3].T @ obs.world_to_cam[:3, 3]
            vec = eye - center
            norm = float(np.linalg.norm(vec))
            if norm > 1e-6:
                candidates.append((float(t), vec / norm, obs))
    if not candidates:
        return []
    chosen = [min(candidates, key=lambda c: abs(c[0] - primary_stamp))]
    while len(chosen) < min(max_views, len(candidates)):
        best = max(candidates, key=lambda c: min(1.0 - float(np.dot(c[1], s[1])) for s in chosen))
        if min(1.0 - float(np.dot(best[1], s[1])) for s in chosen) < 0.02:
            break
        chosen.append(best)
    return [(t, obs) for t, _, obs in chosen]


def project_scene(nodes, k, pose, shape):
    """Rasterize all physical triangles together, preserving face-to-instance ownership."""
    if not nodes:
        return np.full(shape, np.inf), np.full(shape, -1, int), np.empty(0, int)
    triangles = np.concatenate([n.triangles for n in nodes])
    owners = np.repeat(np.arange(len(nodes)), [len(n.triangles) for n in nodes])
    rotation = pose[:3, :3]
    depth, faces = depth_buffer(triangles.reshape(-1, 3), np.arange(triangles.size // 3).reshape(-1, 3),
                                rotation, -rotation.T @ pose[:3, 3], k, shape[::-1], 0.01)
    return depth, faces, owners


def decide_part(nodes, part, z, projection, reference=None, *, extra_views=None, capture_to_gltf=None):
    depth, face, owners = projection
    owner = np.full(face.shape, -1, int)
    hit = face >= 0
    owner[hit] = owners[face[hit]]
    mask = _mask(part, z.shape) & (z > 0)
    valid = hit & mask & (np.abs(z - depth) <= _depth_margin(z, 0.08))
    mask_px = int(mask.sum())
    metrics = []
    face_start = 0
    for i, node in enumerate(nodes):
        visible = owner == i
        count = int((visible & valid).sum())
        visible_px = int(visible.sum())
        spill = None
        excess = None
        outside_reference = False
        completion_verified = False
        completion_check = None
        if reference:
            low = np.array(reference["bbox_min"])
            high = np.array(reference["bbox_max"])
            # A margin tolerates small retessellation changes, including on flat parts.
            outside = (node.triangles < low - 0.08) | (node.triangles > high + 0.08)
            weights = np.linalg.norm(node.area_vectors, axis=1)
            spill = float(weights[outside.any(axis=(1, 2))].sum() / max(weights.sum(), 1e-15))
            overshoot = np.maximum(low - node.triangles.min(axis=(0, 1)),
                                   node.triangles.max(axis=(0, 1)) - high)
            excess = float(np.maximum(0, overshoot - 0.08).max())
            outside_reference = spill > 0.30 or excess > 0.30 * np.linalg.norm(high - low)
            recall = count / max(1, mask_px)
            precision = count / max(1, visible_px)
            if (outside_reference and extra_views and count >= 25 and recall >= 0.55
                    and precision >= 0.70 and _within_completion_envelope(node, reference, capture_to_gltf)):
                completion_check = _verify_completion_freespace(nodes, i, reference, extra_views)
                if completion_check["verified"]:
                    outside_reference = False
                    completion_verified = True
        normal = part.get("normal_filter")
        normal_ratio = None
        if normal and count:
            axis = np.asarray(normal["axis"])
            vectors = node.area_vectors
            magnitude = np.linalg.norm(vectors, axis=1) * np.linalg.norm(axis)
            dot = abs(vectors @ axis) / np.maximum(magnitude, 1e-15)
            normal_ratio = float((dot[face[visible & valid] - face_start] >= normal["min_abs_dot"]).mean())
        face_start += len(node.triangles)
        entry = dict(node=node.index, inside_px=count, visible_px=visible_px,
                     recall=count / max(1, mask_px), precision=count / max(1, visible_px),
                     bbox_spillover_ratio=spill, bbox_excess_m=excess,
                     outside_reference=bool(outside_reference), normal_match_ratio=normal_ratio)
        if completion_check is not None:
            entry["completion_verified"] = completion_verified
            entry["completion_check"] = completion_check
        metrics.append(entry)
    status, recipients, reason = _classify(metrics)
    return dict(status=status, blocked=not recipients, recipients=recipients, reason=reason,
                translation_requires_confirmation=(status == "matched_split"),
                metrics=metrics, mask_px=mask_px, total_src_covered_px=int(valid.sum()))


@dataclass
class _Surface:
    points: np.ndarray
    center: np.ndarray
    axes: np.ndarray
    spans: np.ndarray
    tree: cKDTree


def _sample_surface(node, areas):
    rng = np.random.default_rng(0)
    triangles = node.triangles[rng.choice(len(areas), 400, p=areas / areas.sum())]
    u, v = rng.random((2, len(triangles)))
    s = np.sqrt(u)
    a, b, c = triangles.transpose(1, 0, 2)
    points = a + (s * (1 - v))[:, None] * (b - a) + (s * v)[:, None] * (c - a)
    center = np.average(node.triangles.mean(axis=1), axis=0, weights=areas)
    _, _, axes = np.linalg.svd(points - center, full_matrices=False)
    if np.linalg.det(axes) < 0:
        axes[-1] *= -1  # Both PCA frames must be right-handed.
    spans = np.sort(np.ptp((node.triangles.reshape(-1, 3) - center) @ axes.T, axis=0))
    return _Surface(points, center, axes, spans, cKDTree(points))


def _kabsch(x, y):
    cx, cy = x.mean(axis=0), y.mean(axis=0)
    u, _, vt = np.linalg.svd((x - cx).T @ (y - cy))
    if np.linalg.det(vt.T @ u.T) < 0:
        vt[-1] *= -1
    rotation = vt.T @ u.T
    return rotation, cy - rotation @ cx


@dataclass
class _RigidFit:
    rotation: np.ndarray
    offset: np.ndarray
    inlier_12: float
    inlier_21: float
    rms: float

    @property
    def rank(self):
        return min(self.inlier_12, self.inlier_21), -self.rms


def _register(source, target, tau):
    """Four proper PCA initializations (plus planar symmetry seeds), scored after ICP."""
    # Detect near-degenerate PCA axis pairs (e.g., round/square tables, ottomans, cylinders)
    # where the eigenvector angle in the degenerate plane is numerically unstable.
    ext = np.ptp((source.points - source.center) @ source.axes.T, axis=0)
    extra_local_rots = [np.eye(3)]
    if ext[0] > 1e-6 and ext[1] >= 0.85 * ext[0]:
        for deg in (45.0, 90.0, 135.0):
            extra_local_rots.append(Rotation.from_euler("z", deg, degrees=True).as_matrix())
    if ext[1] > 1e-6 and ext[2] >= 0.85 * ext[1]:
        for deg in (45.0, 90.0, 135.0):
            extra_local_rots.append(Rotation.from_euler("x", deg, degrees=True).as_matrix())
    init_rots = []
    for signs in ((1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)):
        base = target.axes.T * signs
        for local_rot in extra_local_rots:
            init_rots.append(base @ local_rot @ source.axes)
    best = None
    for rotation in init_rots:
        offset = target.center - rotation @ source.center
        for step in range(26):  # Evaluate the initial pose and at most 25 updates.
            moved = source.points @ rotation.T + offset
            d12, j = target.tree.query(moved)
            d21, i = source.tree.query((target.points - offset) @ rotation)
            forward, reverse = d12 <= tau, d21 <= tau
            if min(forward.sum(), reverse.sum()) < 3:
                break
            rms = float(np.sqrt(np.mean(np.r_[d12[forward], d21[reverse]] ** 2)))
            fit = _RigidFit(rotation, offset, float(forward.mean()), float(reverse.mean()), rms)
            if best is None or fit.rank > best.rank:
                best = fit
            if step == 25 or rms < 1e-10:
                break
            x = np.concatenate((source.points[forward], source.points[i[reverse]]))
            y = np.concatenate((target.points[j[forward]], target.points[reverse]))
            updated, shift = _kabsch(x, y)
            converged = (np.linalg.norm(updated - rotation) < 1e-9
                         and np.linalg.norm(shift - offset) < 1e-9)
            rotation, offset = updated, shift
            if converged:
                break
    return best


def _corners_support_small_rotation(original, node, center1, center2):
    # A symmetric surface can give perfect coverage at a spurious half-turn
    # after face reordering. Check for a near-identity explanation of *all*
    # corners without depending on the triangle order or surface samples.
    x = np.unique(original.triangles.reshape(-1, 3), axis=0) - center1
    y = np.unique(node.triangles.reshape(-1, 3), axis=0) - center2
    tree1, tree2 = cKDTree(x), cKDTree(y)
    _, j = tree2.query(x)
    _, i = tree1.query(y)
    rotation, offset = _kabsch(np.concatenate((x, x[i])), np.concatenate((y[j], y)))
    if round(np.rad2deg(Rotation.from_matrix(rotation).magnitude()), 7) >= 5:
        return False
    forward, _ = tree2.query(x @ rotation.T + offset)
    reverse, _ = tree1.query((y - offset) @ rotation)
    return max(forward.max(), reverse.max()) <= 1e-4


def _relocation(original, available, transform):
    areas = np.linalg.norm(original.area_vectors, axis=1)
    area = areas.sum()
    if area <= 0:
        return None
    source = _sample_surface(original, areas)
    diag = np.linalg.norm(np.ptp(original.triangles.reshape(-1, 3), axis=0))
    tau = max(0.04, 0.06 * diag)
    candidates = []
    for node in available:
        weights = np.linalg.norm(node.area_vectors, axis=1)
        if not 0.45 <= weights.sum() / area <= 2.2:
            continue
        target = _sample_surface(node, weights)
        if not 0.65 <= target.spans[-1] / source.spans[-1] <= 1.55:
            continue
        # Allow sampling noise on the two shorter axes, including planar meshes.
        if (np.any(target.spans < 0.65 * source.spans - tau)
                or np.any(target.spans > 1.55 * source.spans + tau)):
            continue
        fit = _register(source, target, tau)
        if fit is not None:
            candidates.append((fit, node, target.center))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0].rank, reverse=True)
    fit, node, center = candidates[0]
    coverage = min(fit.inlier_12, fit.inlier_21)
    runner_up = candidates[1][0].rank[0] if len(candidates) > 1 else 0.
    gap = round(coverage - runner_up, 12)
    if coverage < 0.78 or fit.rms > 0.035 or gap < 0.15:
        return None
    pose = np.eye(4)
    pose[:3, :3], pose[:3, 3] = fit.rotation, fit.offset
    # The runtime consumes the fitted transform in the imported GLB's metric frame.
    pose = transform @ pose @ np.linalg.inv(transform)
    rotation_gltf = Rotation.from_matrix(pose[:3, :3])
    angle = float(np.rad2deg(rotation_gltf.magnitude()))
    motion = np.linalg.norm(center - source.center)
    if round(motion, 9) < 0.05:
        if round(angle, 7) < 5 or _corners_support_small_rotation(original, node, source.center, center):
            return None
    return dict(status="matched_relocated", recipients=[node.index], blocked=False,
                translation_requires_confirmation=True,
                relocation=dict(translation_m=pose[:3, 3].tolist(), rotation_deg=angle,
                                rotation_quat_xyzw=rotation_gltf.as_quat().tolist(),
                                inlier_12=fit.inlier_12, inlier_21=fit.inlier_21, rms_m=fit.rms, runner_up_gap=gap),
                reason=(f"Rigid alignment to node {node.index}: {motion:.3f} m centroid motion, "
                        f"{angle:.2f} deg, coverage {fit.inlier_12:.3f}/{fit.inlier_21:.3f}, "
                        f"RMS {fit.rms:.4f} m, runner-up gap {gap:.3f}. Confirmation required."))


def match_room(v2_glb, selection, source: CaptureSource, edits=None, *, v1_glb=None, capture_to_gltf=None):
    """Index edits by selection name. Recipients are node indices in this exact v2 GLB.

    selection is a declarative mapping or its JSON path.
    Each edit may specify material_rgba and/or translation_world_m (Godot axes).
    With edits=None, evaluate every physical selection without supplying an edit.
    """
    if isinstance(selection, (str, Path)):
        selection = json.loads(Path(selection).read_text())
    v2_glb = Path(v2_glb)
    transform = source.capture_to_gltf if capture_to_gltf is None else capture_to_gltf
    checksum = digest(v2_glb)
    nodes = mesh_nodes(*load_glb(v2_glb), transform)
    if checksum != digest(v2_glb):
        raise ValueError("v2 changed during geometry read")
    sources = mesh_nodes(*load_glb(Path(v1_glb)), transform) if v1_glb else []
    selected = [p for p in selection.get("parts", []) if not p.get("visual_only")]
    unedited = []
    if edits is not None:
        unknown = set(edits) - {p["name"] for p in selected}
        if unknown:
            raise ValueError(f"Unknown edited parts: {sorted(unknown)}")
        unedited = [p for p in selected if p["name"] not in edits]
        selected = [p for p in selected if p["name"] in edits]
    parts = []
    views = {}
    claimed = set()
    unresolved = []
    for index, part in enumerate(selected + unedited):
        requested = index < len(selected)
        if not requested and not unresolved:
            break
        name = part["name"]
        part_id = part.get("part_id") or name
        originals = [n for n in sources if n.part_id == part_id]
        if len(originals) != 1:
            originals = [n for n in sources if n.name == name]
        if requested and v1_glb and len(originals) != 1:
            raise ValueError(f"Expected one v1 reference for {name}, found {len(originals)}")
        if len(originals) != 1:
            originals = []
        reference = _reference(originals[0]) if originals else None
        if originals and "part_id" not in part and originals[0].part_id is not None:
            part_id = originals[0].part_id
        stamp = part["fit_stamp"]
        if stamp not in views:
            view = source.observation(stamp)
            views[stamp] = view.depth_m, project_scene(nodes, view.k, view.world_to_cam, view.depth_m.shape)
        z, projection = views[stamp]
        decision = decide_part(nodes, part, z, projection, reference)
        if decision["status"] == "rejected_overscope" and reference is not None:
            needs_check = any(
                m["outside_reference"] and m["inside_px"] >= 25 and m["recall"] >= 0.55
                and m["precision"] >= 0.70 and _within_completion_envelope(nodes[idx], reference, transform)
                for idx, m in enumerate(decision["metrics"])
            )
            if needs_check:
                center = 0.5 * (np.array(reference["bbox_min"], float) + np.array(reference["bbox_max"], float))
                obs_views = _sample_observing_views(source, stamp, center)
                extra = []
                for obs_stamp, obs in obs_views:
                    if obs_stamp not in views:
                        views[obs_stamp] = obs.depth_m, project_scene(
                            nodes, obs.k, obs.world_to_cam, obs.depth_m.shape
                        )
                    extra.append(views[obs_stamp])
                if len(extra) >= 2:
                    decision = decide_part(nodes, part, z, projection, reference,
                                           extra_views=extra, capture_to_gltf=transform)
        claimed.update(decision["recipients"])
        if originals and decision["status"] == "unresolved":
            unresolved.append((originals[0], decision))
        if not requested:
            continue
        exact = [n.index for n in nodes if n.part_id == part_id]
        baseline = dict(matches=exact, recipients=exact if len(exact) == 1 else [],
                        blocked=len(exact) != 1)
        parts.append(dict(name=name, part_id=part_id, fit_stamp=stamp, reference=reference,
                          reference_node=originals[0].name if originals else None,
                          baseline_exact_id=baseline, source_backed=decision,
                          edits=(edits or {}).get(name, {})))
    available = [node for node in nodes if node.index not in claimed]
    proposals = {}
    for original, decision in unresolved:
        proposal = _relocation(original, available, transform)
        if proposal:
            recipient, = proposal["recipients"]
            proposals.setdefault(recipient, []).append((decision, proposal))
    for competing in proposals.values():
        if len(competing) == 1:
            decision, proposal = competing[0]
            decision.update(proposal)
    return dict(schema_version=1, v2_sha256=checksum, capture=selection["capture"],
                nodes=[dict(index=n.index, name=n.name, part_id=n.part_id, path_indices=list(n.path_indices),
                            local_bounds=list(n.local_bounds), faces=len(n.triangles))
                       for n in nodes], parts=parts)


match_scene = match_room

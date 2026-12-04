"""Match edited glTF nodes using calibrated source pixels and reference geometry."""
from dataclasses import dataclass
import json
from pathlib import Path

import cv2
import numpy as np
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
        extras = node.get("extras", {})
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

    roots = doc["scenes"][doc.get("scene", 0)]["nodes"]
    single = "GODOT_single_root" in doc.get("extensionsUsed", [])
    for slot, root in enumerate(roots):
        visit(root, np.eye(4), False, () if single else (slot,))
    return sorted(result, key=lambda n: n.index)


def _mask(part, shape):
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.asarray(part["outline"], np.int32)], 1)
    polygons = part.get("exclude", [])
    if polygons and np.isscalar(polygons[0][0]):
        polygons = [polygons]
    for polygon in polygons:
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
            return "matched_unique", recipients, "One pure node covers the selection."
        if len(pieces) >= 2:
            return "matched_split", recipients, "Pure pieces jointly cover the selection."
    return "unresolved", [], "Insufficient or ambiguous compatible coverage."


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


def decide_part(nodes, part, z, projection, reference=None):
    depth, face, owners = projection
    owner = np.full(face.shape, -1, int)
    hit = face >= 0
    owner[hit] = owners[face[hit]]
    mask = _mask(part, z.shape) & (z > 0)
    valid = hit & mask & (np.abs(z - depth) <= 0.08)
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
        normal = part.get("normal_filter")
        normal_ratio = None
        if normal and count:
            axis = np.asarray(normal["axis"])
            vectors = node.area_vectors
            magnitude = np.linalg.norm(vectors, axis=1) * np.linalg.norm(axis)
            dot = abs(vectors @ axis) / np.maximum(magnitude, 1e-15)
            normal_ratio = float((dot[face[visible & valid] - face_start] >= normal["min_abs_dot"]).mean())
        face_start += len(node.triangles)
        metrics.append(dict(node=node.index, inside_px=count, visible_px=visible_px,
                            recall=count / max(1, mask_px), precision=count / max(1, visible_px),
                            bbox_spillover_ratio=spill, bbox_excess_m=excess,
                            outside_reference=bool(outside_reference), normal_match_ratio=normal_ratio))
    status, recipients, reason = _classify(metrics)
    return dict(status=status, blocked=not recipients, recipients=recipients, reason=reason,
                translation_requires_confirmation=(status == "matched_split"),
                metrics=metrics, mask_px=mask_px, total_src_covered_px=int(valid.sum()))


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
    if edits is not None:
        unknown = set(edits) - {p["name"] for p in selected}
        if unknown:
            raise ValueError(f"Unknown edited parts: {sorted(unknown)}")
        selected = [p for p in selected if p["name"] in edits]
    parts = []
    views = {}
    for part in selected:
        name = part["name"]
        part_id = part.get("part_id", name)
        originals = [n for n in sources if n.part_id == part_id]
        if len(originals) != 1:
            originals = [n for n in sources if n.name == name]
        if v1_glb and len(originals) != 1:
            raise ValueError(f"Expected one v1 reference for {name}, found {len(originals)}")
        reference = _reference(originals[0]) if originals else None
        if originals and "part_id" not in part and originals[0].part_id is not None:
            part_id = originals[0].part_id
        stamp = part["fit_stamp"]
        if stamp not in views:
            view = source.observation(stamp)
            views[stamp] = view.depth_m, project_scene(nodes, view.k, view.world_to_cam, view.depth_m.shape)
        z, projection = views[stamp]
        decision = decide_part(nodes, part, z, projection, reference)
        exact = [n.index for n in nodes if n.part_id == part_id]
        baseline = dict(matches=exact, recipients=exact if len(exact) == 1 else [],
                        blocked=len(exact) != 1)
        parts.append(dict(name=name, part_id=part_id, fit_stamp=stamp, reference=reference,
                          reference_node=originals[0].name if originals else None,
                          baseline_exact_id=baseline, source_backed=decision,
                          edits=(edits or {}).get(name, {})))
    return dict(schema_version=1, v2_sha256=checksum, capture=selection["capture"],
                nodes=[dict(index=n.index, name=n.name, part_id=n.part_id, path_indices=list(n.path_indices),
                            local_bounds=list(n.local_bounds), faces=len(n.triangles))
                       for n in nodes], parts=parts)

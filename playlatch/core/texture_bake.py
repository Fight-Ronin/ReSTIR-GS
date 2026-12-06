"""Pack orthographic UV charts and bake calibrated RGB-D observations into a PNG atlas."""
import base64
from collections import Counter, defaultdict
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from urllib.parse import unquote_to_bytes

import cv2
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter, label as cc_label

from .glb import append_array, append_bytes, array, load_glb, save_glb, srgb_to_linear
from .visibility import depth_buffer


def _linear_to_srgb_u8(linear):
    linear = np.clip(linear, 0.0, 1.0)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.power(linear, 1.0 / 2.4) - 0.055)
    return np.rint(np.clip(srgb, 0.0, 1.0) * 255.0).astype(np.uint8)


def _depth_discontinuity_mask(depth_m):
    """Flag 1-pixel depth jump halos in measured depth so silhouettes do not tint backgrounds."""
    z = np.asarray(depth_m, float)
    valid = z > 0
    if not valid.any():
        return np.zeros(z.shape, bool)
    z_hi = np.where(valid, z, -np.inf)
    z_lo = np.where(valid, z, np.inf)
    pad_hi = np.pad(z_hi, 1, mode="constant", constant_values=-np.inf)
    pad_lo = np.pad(z_lo, 1, mode="constant", constant_values=np.inf)
    nb_hi = np.full(z.shape, -np.inf)
    nb_lo = np.full(z.shape, np.inf)
    for dy in range(3):
        for dx in range(3):
            sl = (slice(dy, dy + z.shape[0]), slice(dx, dx + z.shape[1]))
            nb_hi = np.maximum(nb_hi, pad_hi[sl])
            nb_lo = np.minimum(nb_lo, pad_lo[sl])
    jump = np.maximum(nb_hi - z, z - nb_lo)
    return valid & (jump > np.maximum(0.15, 0.08 * z))


def _adjacency(faces, compatible):
    """Connect faces incident on the same undirected edge, including nonmanifold edges."""
    edges = defaultdict(list)
    neighbors = [[] for _ in faces]
    for i, (a, b, c) in enumerate(faces):
        for u, v in ((a, b), (b, c), (c, a)):
            incident = edges[min(u, v), max(u, v)]
            for j in incident:
                if compatible(i, j):
                    neighbors[i].append(j)
                    neighbors[j].append(i)
            incident.append(i)
    return neighbors


def _components(neighbors, ids):
    remaining = set(ids)
    for seed in ids:
        if seed not in remaining:
            continue
        remaining.remove(seed)
        stack = [seed]
        group = []
        while stack:
            i = stack.pop()
            group.append(i)
            for j in neighbors[i]:
                if j in remaining:
                    remaining.remove(j)
                    stack.append(j)
        yield group


def _cross(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def _separated(p, q):
    # For clockwise polygons, all corners on or outside one edge imply disjoint interiors.
    edge = np.roll(p, -1, axis=-2) - p
    side = _cross(edge[..., None, :], q[..., None, :, :] - p[..., :, None, :])
    return (side >= 0).all(axis=-1).any(axis=-1)


def _overlap_splits(xy):
    """Sweep projected bounds, then test all six separating edges for interior overlap."""
    lower, upper = xy.min(axis=1), xy.max(axis=1)
    order = np.argsort(lower[:, 0], kind="stable")
    active = []
    split = set()
    winding = _cross(xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0])
    xy = np.where((winding > 0)[:, None, None], xy[:, ::-1], xy)
    for i in order:
        if winding[i] == 0:
            continue
        active = [j for j in active if upper[j, 0] > lower[i, 0]]
        candidates = [j for j in active if upper[j, 1] > lower[i, 1] and upper[i, 1] > lower[j, 1]]
        if candidates:
            a, b = xy[i], xy[candidates]
            if (~(_separated(a, b) | _separated(b, a))).any():
                split.add(i)
                continue
        active.append(i)
    return split


def _charts(part, isolated):
    tri = np.asarray(part.vertices, dtype=float)[part.faces]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-30)
    axis = np.argmax(abs(normal), axis=1)
    sign = np.where(normal[np.arange(len(axis)), axis] < 0, -1, 1)
    bins = (axis + 1) * sign
    neighbors = _adjacency(part.faces, lambda i, j: i not in isolated and j not in isolated
                           and bins[i] == bins[j] and normal[i] @ normal[j] >= 0.5)
    projected = np.empty((len(tri), 3, 2))
    for k in range(3):
        mask = axis == k
        projected[mask, :, 0] = tri[mask, :, (k + 1) % 3]
        projected[mask, :, 1] = tri[mask, :, (k + 2) % 3] * -sign[mask, None]
    for group in _components(neighbors, range(len(tri))):
        split = _overlap_splits(projected[group]) if len(group) > 1 else set()
        pieces = [[group[i]] for i in sorted(split)]
        if split:
            pieces.extend(_components(neighbors, [f for i, f in enumerate(group) if i not in split]))
        else:
            pieces.append(group)
        for faces in pieces:
            xy = projected[faces]
            yield faces, xy - xy.min(axis=(0, 1))


def _shelf_layout(extents, texture_size, gutter_px):
    order = np.lexsort((-extents[:, 0], -extents[:, 1]))

    def shelves(scale):
        sizes = np.maximum(1, np.ceil(extents * scale).astype(int)) + 2 * gutter_px
        origins = np.empty_like(sizes)
        x = y = height = 0
        for i in order:
            w, h = sizes[i]
            if x + w > texture_size:
                x, y, height = 0, y + height, 0
            if w > texture_size or y + h > texture_size:
                return None
            origins[i] = (x + gutter_px, y + gutter_px)
            x += w
            height = max(height, h)
        return origins

    if shelves(0) is None:
        raise ValueError("Texture size too small for chart gutters")
    lo, hi = 0., texture_size / max(extents.max(), 1e-30)
    for _ in range(32):
        mid = (lo + hi) / 2
        if shelves(mid) is None:
            hi = mid
        else:
            lo = mid
    return lo, shelves(lo)


def _pack_uv_xatlas(parts, *, texture_size=2048, gutter_px=4):
    """Parameterize and pack all parts using optional xatlas for high UV fill efficiency."""
    import xatlas

    atlas = xatlas.Atlas()
    non_empty = []
    for i, part in enumerate(parts):
        if len(part.faces) == 0:
            continue
        atlas.add_mesh(
            np.ascontiguousarray(part.vertices, dtype=np.float32),
            np.ascontiguousarray(part.faces, dtype=np.uint32),
        )
        non_empty.append(i)
    if not non_empty:
        raise ValueError("Cannot pack an atlas without faces")
    pack_opts = xatlas.PackOptions()
    pack_opts.padding = int(gutter_px)
    pack_opts.resolution = int(texture_size)
    pack_opts.max_chart_size = int(texture_size)
    pack_opts.bilinear = True
    pack_opts.blockAlign = True
    atlas.generate(pack_options=pack_opts)
    atlas_count = int(getattr(atlas, "atlas_count", 1))
    if atlas_count > 1:
        pack_opts.resolution = 0
        atlas.generate(pack_options=pack_opts)
        atlas_count = int(getattr(atlas, "atlas_count", 1))
        if atlas_count > 1:
            raise RuntimeError(f"xatlas produced {atlas_count} atlas pages; single-page packing required")
    w = max(int(atlas.width), 1)
    h = max(int(atlas.height), 1)
    side = float(max(w, h))

    raw_meshes = []
    global_max = 0.0
    for mesh_idx, part_idx in enumerate(non_empty):
        _, indices, verts_uv = atlas[mesh_idx]
        verts_uv = np.asarray(verts_uv, dtype=np.float64)
        if len(verts_uv):
            global_max = max(global_max, float(verts_uv.max()))
        raw_meshes.append((part_idx, np.asarray(indices, dtype=np.int64), verts_uv))
    pixel_coords = global_max > 1.01

    uvs = [np.empty((0, 2), dtype=np.float32) for _ in parts]
    total_uv_area = 0.0
    total_world_area = 0.0
    for part_idx, indices, verts_uv in raw_meshes:
        part = parts[part_idx]
        if len(verts_uv):
            if pixel_coords:
                verts_uv = verts_uv / side
            elif w != h:
                # Preserve isotropic aspect ratio when xatlas normalized u by width and v by height.
                verts_uv = np.column_stack((verts_uv[:, 0] * (w / side), verts_uv[:, 1] * (h / side)))
        verts_uv = np.clip(verts_uv, 0.0, 1.0)
        corners = verts_uv[indices.ravel()].reshape(-1, 3, 2)
        if len(corners) != len(part.faces):
            raise RuntimeError(f"xatlas returned {len(corners)} faces for {len(part.faces)} input faces")
        total_uv_area += float(np.abs(_cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])).sum() * 0.5)
        tri = part.vertices[part.faces]
        total_world_area += float(np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum() * 0.5)
        uvs[part_idx] = corners.reshape(-1, 2).astype(np.float32)

    px_per_m = float(texture_size * np.sqrt(total_uv_area / total_world_area)) if total_world_area > 0 else 0.0
    chart_count = int(getattr(atlas, "chart_count", len(non_empty)))
    return uvs, dict(
        chart_count=chart_count,
        px_per_meter=px_per_m,
        atlas_fill_ratio=float(total_uv_area),
        packer="xatlas",
    )


def pack_uv_atlas(parts, *, texture_size=2048, gutter_px=4, method="ortho"):
    """Return corner UV arrays in face order and measured packing statistics.

    method: 'ortho' (deterministic 6-axis orthographic shelf packer, default),
            'xatlas' (require optional xatlas parameterization for 70%+ fill efficiency),
            'auto' (use xatlas when installed, else fall back to 'ortho').
    """
    if texture_size <= 0 or gutter_px < 0:
        raise ValueError("Expected a positive atlas size and nonnegative gutter")
    if method not in ("ortho", "xatlas", "auto"):
        raise ValueError(f"Unknown UV packing method: {method!r}")
    if method in ("xatlas", "auto"):
        try:
            return _pack_uv_xatlas(parts, texture_size=texture_size, gutter_px=gutter_px)
        except ImportError:
            if method == "xatlas":
                raise RuntimeError("method='xatlas' requires the optional 'xatlas' package (pip install xatlas)")
        except RuntimeError:
            if method == "xatlas":
                raise
    uvs = [np.empty((len(p.faces), 3, 2), dtype=np.float32) for p in parts]
    isolated = [set() for _ in parts]
    while True:
        charts = [(i, faces, xy) for i, part in enumerate(parts) for faces, xy in _charts(part, isolated[i])]
        if not charts:
            raise ValueError("Cannot pack an atlas without faces")
        extents = np.array([xy.max(axis=(0, 1)) for _, _, xy in charts])
        scale, origins = _shelf_layout(extents, texture_size, gutter_px)
        area = 0.
        repack = False
        for (part, faces, xy), origin in zip(charts, origins):
            # Row zero of the embedded PNG is v=0 in glTF.
            uv = ((origin + xy * scale) / texture_size).astype(np.float32)
            uvs[part][faces] = uv
            corners = uv.astype(float)
            area += abs(_cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])).sum() / 2
            # Rounding a nearly collinear edge into a float accessor can introduce
            # a new intersection. Each retry permanently isolates the affected faces.
            if len(faces) > 1:
                split = _overlap_splits(corners)
                isolated[part].update(faces[i] for i in split)
                repack |= bool(split)
        if not repack:
            return [uv.reshape(-1, 2) for uv in uvs], dict(
                chart_count=len(charts), px_per_meter=float(scale), atlas_fill_ratio=float(area))


def _rasterize(parts, uv_per_part, size, height=None):
    height = size if height is None else height
    extent = np.array([size, height])
    pos = np.empty((height, size, 3), np.float32)
    normal = np.empty_like(pos)
    face_id = np.full((height, size), -1, np.int32)
    part_id = np.full_like(face_id, -1)
    for i, (part, uv) in enumerate(zip(parts, uv_per_part, strict=True)):
        triangles = part.vertices[part.faces]
        coords = np.asarray(uv, dtype=float).reshape(len(triangles), 3, 2) * extent
        lower = np.maximum(0, np.ceil(coords.min(axis=1) - 0.5).astype(int))
        upper = np.minimum(extent - 1, np.floor(coords.max(axis=1) - 0.5).astype(int))
        for f, (a, b, c) in enumerate(coords):
            x0, y0 = lower[f]
            x1, y1 = upper[f]
            ab, ac = b - a, c - a
            det = _cross(ab, ac)
            if det == 0 or x0 > x1 or y0 > y1:
                continue
            y, x = np.ogrid[y0:y1+1, x0:x1+1]
            dx, dy = x + 0.5 - a[0], y + 0.5 - a[1]
            u = (dx * ac[1] - dy * ac[0]) / det
            v = (ab[0] * dy - ab[1] * dx) / det
            iy, ix = np.nonzero((u >= 0) & (v >= 0) & (u + v <= 1))
            p, q, r = triangles[f]
            pixels = (iy + y0, ix + x0)
            pos[pixels] = p + u[iy, ix, None] * (q - p) + v[iy, ix, None] * (r - p)
            normal[pixels] = part.normals[f]
            face_id[pixels] = f
            part_id[pixels] = i
    return pos, normal, face_id, part_id


def compute_corner_tangents(positions, normals, uvs):
    """Compute orthonormal glTF tangent frames in the supplied triangle corner order."""
    p = np.asarray(positions, dtype=float).reshape(-1, 3, 3)
    uv = np.asarray(uvs, dtype=float).reshape(-1, 3, 2)
    n = np.asarray(normals, dtype=float).reshape(p.shape)
    n = n / np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-30)
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    uv1, uv2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    det = _cross(uv1, uv2)
    inv = np.divide(1., det, out=np.zeros_like(det), where=abs(det) > 1e-12)[:, None]
    t = ((e1 * uv2[:, 1:2] - e2 * uv1[:, 1:2]) * inv)[:, None, :]
    # glTF UV (0, 0) is top-left (+v points down in PNG rows), while glTF 2.0 / Godot 4
    # normalTexture uses OpenGL Y+ (green-up, pointing along -∂P/∂v). Align bitangent B = (N x T) * w
    # with -∂P/∂v to match MikkTSpace / Godot SurfaceTool.generate_tangents().
    b_up = -((e2 * uv1[:, 0:1] - e1 * uv2[:, 0:1]) * inv)[:, None, :]
    t = t - n * np.sum(n * t, axis=2, keepdims=True)
    length = np.linalg.norm(t, axis=2)
    usable = length > 1e-8
    t[usable] /= length[usable, None]
    # Project the least-aligned coordinate axis onto the tangent plane.
    fallback_n = n[~usable]
    axis = np.eye(3)[np.argmin(abs(fallback_n), axis=1)]
    fallback = axis - fallback_n * np.sum(axis * fallback_n, axis=1, keepdims=True)
    t[~usable] = fallback / np.linalg.norm(fallback, axis=1, keepdims=True)
    result = np.empty((*p.shape[:2], 4), dtype="<f4")
    result[..., :3] = t
    result[..., 3] = np.where(usable & (np.sum(np.cross(n, t) * b_up, axis=2) < 0), -1, 1)
    return result.reshape(-1, 4)


def _surface_density(parts, voxel_m):
    triangles = np.concatenate([p.vertices[p.faces] for p in parts if len(p.faces)])
    origin = triangles.min(axis=(0, 1)) - 0.55
    span = triangles.max(axis=(0, 1)) + 0.55 - origin
    vox = max(float(voxel_m), float(span.max()) / 192)
    occ = np.zeros(np.ceil(span / vox).astype(int) + 1, dtype=bool)
    tri = (triangles - origin) / vox

    def occupy(points):
        occ[tuple(np.rint(points.reshape(-1, 3)).astype(np.intp).T)] = True

    occupy(tri)
    occupy(tri.mean(axis=1))
    # Half-voxel spacing covers the interiors of long triangles as well as their edges.
    edges = tri - np.roll(tri, 1, axis=1)
    steps = np.maximum(1, np.ceil(2 * np.linalg.norm(edges, axis=2).max(axis=1)).astype(int))
    for count in np.unique(steps):
        i, j = np.tril_indices(count + 1)
        u, v = (i - j)[:, None] / count, j[:, None] / count
        ids = np.flatnonzero(steps == count)
        batch = max(1, 65536 // len(u))
        for start in range(0, len(ids), batch):
            a, b, c = tri[ids[start:start + batch]].transpose(1, 0, 2)[:, :, None, :]
            occupy(a + u * (b - a) + v * (c - a))
    density = gaussian_filter(occ.astype(np.float32), sigma=0.65, mode="constant")
    return density.clip(0, 1), origin, vox


def _ambient_occlusion(pos, normals, density, origin, vox):
    # Uniform azimuth within each ring, weighted by the incident cosine.
    rays = [(0., 0., 1.)]
    for count, elevation, phase in ((5, 35, 0.), (6, 60, np.pi / 6)):
        angle = np.arange(count) * (2 * np.pi / count) + phase
        el = np.deg2rad(elevation)
        rays.extend(zip(np.cos(angle) * np.cos(el), np.sin(angle) * np.cos(el), np.full(count, np.sin(el))))
    total_weight = sum(z for _, _, z in rays)
    ao = np.empty(len(pos), dtype=np.float32)
    # A zero border makes clipped lookups outside the volume return empty space.
    field = np.pad(density, 1)
    limits = np.array(field.shape) - 1
    for start in range(0, len(pos), 65536):
        chunk = slice(start, start + 65536)
        n = normals[chunk] / np.maximum(np.linalg.norm(normals[chunk], axis=1, keepdims=True), 1e-20)
        axis = np.zeros_like(n)
        axis[np.arange(len(n)), np.argmin(abs(n), axis=1)] = 1
        u = np.cross(axis, n)
        u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-20)
        v = np.cross(n, u)
        base = ((pos[chunk] - origin) / vox + 1).astype(np.float32) + 1.4 * n
        base, u, v, n = (np.ascontiguousarray(a.T) for a in (base, u, v, n))
        occlusion = np.zeros(base.shape[1], np.float32)
        for x, y, z in rays:
            ray = np.float32(x) * u + np.float32(y) * v + np.float32(z) * n
            depth = np.zeros_like(occlusion)
            # Integrate the smoothed surface density over the radial intervals,
            # with distance falloff. Saturate each ray at one opaque surface.
            for radius, weight in ((2.2, 2.2), (4., 2.0), (7., 1.8), (11.5, 1.6)):
                ix, iy, iz = np.rint(base + radius * ray).astype(np.int32)
                depth += weight * field[ix.clip(0, limits[0]), iy.clip(0, limits[1]), iz.clip(0, limits[2])]
            occlusion += np.float32(z) * np.minimum(depth, 1.)
        ao[chunk] = np.clip(1. - (0.65 / total_weight) * occlusion, 0.35, 1.)
    return ao


def bake_pbr_maps(parts, uv_per_part, atlas_rgb, *, texture_size=2048, voxel_m=0.04,
                  normal_strength=1.0, raster=None):
    """Bake geometric AO, dielectric roughness and chart-masked tangent-space detail."""
    start = perf_counter()
    pos, normals, face, part_id = _rasterize(parts, uv_per_part, texture_size) if raster is None else raster
    valid = face >= 0
    if not valid.any():
        raise ValueError("Atlas contains no covered texel centers")
    if atlas_rgb.shape != (*valid.shape, 3):
        raise ValueError("Expected an RGB atlas matching the raster dimensions")
    density, origin, vox = _surface_density(parts, voxel_m)
    ao = _ambient_occlusion(pos[valid], normals[valid], density, origin, vox)

    lum = atlas_rgb @ (np.array([0.2126, 0.7152, 0.0722], np.float32) / 255)
    mean = cv2.GaussianBlur(lum, (0, 0), 2.)
    detail = cv2.GaussianBlur(abs(lum - mean), (0, 0), 3.5)
    contrast = np.sqrt(np.maximum(cv2.GaussianBlur(lum * lum, (0, 0), 2.) - mean * mean, 0.))
    roughness = 0.56 + 0.39 * (1. - np.exp(-10. * detail - 3. * contrast))
    orm = np.zeros(atlas_rgb.shape, np.uint8)
    orm[valid, 0] = np.rint(255 * ao).astype(np.uint8)
    orm[..., 1] = np.rint(255 * roughness).astype(np.uint8)

    # Invalid neighbors (including the image exterior) and adjacent parts flatten relief.
    ids = np.where(valid, part_id, -1).astype(np.float32)
    kernel = np.ones((3, 3), np.uint8)
    interior = valid & (cv2.erode(ids, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=-1)
                        == cv2.dilate(ids, kernel))
    normal = np.ones((*lum.shape, 3), np.float32)
    # glTF 2.0 / OpenGL Y+ normal map convention: +X = +u (right), +Y = -v (up in PNG rows).
    # For a bright bump: dh/dx > 0 on left slope -> nx < 0; dh/dy > 0 on top slope -> ny > 0 (green-up).
    for channel, (dx, dy, sign) in enumerate(((1, 0, -1.0), (0, 1, 1.0))):
        grad = cv2.Scharr(lum, cv2.CV_32F, dx, dy) / 32.
        normal[..., channel] = np.where(interior, sign * 2.5 * normal_strength * grad, 0.)
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    normal_rgb = np.rint((normal * 0.5 + 0.5) * 255).clip(0, 255).astype(np.uint8)

    nearest = tuple(distance_transform_edt(~valid, return_distances=False, return_indices=True))
    orm, normal_rgb = orm[nearest], normal_rgb[nearest]
    rough = roughness[valid]
    return orm, normal_rgb, dict(ao_range=[float(ao.min()), float(ao.max())],
                                 roughness_range=[float(rough.min()), float(rough.max())],
                                 voxel_m=vox, pbr_bake_s=perf_counter() - start)


def _sample_view(view, depth, eye, pos, normal, two_sided, rgb_sum, weight_sum, *, relaxed,
                 depth_edge=None, linear_blend=False, exposure_gain=1.0, rgb_img=None):
    pose = view.world_to_cam
    cam = pos @ pose[:3, :3].T + pose[:3, 3]
    z = cam[:, 2]
    xy = cam[:, :2] / np.maximum(z[:, None], 0.05) * view.k.diagonal()[:2] + view.k[:2, 2]
    direction = eye - pos
    cosine = np.sum(direction * normal, axis=1) / np.maximum(np.linalg.norm(direction, axis=1), 1e-20)
    cosine = np.where(two_sided, abs(cosine), cosine)
    bounds = np.array(view.size) - 1
    min_cosine, tolerance = (0.04, 0.18) if relaxed else (0.15, 0.08)
    ids = np.flatnonzero((z > 0.05) & (cosine > min_cosine) & ((xy >= 0) & (xy <= bounds)).all(axis=1))

    def visible(pixel, distance):
        x, y = pixel.T
        measured = view.depth_m[y, x]
        ok = (distance <= depth[y, x] + 0.03) & ((measured <= 0) | (abs(distance - measured) <= tolerance))
        if depth_edge is not None:
            ok &= ~depth_edge[y, x]
        return ok

    ids = ids[visible(np.rint(xy[ids]).astype(int), z[ids])]
    if not len(ids):
        return
    base = np.floor(xy[ids]).astype(int)
    frac = xy[ids] - base
    weights = cosine[ids]**2 / (z[ids]**2 + 0.05) if relaxed else cosine[ids]**6 / (z[ids]**3 + 0.01)
    # Test each bilinear tap as well as the central depth sample so a foreground
    # silhouette cannot tint a visible background texel at a subpixel boundary.
    if rgb_img is None:
        inv_gain = 1.0 / max(float(exposure_gain), 1e-3)
        rgb_img = (srgb_to_linear(view.rgb).astype(np.float32) * inv_gain
                   if linear_blend else view.rgb.astype(np.float32) * inv_gain)
    for offset in ((0, 0), (1, 0), (0, 1), (1, 1)):
        pixel = np.minimum(base + offset, bounds)
        x, y = pixel.T
        blend = np.where(offset, frac, 1 - frac).prod(axis=1)
        w = weights * blend * visible(pixel, z[ids])
        weight_sum[ids] += w
        rgb_sum[ids] += w[:, None] * rgb_img[y, x]


def _solve_view_exposures(views_data, pos, normal, two_sided, *, max_samples=4096, reg=0.05):
    """Solve regularized global log-exposure gains across views from co-visible texels."""
    n_views = len(views_data)
    if n_views <= 1 or len(pos) == 0:
        return np.ones(n_views, dtype=np.float64)
    step = max(1, len(pos) // max_samples)
    s_pos, s_norm, s_two = pos[::step], normal[::step], two_sided[::step]
    m = len(s_pos)
    log_lum = np.full((n_views, m), np.nan, dtype=np.float64)
    for v_idx, (view, depth, eye, depth_edge) in enumerate(views_data):
        pose = view.world_to_cam
        cam = s_pos @ pose[:3, :3].T + pose[:3, 3]
        z = cam[:, 2]
        xy = cam[:, :2] / np.maximum(z[:, None], 0.05) * view.k.diagonal()[:2] + view.k[:2, 2]
        direction = eye - s_pos
        cosine = np.sum(direction * s_norm, axis=1) / np.maximum(np.linalg.norm(direction, axis=1), 1e-20)
        cosine = np.where(s_two, abs(cosine), cosine)
        bounds = np.array(view.size) - 1
        ids = np.flatnonzero((z > 0.05) & (cosine > 0.25) & ((xy >= 0) & (xy <= bounds)).all(axis=1))
        if not len(ids):
            continue
        pix = np.rint(xy[ids]).astype(int)
        x, y = pix.T
        measured = view.depth_m[y, x]
        ok = (z[ids] <= depth[y, x] + 0.03) & ((measured <= 0) | (abs(z[ids] - measured) <= 0.08))
        if depth_edge is not None:
            ok &= ~depth_edge[y, x]
        ids = ids[ok]
        if not len(ids):
            continue
        px, py = x[ok], y[ok]
        lin = srgb_to_linear(view.rgb[py, px])
        # Rec. 709 luminance; ignore clipped highlights (>0.92) and crushed darks (<0.03).
        lum = 0.2126 * lin[:, 0] + 0.7152 * lin[:, 1] + 0.0722 * lin[:, 2]
        mid = (lum >= 0.03) & (lum <= 0.92)
        if mid.any():
            log_lum[v_idx, ids[mid]] = np.log(lum[mid])

    # Assemble normal equations: minimize sum_p sum_{v in V_p} (e_v - mean_u(e_u) - (y_{p,v} - mean_u(y_{p,u})))^2 + reg * ||e||^2
    A = np.eye(n_views, dtype=np.float64) * reg
    b = np.zeros(n_views, dtype=np.float64)
    obs_counts = np.isfinite(log_lum).sum(axis=0)
    shared = np.flatnonzero(obs_counts >= 2)
    if not len(shared):
        return np.ones(n_views, dtype=np.float64)
    for p in shared:
        vs = np.flatnonzero(np.isfinite(log_lum[:, p]))
        k = len(vs)
        ys = log_lum[vs, p]
        y_centered = ys - ys.mean()
        # Centering projector P = I_k - (1/k) 1 1^T satisfies P^T P = P.
        A[np.ix_(vs, vs)] += np.eye(k) - 1.0 / k
        b[vs] += y_centered
    e = np.linalg.solve(A, b)
    e -= float(e.mean())
    return np.clip(np.exp(e), 0.65, 1.55)


def _inpaint_unbaked_atlas(atlas, valid_mask, baked_mask, *, iterations=40):
    """Smoothly diffuse baked texels across unbaked interior regions inside each valid UV chart."""
    missing = valid_mask & ~baked_mask
    if not missing.any() or not baked_mask.any():
        return atlas
    # Keep diffusion strictly inside each connected UV chart so dark shadows or legs on
    # neighboring charts never bleed across gutters; unphotographed charts use the part median.
    chart_ids, _ = cc_label(valid_mask)
    baked_charts = np.unique(chart_ids[baked_mask])
    in_baked_chart = np.isin(chart_ids, baked_charts)
    work = atlas.astype(np.float32, copy=True)
    global_med = np.median(atlas[baked_mask], axis=0).astype(np.float32)
    unseen_chart_missing = missing & ~in_baked_chart
    if unseen_chart_missing.any():
        work[unseen_chart_missing] = global_med
    diff_missing = missing & in_baked_chart
    if diff_missing.any():
        work[diff_missing] = global_med
        m_y, m_x = np.nonzero(diff_missing)
        h, w = atlas.shape[:2]
        y0, y1 = np.maximum(m_y - 1, 0), np.minimum(m_y + 1, h - 1)
        x0, x1 = np.maximum(m_x - 1, 0), np.minimum(m_x + 1, w - 1)
        c_self = chart_ids[m_y, m_x]
        v_up = (chart_ids[y0, m_x] == c_self).astype(np.float32)[:, None]
        v_dn = (chart_ids[y1, m_x] == c_self).astype(np.float32)[:, None]
        v_lt = (chart_ids[m_y, x0] == c_self).astype(np.float32)[:, None]
        v_rt = (chart_ids[m_y, x1] == c_self).astype(np.float32)[:, None]
        denom = np.maximum(v_up + v_dn + v_lt + v_rt, 1.0)
        for _ in range(iterations):
            avg = (v_up * work[y0, m_x] + v_dn * work[y1, m_x]
                   + v_lt * work[m_y, x0] + v_rt * work[m_y, x1]) / denom
            work[m_y, m_x] = avg
    out = atlas.copy()
    out[missing] = np.rint(np.clip(work[missing], 0.0, 255.0)).astype(np.uint8)
    return out


def _uv_stats(parts, uv_per_part, size):
    """Recover chart connectivity and projected density for independently supplied UVs."""
    count = 0
    uv_area = world_area = 0.
    for part, uv in zip(parts, uv_per_part, strict=True):
        xy = uv.reshape(-1, 3, 2).astype(float)
        corners = np.column_stack((part.faces.ravel(), uv))
        _, indices = np.unique(corners, axis=0, return_inverse=True)
        neighbors = _adjacency(indices.reshape(-1, 3), lambda i, j: True)
        count += sum(1 for _ in _components(neighbors, range(len(xy))))
        uv_area += abs(_cross(xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0])).sum()
        tri = part.vertices[part.faces]
        world_area += abs(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])).max(axis=1).sum()
    return dict(chart_count=count, px_per_meter=float(size * np.sqrt(uv_area / world_area)) if world_area else 0.)


def bake_atlas(parts, uv_per_part, source, fit_stamps, *, texture_size=2048, max_views=96, gutter_px=4,
               packing=None, linear_blend=False, exposure_compensation=False, depth_edge_guard=True,
               inpaint_unbaked=False, occluders=(), raster=None):
    """Bake fit observations at texel centers.

    The UVs already include the packing gutter. Dilation fills all unoccupied pixels
    regardless of gutter width. Pass the packer's metadata to reuse its measurements.
    Optional `occluders` are additional MeshPart-like objects included in visibility
    depth buffers without occupying UV atlas space.
    """
    start = perf_counter()
    stats = dict(packing) if packing is not None else _uv_stats(parts, uv_per_part, texture_size)
    pos, normal, face, part_id = _rasterize(parts, uv_per_part, texture_size) if raster is None else raster
    valid = face >= 0
    if not valid.any():
        raise ValueError("Atlas contains no covered texel centers")
    pos, normal = pos[valid], normal[valid]
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-20)
    part_id, face = part_id[valid], face[valid]
    two_sided = np.array([p.visual_only for p in parts])[part_id]
    color = np.empty((len(pos), 3), np.uint8)
    for i, part in enumerate(parts):
        mask = part_id == i
        color[mask] = part.colors[face[mask]]
    all_geom = [*parts, *occluders]
    vertices = np.concatenate([p.vertices for p in all_geom])
    offsets = np.cumsum([0] + [len(p.vertices) for p in all_geom[:-1]])
    faces = np.concatenate([p.faces + offset for p, offset in zip(all_geom, offsets)])
    stamps = sorted(fit_stamps)
    selected = np.linspace(0, len(stamps) - 1, min(max_views, len(stamps)), dtype=int)
    observation = getattr(source, "texture_observation", source.observation)

    views_data = []
    for index in selected:
        view = observation(stamps[index])
        rotation = view.world_to_cam[:3, :3]
        eye = -rotation.T @ view.world_to_cam[:3, 3]
        depth, _ = depth_buffer(vertices, faces, rotation, eye, view.k, view.size, 0.05)
        edge = _depth_discontinuity_mask(view.depth_m) if depth_edge_guard else None
        views_data.append((view, depth, eye, edge))

    use_linear = bool(linear_blend or exposure_compensation)
    gains = (_solve_view_exposures(views_data, pos, normal, two_sided)
             if exposure_compensation else np.ones(len(views_data), dtype=np.float64))

    def sample_views(points, normals, sides, *, relaxed):
        rgb_sum = np.zeros_like(points)
        weight_sum = np.zeros(len(points), np.float32)
        for v_idx, (view, depth, eye, edge) in enumerate(views_data):
            inv_gain = 1.0 / max(float(gains[v_idx]), 1e-3)
            rgb_img = (srgb_to_linear(view.rgb).astype(np.float32) * inv_gain
                       if use_linear else view.rgb.astype(np.float32) * inv_gain)
            for start_id in range(0, len(points), 131072):
                s = slice(start_id, start_id + 131072)
                _sample_view(view, depth, eye, points[s], normals[s], sides[s], rgb_sum[s], weight_sum[s],
                             relaxed=relaxed, depth_edge=edge, linear_blend=use_linear,
                             exposure_gain=gains[v_idx], rgb_img=rgb_img)
        baked = weight_sum > 0
        avg = rgb_sum[baked] / weight_sum[baked, None]
        if use_linear:
            return baked, _linear_to_srgb_u8(avg)
        return baked, np.rint(avg).clip(0, 255).astype(np.uint8)

    primary, samples = sample_views(pos, normal, two_sided, relaxed=False)
    color[primary] = samples
    missing = np.flatnonzero(~primary)
    relaxed_count = 0
    baked_flat = primary.copy()
    if len(missing):
        recovered, samples = sample_views(pos[missing], normal[missing], two_sided[missing], relaxed=True)
        color[missing[recovered]] = samples
        baked_flat[missing[recovered]] = True
        relaxed_count = int(recovered.sum())
    atlas = np.empty((texture_size, texture_size, 3), np.uint8)
    atlas[valid] = color
    if inpaint_unbaked and not baked_flat.all():
        baked_grid = np.zeros((texture_size, texture_size), bool)
        baked_grid[valid] = baked_flat
        atlas = _inpaint_unbaked_atlas(atlas, valid, baked_grid)
    nearest = distance_transform_edt(~valid, return_distances=False, return_indices=True)
    atlas = atlas[tuple(nearest)]
    stats.update(texture_size=texture_size, valid_texels=len(pos), baked_texels=int(primary.sum()) + relaxed_count,
                 relaxed_baked_texels=relaxed_count, fallback_texels=len(missing) - relaxed_count,
                 views_used=len(selected), bake_s=perf_counter() - start)
    if exposure_compensation:
        stats["exposure_gain_range"] = [round(float(gains.min()), 4), round(float(gains.max()), 4)]
    return atlas, stats


def _contact_geometry(doc, binary, wanted):
    from .scene_transfer import _transform

    parts, targets = [], []

    def visit(index, parent):
        node = doc["nodes"][index]
        extras = node.get("extras")
        extras = extras if isinstance(extras, dict) else {}
        if extras.get("visual_only") is True:
            return
        world = parent @ _transform(node)
        if "mesh" in node:
            reflected = np.linalg.det(world[:3, :3]) < 0
            selected = wanted is None or node.get("name") in wanted or extras.get("part_id") in wanted
            for ordinal, prim in enumerate(doc["meshes"][node["mesh"]]["primitives"]):
                attrs = prim["attributes"]
                if prim.get("mode", 4) != 4 or "POSITION" not in attrs:
                    continue
                local = array(doc, binary, attrs["POSITION"])
                vertices = local @ world[:3, :3].T + world[:3, 3]
                indices = array(doc, binary, prim["indices"]) if "indices" in prim else np.arange(len(local))
                faces = indices.reshape(-1, 3)
                if not len(faces):
                    continue
                if reflected:
                    faces = faces[:, ::-1]
                a, b, c = vertices[faces].transpose(1, 0, 2)
                normals = np.cross(b - a, c - a)
                normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-20)
                part = SimpleNamespace(vertices=vertices, faces=faces, normals=normals)
                parts.append(part)
                if selected and "TEXCOORD_0" in attrs:
                    name = node.get("name") or extras.get("part_id") or f"node_{index}"
                    targets.append((index, ordinal, name, part, attrs["TEXCOORD_0"]))
        for child in node.get("children", []):
            visit(child, world)

    for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
        visit(root, np.eye(4))
    return parts, targets


def _ao_canvas(doc, binary, material, max_size):
    occlusion = material.get("occlusionTexture")
    info = occlusion or material.get("pbrMetallicRoughness", {}).get("baseColorTexture")
    if info is None:
        side = min(512, max_size)
        return side, side, None
    image = doc["images"][doc["textures"][info["index"]]["source"]]
    if "bufferView" in image:
        view = doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        payload = binary[start:start + view["byteLength"]]
    else:
        header, data = image["uri"].split(",", 1)
        payload = unquote_to_bytes(data)
        if header.endswith(";base64"):
            payload = base64.b64decode(payload)
    with Image.open(BytesIO(payload)) as source:
        w, h = source.size
        if occlusion is not None:
            return w, h, np.array(source.convert("RGB"))
    scale = min(1., max_size / max(w, h))
    return max(1, round(w * scale)), max(1, round(h * scale)), None


def _linear_clamp_sampler(doc):
    sampler = dict(magFilter=9729, minFilter=9987, wrapS=33071, wrapT=33071)
    samplers = doc.setdefault("samplers", [])
    sampler_idx = next((i for i, s in enumerate(samplers) if sampler.items() <= s.items()), len(samplers))
    if sampler_idx == len(samplers):
        samplers.append(sampler)
    return sampler_idx


def _embed_rgb(doc, binary, rgb, name, sampler_idx):
    png = BytesIO()
    Image.fromarray(rgb).save(png, format="PNG")
    images = doc.setdefault("images", [])
    images.append(dict(bufferView=append_bytes(doc, binary, png.getvalue()), mimeType="image/png", name=name))
    textures = doc.setdefault("textures", [])
    textures.append(dict(source=len(images) - 1, sampler=sampler_idx))
    return len(textures) - 1


def rebake_glb_contact_ao(
    input_glb, output_glb, *, target_parts=("RoomShell",), voxel_m=0.04, ao_strength=0.85, max_ao_size=1024,
):
    """Bake contact occlusion in active-scene world space using each receiver's existing UV atlas."""
    start = perf_counter()
    max_ao_size = int(max_ao_size)
    if not np.isfinite(voxel_m) or voxel_m <= 0 or not 0 <= ao_strength <= 1 or max_ao_size < 1:
        raise ValueError("Require positive finite voxel_m, ao_strength in [0, 1], and a positive max_ao_size")
    doc, binary = load_glb(Path(input_glb))
    out_binary = bytearray(binary)
    parts, targets = _contact_geometry(doc, binary, None if target_parts is None else set(target_parts))
    vox = voxel_m
    if parts:
        density, origin, vox = _surface_density(parts, voxel_m)

    # Count uses across the document, including instances outside the active scene.
    mesh_uses = Counter(n["mesh"] for n in doc.get("nodes", []) if "mesh" in n)
    material_uses = Counter(p["material"] for m in doc.get("meshes", []) for p in m["primitives"] if "material" in p)
    reports = {}
    for index, ordinal, name, part, uv_accessor in targets:
        node = doc["nodes"][index]
        mesh = doc["meshes"][node["mesh"]]
        prim = mesh["primitives"][ordinal]
        mat_idx = prim.get("material")
        material = doc["materials"][mat_idx] if mat_idx is not None else {}
        w, h, orm = _ao_canvas(doc, binary, material, max_ao_size)
        uv = array(doc, binary, uv_accessor)[part.faces]
        pos, normal, face, _ = _rasterize([part], [uv], w, h)
        valid = face >= 0
        if not valid.any():
            continue
        ao = _ambient_occlusion(pos[valid], normal[valid], density, origin, vox)
        red = np.empty((h, w), dtype=np.uint8)
        red[valid] = np.rint(255 * ao).astype(np.uint8)
        if not valid.all():
            nearest = distance_transform_edt(~valid, return_distances=False, return_indices=True)
            red = red[tuple(nearest)]
        if orm is None:
            rgb = np.repeat(red[..., None], 3, axis=2)
        else:
            orm[..., 0] = red
            rgb = orm
        tex_idx = _embed_rgb(doc, out_binary, rgb, f"{name}_contact_ao", _linear_clamp_sampler(doc))

        if mesh_uses[node["mesh"]] > 1:
            mesh = deepcopy(mesh)
            mesh_uses[node["mesh"]] -= 1
            node["mesh"] = len(doc["meshes"])
            mesh_uses[node["mesh"]] = 1
            doc["meshes"].append(mesh)
            material_uses.update(p["material"] for p in mesh["primitives"] if "material" in p)
            prim = mesh["primitives"][ordinal]
        if mat_idx is None or material_uses[mat_idx] > 1:
            material = deepcopy(material)
            materials = doc.setdefault("materials", [])
            prim["material"] = len(materials)
            materials.append(material)
            if mat_idx is not None:
                material_uses[mat_idx] -= 1
            material_uses[prim["material"]] = 1
        if orm is None:
            material["occlusionTexture"] = dict(index=tex_idx, strength=float(ao_strength))
        else:
            occlusion = material["occlusionTexture"]
            mr = material.get("pbrMetallicRoughness", {}).get("metallicRoughnessTexture")
            if mr and mr["index"] == occlusion["index"]:
                mr["index"] = tex_idx
            occlusion["index"] = tex_idx
        stats = dict(size=[w, h], ao_range=[float(ao.min()), float(ao.max())], mean_ao=float(ao.mean()),
                     valid_texels=int(valid.sum()), mode="orm_update" if orm is not None else "occlusion_added")
        reports.setdefault(name, []).append(stats)

    # A multi-surface part can use several resolutions and packing modes. Keep every surface's measurements.
    by_name = {name: stats[0] if len(stats) == 1 else dict(stats[0], primitives=stats)
               for name, stats in reports.items()}
    out_path = Path(output_glb)
    save_glb(out_path, doc, out_binary)
    return dict(output_glb=str(out_path), updated_parts=sorted(reports), voxel_m=float(vox),
                elapsed_s=perf_counter() - start, parts=by_name)


def rebake_glb_parts(
    input_glb,
    output_glb,
    source,
    part_names,
    *,
    fit_stamps=None,
    texture_size=512,
    max_views=48,
    exposure_align=True,
    inpaint_unbaked=True,
    crease_deg=50.0,
    uv_packer="auto",
):
    """Project calibrated HD capture photography onto upgraded low-poly parts inside a GLB.

    Preserves every non-target node (including RoomShell's existing UV atlas and materials)
    as well as each target node's local glTF transform/pivot so edit transfer stays exact.
    """
    from .scene_export import MeshPart, smooth_corner_normals
    from .scene_transfer import _transform, mesh_nodes

    start = perf_counter()
    doc, binary = load_glb(Path(input_glb))
    out_binary = bytearray(binary)
    transform = np.asarray(source.capture_to_gltf, float)
    nodes = mesh_nodes(doc, binary, transform)
    wanted = set(part_names)
    stamps = list(source.registered_stamps()) if fit_stamps is None else list(fit_stamps)

    def _node_to_part(node):
        verts = node.triangles.reshape(-1, 3)
        uniq_v, inv = np.unique(np.round(verts, 6), axis=0, return_inverse=True)
        # Re-use exact float64 coordinates for unique vertex slots.
        exact_v = np.empty_like(uniq_v)
        exact_v[inv] = verts
        f = inv.reshape(-1, 3).astype(np.int32)
        tri = exact_v[f]
        n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
        colors = np.full((len(f), 3), 160, dtype=np.uint8)
        return MeshPart(node.name, exact_v, f, n, colors)

    all_parts = {n.index: _node_to_part(n) for n in nodes}
    # Compute full parent world transform for every glTF node so target vertices map cleanly back to local space.
    node_world = {}

    def _collect_worlds(idx, parent):
        w = parent @ _transform(doc["nodes"][idx])
        node_world[idx] = w
        for ch in doc["nodes"][idx].get("children", []):
            _collect_worlds(ch, w)

    for root in doc["scenes"][doc.get("scene", 0)].get("nodes", []):
        _collect_worlds(root, np.eye(4))

    sampler_idx = _linear_clamp_sampler(doc)
    part_reports = {}
    for node in nodes:
        if node.name not in wanted and node.part_id not in wanted:
            continue
        # Allow two-sided normal cosine during visibility-gated baking so external/AI-generated GLBs
        # with inconsistent or inward winding still bake all depth-visible front surfaces cleanly.
        target_part = MeshPart(
            all_parts[node.index].name, all_parts[node.index].vertices, all_parts[node.index].faces,
            all_parts[node.index].normals, all_parts[node.index].colors, visual_only=True,
        )
        occluders = [p for idx, p in all_parts.items() if idx != node.index]
        uvs, packing = pack_uv_atlas([target_part], texture_size=texture_size, method=uv_packer)
        atlas, bake_stats = bake_atlas(
            [target_part], uvs, source, stamps,
            texture_size=texture_size, max_views=max_views, packing=packing,
            linear_blend=exposure_align, exposure_compensation=exposure_align,
            depth_edge_guard=True, inpaint_unbaked=inpaint_unbaked,
            occluders=occluders,
        )
        tex_idx = _embed_rgb(doc, out_binary, atlas, f"{node.name}_rebaked", sampler_idx)
        mat_idx = len(doc.setdefault("materials", []))
        doc["materials"].append(dict(
            name=f"{node.name}_RebakedPBR",
            pbrMetallicRoughness=dict(baseColorTexture=dict(index=tex_idx), metallicFactor=0.0, roughnessFactor=0.82),
            doubleSided=True,
        ))

        # Map world capture-space corners back into the node's exact local glTF frame (preserving pivot!).
        # mesh_nodes preserves each primitive's original local triangle winding when mapping local -> capture,
        # so mapping capture -> local must keep the exact same winding and flip the transformed normal sign
        # when det(lin) < 0 so mirrored nodes retain outward local normals.
        world_to_local_gltf = np.linalg.inv(node_world[node.index]) @ transform
        lin = world_to_local_gltf[:3, :3]
        det_sign = -1.0 if float(np.linalg.det(lin)) < 0 else 1.0
        corners_cap = target_part.vertices[target_part.faces]  # (F, 3, 3)
        corner_normals_cap = smooth_corner_normals(
            target_part.vertices, target_part.faces, target_part.normals, crease_deg=crease_deg
        ).reshape(len(target_part.faces), 3, 3)
        corner_uv = uvs[0].reshape(len(target_part.faces), 3, 2)
        pos_local = (corners_cap.reshape(-1, 3) @ lin.T + world_to_local_gltf[:3, 3]).astype("<f4")
        norm_tf = np.linalg.inv(lin).T
        norm_local = (corner_normals_cap.reshape(-1, 3) @ norm_tf.T) * det_sign
        norm_local /= np.maximum(np.linalg.norm(norm_local, axis=1, keepdims=True), 1e-20)
        norm_local = norm_local.astype("<f4")
        uv_local = corner_uv.reshape(-1, 2).astype("<f4")

        p_acc = append_array(doc, out_binary, pos_local, "VEC3", 5126, 34962)
        doc["accessors"][p_acc].update(min=pos_local.min(axis=0).tolist(), max=pos_local.max(axis=0).tolist())
        n_acc = append_array(doc, out_binary, norm_local, "VEC3", 5126, 34962)
        t_acc = append_array(doc, out_binary, uv_local, "VEC2", 5126, 34962)
        prim = dict(attributes=dict(POSITION=p_acc, NORMAL=n_acc, TEXCOORD_0=t_acc), mode=4, material=mat_idx)
        mesh_idx = len(doc["meshes"])
        doc["meshes"].append(dict(name=f"{node.name}_rebaked", primitives=[prim]))
        doc["nodes"][node.index]["mesh"] = mesh_idx
        part_reports[node.name] = bake_stats

    out_path = Path(output_glb)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_glb(out_path, doc, out_binary)
    return dict(
        output_glb=str(out_path),
        rebaked_parts=sorted(part_reports),
        elapsed_s=round(perf_counter() - start, 3),
        parts=part_reports,
    )

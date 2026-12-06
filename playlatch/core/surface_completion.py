"""Visibility-constrained distance extension, mesh smoothing and color completion."""
from numbers import Integral

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse import csgraph
from scipy.sparse.linalg import cg, spsolve

from .visibility import depth_buffer


def _solve(matrix, rhs):
    """Solve an anchored positive definite system, sharing factors across channels."""
    matrix = matrix.tocsc()
    if matrix.shape[0] <= 8192:
        return spsolve(matrix, rhs)
    preconditioner = sparse.diags(1.0 / matrix.diagonal())
    columns = []
    for column in rhs.reshape(matrix.shape[0], -1).T:
        solution, status = cg(matrix, column, M=preconditioner, atol=1e-10)
        if status != 0:
            raise RuntimeError(f"Completion solve did not converge (status {status})")
        columns.append(solution)
    return np.column_stack(columns).reshape(rhs.shape)


def _bracketed(near_surface, radius):
    """Require opposing measured samples along at least one lattice axis."""
    supported = np.zeros_like(near_surface)
    for axis, length in enumerate(near_surface.shape):
        samples = np.moveaxis(near_surface, axis, 0)
        before, after = np.zeros_like(samples), np.zeros_like(samples)
        for offset in range(1, min(2 * radius + 1, length)):
            before[offset:] |= samples[:-offset]
            after[:-offset] |= samples[offset:]
        supported |= np.moveaxis(before & after, 0, axis)
    return supported


def complete_tsdf(field, known, free_space, *, band_voxels=3, data_weight=25.0,
                  biharmonic_weight=1.0, laplacian_weight=0.05):
    """Extend a normalized TSDF in bounded gaps. Measured values are clamped exactly.

    Exact elimination of the two observed rings makes the data penalty zero for
    every positive data_weight. Protected air is positive and never synthesized.
    """
    result = np.array(field, dtype=np.float32, copy=True)
    known, free_space = np.asarray(known, bool), np.asarray(free_space, bool)
    if result.ndim != 3 or known.shape != result.shape or free_space.shape != result.shape:
        raise ValueError("Expected a 3-D field and matching observation masks")
    weights = (data_weight, biharmonic_weight, laplacian_weight)
    if (not isinstance(band_voxels, Integral) or band_voxels < 0 or
            not np.all(np.isfinite(weights)) or data_weight <= 0 or min(weights) < 0 or
            max(weights[1:]) == 0):
        raise ValueError("Expected a nonnegative band and positive regularization")
    result[free_space & (result <= 0)] = 1
    near = known & ~free_space & (np.abs(result) < 0.85)
    filled = np.zeros_like(known)
    if band_voxels and near.any():
        filled = (~known & ~free_space & _bracketed(near, band_voxels)
                  & (ndimage.distance_transform_edt(~near) <= band_voxels))
        # Disallow extension onto the outer faces and unanchored islands behind air.
        for axis in range(3):
            np.moveaxis(filled, axis, 0)[[0, -1]] = False
        anchors = known & ~free_space
        filled = ndimage.binary_propagation(ndimage.binary_dilation(anchors) & filled, mask=filled)
    if not filled.any():
        return result, known.copy(), filled

    first = ndimage.binary_dilation(filled) & anchors
    second = ndimage.binary_dilation(first) & anchors & ~first
    # Ordering U, B1, B2 makes both the residual rows and variable columns slices.
    indices = np.concatenate([np.flatnonzero(mask) for mask in (filled, first, second)])
    n, nrows = filled.sum(), filled.sum() + first.sum()
    ids = np.full(result.shape, -1, dtype=np.int32)
    ids.flat[indices] = np.arange(len(indices))
    left, right = [], []
    for axis in range(3):
        grid = np.moveaxis(ids, axis, 0)
        a, b = grid[:-1], grid[1:]
        edge = (a >= 0) & (b >= 0)
        left.append(a[edge])
        right.append(b[edge])
    a, b = np.concatenate(left), np.concatenate(right)
    row, col = np.r_[a, b], np.r_[b, a]
    graph = sparse.csc_matrix((np.ones(len(row)), (row, col)), shape=(len(indices),) * 2)
    lap = csgraph.laplacian(graph).tocsc()
    observed = result.flat[indices[n:]].astype(float)
    residual = lap[:nrows, :n]
    system = biharmonic_weight * (residual.T @ residual) + laplacian_weight * lap[:n, :n]
    rhs = (-biharmonic_weight * (residual.T @ (lap[:nrows, n:] @ observed))
           - laplacian_weight * (lap[:n, n:] @ observed))
    result[filled] = np.clip(_solve(system, rhs), -1, 1)
    return result, known | filled, filled


def _extract_dominant_planes(field, surface_mask, *, max_planes=6, min_plane_voxels=120,
                             dist_tol=0.75, normal_cos=0.90):
    """Extract dominant planar surfaces directly from a TSDF volume via oriented RANSAC."""
    pts_ijk = np.argwhere(surface_mask)
    if len(pts_ijk) < min_plane_voxels:
        return []
    # Central finite-difference TSDF gradient at surface voxels (points toward positive/air side).
    g0, g1, g2 = np.gradient(field.astype(np.float32, copy=False))
    grads = np.column_stack((
        g0[pts_ijk[:, 0], pts_ijk[:, 1], pts_ijk[:, 2]],
        g1[pts_ijk[:, 0], pts_ijk[:, 1], pts_ijk[:, 2]],
        g2[pts_ijk[:, 0], pts_ijk[:, 1], pts_ijk[:, 2]],
    )).astype(np.float64)
    gnorm = np.linalg.norm(grads, axis=1)
    ok = gnorm >= 0.08
    if int(ok.sum()) < min_plane_voxels:
        return []
    pts_ijk = pts_ijk[ok]
    grads = grads[ok]
    gnorm = gnorm[ok]
    normals = grads / gnorm[:, None]
    vals = field[pts_ijk[:, 0], pts_ijk[:, 1], pts_ijk[:, 2]].astype(np.float64)
    # Sub-voxel zero-crossing position along the local TSDF gradient.
    zero_pts = pts_ijk.astype(np.float64) - (vals / gnorm)[:, None] * normals

    rng = np.random.default_rng(0)
    remaining = np.ones(len(pts_ijk), bool)
    planes = []
    for _ in range(max_planes):
        rem_idx = np.flatnonzero(remaining)
        if len(rem_idx) < min_plane_voxels:
            break
        sub_p = zero_pts[rem_idx]
        sub_n = normals[rem_idx]
        seed_count = min(200, len(rem_idx))
        seeds = rng.choice(len(rem_idx), size=seed_count, replace=False)
        best_count = 0
        best_inliers = None
        for s in seeds:
            n0 = sub_n[s]
            p0 = sub_p[s]
            inl = ((sub_n @ n0) >= normal_cos) & (np.abs((sub_p - p0) @ n0) <= dist_tol)
            cnt = int(inl.sum())
            if cnt > best_count:
                best_count = cnt
                best_inliers = inl
        if best_count < min_plane_voxels or best_inliers is None:
            break
        # SVD least-squares plane refinement on inlier zero-crossings.
        inlier_pts = sub_p[best_inliers]
        inlier_n = sub_n[best_inliers]
        mean_p = inlier_pts.mean(axis=0)
        _, _, vh = np.linalg.svd(inlier_pts - mean_p, full_matrices=False)
        n_plane = vh[-1]
        if float(np.mean(inlier_n @ n_plane)) < 0:
            n_plane = -n_plane
        d_plane = -float(n_plane @ mean_p)
        refined = ((sub_n @ n_plane) >= normal_cos) & (np.abs(sub_p @ n_plane + d_plane) <= dist_tol)
        if int(refined.sum()) < min_plane_voxels:
            break
        global_inliers = rem_idx[refined]
        inv_trunc = float(np.median(gnorm[global_inliers]))
        planes.append((n_plane, d_plane, inv_trunc, pts_ijk[global_inliers]))
        remaining[global_inliers] = False
    return planes


def propose_plane_shadow_voxels(field, known, free_space, *, max_planes=8, min_plane_voxels=120,
                                max_extend_voxels=22, slab_voxels=2.5, envelope_frac=0.96,
                                envelope_only=False):
    """Propose analytic TSDF values on dominant planes strictly inside unobserved shadow voxels.

    Envelope planes (planes where >= envelope_frac of all observed surface voxels lie on their
    interior side, such as floors, ceilings, outer walls, or plazas) extend cleanly across the
    convex half-space intersection of all envelope planes inside the observed scene bounds.
    When ``envelope_only=True``, interior planes (furniture) are untouched and envelope planes
    fill interior holes + bounded local reach rather than synthesizing distant exterior slabs.
    Callers with calibrated views should ray-test coords for free-space before committing.
    """
    field = np.asarray(field, dtype=np.float32)
    known, free_space = np.asarray(known, bool), np.asarray(free_space, bool)
    surface = known & ~free_space & (np.abs(field) < 0.55)
    all_surface_pts = np.argwhere(surface)
    planes = _extract_dominant_planes(field, surface, max_planes=max_planes,
                                      min_plane_voxels=min_plane_voxels)
    if not planes:
        return np.empty((0, 3), np.int32), np.empty((0,), np.float32)

    shape = np.asarray(field.shape, int)
    slab_half = max(2, int(np.ceil(slab_voxels)))
    scene_lo = np.maximum(1, all_surface_pts.min(axis=0) - slab_half)
    scene_hi = np.minimum(shape - 2, all_surface_pts.max(axis=0) + slab_half)

    # Classify purely geometric outer envelope planes vs interior planes.
    is_envelope = [
        float((all_surface_pts @ n_p + d_p >= -3.5).mean()) >= envelope_frac
        for n_p, d_p, _, _ in planes
    ]
    env_planes = [(idx, planes[idx][0], planes[idx][1]) for idx, flag in enumerate(is_envelope) if flag]

    # Track minimum (most interior/solid) CSG signed distance across intersecting planes
    # so concave corners (e.g. floor meeting wall or ceiling meeting wall) form crisp seams.
    best_val = np.full(field.shape, np.inf, np.float32)
    proposed = np.zeros(field.shape, bool)
    blocked = known | free_space

    for p_idx, (n_plane, d_plane, inv_trunc, inlier_ijk) in enumerate(planes):
        if envelope_only and not is_envelope[p_idx]:
            continue
        # Build orthonormal 2D tangent basis (u, v) on the plane.
        ref_axis = np.array([1.0, 0.0, 0.0]) if abs(n_plane[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
        u_ax = np.cross(n_plane, ref_axis)
        u_ax /= np.linalg.norm(u_ax)
        v_ax = np.cross(n_plane, u_ax)

        dom = int(np.argmax(np.abs(n_plane)))
        ax0, ax1 = (a for a in (0, 1, 2) if a != dom)
        use_bounded_2d = (not is_envelope[p_idx]) or envelope_only
        if not use_bounded_2d:
            # Envelope plane spans the full observed scene footprint, bounded by all other
            # envelope half-spaces (e.g. ceiling meets all 4 walls; floor reaches behind sofas).
            aa, bb = np.meshgrid(np.arange(scene_lo[ax0], scene_hi[ax0] + 1, dtype=np.int32),
                                 np.arange(scene_lo[ax1], scene_hi[ax1] + 1, dtype=np.int32), indexing="ij")
            a_flat, b_flat = aa.ravel(), bb.ravel()
        else:
            proj_u = np.rint(inlier_ijk @ u_ax).astype(int)
            proj_v = np.rint(inlier_ijk @ v_ax).astype(int)
            u0, u1 = int(proj_u.min()), int(proj_u.max())
            v0, v1 = int(proj_v.min()), int(proj_v.max())
            pad = max(1, int(max_extend_voxels))
            w_u = (u1 - u0 + 1) + 2 * pad
            w_v = (v1 - v0 + 1) + 2 * pad
            occ = np.zeros((w_u, w_v), bool)
            occ[proj_u - u0 + pad, proj_v - v0 + pad] = True
            near_2d = ndimage.distance_transform_edt(~occ) <= max_extend_voxels
            dil_iters = 3 if envelope_only else 2
            closed_2d = ndimage.binary_fill_holes(ndimage.binary_dilation(occ, iterations=dil_iters))
            ext_2d = (near_2d | closed_2d) & ~occ
            if not envelope_only:
                margin = min(pad, max(2, int(max_extend_voxels // 2)))
                span_mask = np.zeros_like(occ)
                span_mask[pad - margin:w_u - pad + margin, pad - margin:w_v - pad + margin] = True
                ext_2d &= span_mask
            eu, ev = np.nonzero(ext_2d)
            if not len(eu):
                continue
            u_c = (eu + u0 - pad).astype(np.float64)
            v_c = (ev + v0 - pad).astype(np.float64)
            base_3d = u_c[:, None] * u_ax + v_c[:, None] * v_ax - d_plane * n_plane
            slab_reach = np.abs(n_plane) * (slab_half + 0.5) + 1.0
            lo3 = np.maximum(scene_lo, np.floor(base_3d.min(axis=0) - slab_reach).astype(np.int32))
            hi3 = np.minimum(scene_hi, np.ceil(base_3d.max(axis=0) + slab_reach).astype(np.int32))
            if (lo3 > hi3).any():
                continue
            aa, bb = np.meshgrid(np.arange(lo3[ax0], hi3[ax0] + 1, dtype=np.int32),
                                 np.arange(lo3[ax1], hi3[ax1] + 1, dtype=np.int32), indexing="ij")
            a_flat, b_flat = aa.ravel(), bb.ravel()

        # Enumerate every integer voxel in the slab along the plane's dominant normal axis
        # so oblique planes never suffer forward-splatting rounding pinholes.
        c_center = -(n_plane[ax0] * a_flat + n_plane[ax1] * b_flat + d_plane) / n_plane[dom]
        c_half = int(np.ceil((slab_half + 0.5) / abs(n_plane[dom]) + 0.5))
        c_offsets = np.arange(-c_half, c_half + 1, dtype=np.int32)
        c_grid = np.rint(c_center).astype(np.int32)[:, None] + c_offsets[None, :]
        k_count = len(c_offsets)
        pts = np.empty((len(a_flat) * k_count, 3), dtype=np.int32)
        pts[:, ax0] = np.repeat(a_flat, k_count)
        pts[:, ax1] = np.repeat(b_flat, k_count)
        pts[:, dom] = c_grid.ravel()
        in_bounds = (pts[:, dom] >= scene_lo[dom]) & (pts[:, dom] <= scene_hi[dom])
        pts = pts[in_bounds]
        if not len(pts):
            continue
        in_slab = np.abs(pts.astype(np.float64) @ n_plane + d_plane) <= (slab_half + 0.5)
        pts = pts[in_slab]
        if not len(pts):
            continue
        free_ok = ~blocked[pts[:, 0], pts[:, 1], pts[:, 2]]
        pts = pts[free_ok]
        if not len(pts):
            continue
        if use_bounded_2d:
            pu = np.rint(pts @ u_ax).astype(np.int32) - (u0 - pad)
            pv = np.rint(pts @ v_ax).astype(np.int32) - (v0 - pad)
            in_ext = (pu >= 0) & (pu < w_u) & (pv >= 0) & (pv < w_v)
            pts, pu, pv = pts[in_ext], pu[in_ext], pv[in_ext]
            if not len(pts):
                continue
            pts = pts[ext_2d[pu, pv]]
            if not len(pts):
                continue
        if is_envelope[p_idx] and len(env_planes) > 1:
            # Keep only voxels inside the convex intersection of all other envelope planes.
            inside = np.ones(len(pts), bool)
            pts_f = pts.astype(np.float64)
            for other_idx, n_other, d_other in env_planes:
                if other_idx == p_idx:
                    continue
                inside &= (pts_f @ n_other + d_other) >= -(slab_half + 1.0)
            pts = pts[inside]
            if not len(pts):
                continue
        sdf = np.clip((pts.astype(np.float64) @ n_plane + d_plane) * inv_trunc, -1.0, 1.0).astype(np.float32)
        idx = (pts[:, 0], pts[:, 1], pts[:, 2])
        best_val[idx] = np.minimum(best_val[idx], sdf)
        proposed[idx] = True

    if not proposed.any():
        return np.empty((0, 3), np.int32), np.empty((0,), np.float32)
    coords = np.argwhere(proposed).astype(np.int32)
    values = best_val[coords[:, 0], coords[:, 1], coords[:, 2]]
    return coords, values


def complete_dominant_planes(field, known, free_space, *, max_planes=8, min_plane_voxels=120,
                             max_extend_voxels=22, slab_voxels=2.5, envelope_only=False):
    """Extend dominant planar surfaces across unobserved shadow voids without entering free space."""
    result = np.array(field, dtype=np.float32, copy=True)
    known, free_space = np.asarray(known, bool), np.asarray(free_space, bool)
    result[free_space & (result <= 0)] = 1.0
    coords, values = propose_plane_shadow_voxels(
        result, known, free_space, max_planes=max_planes, min_plane_voxels=min_plane_voxels,
        max_extend_voxels=max_extend_voxels, slab_voxels=slab_voxels,
        envelope_only=envelope_only,
    )
    filled = np.zeros_like(known)
    if not len(coords):
        return result, known.copy(), filled
    cand = np.zeros_like(known)
    cand[coords[:, 0], coords[:, 1], coords[:, 2]] = True
    # Only keep shadow voxels connected to observed non-air anchors through non-air space.
    anchors = known & ~free_space
    connected = ndimage.binary_propagation(ndimage.binary_dilation(anchors) & cand, mask=cand)
    if not connected.any():
        return result, known.copy(), filled
    val_grid = np.zeros_like(result)
    val_grid[coords[:, 0], coords[:, 1], coords[:, 2]] = values
    result[connected] = val_grid[connected]
    filled = connected
    return result, known | filled, filled


def taubin_smooth(vertices, faces, *, iterations=6, lam=0.45, mu=-0.48, pinned=None):
    """Apply alternating uniform one-ring updates while holding pinned vertices fixed."""
    vertices = np.asarray(vertices)
    points = vertices.astype(np.result_type(vertices.dtype, np.float32), copy=True)
    if not isinstance(iterations, Integral) or iterations < 0 or not mu < -lam < 0:
        raise ValueError("Expected a nonnegative iteration count and mu < -lam < 0")
    if not iterations or not len(faces):
        return points
    faces = np.asarray(faces)
    a, b = faces.ravel(), np.roll(faces, -1, axis=1).ravel()
    adjacency = sparse.csr_matrix((np.ones(len(a)), (a, b)), shape=(len(points),) * 2)
    adjacency = adjacency.maximum(adjacency.T)
    adjacency.setdiag(0)
    adjacency.eliminate_zeros()
    adjacency.data.fill(1)
    degree = adjacency.getnnz(axis=1)
    movable = degree > 0
    if pinned is not None:
        movable &= ~np.asarray(pinned, bool)
    inv_degree = movable / np.maximum(degree, 1)
    update = sparse.diags(inv_degree) @ adjacency - sparse.diags(movable.astype(float))
    for _ in range(iterations):
        points += lam * (update @ points)
        points += mu * (update @ points)
    return points


def _visible_colors(vertices, faces, views, missing):
    sums = np.zeros((len(faces), 3))
    counts = np.zeros(len(faces), dtype=int)
    centers = vertices[faces].mean(axis=1)
    for view in views:
        rotation = view.world_to_cam[:3, :3]
        eye = -rotation.T @ view.world_to_cam[:3, 3]
        depth, owner = depth_buffer(vertices, faces, rotation, eye, view.k, view.size, 1e-6)
        # A visible mesh fragment can still be behind a measured foreground
        # absent from the mesh. Missing sensor depth provides no such veto.
        y, x = np.nonzero((owner >= 0) & missing[owner] &
                          ((view.depth_m <= 0) | (depth <= view.depth_m + 0.01)))
        face = owner[y, x]
        if not len(face):
            continue
        cam = (centers - eye) @ rotation.T
        uv = cam[:, :2] / np.maximum(cam[:, 2:], 1e-10) * view.k.diagonal()[:2] + view.k[:2, 2]
        distance = (x - uv[face, 0]) ** 2 + (y - uv[face, 1]) ** 2
        order = np.lexsort((distance, face))
        chosen = order[np.r_[True, np.diff(face[order]) != 0]]
        sums[face[chosen]] += view.rgb[y[chosen], x[chosen]]
        counts[face[chosen]] += 1
    return sums, counts


def complete_face_colors(vertices, faces, views, *, base_colors=None, base_counts=None):
    """Color visible faces from RGB and harmonically extend anchored dual components.

    Positive base counts mark Dirichlet faces. With colors alone all are anchored.
    Statistics count only faces lacking a base observation.
    """
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    colors = np.full((len(faces), 3), 150, dtype=np.uint8)
    fixed = np.zeros(len(faces), bool)
    if base_colors is not None:
        fixed[:] = True if base_counts is None else np.asarray(base_counts) > 0
        colors[fixed] = np.asarray(base_colors)[fixed]
    elif base_counts is not None:
        raise ValueError("Base counts require base colors")
    stats = dict(reprojected_faces=0, diffused_faces=0, fallback_faces=0)
    if fixed.all():
        return colors, stats

    sums, counts = _visible_colors(vertices, faces, views, ~fixed)
    seen = counts > 0
    colors[seen] = np.rint(sums[seen] / counts[seen, None]).astype(np.uint8)
    fixed |= seen
    stats["reprojected_faces"] = int(seen.sum())
    if fixed.all() or not fixed.any():
        stats["fallback_faces"] = int((~fixed).sum())
        return colors, stats

    edges = np.stack((faces, np.roll(faces, -1, axis=1)), axis=-1).reshape(-1, 2)
    _, edge_ids = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True)
    incidence = sparse.csr_matrix((np.ones(len(edges)), (np.repeat(np.arange(len(faces)), 3),
                                                         edge_ids.ravel())))
    dual = incidence @ incidence.T
    _, labels = csgraph.connected_components(dual, directed=False)
    anchored = np.isin(labels, labels[fixed])
    unknown = anchored & ~fixed
    if unknown.any():
        lap = csgraph.laplacian(dual).tocsr()[unknown]
        solution = _solve(lap[:, unknown], -(lap[:, fixed] @ colors[fixed]))
        colors[unknown] = np.clip(np.rint(solution), 0, 255).astype(np.uint8)
    stats.update(diffused_faces=int(unknown.sum()), fallback_faces=int((~anchored).sum()))
    return colors, stats

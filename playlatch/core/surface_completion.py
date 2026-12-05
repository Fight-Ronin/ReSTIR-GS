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

"""CPU triangle depth and face IDs for calibrated pinhole cameras."""
import numpy as np


def depth_buffer(vertices, faces, rotation, eye, k, size, near):
    """Depth and originating face ID at each pixel, including near-plane clipping."""
    w, h = size
    depth = np.full((h, w), np.inf)
    owner = np.full((h, w), -1, dtype=np.int32)
    camera = ((vertices-eye) @ rotation.T)[faces]
    inside = camera[:, :, 2] >= near
    ids = np.flatnonzero(inside.all(axis=1))
    fragments = []
    clipped_ids = []
    for i in np.flatnonzero(inside.any(axis=1) & ~inside.all(axis=1)):
        poly = []
        tri = camera[i]
        for a, b in zip(tri, np.roll(tri, -1, axis=0)):
            if a[2] >= near:
                poly.append(a)
            if (a[2] >= near) != (b[2] >= near):
                poly.append(a + (b-a)*((near-a[2])/(b[2]-a[2])))
        for j in range(1, len(poly)-1):
            fragments.append([poly[0], poly[j], poly[j+1]])
            clipped_ids.append(i)
    tri = camera[ids]
    if fragments:
        tri = np.concatenate([tri, fragments])
        ids = np.append(ids, clipped_ids)
    if not len(ids):
        return depth, owner
    screen = tri[:, :, :2]/tri[:, :, 2:] * k.diagonal()[:2] + k[:2, 2]
    lower = np.maximum(np.ceil(screen.min(axis=1)), 0).astype(int)
    upper = np.minimum(np.floor(screen.max(axis=1)), [w-1, h-1]).astype(int)
    extent = upper-lower+1
    valid = (extent > 0).all(axis=1)
    # Bucket screen bounds by size to rasterize small triangles together.
    buckets = np.ceil(np.log2(np.maximum(extent, 1))).astype(int)
    for power in np.unique(buckets[valid], axis=0):
        group = np.flatnonzero(valid & (buckets == power).all(axis=1))
        sx, sy = np.minimum(2**power, [w, h])
        gy, gx = np.mgrid[:sy, :sx]
        chunk = max(1, 131072//(sx*sy))
        for start in range(0, len(group), chunk):
            idx = group[start:start+chunk]
            x = lower[idx, 0, None] + gx.ravel()
            y = lower[idx, 1, None] + gy.ravel()
            xy = screen[idx]
            a, b, c = xy[:, 0], xy[:, 1], xy[:, 2]
            ab, ac = b-a, c-a
            det = ab[:, 0]*ac[:, 1]-ab[:, 1]*ac[:, 0]
            dx, dy = x-a[:, 0, None], y-a[:, 1, None]
            denominator = np.where(abs(det) > 1e-10, det, 1)[:, None]
            u = (dx*ac[:, 1, None]-dy*ac[:, 0, None])/denominator
            v = (ab[:, 0, None]*dy-ab[:, 1, None]*dx)/denominator
            mask = (abs(det[:, None]) > 1e-10) & (u >= 0) & (v >= 0) & (u+v <= 1) & (x<w) & (y<h)
            rows, cols = np.where(mask)
            if not len(rows):
                continue
            index = idx[rows]
            weights = np.column_stack([1-u[rows, cols]-v[rows, cols], u[rows, cols], v[rows, cols]])
            z = 1/np.sum(weights/tri[index, :, 2], axis=1)
            pixel = y[rows, cols]*w + x[rows, cols]
            np.minimum.at(depth.ravel(), pixel, z)
            nearest = z == depth.ravel()[pixel]
            owner.ravel()[pixel[nearest]] = ids[index[nearest]]
    return depth, owner

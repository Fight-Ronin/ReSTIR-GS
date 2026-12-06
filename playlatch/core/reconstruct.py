"""Reconstruct and assess metric surfaces from registered pinhole observations."""
from itertools import permutations
import json

import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy.stats import spearmanr
from scipy.ndimage import binary_dilation

from . import surface_completion
from .capture import CaptureSource, ViewObservation, backproject
from .glb import digest
from .visibility import depth_buffer


def check_reprojection(first: ViewObservation, second: ViewObservation, *, strict=True):
    """Compare tracked RGB features with measured-depth predictions in the next camera."""
    times = [first.time_s, second.time_s]
    a, b = [cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY) for frame in (first.rgb, second.rgb)]
    z = first.depth_m
    p = cv2.goodFeaturesToTrack(a, 800, 0.01, 3, mask=(z > 0).astype("uint8"))
    if p is None:
        if strict:
            raise ValueError(f"No depth-supported image features at {first.time_s}s")
        return dict(time_s=times, tracks=0, median_px=None, p95_px=None, passed=False)
    q, good, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None)
    back, good2, _ = cv2.calcOpticalFlowPyrLK(b, a, q, None)
    keep = good.ravel().astype(bool) & good2.ravel().astype(bool) & (np.linalg.norm(back-p, axis=2).ravel() < 0.75)
    p, q = p[keep, 0], q[keep, 0]
    u, v = np.rint(p).astype(int).T
    xyz = backproject(p, z[v, u], first.k, first.world_to_cam)
    e, k = second.world_to_cam, second.k
    cam = xyz @ e[:3, :3].T + e[:3, 3]
    front = cam[:, 2] > 1e-6
    cam, q = cam[front], q[front]
    if len(cam):
        projected = cam[:, :2]/cam[:, 2:]*k.diagonal()[:2]+k[:2, 2]
        err = np.linalg.norm(projected-q, axis=1)
    else:
        err = np.empty(0, dtype=float)
    result = dict(time_s=times, tracks=len(err),
                  median_px=float(np.median(err)) if len(err) else None,
                  p95_px=float(np.percentile(err, 95)) if len(err) else None)
    result["passed"] = bool(len(err) >= 20 and result["median_px"] <= 2)
    if strict and not result["passed"]:
        raise ValueError(f"RGB, depth and pose check failed: {result}")
    return result


def _marching_tetrahedra(field, known, filled=None):
    """Triangulate the zero level set inside fully observed cubes using NumPy."""
    cells = np.lib.stride_tricks.sliding_window_view(field, (2, 2, 2))
    measured = np.lib.stride_tricks.sliding_window_view(known, (2, 2, 2))
    axes = (3, 4, 5)
    crossing = measured.all(axis=axes) & (cells.min(axis=axes) < 0) & (cells.max(axis=axes) >= 0)
    starts = np.argwhere(crossing)
    batches = []
    flags = []
    if filled is not None:
        # Eligibility depends on all eight corners, even for an exact zero on
        # a shared cell face. Carry the generating cell through triangulation.
        footprints = np.lib.stride_tricks.sliding_window_view(filled, (2, 2, 2))
        synthesized = footprints[crossing].any(axis=(1, 2, 3))
    unit = np.eye(3, dtype=int)
    # The six tetrahedra share the cube's main diagonal. Adjacent cubes use
    # identical face diagonals, so intersections agree across cell boundaries.
    for a, b, _ in permutations(range(3)):
        corners = np.array([[0, 0, 0], unit[a], unit[a] + unit[b], [1, 1, 1]])
        samples = field[tuple((starts[:, None] + corners).transpose(2, 0, 1))]
        cases = (samples < 0) @ (1 << np.arange(4))
        for case in np.unique(cases):
            if case == 0 or case == 15:
                continue
            negative = (case & (1 << np.arange(4))) != 0
            inside, outside = np.flatnonzero(negative), np.flatnonzero(~negative)
            toward_free = corners[outside].mean(axis=0) - corners[inside].mean(axis=0)
            if len(inside) == 3:
                inside, outside = outside, inside
            if len(inside) == 1:
                edges = [(inside[0], vertex) for vertex in outside]
            else:
                left, right = inside
                low, high = outside
                edges = [(left, low), (left, high), (right, high), (right, low)]
            active = cases == case
            values, origin = samples[active], starts[active]
            polygon = []
            for first, second in edges:
                # Canonical endpoint order also welds vertices on shared edges.
                first, second = sorted((first, second))
                t = values[:, first] / (values[:, first] - values[:, second])
                polygon.append(origin + corners[first] + t[:, None] * (corners[second] - corners[first]))
            for i in range(1, len(polygon) - 1):
                tri = np.stack([polygon[0], polygon[i], polygon[i + 1]], axis=1)
                area = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]) @ toward_free
                tri[area < 0] = tri[area < 0, ::-1]
                batches.append(tri[area != 0])
                if filled is not None:
                    flags.append(synthesized[active][area != 0])
    if not batches:
        mesh = np.empty((0, 3)), np.empty((0, 3), dtype=int)
        return mesh if filled is None else (*mesh, np.empty(0, bool))
    vertices, indices = np.unique(np.concatenate(batches).reshape(-1, 3), axis=0, return_inverse=True)
    mesh = vertices, indices.reshape(-1, 3)
    return mesh if filled is None else (*mesh, np.concatenate(flags))


def _marching_cubes(field, known, filled=None):
    from skimage.measure import marching_cubes

    vertices, faces, _, _ = marching_cubes(field, 0, allow_degenerate=False)
    cell = np.floor(vertices[faces].mean(axis=1)).astype(int)
    cell = np.clip(cell, 0, np.array(field.shape) - 2)
    safe = np.ones(len(faces), bool)
    if filled is not None:
        synthesized = np.zeros(len(faces), bool)
    for delta in np.ndindex(2, 2, 2):
        corner = tuple((cell + delta).T)
        safe &= known[corner]
        if filled is not None:
            synthesized |= filled[corner]
    mesh = vertices, faces[safe]
    return mesh if filled is None else (*mesh, synthesized[safe])


def fuse_depth(views, voxel=0.04, *, min_observations=2, method="tetrahedra",
               complete_holes=False, complete_planes=False, smooth_iters=0, return_provenance=False):
    """Fuse metric observations into indexed triangles.

    The NumPy tetrahedra extractor requires only the base environment. The
    cubes extractor uses scikit-image to reproduce historical frozen meshes.
    Both operate on the same signed distances and eight-corner support mask.
    With provenance, the third result records pre-smoothing cell support for
    each face. Smoothing may move measured vertices as well as synthesized ones.
    """
    if method not in ("tetrahedra", "cubes"):
        raise ValueError("Expected a tetrahedra or cubes isosurface method")
    trunc = 3*voxel
    samples = []
    views = tuple(views)
    if voxel <= 0 or min_observations < 1:
        raise ValueError("Expected positive voxel size and observation count")
    for view in views:
        depth, k, pose = view.depth_m, view.k, view.world_to_cam
        y, x = np.nonzero(depth[::3, ::3] > 0)
        y, x = y*3, x*3
        samples.append(backproject(np.column_stack((x, y)), depth[y, x], k, pose))
    if not any(len(sample) for sample in samples):
        raise ValueError("No valid depth samples to fuse")
    points = np.vstack(samples)
    origin = np.floor(points.min(axis=0)/voxel)*voxel-trunc-voxel
    ijk = np.rint((points-origin)/voxel).astype(int)
    shape = ijk.max(axis=0)+6
    active = np.zeros(shape, bool)
    active[tuple(ijk.T)] = True
    # Work only near observed surfaces. Unknown cells cannot contribute an isosurface.
    active = binary_dilation(active, structure=np.ones((3, 3, 3)), iterations=4)
    track_space = complete_holes or complete_planes or return_provenance
    if track_space:
        # Include every possible three-voxel extension candidate in ray tests.
        # The legacy integration domain stays fixed for measured geometry.
        domain = binary_dilation(active, iterations=3, structure=np.ones((3, 3, 3)))
        coords = np.array(domain.nonzero()).T
        integrate = active[tuple(coords.T)]
        free_count = np.zeros(len(coords), np.int32)
    else:
        coords = np.array(active.nonzero()).T
    grid = np.ascontiguousarray(coords*voxel+origin, dtype="f4")
    total = np.zeros(len(grid), "f4")
    count = np.zeros(len(grid), "f4")
    for view in views:
        depth, k, pose = view.depth_m, view.k, view.world_to_cam.astype("f4")
        cam = grid @ pose[:3, :3].T + pose[:3, 3]
        x, y, z = cam.T
        u = np.rint(x/np.maximum(z, 1e-10)*k[0, 0]+k[0, 2]).astype(int)
        v = np.rint(y/np.maximum(z, 1e-10)*k[1, 1]+k[1, 2]).astype(int)
        ids = np.flatnonzero((z > 0) & (u >= 0) & (u < depth.shape[1])
                             & (v >= 0) & (v < depth.shape[0]))
        observed = depth[v[ids], u[ids]]
        sdf = observed-z[ids]
        valid = (observed > 0) & (sdf >= -trunc)
        if track_space:
            free_count[ids[(observed > 0) & (sdf > trunc)]] += 1
            valid &= integrate[ids]
        ids = ids[valid]
        total[ids] += np.minimum(sdf[valid]/trunc, 1)
        count[ids] += 1
    field = np.ones(shape, "f4")
    known = np.zeros(shape, bool)
    valid = count >= min_observations
    known[tuple(coords[valid].T)] = True
    field[tuple(coords[valid].T)] = total[valid]/count[valid]
    if not np.any(field < 0):
        raise ValueError("Insufficient overlapping depth to reconstruct a surface")
    extract = _marching_tetrahedra if method == "tetrahedra" else _marching_cubes
    filled = None
    plane_filled_count = 0
    if track_space:
        # The legacy count also integrates saturated +1 air votes. Separate
        # actual truncation-band support before classifying confirmed air.
        near_support = integrate & (count - free_count >= min_observations)
        free_space = np.zeros_like(known)
        free_space[tuple(coords.T)] = ~near_support & (free_count >= min_observations)
        measured = known & ~free_space
        plane_filled = np.zeros_like(known)
        if complete_planes:
            plane_kwargs = (
                dict(envelope_only=True, envelope_frac=0.92, max_extend_voxels=18)
                if complete_planes == "envelope"
                else {}
            )
            cand_coords, cand_vals = surface_completion.propose_plane_shadow_voxels(
                field, known, free_space, **plane_kwargs,
            )
            if len(cand_coords):
                # Ray-test every proposed shadow-plane voxel against all calibrated views
                # so open doorways, windows, and walkways are strictly preserved as free air.
                cand_world = np.ascontiguousarray(cand_coords * voxel + origin, dtype="f4")
                cand_free = np.zeros(len(cand_world), np.int32)
                for view in views:
                    depth, k, pose = view.depth_m, view.k, view.world_to_cam.astype("f4")
                    cam = cand_world @ pose[:3, :3].T + pose[:3, 3]
                    x, y, z = cam.T
                    u = np.rint(x / np.maximum(z, 1e-10) * k[0, 0] + k[0, 2]).astype(int)
                    v = np.rint(y / np.maximum(z, 1e-10) * k[1, 1] + k[1, 2]).astype(int)
                    ids = np.flatnonzero((z > 0) & (u >= 0) & (u < depth.shape[1])
                                         & (v >= 0) & (v < depth.shape[0]))
                    observed = depth[v[ids], u[ids]]
                    cand_free[ids[(observed > 0) & ((observed - z[ids]) > trunc)]] += 1
                is_air = cand_free >= min_observations
                if is_air.any():
                    air_c = cand_coords[is_air]
                    free_space[air_c[:, 0], air_c[:, 1], air_c[:, 2]] = True
                keep = ~is_air
                if keep.any():
                    kept_c = cand_coords[keep]
                    kept_v = cand_vals[keep]
                    cand_mask = np.zeros_like(known)
                    cand_mask[kept_c[:, 0], kept_c[:, 1], kept_c[:, 2]] = True
                    from scipy.ndimage import binary_propagation
                    connected = binary_propagation(
                        binary_dilation(measured, iterations=2) & cand_mask, mask=cand_mask
                    )
                    if connected.any():
                        val_grid = np.zeros_like(field)
                        val_grid[kept_c[:, 0], kept_c[:, 1], kept_c[:, 2]] = kept_v
                        field[connected] = val_grid[connected]
                        plane_filled = connected
                        plane_filled_count = int(plane_filled.sum())
                        known |= plane_filled
                        filled = plane_filled.copy()
        if complete_holes:
            # Preserve every legacy observed corner as a clamp, including
            # mixed near/far evidence. Confirmed air cannot anchor extension.
            field, extended, hole_filled = surface_completion.complete_tsdf(
                field, measured | plane_filled, free_space
            )
            known |= extended
            filled = hole_filled if filled is None else (filled | hole_filled)
    if return_provenance and filled is not None:
        vertices, faces, synthesized = extract(field, known, filled)
    else:
        vertices, faces = extract(field, known)
    if not len(faces):
        raise ValueError("No triangles have a fully observed footprint")
    used, inverse = np.unique(faces, return_inverse=True)
    vertices, faces = vertices[used]*voxel+origin, inverse.reshape(-1, 3).astype("i4")
    if smooth_iters:
        vertices = surface_completion.taubin_smooth(vertices, faces, iterations=smooth_iters)
    if return_provenance:
        if filled is None:
            synthesized = np.zeros(len(faces), bool)
        provenance = dict(synthesized=synthesized, filled_voxels=0 if filled is None else int(filled.sum()),
                          plane_filled_voxels=plane_filled_count,
                          free_space_voxels=int(free_space.sum()), measured_voxels=int(measured.sum()))
        return vertices, faces, provenance
    return vertices, faces


def _sample_appearance_counts(vertices, faces, views):
    centers = vertices[faces].mean(axis=1)
    rgb_sum = np.zeros((len(faces), 3))
    counts = np.zeros(len(faces), int)
    for view in views:
        pose, k, depth, rgb = view.world_to_cam, view.k, view.depth_m, view.rgb
        cam = centers @ pose[:3, :3].T + pose[:3, 3]
        x, y = np.rint(cam[:, :2]/np.maximum(cam[:, 2:], 1e-10)*k.diagonal()[:2]+k[:2, 2]).astype(int).T
        ids = np.flatnonzero((cam[:, 2] > 0) & (x >= 0) & (y >= 0)
                             & (x < depth.shape[1]) & (y < depth.shape[0]))
        z = depth[y[ids], x[ids]]
        ids = ids[(z > 0) & (abs(z-cam[ids, 2]) < 0.06)]
        rgb_sum[ids] += rgb[y[ids], x[ids]]
        counts[ids] += 1
    color = np.full((len(faces), 3), 150, dtype=np.uint8)
    np.divide(rgb_sum, counts[:, None], where=counts[:, None]>0, out=rgb_sum)
    color[counts>0] = np.rint(rgb_sum[counts>0]).astype("u1")
    return color, counts


def sample_appearance(vertices, faces, views):
    color, counts = _sample_appearance_counts(vertices, faces, views)
    return color, int((counts == 0).sum())


def depth_support(points, views):
    """Count agreeing fit depths and check angular separation from the first agreeing view."""
    first = np.zeros_like(points, dtype=float)
    count = np.zeros(len(points), int)
    separated = np.zeros(len(points), bool)
    for view in views:
        pose, k, depth = view.world_to_cam, view.k, view.depth_m
        cam = points @ pose[:3, :3].T+pose[:3, 3]
        uv = np.rint(cam[:, :2]/np.maximum(cam[:, 2:], 1e-10)*k.diagonal()[:2]+k[:2, 2]).astype(int)
        x, y = uv.T
        ids = np.flatnonzero((cam[:, 2] > 0) & (x >= 0) & (x < depth.shape[1]) & (y >= 0) & (y < depth.shape[0]))
        ref = depth[y[ids], x[ids]]
        ids = ids[(ref > 0) & (abs(ref-cam[ids, 2]) <= 0.05)]
        eye = -pose[:3, :3].T @ pose[:3, 3]
        offset = points[ids]-eye
        directions = offset/np.maximum(np.linalg.norm(offset, axis=1, keepdims=True), 1e-15)
        fresh = count[ids] == 0
        first[ids[fresh]] = directions[fresh]
        separated[ids] |= (directions*first[ids]).sum(axis=1) <= np.cos(np.deg2rad(5))
        count[ids] += 1
    return count, separated


def predict_rays(mesh_depth_m, pixels, k, world_to_camera, views):
    """Classify sampled camera rays as missing (0), hit (1), or independently supported hit (2)."""
    z = mesh_depth_m
    hit = np.isfinite(z) & (z > 0)
    state = hit.astype(np.uint8)
    world = backproject(pixels[hit], z[hit], k, world_to_camera)
    if len(world):
        _, supported = depth_support(world, views)
        state[hit] += supported
    return state


ROUTE_RISK = "hit_only_risk"


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False)+"\n")


def freeze_route(views, route, interval, output, raw_hashes, *, style_normals=None,
                 complete_holes=False, complete_planes=False, smooth_iters=0):
    """Freeze fit-only geometry and predictions from held-out camera calibration."""
    from fast_simplification import simplify

    if (output / "freeze.json").exists():
        raise FileExistsError("Use a fresh output directory to preserve the recorded prediction")
    if smooth_iters < 0:
        raise ValueError("Smoothing iterations must be nonnegative")
    output.mkdir(parents=True, exist_ok=True)
    if len(views) < 2:
        raise ValueError("At least two fit observations are required")
    # Keep failed pairs in the report, including the original three spot checks.
    fractions = np.unique(np.r_[np.arange(1, 20)/20, [0.15, 0.65, 0.85]])
    pairs = [min(int(f * len(views)), len(views) - 2) for f in fractions]
    checks = [check_reprojection(views[i], views[i + 1], strict=False) for i in pairs]
    print("Fit-camera checks", [(round(c["time_s"][0], 1), c["tracks"], c["median_px"])
                                for c in checks if not c["passed"]], flush=True)
    completion = None
    if complete_holes or complete_planes or smooth_iters > 0:
        v, f, provenance = fuse_depth(views, method="cubes", complete_holes=complete_holes,
                                      complete_planes=complete_planes, smooth_iters=smooth_iters,
                                      return_provenance=True)
        # Face provenance belongs to the extracted surface, before decimation.
        completion = dict(complete_holes=complete_holes, complete_planes=complete_planes,
                          smooth_iters=smooth_iters,
                          synthesized_faces=int(provenance["synthesized"].sum()),
                          filled_voxels=provenance["filled_voxels"],
                          plane_filled_voxels=provenance["plane_filled_voxels"],
                          measured_voxels=provenance["measured_voxels"],
                          free_space_voxels=provenance["free_space_voxels"])
    else:
        v, f = fuse_depth(views, method="cubes")
    raw_faces = len(f)
    if complete_planes == "envelope" and completion is not None and provenance["synthesized"].any():
        # Simplify measured geometry and synthesized envelope patches separately so flat
        # envelope fill never steals polygon budget from real measured furniture.
        synth_mask = provenance["synthesized"]
        f_meas = f[~synth_mask]
        f_synth = f[synth_mask]
        parts_v, parts_f = [], []
        v_off = 0
        for sub_f, budget in ((f_meas, 24000), (f_synth, 4000)):
            if not len(sub_f):
                continue
            used, inv = np.unique(sub_f, return_inverse=True)
            sv, sf = simplify(v[used], inv.reshape(-1, 3).astype(np.int32),
                              target_count=min(budget, len(sub_f)))
            parts_v.append(sv)
            parts_f.append(sf + v_off)
            v_off += len(sv)
        v = np.vstack(parts_v)
        f = np.vstack(parts_f)
    else:
        v, f = simplify(v, f, target_count=min(24000, raw_faces))
    tri = v[f]
    normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, norms, out=np.tile([0.0, 0.0, 1.0], (len(normals), 1)), where=norms > 1e-15)
    if completion is None:
        colors, _ = sample_appearance(v, f, views)
    else:
        base, counts = _sample_appearance_counts(v, f, views)
        colors, stats = surface_completion.complete_face_colors(v, f, views, base_colors=base, base_counts=counts)
        completion.update(missing_color_faces=int((counts == 0).sum()), **stats)
    proxy, regions = style_normals(v, f) if style_normals else (normals, len(f))
    np.savez_compressed(output/"mesh.npz", vertices=v, faces=f, colors=colors, normals=normals, merged=proxy)
    near = max(np.linalg.norm(np.ptp(v, axis=0)) * 1e-4, 1e-7)
    predicted, depths = [], []
    for k, pose, size in zip(route["k"], route["world_to_cam"], route["size"]):
        rot = pose[:3, :3]
        z, _ = depth_buffer(v, f, rot, -rot.T @ pose[:3, 3], k, tuple(size), near)
        y, x = np.mgrid[0:z.shape[0]:4, 0:z.shape[1]:4]
        sampled = z[y, x]
        # The points queried against fit depths originate solely on the rendered mesh.
        state = predict_rays(sampled.ravel(), np.column_stack((x.ravel(), y.ravel())), k, pose, views)
        predicted.append(state.reshape(sampled.shape))
        depths.append(sampled)
    state = np.stack(predicted)
    bins = np.floor(route["time"]-interval[0]).astype(int)
    segments = []
    for second in np.unique(bins):
        mask = bins == second
        segments.append(dict(second=int(second), from_s=float(route["time"][mask][0]),
                             to_s=float(route["time"][mask][-1]), frames=int(mask.sum()),
                             risk=float((state[mask] < 2).mean()), hit_only_risk=float((state[mask] == 0).mean())))
    np.savez_compressed(output/"prediction.npz", **route, state=state, z_m=np.stack(depths), bins=bins,
                        fit_stamps=[view.stamp for view in views])
    lock = dict(raw=raw_hashes,
                artifacts={name: digest(output/name) for name in ("mesh.npz", "prediction.npz")},
                interval_s=interval, fit_frames=len(views), review_frames=len(state),
                raw_faces=raw_faces, faces=len(f), regions=regions, fit_pose_checks=checks,
                segments=segments, thresholds=dict(support_m=0.05, separation_deg=5, correct_m=0.1))
    if completion is not None:
        lock["completion"] = completion
    write_json(output/"freeze.json", lock)
    print(json.dumps({k: lock[k] for k in ("interval_s", "fit_frames", "review_frames", "faces", "fit_pose_checks")}))
    eligible = [s for s in segments if s["frames"] >= 3]
    if eligible:
        print("Frozen worst hit-only second", max(eligible, key=lambda s: s[ROUTE_RISK]))
        print("Frozen worst supported second", max(eligible, key=lambda s: s["risk"]))
    return lock


def classification(accepted, good, valid):
    true = int((valid & good & accepted).sum())
    false = int((valid & ~good & accepted).sum())
    reject_good = int((valid & good & ~accepted).sum())
    reject_bad = int((valid & ~good & ~accepted).sum())
    return dict(correct_accept=true, false_accept=false, false_reject=reject_good, correct_reject=reject_bad,
                accepted_fraction=(true+false)/int(valid.sum()),
                bad_fraction_of_accepted=false/(true+false) if true+false else None,
                rejected_fraction_of_good=reject_good/(true+reject_good) if true+reject_good else None)


def ranking(segments, key):
    ordered = sorted(segments, key=lambda s: s[key], reverse=True)
    observed = sorted(segments, key=lambda s: s["actual_risk"], reverse=True)
    top = observed[:int(np.ceil(len(segments)/4))]
    a, b = [np.array([s[k] for s in segments]) for k in (key, "actual_risk")]
    rho = float(spearmanr(a, b).statistic) if min(len(np.unique(a)), len(np.unique(b))) > 1 else None
    return dict(spearman=rho, predicted_worst=ordered[0]["second"], actual_worst=observed[0]["second"],
                in_worst_quartile=ordered[0]["actual_risk"] >= top[-1]["actual_risk"])


def ranking_goal_met(rank):
    return bool(rank["spearman"] is not None and rank["spearman"] > 0.5 and rank["in_worst_quartile"])


def board_row(images, titles):
    h, w = images[0].shape[:2]
    row = Image.new("RGB", (len(images)*w, h+28), "#233039")
    draw = ImageDraw.Draw(row)
    for i, (picture, title) in enumerate(zip(images, titles)):
        row.paste(Image.fromarray(picture), (i*w, 28))
        draw.text((i*w+6, 8), title, fill="white")
    return row


def score_route(source: CaptureSource, output, pred, lock):
    """Evaluate the frozen ray grid against newly opened review observations."""
    ref = np.stack([source.observation(t).depth_m[::4, ::4] for t in pred["stamp"]])
    state = pred["state"]
    valid = ref > 0
    good = abs(pred["z_m"]-ref) <= 0.1
    segments = []
    for s in lock["segments"]:
        mask = pred["bins"] == s["second"]
        if valid[mask].any():
            segments.append(dict(s, actual_risk=float((~good[mask][valid[mask]]).mean()),
                                 evaluable_fraction=float(valid[mask].mean())))
    eligible = [s for s in segments if s["frames"] >= 3]
    if not eligible:
        raise ValueError("Scoring requires a segment with measured depth and at least three review frames")
    supported = classification(state == 2, good, valid)
    hit = classification(state >= 1, good, valid)
    ranks = {k: ranking(eligible, k) for k in ("risk", "hit_only_risk")}
    primary = ranks[ROUTE_RISK]
    hit_only_goal = ranking_goal_met(primary)
    rates = (hit["bad_fraction_of_accepted"], supported["bad_fraction_of_accepted"])
    improved = None not in rates and rates[0]-rates[1] >= 0.05
    result = dict(freeze_sha256=digest(output/"freeze.json"), sensor_rays=int(valid.sum()), grid_rays=valid.size,
                  hit_only=hit, supported=supported, segments=segments, ranks=ranks,
                  acceptance_goal_met=bool(improved and supported["accepted_fraction"] >= 0.5),
                  ranking_goal_met=hit_only_goal, hit_only_ranking_goal_met=hit_only_goal,
                  multiview_ranking_goal_met=ranking_goal_met(ranks["risk"]))
    np.savez_compressed(output/"truth.npz", valid=valid, correct=valid & good)
    write_json(output/"score.json", result)
    selected = sorted({primary["predicted_worst"], primary["actual_worst"],
                       min(eligible, key=lambda s: s[ROUTE_RISK])["second"]})
    rows = []
    for second in selected:
        frames = np.flatnonzero(pred["bins"] == second)
        i = frames[len(frames)//2]
        # Gray denotes unscored sensor rays. Predicted maps retain all screen rays.
        forecast = np.array([[150, 54, 44], [227, 161, 68], [51, 146, 132]], "u1")[state[i]]
        actual = np.where(good[i, ..., None], [51, 146, 132], [150, 54, 44])
        actual = np.where(valid[i, ..., None], actual, [105, 109, 118]).astype("u1")
        rgb = source.observation(pred["stamp"][i]).rgb
        views = [rgb]+[cv2.resize(a, rgb.shape[1::-1], interpolation=cv2.INTER_NEAREST)
                            for a in (forecast, actual)]
        rows.append(board_row(views, [f"RGB   {pred['time'][i]:.1f} s", "Red miss / amber weak hit / teal supported hit",
                                      "Measured: teal correct / red error / gray unknown"]))
    board = Image.new("RGB", (rows[0].width, rows[0].height*len(rows)))
    for j, row in enumerate(rows):
        board.paste(row, (0, j*row.height))
    board.save(output/"route-check.jpg", quality=95)
    print(json.dumps({k: v for k, v in result.items() if k != "segments"}, indent=2))
    return result

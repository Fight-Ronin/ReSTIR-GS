"""Analytic geometry, visibility and held-out room checks for surface completion."""
from pathlib import Path
from time import perf_counter
import unittest

import numpy as np
from scipy import sparse

from playlatch.core.capture import ViewObservation
from playlatch.core.reconstruct import _sample_appearance_counts, classification, fuse_depth
from playlatch.core.surface_completion import complete_face_colors, complete_tsdf, taubin_smooth
from playlatch.core.visibility import depth_buffer


def surface_views(curvature=0., doorway=False):
    size = (81, 65)
    k = np.array([[80., 0, 40], [0, 80., 32], [0, 0, 1]])
    y, x = np.indices(size[::-1])
    dx, dy = (x - 40) / 80, (y - 32) / 80
    rgb = np.stack((x, y, x + y), axis=-1).astype(np.uint8)
    views = []
    for i, eye in enumerate((0., -0.09, 0.09)):
        # Intersect (eye + dx*z, dy*z, z) with z = h + a*(X^2+Y^2).
        a, b, c = curvature * (dx**2 + dy**2), 1 - 2 * curvature * eye * dx, 1.613 + curvature * eye**2
        depth = 2 * c / (b + np.sqrt(b*b - 4*a*c))
        wx, wy = eye + dx*depth, dy*depth
        if doorway:
            depth[(abs(wx) < 0.09) & (abs(wy) < 0.26)] = 2.3
            depth[(wx - 0.34)**2 + wy**2 < 0.078**2] = 0
        else:
            depth[wx**2 + wy**2 < 0.078**2] = 0
        pose = np.eye(4)
        pose[0, 3] = -eye
        views.append(ViewObservation(i, size, k, pose, rgb, depth))
    return views


def render(vertices, faces, view):
    rotation = view.world_to_cam[:3, :3]
    return depth_buffer(vertices, faces, rotation, -rotation.T @ view.world_to_cam[:3, 3],
                        view.k, view.size, 1e-6)


def triangles(vertices, faces):
    # Extraction and compaction can renumber vertices and reorder triangles.
    return {tuple(row) for row in np.round(vertices[faces].reshape(-1, 9), 8)}


class CompletionTests(unittest.TestCase):
    def check_surface(self, curvature, method):
        views = surface_views(curvature)
        base, face = fuse_depth(views, method=method)
        v, f, p = fuse_depth(views, method=method, return_provenance=True)
        np.testing.assert_array_equal(v, base)
        np.testing.assert_array_equal(f, face)
        self.assertFalse(p["synthesized"].any())
        self.assertEqual(p["filled_voxels"], 0)
        v, f, p = fuse_depth(views, method=method, complete_holes=True, return_provenance=True)
        synth = p["synthesized"]
        self.assertEqual(synth.dtype, bool)
        self.assertGreater(p["filled_voxels"], 0)
        self.assertGreater(p["measured_voxels"], 0)
        self.assertEqual(triangles(v, f[~synth]), triangles(base, face))
        self.assertTrue(triangles(v, f[synth]).isdisjoint(triangles(base, face)))
        pts = v[f[synth]]
        truth = 1.613 + curvature * (pts[..., 0]**2 + pts[..., 1]**2)
        rms = np.sqrt(np.mean((pts[..., 2] - truth)**2))
        self.assertLessEqual(rms, 0.02)
        old_depth, _ = render(base, face, views[0])
        y, x = np.indices(old_depth.shape)
        interior = ((x - 40)**2 + (y - 32)**2 <= 3**2)
        self.assertTrue(np.isinf(old_depth[interior]).all())
        for view in views:
            new_depth, owner = render(v, f, view)
            hole = view.depth_m == 0
            self.assertTrue(np.isfinite(new_depth[hole]).all())
            self.assertTrue(synth[owner[hole]].all())

    def test_analytic_holes(self):
        for curvature in (0., 0.12):
            with self.subTest(curvature=curvature):
                self.check_surface(curvature, "tetrahedra")

    def test_cubes_provenance(self):
        try:
            import skimage.measure
        except ImportError:
            self.skipTest("Optional cubes extractor unavailable")
        self.check_surface(0.12, "cubes")

    def test_open_doorway(self):
        views = surface_views(doorway=True)
        v, f, p = fuse_depth(views, complete_holes=True, return_provenance=True)
        self.assertGreater(p["free_space_voxels"], 0)
        self.assertTrue(p["synthesized"].any())  # Adjacent missing-depth patch.
        for view in views:
            depth, owner = render(v, f, view)
            false_hits = (view.depth_m == 2.3) & (depth < 2.2)
            self.assertFalse(p["synthesized"][owner[false_hits]].any())
        depth, _ = render(v, f, views[0])
        # The aperture has measured background; an erroneous cap anywhere in
        # these interior rays would become the first visible surface.
        window = depth[24:41, 38:43]
        self.assertTrue(np.isfinite(window).all())
        np.testing.assert_allclose(window, 2.3, atol=0.02)
        pts = v[f].mean(axis=1)
        opening = (abs(pts[:, 0]) < 0.09) & (abs(pts[:, 1]) < 0.26) & (pts[:, 2] < 2.2)
        self.assertFalse((opening & p["synthesized"]).any())
        wrong = (abs(pts[:, 0]) < 0.05) & (abs(pts[:, 1]) < 0.17) & (pts[:, 2] < 2.2)
        self.assertEqual(int(wrong.sum()), 0)

    def test_smoothed_provenance(self):
        views = surface_views(0.12)
        v, f, p = fuse_depth(views, complete_holes=True, return_provenance=True)
        smooth, faces, provenance = fuse_depth(views, complete_holes=True, smooth_iters=6, return_provenance=True)
        np.testing.assert_array_equal(faces, f)
        np.testing.assert_array_equal(provenance["synthesized"], p["synthesized"])
        np.testing.assert_allclose(smooth, taubin_smooth(v, f))
        self.assertGreater(abs(smooth - v).max(), 0)

    def test_clamps_free_space_and_exterior(self):
        known = np.zeros((15, 15, 11), bool)
        known[3:12, 3:12, 2:9] = True
        known[6:9, 6:9] = False
        field = np.ones(known.shape, np.float32)
        ramp = np.broadcast_to(np.clip((5.2 - np.arange(11)) / 3, -1, 1), known.shape)
        field[known] = ramp[known]
        free = np.zeros_like(known)
        free[7, 7] = True
        field[free] = -0.9
        original = field.copy()
        out, supported, filled = complete_tsdf(field, known, free)
        np.testing.assert_array_equal(field, original)
        np.testing.assert_array_equal(out[known], field[known])
        self.assertTrue((out[free] > 0).all())
        self.assertFalse((filled & (known | free)).any())
        self.assertFalse(filled[:3].any() or filled[12:].any())
        self.assertTrue(filled[6, 6, 5])
        np.testing.assert_array_equal(supported, known | filled)
        self.assertLessEqual(abs(out).max(), 1)

    def test_taubin_noise_and_radius(self):
        from trimesh.creation import icosphere

        sphere = icosphere(subdivisions=2)
        v, f = sphere.vertices.copy(), sphere.faces.copy()
        rng = np.random.default_rng(43)
        noisy = v * (1 + rng.choice([-0.035, 0.035], (len(v), 1)))
        smooth = taubin_smooth(noisy, f)
        a, b = sphere.edges_unique.T
        adj = sparse.csr_matrix((np.ones(2*len(a)), (np.r_[a, b], np.r_[b, a])), shape=(len(v),)*2)
        mean = sparse.diags(1 / np.asarray(adj.sum(axis=1)).ravel()) @ adj
        plain = noisy.copy()
        for _ in range(6):
            plain += 0.45 * (mean @ plain - plain)

        def normal_error(points):
            tri = points[f]
            n = np.cross(tri[:, 1]-tri[:, 0], tri[:, 2]-tri[:, 0])
            center = tri.mean(axis=1)
            residual = n / np.linalg.norm(n, axis=1)[:, None] - center / np.linalg.norm(center, axis=1)[:, None]
            return np.var(residual, axis=0).sum()

        radius = lambda points: np.linalg.norm(points, axis=1).mean()
        self.assertLess(normal_error(smooth), 0.25 * normal_error(noisy))
        self.assertLess(abs(radius(smooth) / radius(noisy) - 1), 0.02)
        self.assertLess(radius(plain) / radius(noisy), 0.95)
        volume = lambda points: abs((points[f[:, 0]] * np.cross(points[f[:, 1]], points[f[:, 2]])).sum() / 6)
        self.assertLess(abs(volume(smooth) / volume(noisy) - 1), 0.02)
        pinned = np.arange(len(v)) % 7 == 0
        anchored = taubin_smooth(noisy, f, pinned=pinned)
        np.testing.assert_array_equal(anchored[pinned], noisy[pinned])
        self.assertTrue(np.isfinite(anchored).all())

    def test_rgb_visibility(self):
        view = surface_views()[0]
        depth = np.zeros_like(view.depth_m)
        view = ViewObservation(0, view.size, view.k, view.world_to_cam, view.rgb, depth)
        uv = np.array([[18, 18], [30, 18], [24, 30]])
        rays = np.column_stack(((uv - view.k[:2, 2]) / 80, np.ones(3)))
        v = np.vstack([rays, rays * 2])
        f = np.arange(6).reshape(2, 3)
        colors, stats = complete_face_colors(v, f, [view])
        np.testing.assert_array_equal(colors[0], view.rgb[22, 24])
        np.testing.assert_array_equal(colors[1], [150]*3)
        self.assertEqual(stats, dict(reprojected_faces=1, diffused_faces=0, fallback_faces=1))
        depth.fill(0.5)
        _, stats = complete_face_colors(v, f, [view])
        self.assertEqual(stats["fallback_faces"], 2)

    def test_harmonic_gradient(self):
        # Shared-edge dual is a chain of eight faces. The last triangle
        # touches the strip at just one vertex and has no color boundary.
        v = np.array([[x, y, 1] for x in range(5) for y in range(2)] + [[6, 0, 1], [6, 1, 1]])
        f = np.array([tri for i in range(0, 8, 2) for tri in
                      ([i, i+1, i+2], [i+1, i+3, i+2])] + [[9, 10, 11]])
        base = np.zeros((len(f), 3), np.uint8)
        base[[0, 7]] = [[30, 210, 15], [170, 70, 155]]
        counts = np.zeros(len(f), int)
        counts[[0, 7]] = 1
        # Sensor foreground obscures the whole in-view strip.
        view = ViewObservation(0, (81, 65), np.array([[8., 0, 10], [0, 8., 10], [0, 0, 1]]),
                               np.eye(4), np.zeros((65, 81, 3), np.uint8), np.full((65, 81), 0.5))
        colors, stats = complete_face_colors(v, f, [view], base_colors=base, base_counts=counts)
        np.testing.assert_array_equal(colors[:8], np.linspace(base[0].astype(float), base[7], 8))
        np.testing.assert_array_equal(colors[8], [150]*3)
        self.assertEqual(stats, dict(reprojected_faces=0, diffused_faces=6, fallback_faces=1))

    def test_dominant_plane_seals_large_shadow_hole_and_preserves_open_doorway(self):
        # Wall at z=1.613 with BOTH a large 0.40m unobserved shadow void (too wide for
        # band_voxels=3 alone) AND an open doorway seeing measured background at z=2.3m.
        size = (81, 65)
        k = np.array([[80., 0, 40], [0, 80., 32], [0, 0, 1]])
        y, x = np.indices(size[::-1])
        dx, dy = (x - 40) / 80, (y - 32) / 80
        rgb = np.full((65, 81, 3), 180, dtype=np.uint8)
        views = []
        for i, eye in enumerate((0., -0.09, 0.09)):
            depth = np.full((65, 81), 1.613, dtype=float)
            wx, wy = eye + dx * depth, dy * depth
            depth[(abs(wx + 0.34) < 0.11) & (abs(wy) < 0.24)] = 2.3   # Open doorway on left
            depth[(wx - 0.16)**2 + wy**2 < 0.20**2] = 0.0            # Large 0.40m shadow void on right
            pose = np.eye(4)
            pose[0, 3] = -eye
            views.append(ViewObservation(i, size, k, pose, rgb, depth))

        base, bf = fuse_depth(views)
        v_h, f_h, _ = fuse_depth(views, complete_holes=True, return_provenance=True)
        # band_voxels=3 (~0.12m) alone cannot seal the center of a 0.40m shadow void.
        d_h, _ = render(v_h, f_h, views[0])
        self.assertTrue(np.isinf(d_h[32, 48]))

        v_p, f_p, p = fuse_depth(views, complete_holes=True, complete_planes=True, return_provenance=True)
        self.assertGreater(p["plane_filled_voxels"], 0)
        self.assertEqual(triangles(v_p, f_p[~p["synthesized"]]), triangles(base, bf))
        d_p, owner_p = render(v_p, f_p, views[0])
        # Large shadow void is now sealed watertight at z ~= 1.613!
        hole_center = d_p[28:36, 44:52]
        self.assertTrue(np.isfinite(hole_center).all())
        np.testing.assert_allclose(hole_center, 1.613, atol=0.025)
        # Open doorway remains 100% open to the z=2.3m background!
        door = d_p[25:40, 21:26]
        self.assertTrue(np.isfinite(door).all())
        np.testing.assert_allclose(door, 2.3, atol=0.025)
        false_hits = (views[0].depth_m == 2.3) & (d_p < 2.2)
        self.assertFalse(p["synthesized"][owner_p[false_hits]].any())

    def test_dominant_plane_corner_csg_seals_concave_corner(self):
        from playlatch.core.surface_completion import complete_dominant_planes

        shape = (24, 24, 24)
        ii, jj, kk = np.indices(shape)
        # Floor plane at k=6 (air at k>6) + Wall plane at i=6 (air at i>6) -> CSG union is min(k-6, i-6).
        s_floor = (kk - 6.0) / 3.0
        s_wall = (ii - 6.0) / 3.0
        truth = np.clip(np.minimum(s_floor, s_wall), -1.0, 1.0).astype(np.float32)
        known = np.zeros(shape, bool)
        known[3:21, 3:21, 3:10] = True   # Observed floor slab
        known[3:10, 3:21, 3:21] = True   # Observed wall slab
        # Carve out a large 7x7 unobserved shadow block right at the corner (i=3..10, j=8..15, k=3..10)
        known[3:10, 8:15, 3:10] = False
        free = np.zeros(shape, bool)
        free[11:20, 4:20, 11:20] = True  # Confirmed open air in the room interior
        field = np.ones(shape, np.float32)
        field[known] = truth[known]

        out, supported, filled = complete_dominant_planes(field, known, free, min_plane_voxels=80)
        np.testing.assert_array_equal(out[known], field[known])
        self.assertTrue((out[free] > 0).all())
        self.assertFalse((filled & (known | free)).any())
        self.assertTrue(filled[6, 11, 6])
        np.testing.assert_allclose(out[6, 11, 6], 0.0, atol=0.15)
        self.assertLess(out[4, 11, 4], -0.3)
        self.assertGreater(out[8, 11, 8], 0.3)

    def test_convex_envelope_seals_distant_unobserved_ceiling_strip(self):
        from playlatch.core.surface_completion import complete_dominant_planes

        # 6-sided box envelope (i in [4, 24], j in [4, 24], k in [4, 20]).
        # Ceiling (k=20) is only observed on i in [4, 12], leaving a huge 12-voxel strip
        # (i in [13, 24]) completely unobserved — beyond local max_extend_voxels!
        shape = (29, 29, 25)
        ii, jj, kk = np.indices(shape)
        s_lo_i, s_hi_i = (ii - 4.0) / 3.0, (24.0 - ii) / 3.0
        s_lo_j, s_hi_j = (jj - 4.0) / 3.0, (24.0 - jj) / 3.0
        s_floor, s_ceil = (kk - 4.0) / 3.0, (20.0 - kk) / 3.0
        truth = np.clip(np.minimum.reduce([s_lo_i, s_hi_i, s_lo_j, s_hi_j, s_floor, s_ceil]), -1.0, 1.0).astype(np.float32)

        known = np.zeros(shape, bool)
        known[2:27, 2:27, 2:7] = True     # Floor
        known[2:7, 2:27, 2:23] = True     # Wall i=4
        known[22:27, 2:27, 2:23] = True   # Wall i=24
        known[2:27, 2:7, 2:23] = True     # Wall j=4
        known[2:27, 22:27, 2:23] = True   # Wall j=24
        known[2:12, 2:27, 18:23] = True   # Only left half of ceiling observed!
        free = np.zeros(shape, bool)
        free[8:21, 8:21, 8:17] = True     # Confirmed interior air
        field = np.ones(shape, np.float32)
        field[known] = truth[known]

        # Use a tiny local max_extend_voxels=3 so ONLY convex envelope bounding can reach i=19!
        out, _, filled = complete_dominant_planes(field, known, free, min_plane_voxels=80, max_extend_voxels=3)
        np.testing.assert_array_equal(out[known], field[known])
        self.assertTrue((out[free] > 0).all())
        # Distant unobserved ceiling at i=19, j=14, k=20 is cleanly sealed to zero-crossing!
        self.assertTrue(filled[19, 14, 20])
        np.testing.assert_allclose(out[19, 14, 20], 0.0, atol=0.15)
        # Voxels strictly outside the outer walls (e.g. i=0 or i=28) remain untouched.
        self.assertFalse(filled[0].any() or filled[-1].any())

    def test_oblique_45_deg_plane_completion_has_zero_pinholes(self):
        from playlatch.core.surface_completion import complete_dominant_planes

        # Oblique 45-degree plane: (-i + j) / sqrt(2) = 0, with a wide unobserved gap across j in [9, 15].
        shape = (26, 26, 18)
        ii, jj, kk = np.indices(shape)
        signed = (jj - ii) / np.sqrt(2.0)
        truth = np.clip(signed / 3.0, -1.0, 1.0).astype(np.float32)
        on_slab = (np.abs(signed) <= 3.0) & (ii >= 3) & (ii <= 22) & (jj >= 3) & (jj <= 22) & (kk >= 3) & (kk <= 14)
        known = on_slab & ~((ii >= 9) & (ii <= 15) & (jj >= 9) & (jj <= 15))
        free = (signed > 4.0) & (ii >= 3) & (ii <= 22) & (jj >= 3) & (jj <= 22) & (kk >= 3) & (kk <= 14)
        field = np.ones(shape, np.float32)
        field[known] = truth[known]

        out, supported, filled = complete_dominant_planes(field, known, free, min_plane_voxels=80, slab_voxels=2.5)
        self.assertTrue((out[free] > 0).all())
        # Every single integer voxel inside the unobserved 45-degree slab center (|signed| <= 2.0) must be supported (0 pinholes).
        gap_core = (np.abs(signed) <= 2.0) & (ii >= 10) & (ii <= 14) & (jj >= 10) & (jj <= 14) & (kk >= 5) & (kk <= 12)
        self.assertGreater(int(gap_core.sum()), 50)
        self.assertTrue(supported[gap_core].all(), "Oblique plane slab must have zero rounding pinholes")
        np.testing.assert_allclose(out[gap_core], truth[gap_core], atol=0.15)


class RealRoomTests(unittest.TestCase):
    def test_frozen_slices(self):
        from playlatch.adapters.arkitscenes import ARKitScenesSource, CaptureReader

        root = Path(__file__).resolve().parents[2] / "outputs/playlatch"
        if not root.is_dir():
            self.skipTest("Local room observations unavailable")
        for room in ("41069021", "42445991"):
            with self.subTest(room=room):
                folder = root / "route-trial" / room
                raw = folder / "raw"
                if not raw.is_dir():
                    raw = root / f"arkitscenes-{room}"
                if not (raw / "confidence.zip").is_file() or not (folder / "first/prediction.npz").is_file():
                    self.skipTest(f"Frozen split or observations unavailable for {room}")
                with np.load(folder / "first/prediction.npz") as split, CaptureReader(raw) as reader:
                    source = ARKitScenesSource(reader)
                    def select(key, count):
                        stamps = split[key]
                        return [source.observation(t) for t in stamps[np.linspace(0, len(stamps)-1, count, dtype=int)]]
                    fit, review = select("fit_stamps", 64), select("stamp", 21)
                self.assertTrue({v.stamp for v in fit}.isdisjoint(v.stamp for v in review))
                for complete in (False, True):
                    start = perf_counter()
                    v, f, p = fuse_depth(fit, complete_holes=complete, smooth_iters=6 if complete else 0,
                                         return_provenance=True)
                    fusion_s = perf_counter() - start
                    colors, counts = _sample_appearance_counts(v, f, fit)
                    _, stats = complete_face_colors(v, f, fit, base_colors=colors, base_counts=counts)
                    color_s = perf_counter() - start - fusion_s
                    self.assertEqual(sum(stats.values()), (counts == 0).sum())
                    pred = np.stack([render(v, f, frame)[0][::4, ::4] for frame in review])
                    ref = np.stack([frame.depth_m[::4, ::4] for frame in review])
                    score = classification(np.isfinite(pred), abs(pred - ref) <= 0.1, ref > 0)
                    synth = p["synthesized"].sum()
                    self.assertGreater(score["correct_accept"], 0)
                    if complete:
                        self.assertGreater(synth, 0)
                        self.assertEqual(len(f) - synth, baseline_faces)
                    else:
                        baseline_faces = len(f)
                        self.assertEqual(synth, 0)
                    print(f"\n{room} complete={complete} measured={len(f)-synth} synthesized={synth} "
                          f"fusion_s={fusion_s:.3f} color_s={color_s:.3f} valid_rays={(ref>0).sum()} "
                          f"correct={score['correct_accept']} bad={score['false_accept']} "
                          f"accepted_fraction={score['accepted_fraction']:.6f} "
                          f"bad_fraction_of_accepted={score['bad_fraction_of_accepted']:.6f} {stats}", flush=True)

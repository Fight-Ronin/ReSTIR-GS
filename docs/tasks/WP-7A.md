# WP-7A: Baked PBR Surface Maps (AO / Roughness / Normal + TANGENT) & `physics_mode` Export

## Objective
Add scene-agnostic, fast CPU-baked glTF 2.0 PBR surface maps (`--pbr-maps`) to PlayLatch's textured room exporter:
1. **Geometric Voxel-Cone Ambient Occlusion (AO)** — packed into ORM `R` (`occlusionTexture`), giving realistic soft contact shadows in wall/floor corners and under furniture with zero Monte Carlo noise.
2. **Albedo Micro-Detail Roughness** — packed into ORM `G` (`metallicRoughnessTexture`, with `B = 0` dielectric metallic), distinguishing smooth low-variance surfaces from matte/textured surfaces.
3. **Chart-Masked Tangent-Space Normal Map + `TANGENT` (`VEC4`)** — subtle micro-relief normal map (`normalTexture`) with clean seam-free chart borders and valid per-corner MikkTSpace-compatible `TANGENT` attributes on textured glTF primitives.
4. **`physics_mode` Selection Forwarding** — optional `"physics_mode": "static" | "dynamic"` on parts in `selection.json`, emitted to `node.extras["physics_mode"] = "dynamic"` only when `"dynamic"` (default exports stay 100% byte-identical).

## Owned Files (ONLY modify/create these)
- `playlatch/core/texture_bake.py`
- `playlatch/core/room_export.py`
- `playlatch/adapters/arkitscenes.py`
- `playlatch/adapters/tum_rgbd.py`
- `playlatch/adapters/polycam.py`
- `playlatch/cli.py`
- `playlatch/tests/test_texture_bake.py`
- `docs/tasks/WP-7A_handoff.md`

## Do NOT Touch
- `examples/arkit_room/room_collision.gd` (owned by WP-7B)
- `examples/arkit_room/review.gd` (owned by WP-7B)
- `playlatch/tests/test_dynamic_physics.py` (owned by WP-7B)
- Any other files outside Owned Files.

## Core Invariants
- `playlatch/core/` MUST remain 100% scene-agnostic (`test_core_scene_agnostic.py` must pass).
- Default (non-`--pbr-maps`) exports — both vertex-color and `--textured` without `--pbr-maps` — MUST remain 100% backward-compatible with existing tests (same material keys, same attributes `POSITION`, `NORMAL`, `TEXCOORD_0` when `pbr_maps=False`, no `physics_mode` key in `extras` when `"static"`).
- No new third-party dependencies (use `numpy`, `scipy.ndimage`, `cv2`, `PIL` already in core).

## Detailed Requirements

### 1. `playlatch/core/texture_bake.py`
Add two clean, well-tested public helpers:

1. `compute_corner_tangents(positions, normals, uvs)`:
   - Inputs: flat corner arrays in glTF space for a triangle soup (`positions`: `(3F, 3)`, `normals`: `(3F, 3)`, `uvs`: `(3F, 2)`).
   - For each triangle `(p0, p1, p2)` with UVs `(uv0, uv1, uv2)`:
     - `e1 = p1 - p0`, `e2 = p2 - p0`, `du1, dv1 = uv1 - uv0`, `du2, dv2 = uv2 - uv0`, `det = du1 * dv2 - du2 * dv1`.
     - When `abs(det) > 1e-12`: `t_raw = (e1 * dv2 - e2 * dv1) / det`, `b_raw = (e2 * du1 - e1 * du2) / det`.
     - For each of the 3 corners with unit normal `n`:
       - Gram-Schmidt orthogonalize: `t = t_raw - n * dot(n, t_raw)`.
       - If `||t|| > 1e-8`: normalize `t`, set handedness `w = 1.0 if dot(cross(n, t), b_raw) >= 0 else -1.0`.
       - Else (degenerate UV or collinear): construct an arbitrary unit tangent perpendicular to `n` with `w = 1.0`.
   - Return `float32` array of shape `(3F, 4)` (`<f4`) where every row is finite, `||xyz|| ≈ 1`, `|dot(xyz, n)| < 1e-5`, and `w in {-1.0, 1.0}`.

2. `bake_pbr_maps(parts, uv_per_part, atlas_rgb, *, texture_size=2048, voxel_m=0.04, normal_strength=1.0, raster=None)`:
   - Purely geometric + photometric, vectorized, fast (<1.5s at `texture_size=1024` on typical room meshes).
   - If `raster is None`, call `_rasterize(parts, uv_per_part, texture_size)` to get `(pos, normal, face_id, part_id)`. `valid = face_id >= 0`.
   - Also keep `bake_atlas(...)` return signature `(atlas, stats)` unchanged! (Optionally allow `bake_pbr_maps` to reuse rasterized buffers or run `_rasterize` directly — `_rasterize` is fast; if you add a helper to avoid double-rasterizing internally, do NOT change `bake_atlas`'s default return tuple!)
   - **R channel — Voxel-Cone Geometric Ambient Occlusion**:
     - Concatenate all non-empty part triangles, compute world AABB padded by `0.55 m`.
     - Choose effective voxel size `vox = max(float(voxel_m), float(span.max()) / 192.0)` so grid dimensions stay bounded `<= 196` per axis even on very large scenes.
     - Voxelize triangle surfaces cleanly into a 3D boolean occupancy grid `occ` (sample triangle vertices, centroids, and dense edge/interior barycentric subdivisions proportional to triangle edge length / `vox` so large walls/floors are completely solid with zero gaps!).
     - Smooth `occ.astype(np.float32)` lightly with `scipy.ndimage.gaussian_filter(occ, sigma=0.65)` and clip to `[0, 1]` to obtain a smooth density field `density`.
     - Build a deterministic 12–16 ray hemisphere stencil around `+Z` with elevation angles above grazing (`dir_z >= 0.30`, e.g. 1 pole + 5 at 35° + 6 at 60°, cosine-weighted).
     - For each valid texel `(p, n)` (unit `n`), construct an orthonormal frame `(u_ax, v_ax, n)` and evaluate `density` (trilinear or fast rounded-index lookup in chunks of 65536 texels) along each hemisphere ray at 4 geometric radii `d in (2.2*vox, 4.0*vox, 7.0*vox, 11.5*vox)` starting from `p + n * (1.4 * vox)`.
     - Wait: verify open-plane zero self-occlusion! On an infinite flat plane at `z=0` with normal `+z`, every sample has height `>= 1.4*vox + 2.2*vox*0.30 = 2.06*vox`, where Gaussian `sigma=0.65` density is `< 0.01`, so open-wall AO stays `>= 0.94`, while a concave 90° corner hits the perpendicular wall across multiple rays and drops AO meaningfully (`~0.42–0.70`, at least `0.20` darker than open wall!).
     - Accumulate distance-weighted occlusion per ray (`occ_ray = 1 - prod(1 - w_k * sample_k)` or clamped weighted sum), average with cosine weights across hemisphere rays, and map `ao = np.clip(1.0 - 0.65 * occ_total, 0.35, 1.0)`.
     - Encode to `uint8`: `np.rint(ao * 255.0).astype(np.uint8)`.
   - **G channel — Photometric Micro-Variance Roughness**:
     - Compute Rec. 709 luminance `lum` in `[0, 1]` from `atlas_rgb` (which is already dilated into gutters).
     - Compute local high-frequency detail magnitude using `cv2.GaussianBlur`: `hp = np.abs(lum - blur(lum, sigma=2.0))`, then smooth detail energy `detail = blur(hp, sigma=3.5)`.
     - Compute local luminance variance/contrast and map smoothly to realistic dielectric roughness in `[0.48, 0.95]`: smooth low-detail regions -> ~`0.52–0.70`, textured/rough matte regions -> ~`0.82–0.95`.
     - Encode to `uint8`: `np.rint(roughness * 255.0).astype(np.uint8)`.
   - **B channel — Metallic**: `0` (`np.zeros(..., np.uint8)`).
   - Assemble `orm_rgb` of shape `(H, W, 3)` (`uint8`), and dilate valid texels (`valid`) into gutters via `distance_transform_edt(~valid, return_distances=False, return_indices=True)`.
   - **Tangent-Space Normal Map (`normal_rgb`)**:
     - Compute 3×3 Scharr gradients `gx = cv2.Scharr(lum, cv2.CV_32F, 1, 0) / 32.0`, `gy = cv2.Scharr(lum, cv2.CV_32F, 0, 1) / 32.0`.
     - **Seam & gutter guard**: build `interior` mask where the entire 3×3 neighborhood is `valid` AND shares the same `part_id` (using `cv2.erode` / neighbor equality). Set `gx = np.where(interior, gx, 0.0)` and `gy = np.where(interior, gy, 0.0)`.
     - Construct tangent-space unit normal `nx = -gx * (2.5 * normal_strength)`, `ny = -gy * (2.5 * normal_strength)`, `nz = 1.0`, normalize, encode `np.rint((n * 0.5 + 0.5) * 255.0).clip(0, 255).astype(np.uint8)`.
     - On flat/border texels, this produces exact neutral `(128, 128, 255)`.
     - Dilate valid texels into gutters using the same `nearest` EDT indices (so mipmaps don't bleed garbage).
   - Return `(orm_rgb, normal_rgb, stats)` where `stats` includes `ao_range` (`[min, max]` over valid texels in `[0, 1]`), `roughness_range` (`[min, max]` over valid texels in `[0, 1]`), `voxel_m` (effective voxel size), and `pbr_bake_s`.

### 2. `playlatch/core/room_export.py`
1. `MeshPart`: add `physics_mode: str = "static"`.
2. `normalize_part(mark)`:
   - Validate optional `physics_mode`: if present, must be `"static"` or `"dynamic"`, else raise `ValueError(f"{name}: physics_mode must be 'static' or 'dynamic'")`.
   - Default to `"static"`.
3. `split_parts(...)`:
   - Pass `physics_mode=mark.get("physics_mode", "static")` for extracted parts (`RoomShell` stays `"static"`).
4. `write_mesh(path, parts, capture_to_gltf, *, atlas_rgb=None, uv_per_part=None, orm_rgb=None, normal_rgb=None)`:
   - When `atlas_rgb is None` and (`orm_rgb is not None` or `normal_rgb is not None`): raise `ValueError("PBR surface maps require atlas_rgb")`.
   - When `atlas_rgb is not None`:
     - If `orm_rgb is not None`:
       - Embed ORM PNG into `doc["images"]` / `doc["textures"]` (reusing sampler 0).
       - Set `material["occlusionTexture"] = dict(index=orm_tex_idx, strength=0.85)`.
       - Set `material["pbrMetallicRoughness"]["metallicRoughnessTexture"] = dict(index=orm_tex_idx)`.
       - Keep `roughnessFactor=1`, `metallicFactor=0`.
     - If `normal_rgb is not None`:
       - Embed Normal PNG into `doc["images"]` / `doc["textures"]` (reusing sampler 0).
       - Set `material["normalTexture"] = dict(index=normal_tex_idx, scale=0.65)`.
       - Compute per-corner `TANGENT` (`VEC4`, componentType `5126`, target `34962`) using `compute_corner_tangents(tri, normal, uv.reshape(-1, 2))` and add `attrs["TANGENT"]`.
     - When `orm_rgb is None` and `normal_rgb is None`: output MUST remain 100% identical to before!
   - For each part node:
     - `extras = {"part_id": part.name}`
     - If `part.visual_only`: `extras["visual_only"] = True`
     - If `part.physics_mode != "static"`: `extras["physics_mode"] = part.physics_mode`
5. `export(..., pbr_maps=False)`:
   - If `pbr_maps` is True, ensure `textured = True` (or require textured; auto-enabling `textured = True` when `pbr_maps=True` is cleanest and documented).
   - Call `bake_pbr_maps(parts, uvs, atlas, texture_size=texture_size)` after `bake_atlas(...)`, pass `orm_rgb=orm_rgb, normal_rgb=normal_rgb` to `write_mesh(...)`, and attach `bake_stats["pbr_maps"] = pbr_stats`.

### 3. Adapters & CLI (`arkitscenes.py`, `tum_rgbd.py`, `polycam.py`, `cli.py`)
- Add `pbr_maps=False` parameter to `arkitscenes.export`, `tum_rgbd.export` (+ `_export_command`), and `polycam.export` (+ `_export_command`).
- In `cli.py`:
  - Add `--pbr-maps` (`action="store_true"`) to `export-room`: `"Bake geometric AO, micro-detail roughness, and tangent-space normal maps (enables --textured)"`.
  - In `export_room(args)`: when `args.pbr_maps`, set `texture_options["pbr_maps"] = True` and `texture_options["textured"] = True` (plus `texture_size=args.texture_size` if non-default).
  - Include `"--pbr-maps"` in reproduced `README.md` command when `pbr_maps=True`.

### 4. Tests (`playlatch/tests/test_texture_bake.py`)
Add focused, thorough unit + integration tests:
1. **`test_pbr_maps_corner_ao_and_normal_seams`**:
   - Build a synthetic concave 90° L-shaped room corner (floor + vertical wall meeting along `x=0, y=0`) with a high-contrast texture stripe on one wall.
   - Run `pack_uv_atlas` + `bake_pbr_maps`.
   - Assert:
     - Concave corner texels (`dist < 0.15 m` from intersection) have significantly lower AO than open-wall texels (`dist > 0.6 m` from intersection), e.g., `mean(ao_corner) < mean(ao_open) - 0.15`, and `mean(ao_open) > 0.88`.
     - Metallic channel `orm_rgb[..., 2]` is all zeros.
     - Roughness channel is bounded in `[0.45, 0.96]` and textured regions have higher roughness than uniform flat regions.
     - Normal map has neutral `[128, 128, 255]` on uniform flat regions and chart borders, and non-trivial `x/y` perturbation across the luminance stripe.
2. **`test_pbr_maps_gltf_encoding_and_tangents`**:
   - Export a synthetic room with `--pbr-maps` via CLI (verifying `--pbr-maps` auto-enables `--textured` and records `--pbr-maps` in `README.md`).
   - Verify glTF JSON has 3 embedded PNG images (baseColor, ORM, normal), `occlusionTexture`, `metallicRoughnessTexture`, `normalTexture`, and primitive attributes `{"POSITION", "NORMAL", "TEXCOORD_0", "TANGENT"}`.
   - Verify `TANGENT` is `VEC4`, unit length `xyz`, orthogonal to `NORMAL` (`|dot| < 1e-5`), and `w in {-1.0, 1.0}` for both standard and reflected (`det < 0`) transforms.
3. **`test_physics_mode_selection_export`**:
   - Verify `selection.json` with `"physics_mode": "dynamic"` writes `extras["physics_mode"] == "dynamic"` to the part node while `"static"` (default) omits it, and invalid values raise `ValueError`.
4. **`test_godot_pbr_maps_import`** (skips cleanly if Godot or local 41069021 trial absent):
   - Export 41069021 with `textured=True, pbr_maps=True, texture_size=512`, run real Godot 4.7.2 `--headless --import` and a short GDScript check verifying zero errors and that `RoomShell`'s imported `StandardMaterial3D` has `ao_enabled == true`, `ao_texture != null`, `roughness_texture != null`, `normal_enabled == true`, `normal_texture != null`!

## Verification Commands
Run with `${TMPDIR%/}/playlatch-repair-venv/bin/python` (or `python3`):
```sh
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_texture_bake.py playlatch/tests/test_core_scene_agnostic.py playlatch/tests/test_room_selection.py -v
```

## Handoff
Write a concise handoff summary in `docs/tasks/WP-7A_handoff.md` listing exact modified files, measured metrics (corner vs open AO, bake timing, Godot PBR material check), and test results.

# WP-4B-uv: High-Res Multi-View Calibrated UV Texture Atlas Baking

## Goal
Upgrade PlayLatch room exports from per-triangle flat vertex colors to high-resolution, occlusion-aware, multi-view calibrated PBR `baseColorTexture` PNG atlases embedded directly inside `room.glb`, gated behind an opt-in `--textured` / `--texture-size` flag so existing vertex-color exports remain 100% backward compatible.

## Owned Files (ONLY touch these files)
- `playlatch/core/texture_bake.py` (NEW — 100% scene-agnostic)
- `playlatch/core/glb.py`
- `playlatch/core/room_export.py`
- `playlatch/adapters/arkitscenes.py`
- `playlatch/adapters/tum_rgbd.py`
- `playlatch/adapters/polycam.py`
- `playlatch/cli.py`
- `playlatch/tests/test_texture_bake.py` (NEW)
- `docs/tasks/WP-4B-uv_handoff.md` (NEW)

## Do NOT Touch
- `examples/arkit_room/*` (except do not modify templates; `room_export.py` generates `layout.tscn`)
- `examples/blender_addon/*`
- `playlatch/core/room_transfer.py`, `playlatch/core/room_upgrade.py`, `playlatch/core/selection_picker.py`, `playlatch/core/surface_completion.py`
- `playlatch/README.md` (Head Coach will update docs after parallel merge)

## Technical Specification

### 1. Scene-Agnostic Multi-View Texture Baker (`playlatch/core/texture_bake.py`)
- Must strictly pass `playlatch/tests/test_core_scene_agnostic.py` AST boundary checks (zero dataset/scene literals, zero imports from `adapters`/`checks`/`authoring`).
- Zero new third-party dependencies: use only `numpy`, `scipy`, `cv2`, `PIL`, and `playlatch.core.visibility.depth_buffer`.
- **UV Chart Parameterization & Packing (`pack_uv_atlas(parts, *, texture_size=2048, gutter_px=4)`)**:
  - Group triangles per part by 6 axis-aligned normal bins (`±X, ±Y, ±Z` via `argmax(|n|)` and sign), then split into face-adjacency connected components where shared-edge neighbors satisfy `dot(n_i, n_j) >= 0.5`.
  - Project each chart orthogonally onto its 2 tangent axes oriented consistently with face winding.
  - **Zero-overlap guarantee**: If a multi-face chart has 2D overlapping triangles in its projection plane (rare saddle/overhang), split overlapping triangles into clean non-overlapping charts so NO two triangles in the atlas ever overlap in UV space.
  - **Uniform texel density + Skyline/Shelf Rectangle Packing**: Binary-search a global `px_per_meter` scale so all charts (padded on all sides by `gutter_px`) fit inside `(texture_size, texture_size)` with zero overlap and UV coordinates strictly within `[0, 1]`.
  - **Explicit glTF 2.0 UV convention**: `u = x_px / W`, `v = y_px / H` where `y_px = 0` is the **top** row (`row 0`) of the PNG image and `y_px = H - 1` is the **bottom** row, matching glTF 2.0 `TEXCOORD_0` `(0, 0)` = top-left. Verify orientation explicitly in unit tests (no U or V flip!).
  - Return per-part corner UVs `(len(part.faces) * 3, 2)` (`float32`) plus packing metadata (`chart_count`, `px_per_meter`, `atlas_fill_ratio`).
- **Occlusion-Aware Sharp Multi-View Baking (`bake_atlas(parts, uv_per_part, source, fit_stamps, *, texture_size=2048, max_views=32, gutter_px=4)`)**:
  - Rasterize all packed UV triangles into atlas space `(H, W)` (vectorized barycentric rasterization) to produce `world_pos[H, W, 3]`, `face_id[H, W]`, `part_id[H, W]`, and `world_normal[H, W, 3]`.
  - Select up to `max_views` evenly-spaced calibrated views from `fit_stamps`.
  - For each view:
    - Render a single combined-mesh `depth_buffer` across ALL exported parts so furniture/foreground parts properly occlude walls/floors behind them.
    - Project valid texels (`face_id >= 0`) into the view; check image bounds, `z > 0.05`, mesh visibility (`z <= mesh_depth + 0.03`), measured-depth agreement (when `view.depth_m > 0`, `abs(z - view.depth_m) <= 0.08`), and front-facing cosine `cos_theta = dot(n, view_dir) > 0.15` (if `visual_only` double-sided planar patch has inverted normal, allow `abs(cos_theta) > 0.15`).
    - Sample `view.rgb` with bilinear interpolation (`cv2.remap` or vectorized numpy bilinear).
    - **Sharpness-focused blending**: Weight samples by `(cos_theta ** 6) / (z ** 3 + 0.01)` (or top-weight suppression so grazing/blurry views do not blur sharp front-facing views while gentle transitions avoid harsh seams).
  - **Fallback & Mipmap-Safe Gutter Dilation**:
    - Any valid texel (`face_id >= 0`) unobserved by all views falls back cleanly to its triangle's `part.colors[face_id]`.
    - Fill all empty gutter pixels (`face_id < 0`) with their nearest valid texel color (e.g., `scipy.ndimage.distance_transform_edt(~valid, return_indices=True)`) so GPU bilinear/trilinear mipmapping never bleeds dark background seams across chart edges!
  - Return `(atlas_rgb_u8, stats_dict)` where `stats_dict` reports `texture_size`, `chart_count`, `px_per_meter`, `valid_texels`, `baked_texels`, `fallback_texels`, `views_used`, `bake_s`.

### 2. glTF 2.0 Embedded Texture Support (`playlatch/core/glb.py` & `playlatch/core/room_export.py`)
- In `playlatch/core/glb.py`:
  - Support `"VEC2": 2` in `array(...)`.
  - Add a small clean helper `append_bytes(doc, binary, payload)` (4-byte aligned, no `target` needed for image bufferViews) if helpful.
- In `playlatch/core/room_export.py`:
  - Extend `write_mesh(path, parts, capture_to_gltf, *, atlas_rgb=None, uv_per_part=None)` (default `None` preserves 100% identical behavior for non-textured exports!).
  - When `atlas_rgb is not None`:
    - Encode `atlas_rgb` as PNG bytes into the GLB binary chunk (`images`, `samplers` with `magFilter=9729, minFilter=9987, wrapS=33071, wrapT=33071`, `textures`).
    - Material uses `doubleSided: true`, `pbrMetallicRoughness: {"baseColorTexture": {"index": 0}, "metallicFactor": 0, "roughnessFactor": 1}`.
    - Primitives write `POSITION`, `NORMAL`, `TEXCOORD_0` (`VEC2`, `5126`, `34962`) — and **OMIT `COLOR_0`** on textured primitives so glTF 2.0 / Godot does NOT multiply vertex colors with `baseColorTexture` and double-tint the room!
    - Note: if `reverse_winding` is true (`det(capture_to_gltf[:3,:3]) < 0`), reverse the corner UVs per face (`uv.reshape(-1, 3, 2)[:, ::-1].reshape(-1, 2)`) in exact lockstep with `faces[:, ::-1]`!
  - Extend `export(..., textured=False, texture_size=2048)`:
    - When `textured=True`: run `pack_uv_atlas` + `bake_atlas`, pass `atlas_rgb` & `uv_per_part` to `write_mesh`.
    - **CRITICAL `layout.tscn` behavior**: When `textured=True`, do **NOT** emit `material_override = SubResource("captured")` on textured parts in `layout.tscn` (that `vertex_color_use_as_albedo = true` override would hide the embedded `baseColorTexture`!). Authored overrides in `room.tscn` (e.g. `tabletop.tres` on `DiningTabletop`) MUST continue to work identically.
    - Include `texture_bake` stats in the returned result dict when `textured=True`.

### 3. CLI & Adapter Wiring
- `playlatch/cli.py`: add `--textured` (`action="store_true"`) and `--texture-size` (`type=int`, default `2048`) to `export-room`; validate `texture_size >= 64`.
- `playlatch/adapters/arkitscenes.py`, `playlatch/adapters/tum_rgbd.py`, `playlatch/adapters/polycam.py`: forward `textured=False, texture_size=2048` into `room_export.export(...)` and reproduce flags in `_export_command(...)` / `command`.

### 4. Verification & Acceptance Criteria (`playlatch/tests/test_texture_bake.py`)
1. **Synthetic High-Frequency Checkerboard Test (2-triangle wall)**:
   - A single 2-triangle quad wall painted with a 4×4 colored checkerboard (distinct colors in all 4 quadrants) across synthetic calibrated views.
   - Verify `--textured` recovers ALL 16 distinct squares with exact U/V orientation (top-left, top-right, bottom-left, bottom-right colors match ground truth within tight tolerance, proving zero U/V flip) and high PSNR (> 30 dB), dramatically beating flat per-face vertex colors!
2. **Occlusion Test**:
   - A bright red foreground crate in front of a blue checkerboard wall: verify the wall region behind the crate NEVER receives red leakage from the foreground crate.
3. **Det < 0 Winding / UV Corner Lockstep Test**:
   - Verify `write_mesh` with negative-determinant `capture_to_gltf` reverses both face winding and corner UVs consistently.
4. **Backward Compatibility Test**:
   - Export without `--textured` produces identical glTF schema (`COLOR_0`, no `TEXCOORD_0`/`images`, `material_override = SubResource("captured")` in `layout.tscn`).
5. **Real 41069021 Room + `room_transfer` + Godot 4.7.2 Headless Test**:
   - Export real 41069021 room with `textured=True, texture_size=1024` (measure wall time & baked texel coverage!).
   - Verify GLB contains embedded PNG `baseColorTexture`, `TEXCOORD_0`, no `COLOR_0`, passes `room_transfer.match_room` (`matched_unique`), imports cleanly in Godot 4.7.2 `--headless --import` with zero errors, `layout.tscn` does NOT override textures with `SubResource("captured")`, and runtime `RoomShell` uses the glTF textured `StandardMaterial3D` (`albedo_texture != null`) while `DiningTabletop` still supports `res://tabletop.tres` override and `Area3D`/collision!
6. Run:
   - `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_texture_bake playlatch.tests.test_room_style playlatch.tests.test_room_revise`
   - `git diff --check`
7. Write `docs/tasks/WP-4B-uv_handoff.md` with exact measured metrics (bake time, texel coverage, checkerboard PSNR, real 41069021 stats, and verification output).

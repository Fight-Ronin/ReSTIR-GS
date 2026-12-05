# WP-4C-visual: Smooth Normals, Higher-Coverage HD Texture Baking, and PBR Tone Upgrade

## Goal
Significantly upgrade the visual quality of `--textured` PlayLatch rooms so they look clean, smooth, and cohesive in Godot rather than faceted or patchy, while keeping default non-textured exports 100% byte-identical and preserving all 139 existing tests (`room_transfer`, `room_style`, `editor_plugin`, `texture_bake`).

## Owned Files (ONLY touch these files)
- `playlatch/core/capture.py`
- `playlatch/core/texture_bake.py`
- `playlatch/core/room_export.py`
- `playlatch/adapters/polycam.py`
- `examples/arkit_room/review.tscn`
- `playlatch/tests/test_texture_bake.py`
- `docs/tasks/WP-4C-visual_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/room_transfer.py`, `playlatch/core/room_upgrade.py`, `playlatch/core/selection_picker.py`, `playlatch/core/surface_completion.py`
- `examples/arkit_room/room_style.gd`, `examples/arkit_room/room_postprocess.gdshader`, `examples/arkit_room/room_sync.gd`
- `examples/blender_addon/*`
- `playlatch/adapters/arkitscenes.py`, `playlatch/adapters/tum_rgbd.py`

## Technical Specification

### 1. Crease-Aware Smooth Vertex Normals for Textured Exports (`playlatch/core/room_export.py`)
- Currently `write_mesh` writes flat per-face normals (`np.repeat(normals, 3, axis=0)`), which causes visible polygonal faceting across walls, floors, ceilings, and furniture under directional light even when high-resolution textures are applied.
- Add a clean vectorized helper `smooth_corner_normals(vertices, faces, face_normals, *, crease_deg=50.0)` in `room_export.py`:
  - For each face corner `(f, vertex_id)`, accumulate area-weighted face normals of all faces incident to `vertex_id` whose unit normal satisfies `dot(n_f, n_other) >= cos(radians(crease_deg))`.
  - Normalize each corner normal (falling back to `face_normals[f]` if near-zero).
  - Transform into glTF space via `normal_transform = np.linalg.inv(linear)` and normalize, reversing corner order per face if `reverse_winding` (`det(linear) < 0`).
- Use `smooth_corner_normals(...)` in `write_mesh` **ONLY when `atlas_rgb is not None` (`textured=True`)**, leaving the default non-textured vertex-color path **100% byte-identical**.

### 2. Higher-Coverage Seamless Multi-View Texture Baking (`playlatch/core/texture_bake.py`)
- Raise default `max_views` in `bake_atlas` from `32` to `96` so curved corners, ceilings, and alcoves in real room scans receive strong multi-view photographic coverage instead of falling back to flat triangle colors.
- **Two-Tier Visibility Pass (Zero Occlusion Leakage + High Coverage)**:
  - Primary pass (unchanged strict criteria): `z > 0.05`, `cosine > 0.15`, `z <= mesh_depth + 0.03`, and `(measured <= 0) | (abs(z - measured) <= 0.08)` with sharpness weight `cosine**6 / (z**3 + 0.01)`.
  - Secondary fallback pass (ONLY for valid texels that still have `weight_sum == 0` after all views): accumulate with strict **mesh occlusion still enforced** (`z <= mesh_depth + 0.03`), relaxing only grazing angle to `cosine > 0.04` and measured-depth tolerance to `(measured <= 0) | (abs(z - measured) <= 0.18)` with gentler weight `cosine**2 / (z**2 + 0.05)`.
  - Note: Because mesh occlusion `z <= mesh_depth + 0.03` is STILL strictly enforced on every bilinear tap, `test_occluding_crate` and occlusion safety remain 100% exact — foreground objects can NEVER leak onto hidden walls behind them!
  - Report `relaxed_baked_texels` (or include total baked texels cleanly in `stats` while keeping existing keys `valid_texels`, `baked_texels`, `fallback_texels`, `views_used`, `bake_s`, `chart_count`, `px_per_meter`, `atlas_fill_ratio`, `texture_size`).
- **High-Resolution RGB Observation Hook (`playlatch/core/capture.py`, `playlatch/adapters/polycam.py`, `playlatch/core/texture_bake.py`)**:
  - In `playlatch/core/capture.py`, keep `CaptureSource` protocol compatible (no required new method!). In `texture_bake.py`, use `getattr(source, "texture_observation", source.observation)(stamp)` so any adapter can optionally provide higher-resolution RGB for texture baking without changing `observation()`'s `route["size"]` or `selection.json` pixel grid!
  - In `playlatch/adapters/polycam.py`:
    - Add `MAX_TEXTURE_EDGE = 1920` and implement `PolycamSource.texture_observation(self, stamp)`:
      - Keeps `PolycamSource.observation(stamp)` 100% unchanged (`MAX_IMAGE_EDGE = 640`, exact same intrinsics and pixel grid for `freeze`, `pick-room`, `transfer-room`).
      - `texture_observation(stamp)` loads the RGB frame at up to `MAX_TEXTURE_EDGE = 1920` (preserving native HD resolution for 1080p / 1200×680 / 1920×1440 captures!), scales intrinsics `k` and rectifies square pixels identically, and resizes depth (nearest-neighbor) to match the high-res RGB grid so `bake_atlas` gets full HD photographic sharpness!
      - If native image long edge is already `<= 640`, `texture_observation` returns the exact same resolution as `observation`.

### 3. Balanced PBR Tone Mapping in Preview Scene (`examples/arkit_room/review.tscn`)
- Add `tonemap_mode = 3` (ACES Filmic in Godot 4) to `[sub_resource type="Environment" id="light"]` in `examples/arkit_room/review.tscn` (avoid enabling heavy screen-space SSAO if it could break headless/Mobile compatibility or `test_room_style.py`; verify `test_room_style.py` and `test_arkit_room_play.py` pass with zero Godot errors!).

### 4. Verification & Acceptance Criteria (`playlatch/tests/test_texture_bake.py`)
1. **Smooth vs Sharp Normal Crease Test**:
   - On a curved cylinder / gently bent surface (adjacent faces at 20°), verify `write_mesh(..., atlas_rgb=...)` produces smooth averaged vertex normals across shared vertices.
   - On a 90° box corner, verify crease splitting keeps the 90° corner faces crisp (unblended across the 90° edge).
   - Verify non-textured `write_mesh(...)` keeps exact flat face normals (byte-identical to before).
2. **High-Res `PolycamSource.texture_observation` Test**:
   - Create a synthetic 1200×800 `transforms.json` capture with a fine checkerboard pattern that aliases at 640px but resolves cleanly at 1200px; verify `observation()` stays at `<= 640` while `texture_observation()` returns full `1200×800` with accurate scaled intrinsics, and `polycam.export(..., textured=True)` bakes sharply using the high-res RGB!
3. **Real Room 41069021 Coverage Improvement Test**:
   - Verify real 41069021 room (`texture_size=1024`) baked texel coverage rises significantly over the previous 78.27% (target >= 90%!) with zero Godot 4.7.2 import/runtime errors and `matched_unique`.
4. Run:
   - `PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_texture_bake playlatch.tests.test_polycam_adapter playlatch.tests.test_room_style playlatch.tests.test_arkit_room_play`
   - `git diff --check`
5. Write `docs/tasks/WP-4C-visual_handoff.md` with exact measured before/after metrics (coverage %, bake time, smooth normal verification, high-res Polycam PSNR, test outputs).

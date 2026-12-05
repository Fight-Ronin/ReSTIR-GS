# WP-4C visual handoff

The 1024 × 1024 textured export of room 41069021 reached **96.275658% photographic coverage**, exceeding the 90% target. The HD Polycam checkerboard gained **24.507724 dB**. All 16 files in the default vertex-color export matched the pre-change package byte for byte.

## Room 41069021

Both measurements used the frozen `first` mesh, the reference selection, planar repair, and fresh temporary export directories. Coverage counts only texel centers inside UV triangles. It excludes gutter dilation. Both runs packed 1,518 charts at 56.17363517402682 px/m, with 276,371 valid texels.

| Measurement | Before | After |
|---|---:|---:|
| Fit views sampled out of 395 | 32 | 96 |
| Texels receiving strict photographic samples | 216,320 | 261,156 |
| Additional texels receiving relaxed samples | 0 | 4,922 |
| Total photographic texels | 216,320 | 266,078 |
| Photographic coverage | 78.271599% | 96.275658% |
| Texels using triangle color | 60,051 | 10,293 |
| Bake time, seconds | 1.3190602090326138 | 4.853879083006177 |
| End-to-end CLI time, seconds | 9.086605 | 12.968421 |
| Textured GLB size, bytes | 2,878,764 | 2,926,544 |

These single-run timings include rasterization, sampling, and dilation in the bake interval. The CLI interval also includes capture verification, chart packing, and publication. The new GLB was `room-8369101cd7fadb28824f.glb`. It retained 23,949 shell triangles, 51 tabletop triangles, and 54 repaired screen triangles. Source-backed transfer returned `matched_unique` for `DiningTabletop`.

## Normals, occlusion, and HD detail

- **Normals.** The GLB regression uses two triangles with a 2:1 area ratio. Across a 20° fold, the two legacy normals differed by 20.000001°. The textured corners shared the normal `(0, -0.23113202, 0.97292238)`, tilted 13.363728° toward the larger triangle. Across a 90° crease, the exported normals remained 90° apart. Both cases also passed under a reflected, nonuniform scale. Legacy float32 normals matched the flat reference exactly.
- **Occlusion.** On the crate fixture, the wall's maximum red channel was 0 in both the strict bake and a separate relaxed-only bake. Hidden wall texels kept their original triangle color. The relaxed-only fixture assigns measured depth that favors the wall, so the mesh depth test must reject foreground taps. A two-view test checked that strict color wins for either ordering of the views.
- **HD Polycam.** The same one-pixel checkerboard was baked twice through `polycam.export` with a 648 × 648 atlas. PSNR against the analytic 640 × 640 wall crop was 8.060055 dB using the standard 640 × 427 observation and 32.567779 dB using native 1200 × 800 RGB. The crop covers all 409,600 valid texels, with a 1/32-pixel horizontal sampling offset. Additional fixtures check the 1920-pixel cap, square-pixel rectification, nearest-neighbor depth registration, and exact parity for small inputs.
- **Preview.** Fresh textured previews use Godot's ACES tone mapper. The template marks that property for textured exports so the default preview retains its original bytes. Re-exporting an existing room follows the existing authored-scene preservation behavior.

## Default export compatibility

The pre-change exporter and preview at commit `91553e3` and the working tree each exported the repaired room to the same fresh path with identical arguments. Relative paths and SHA-256 digests matched for all 16 files, including the README, route, and preview.

| File | SHA-256 in both packages |
|---|---|
| `generated/room-819efa863aea1926a3ec.glb` | `819efa863aea1926a3ecb5c86d749b929f562256d2dd9a3e56deae2513f691c2` |
| `generated/layout.tscn` | `11823dfadbcb19f07483381dc28f3a4b07f64e3ae3620285d94a0a04ef3e86a1` |
| `review.tscn` | `a1542e6ffc66d71708dbac28ca9db4fe885302b874cd3fe688848f16543c7d9d` |

## Verification

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export PYTHONPATH=/private/tmp/playlatch-region-deps
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_texture_bake playlatch.tests.test_polycam_adapter playlatch.tests.test_room_style playlatch.tests.test_arkit_room_play
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest discover -v -s playlatch/tests
git diff --check
```

The prescribed five-module run completed successfully.

```text
Ran 28 tests in 89.088s
OK (skipped=2)
Godot 4.7.2.stable.official.ed1daf0bf headless import and runtime: 0 errors. ROOM_TEXTURE_OK shell=1024x1024 tabletop=res://tabletop.tres Area3D=1 trimesh=1
```

The textured runtime probe instantiated the preview, asserted the active ACES environment, and checked the shell texture, tabletop material, trigger, and collider. A separate run of the style-switch and relocated-play tests audited every headless Godot transcript with the system CA bundle configured in the temporary editor and projects. Five imports and five runtime processes exited zero with zero engine errors. The Mobile and Forward+ pixel checks skipped because their display/device probes could not start. The headless checks passed.

Full discovery included room transfer and the Godot editor plugin.

```text
Ran 145 tests in 294.867s
OK (skipped=4)
```

Two of those skips were picker browser tests. Both passed on rerun with the locally installed Node.js v24.22.3 on `PATH` (2 tests in 0.193 s). Only the two display-dependent checks remain unverified. The HD cap and rectification regression and the concurrently added textured-room upgrade regression also passed in a separate run (2 tests in 0.097 s). The HD cap test is included in the prescribed five-module result above. `git diff --check` exited zero with no output.

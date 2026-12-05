# WP-4B-uv handoff

`export-room --textured` embeds a calibrated RGB atlas in the versioned room GLB. ARKitScenes, TUM RGB-D, and Polycam support the flag and record the texture size in the reproduction command. The default atlas is 2048 × 2048. The CLI accepts sizes of 64 pixels and above.

## Real room 41069021

The verification test exported the frozen `first` mesh with the reference selection, planar repair, and a 1024 × 1024 atlas into a temporary project. The elapsed time covers the CLI call, including frozen-input verification. Core export time includes packing, baking, and publication. Bake time starts at UV rasterization and includes gutter dilation.

| Measurement | Result |
|---|---:|
| CLI wall time | 9.079826 s |
| Core export time | 3.043 s |
| Bake time | 1.5290999580174685 s |
| Fit views sampled | 32 |
| Charts | 1,518 |
| Projected texel density | 56.17363517402682 px/m |
| Packed triangle area / atlas area | 0.2628266661424232 |
| Covered texel centers / atlas pixels | 276,371 / 1,048,576 |
| Covered texels with calibrated color | 216,320 / 276,371 (78.271599%) |
| Covered texels using their triangle color | 60,051 / 276,371 (21.728401%) |
| Shell / tabletop / repaired screen triangles | 23,949 / 51 / 54 |
| GLB | `room-aedb9cc2b464158ff1a9.glb`, 2,878,764 bytes |

The GLB contained an embedded RGB PNG, a double-sided PBR material with a base color texture, and a clamped linear mipmap sampler. Every primitive used `POSITION`, `NORMAL`, and `TEXCOORD_0`. The generated layout let the imported material reach the shell. Source-backed transfer returned `matched_unique` for `DiningTabletop`.

Godot imported the temporary project from an empty cache. A separate headless process instantiated the authored scene and read the active surface material, external tabletop override, authored trigger shape, and generated static collider. Both processes exited zero with zero errors. On macOS the test points the isolated editor and runtime at the system CA bundle.

```text
Godot 4.7.2.stable.official.ed1daf0bf headless import and runtime: 0 errors. ROOM_TEXTURE_OK shell=1024x1024 tabletop=res://tabletop.tres Area3D=1 trimesh=1
```

## Synthetic measurements and compatibility

| Checkerboard measurement | Result |
|---|---:|
| Correctly oriented square centers | 16 / 16 |
| Full-wall textured PSNR | 43.202254 dB |
| Full-wall flat face-color PSNR | 10.910197 dB |
| Improvement | 32.292057 dB |
| Baked / valid texels | 16,384 / 16,384 |
| Bake time | 0.01822658395394683 s |

The checkerboard test runs the TUM CLI export with three translated cameras, including a fractional-pixel view. It decodes the embedded PNG, checks the UV at every geometry corner, and compares the entire 128 × 128 wall against the analytic target, including transitions. Each flat-color triangle uses its mean target color. The 136 × 136 atlas includes four pixels of gutter per side.

With measured depth disabled, the crate test found zero red in the wall, including its silhouette. The hidden wall retained its fallback blue. Other tests cover rejection by measured depth, visual-only backfaces, angular weighting, disconnected charts after overlap splitting, float32 rounding, uniform projected density, mirrored winding, Polycam export, and CLI minimum size.

A separate byte comparison exported the repaired real room through both the core exporter at `9409856` and the working tree, using the default vertex-color path. Both files matched exactly.

| File | SHA-256 in both exports |
|---|---|
| `room-819efa863aea1926a3ec.glb` | `819efa863aea1926a3ecb5c86d749b929f562256d2dd9a3e56deae2513f691c2` |
| `layout.tscn` | `11823dfadbcb19f07483381dc28f3a4b07f64e3ae3620285d94a0a04ef3e86a1` |

## Verification

Run from the repository root. The existing optional dependency directory enables the room-style freeze test. Python bytecode writing was disabled and generated test projects lived in temporary directories.

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
export PYTHONPATH=/private/tmp/playlatch-region-deps
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_texture_bake playlatch.tests.test_room_style playlatch.tests.test_room_revise
git diff --check
```

```text
Ran 30 tests in 52.906s

OK (skipped=2)
```

All ten texture tests ran. The two skips were the existing Mobile and Forward+ rendered-style checks. Their display/device probes exited with signal 6 before loading the room. The headless style, texture, collision, and revision checks passed. The optional freeze test emitted two scikit-image deprecation warnings.

The three additional CLI regressions for legacy export arguments, TUM routing, and Polycam routing passed in 0.491 s. `git diff --check` exited zero with no output.

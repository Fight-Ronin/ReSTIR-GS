# WP-11 handoff

`python -m playlatch rebake-ao INPUT_GLB OUTPUT_GLB` updates contact AO on `RoomShell` using physical geometry in the active scene. Both `assetize` and `assetize-room` accept `--rebake-ao` to run the bake after an upgrade and before publication.

## Measured contact AO

The synthetic test moved a 0.6 m cube two metres across a 4 m square floor. Each value is the mean exported red channel divided by 255 across the corresponding 0.6 m square footprint. Higher values indicate less occlusion.

| Footprint center | Before move | After move and rebake |
| --- | ---: | ---: |
| Old, (−1, 0, 0) m | 0.650936 | 0.996078 |
| New, (+1, 0, 0) m | 0.996078 | 0.654591 |

The 192 × 192 synthetic rebake took 0.022 s. The test confirmed byte-identical roughness and metallic channels across the atlas and preserved geometry accessors, node transforms, hierarchy, and extras.

The base-color-only export of capture 41069021 took 0.599 s to rebake at 512 × 512, covering 28,508 shell texels. Godot 4.7.2 imported the GLB and ran the headless probe with zero errors. The probe confirmed that the shell's active `StandardMaterial3D` had AO enabled and an assigned AO texture.

## Verification

The prescribed command passed all 65 tests in 108.192 s with zero skips.

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps PYTHONDONTWRITEBYTECODE=1 ${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_texture_bake.py playlatch/tests/test_assetize_loop.py playlatch/tests/test_core_scene_agnostic.py playlatch/tests/test_cli.py -v
```

## Files

- `playlatch/core/texture_bake.py` implements the world-space bake, rectangular UV rasterization, PNG embedding, and isolation of shared meshes and materials.
- `playlatch/cli.py` exposes the standalone command and the assetization flag.
- `playlatch/frontends/assetize.py` rebakes the final GLB when requested, records the AO report, and hashes the baked output before publication.
- `playlatch/tests/test_texture_bake.py` covers moved furniture, ORM preservation, CLI validation, mirrored indexed instances, rectangular maps, assetization, and Godot import.
- `docs/tasks/WP-11_handoff.md` records measurements and verification.

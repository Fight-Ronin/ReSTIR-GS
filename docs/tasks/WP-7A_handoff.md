# WP-7A handoff

`export-room --pbr-maps` enables textured export on all three adapters. The GLB embeds base color, packed AO/roughness/metallic, and tangent-space normals. Only primitives with a normal map gain a tangent accessor. A selection part marked `dynamic` carries its physics mode into glTF node extras. Explicit and default `static` selections produce identical GLBs.

## Verification

All 38 tests passed in 33.094 s, with zero skips, using the requested command and `PYTHONDONTWRITEBYTECODE=1`.

```sh
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_texture_bake.py playlatch/tests/test_core_scene_agnostic.py playlatch/tests/test_room_selection.py -v
```

| Check | Measured result |
| --- | --- |
| Synthetic 90° corner, 1024² | Mean AO was 0.678507 within 0.15 m of the intersection and 0.996375 beyond 0.6 m. PBR baking took 0.342 s including rasterization. |
| Capture 41069021, 1024² | Standalone PBR bake on the 24,000-face frozen mesh took 0.830 s including rasterization, using a uniform albedo input. |
| Capture 41069021, 512² | PBR baking after base-color baking took 0.099 s with the shared raster. Effective voxel size was 0.04304 m. |
| Godot 4.7.2, 512² export | Headless import and the GDScript probe reported zero errors. The imported `RoomShell` had a `StandardMaterial3D` with AO and normals enabled and all three texture slots populated. |
| Compatibility | Synthetic vertex-color and base-color-only GLBs each matched the pre-change room exporter byte for byte. A separate Polycam CLI export also verified all three embedded images, tangents, and the README flag. |

## Modified files

- `playlatch/core/texture_bake.py`
- `playlatch/core/room_export.py`
- `playlatch/adapters/arkitscenes.py`
- `playlatch/adapters/tum_rgbd.py`
- `playlatch/adapters/polycam.py`
- `playlatch/cli.py`
- `playlatch/tests/test_texture_bake.py`
- `docs/tasks/WP-7A_handoff.md`

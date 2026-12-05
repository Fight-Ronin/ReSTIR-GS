# WP-5A handoff

Winning external GLBs retain their primitive materials and embedded textures in the revised room. Floor healing samples registered RGB-D observations separately for each accepted floor-standing part. The prescribed tests exercised both changes through the CLI and Godot.

## External asset and floor verification

The synthetic room and external table each started with a texture at index 0. The room's original shell primitive, material, sampler, texture, image descriptor, and PNG bytes matched after the merge. Both table primitives kept their material assignments. The tabletop retained roughness 0.35, metallic factor 0.1, its checkerboard base color and its normal map. The metal supports retained base color `[0.1, 0.1, 0.12, 1.0]`, metallic factor 0.8 and roughness 0.25.

| Synthetic check | Verified result |
|---|---|
| Aligned artist asset | Quarter-turned, normalized mesh with a translated parent and a reflected, nonuniformly scaled child. Both the visual-only instance and the inactive scene were excluded. |
| Pivot and placement | glTF base-center translation approximately `[1.6, -0.75, -0.7]`. Maximum absolute world-bound error against the winning aligned triangles was `2.121e-8` m in a separate measurement of the same geometry. Source-backed transfer returned `matched_unique`. |
| Embedded base-color PNG | 87 bytes, SHA-256 `f5d1c1ae867b878c23c983c366db550ecc4d51c130bfb43b1d765a8c38635996`. |
| Embedded normal PNG | 89 bytes, SHA-256 `743219bb2e2f36bca8618bcb6c151485b8fb56bde0e3b0d750d93f76ed82bcf1`. The synthetic merge also exercised data-URI storage. Both maps matched the source bytes and decoded pixels. |
| Attributes and topology | Both interleaved normalized UV sets, smooth normals, tangent directions and handedness, and reflected indices matched their expected values. The supports received flat normals. Strip and fan cases verified winding and sparse, strided vertex colors, including alpha. |
| Material references | Shared texture references, alternate UV selection, normal scale, occlusion strength, emissive settings, alpha cutoff, double-sided rendering, and the texture-transform extension survived remapping. |
| Floor color | All six patch vertices decoded to local sRGB `[18, 219, 173]` with a different surrounding floor color and an occluding view. With only the occluded view, the sampler returned the fallback `[165, 148, 126]`. |

The merger uses the same scene traversal for scoring and export. The alignment report stores the full pre-pivot transform in `metadata.alignment.M_gltf`. To sample the floor, the upgrader projects a 5 cm band outside the rectangular patch into each observing camera and takes the per-channel median of pixels with positive measured depth within 0.10 m of the projected depth.

## Real capture 41069021

The integration test exported the frozen `first` mesh and reference selection with `--textured --texture-size 512`. It built a canonical two-material GLB with a closed tabletop fitted to the measured footprint and a narrow central post. It invoked `upgrade-room` for `DiningTabletop` with the candidate and `--heal-floor`, then published the winner through `revise-room`. The published shell atlas matched the v1 PNG byte for byte.

```text
41069021 v1=room-b441b2e974adc464e43d.glb v2=room-87cc172979a93be673b0.glb bytes=2430576 recipe=external:pbr-table@yaw180-height faces=80 score=1.8945 depth_agree=0.9641 free_space=0.029 healed_faces=2 patch_srgb=[148, 103, 57] matched_unique
Godot 4.7.2.stable.official.ed1daf0bf headless import and runtime, 0 errors. PBR_REVISION_OK shell=512x512 tabletop=8x8 normal=8x8 surfaces=2 authored_room=loaded
```

The cold import and separate runtime process both exited zero. The runtime probe checked the active shell, tabletop and support materials in the revised generated layout. It then instantiated the authored `room.tscn` and checked the active shell texture and the tabletop mesh's imported surface texture. An authored material override can still determine the tabletop's visible finish.

## Verification commands

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_upgrade playlatch.tests.test_editor_plugin playlatch.tests.test_texture_bake
git diff --check
```

```text
Ran 39 tests in 59.339s

OK
```

All four requested modules ran, with zero skips. `git diff --check` exited zero with no output. The run used the shared working tree, including concurrent changes to the transfer verifier. WP-5A edits were confined to `playlatch/core/room_upgrade.py`, `playlatch/tests/test_room_upgrade.py`, and this handoff.

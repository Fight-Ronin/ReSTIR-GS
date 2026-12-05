# WP-5D handoff

`ingest-video` now supports `--depth-backend auto|mono-sfm|stereo` and `--mono-model PATH`. Its JSON summary reports the backend used. External depth PNGs take precedence. Auto selects mono-sfm when ONNX Runtime and a local model are available and otherwise selects stereo. Explicit mono-sfm can fetch the default model and verifies its SHA-256 before installing it in the cache.

The adapter uses one CPU inference session per ingest. Each view fits `1/Z = a * prediction + b` using sparse camera-space Z, a deterministic median-pair slope estimate, and eight Huber iterations. Views with insufficient tracks borrow the median successful fit. If every fit fails, the maps contain zero depth. Reprojection into up to three neighbors removes pixels only when a neighbor measures depth and every available measurement contradicts the source.

## Replica room0 acceptance

The test encoded the first 24 sorted room0 RGB images into an MP4 and selected 20 frames at a maximum edge of 640 pixels with exhaustive matching. Both backends ran on the same input. Coverage measures nonzero pixels in the saved depth PNGs. Sparse-to-dense error measures absolute depth disagreement at projected SfM observations with valid dense depth.

| Measurement | mono-sfm | stereo |
| --- | ---: | ---: |
| Registered frames | 20/20 | 20/20 |
| Median depth coverage | 0.9936738070358759 | 0.23034003831417627 |
| Sparse-to-dense median error (m) | 0.04190627201568309 | 0.020363194820205432 |
| Sparse-to-dense samples | 8,092 | 4,324 |
| Ingest (s) | 5.892595042008907 | 4.870398583996575 |
| Freeze (s) | 1.979996 | 1.548639 |
| Export (s) | 3.085265 | 3.908628 |

Both captures passed `freeze --complete-holes --smooth 2` and `export-room --textured --texture-size 512`. The mono-sfm mesh had 24,000 faces. The test opened the 2,406,332-byte GLB, verified its UV attribute and material, and decoded its embedded 512 × 512 atlas.

## Additional 32-frame RGB check

Both backends also processed one MP4 encoded from the first 32 full-resolution room0 images. This run used 24 keyframes, a 640-pixel maximum edge, exhaustive matching, four smoothing iterations with hole completion, and a 512-pixel textured export. Both export commands succeeded, and the check verified each room scene and GLB existed.

| Measurement | mono-sfm | stereo |
| --- | ---: | ---: |
| Registered frames | 24/24 | 24/24 |
| Median depth coverage | 0.9937130402313323 | 0.24579060255820212 |
| Sparse-to-dense median error (m) | 0.052677024827283425 | 0.02119990694287388 |
| Sparse-to-dense samples | 9,101 | 5,055 |
| Ingest (s) | 15.615354625042528 | 6.444665500021074 |
| Freeze (s) | 3.502425124985166 | 1.737941375002265 |
| Export (s) | 5.495046708965674 | 3.8330983340274543 |

## Verification

```sh
export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_video_ingest playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic
git diff --check
```

The unittest command exited 0, with all three test modules exercised and no skips.

```text
Ran 33 tests in 46.565s

OK
```

`git diff --check` exited 0 with empty output. The suite covered the 25% outlier fit, contradiction-only filtering, missing-model stereo fallback, external depth precedence, and model download checksum handling. The real ingest used the cached model with ONNX Runtime 1.32.0. Its SHA-256 matched `afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c`.

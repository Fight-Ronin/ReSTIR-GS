# WP-5C handoff

`python -m playlatch ingest-video INPUT_PATH OUTPUT_DIR` converts an RGB video or photo folder into a capture that PlayLatch detects as Polycam. The command writes undistorted RGB images, millimetre depth PNGs, and a Z-up OpenCV camera-to-world pose and pinhole calibration for each registered frame. It publishes the capture after all files succeed. Use a new or empty output directory.

## Input and calibration

- Video timestamps use the selected decoded frame index divided by the source FPS. The reader uses 30 FPS when the container omits a usable rate. Photo folders use filename order and a 30 Hz timeline.
- Short captures use exhaustive matching. Above 30 frames, `auto` and `sequential` use sequential matching with overlap 10 and quadratic overlap. `--keep-sfm` retains the database, reconstructions, and undistortion workspace in `sfm/` in the original SfM units.
- By default, the 2nd–98th percentile height of the leveled sparse points sets the scale to 2.6 m. This estimates physical scale from the observed scene. Supply a measured `--scale-meters` value in metres per SfM unit for known scale. That option takes precedence over `--room-height-m`.
- Stereo compares both disparity directions, fuses consistent neighbor estimates, and checks the resulting depths by reprojection into neighboring cameras. A zero pixel marks missing depth. The sparse-to-dense error measures agreement at visible SfM tracks in the same estimated scale.
- `--depth-dir` accepts aligned, single-channel 16-bit PNGs in millimetres. Supply a complete set matching either the source photo stems, source video indices (`frame_0000` etc.), or extracted frame stems. These maps must correspond to the undistorted RGB field of view. The adapter resizes them with nearest-neighbor sampling and preserves their values.

## Verification

The RGB-only acceptance fixture encoded the first 24 filename-sorted Replica room0 images into an actual MPEG-4 video using OpenCV. The fallback renders 24 views of independently textured room surfaces at different depths. Both used `--max-frames 20 --max-edge 640 --matcher exhaustive`, auto-format freeze with `--complete-holes --smooth 2`, and auto-format textured export at 512 px. Each run decoded the embedded GLB texture and checked its size and material binding.

| Metric | Replica room0 MP4 | Synthetic room MP4 |
| --- | ---: | ---: |
| Registered / extracted | 20 / 20 (100%) | 20 / 20 (100%) |
| Nonempty uint16 depth PNGs | 20 | 20 |
| Median fraction of pixels with depth | 0.23034003831417627 | 0.43932874882016204 |
| Applied scale (m/SfM unit) | 0.14477407136590886 | 0.10129021062428752 |
| Median absolute sparse-to-dense error (m) | 0.020363194820205432 | 0.00879307006747232 |
| Sparse-to-dense comparisons | 4,324 | 55,880 |
| Ingest elapsed (s) | 5.007833582989406 | 24.690082916989923 |
| Freeze wall time (s) | 1.415616 | 1.543304 |
| Textured export wall time (s) | 3.572809 | 3.361890 |
| Frozen faces | 23,999 | 13,587 |
| GLB size (bytes) | 2,405,728 | 1,488,708 |
| Embedded atlas size (bytes) | 100,499 | 183,030 |

The synthetic fallback ran separately with the Replica fixture path set to an absent path in memory. Its end-to-end test completed in 30.013 s. The external-depth CLI test registered 12/12 synthetic photos, preserved a different 16-bit value and zero region in each resized map, and measured median coverage of 0.7492163009404389 with explicit scale 0.25. Ingestion took 9.695557459024712 s. The test makes any stereo call fail to verify the bypass.

The blur test recovered the original sharp frame in all eight buckets, including when the container's frame count was missing or incorrect. Those cases also verified the 30 FPS fallback.

## Additional integration checks

- A 32-frame Replica MP4 exercised sequential matching. All 32 frames registered in 8.357264709018636 s of ingestion. Median coverage was 0.2129245036572623 and the median sparse-to-dense error was 0.021454830173550654 m over 6,335 observations. Freeze with four smoothing iterations took 1.912809 s and produced 24,000 faces. Textured export at the default 2,048 px took 8.736300 s. Godot 4.7.2 completed `open-room --import-only` in 2.113455 s and wrote one imported GLB scene.
- A separate 20-frame Replica run exercised the picker after four smoothing iterations. Its HTTP state and save requests both returned 200 over the repository's socket-pair transport. The sandbox restricts TCP listeners. The picker exposed 14 fit frames and saved a 6,001-face selection. Textured export reproduced all 6,001 selected faces and 17,998 shell faces.
- The analytic stereo test projected a plane at 2.6 m into four signed horizontal and vertical baselines, including camera rotation. Each recovered depth map covered more than 15% of the image and had less than 5 cm median absolute axial-depth error.

## Verification commands

The run used the local repair virtual environment with OpenCV 5.1.0 and CPU pycolmap 4.2.1. Test captures, models and Godot projects used temporary directories. Python bytecode writes were disabled.

```sh
export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_video_ingest playlatch.tests.test_cli playlatch.tests.test_polycam_adapter
git diff --check
```

Final unittest output (exit 0):

```text
Ran 29 tests in 30.596s

OK
```

The existing scikit-image marching-cubes dependency emitted two NumPy deprecation warnings. `git diff --check` exited 0 with no output.

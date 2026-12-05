# WP-5C: Generic Phone Video / Photo Folder to Calibrated RGB-D Ingestion (`ingest-video`)

## Goal
Eliminate the iPhone LiDAR hardware requirement by adding a 100% generic, scene-agnostic `ingest-video` command (`playlatch/adapters/video_ingest.py` + `playlatch/cli.py`) that converts **any smartphone video (`.mp4`/`.mov`/`.mkv`, e.g., Samsung Android, Pixel, iPhone) or folder of photos** into a standard PlayLatch `transforms.json` + `images/` + 16-bit metric `depth/` capture directory — ready to run directly through `freeze --complete-holes --smooth 4 -> pick-room -> export-room --textured -> open-room` with **zero changes to `playlatch/core/`**.

## Owned Files (ONLY touch these files)
- `playlatch/adapters/video_ingest.py` (NEW)
- `playlatch/cli.py`
- `playlatch/tests/test_video_ingest.py` (NEW)
- `docs/tasks/WP-5C_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/arkitscenes.py`, `playlatch/adapters/tum_rgbd.py`, `playlatch/adapters/polycam.py`, `playlatch/adapters/__init__.py`
- `examples/*`
- `playlatch/README.md` (Head Coach will update after parallel merge)

## Technical Specification

### 1. Environment & Dependencies (Already Installed Locally)
- Do NOT require `ffmpeg`, CUDA, PyTorch, or external CLI binaries!
- Use ONLY packages already installed in `${TMPDIR%/}/playlatch-repair-venv/bin/python`:
  - `cv2` (OpenCV 5.1.0: `cv2.VideoCapture`, `cv2.Laplacian`, `cv2.stereoRectify`, `cv2.StereoSGBM`, `cv2.remap`)
  - `pycolmap` (4.2.1 CPU build: `extract_features`, `match_sequential`, `match_exhaustive`, `incremental_mapping`, `undistort_images`)
  - `numpy`, `scipy`, `PIL`

### 2. Modular Ingestion Pipeline (`playlatch/adapters/video_ingest.py`)
Implement a clean, modular, deterministic pipeline with function entry point `ingest_video(input_path, output_dir, *, max_frames=48, max_edge=960, matcher="sequential", scale_meters=None, room_height_m=2.6, depth_dir=None, keep_sfm=False) -> dict`:

1. **Frame Extraction & Sharpness Selection (`extract_keyframes`)**:
   - Accept either a video file (`.mp4`, `.mov`, `.mkv`, `.avi`, `.m4v` via `cv2.VideoCapture`) OR a directory of image files (`.jpg`, `.jpeg`, `.png`, sorted by filename).
   - For videos: partition total frames into `max_frames` uniform time buckets (if total frames > `max_frames`) and pick the **sharpest frame in each bucket** (highest Laplacian variance `cv2.Laplacian(gray, cv2.CV_64F).var()`) so motion-blurred frames from handheld phone pans are automatically rejected! Preserve original timestamps in seconds (`frame_idx / fps`, defaulting to `30.0` fps if metadata is missing).
   - Resize frames proportionally if `max(w, h) > max_edge` (keeping aspect ratio clean) and save as clean `images/frame_0000.jpg` (or `.png`).
   - Validate at least 5 frames are extracted; raise clear `ValueError` otherwise.

2. **CPU SfM Camera Calibration & Pose Recovery (`run_sfm`)**:
   - Run `pycolmap.extract_features` (single shared camera `SIMPLE_RADIAL` or `PINHOLE` for a single phone video, CPU mode `device=pycolmap.Device.cpu`).
   - Run `pycolmap.match_sequential` (for video sequences, with `overlap=10` and `quadratic_overlap=True` when available) or `pycolmap.match_exhaustive` (when `matcher="exhaustive"` or `<= 30` frames so short loops close tightly!).
   - Run `pycolmap.incremental_mapping`, pick the largest registered `Reconstruction` (by number of registered images). Require at least 5 registered images.
   - Run `pycolmap.undistort_images` so all output RGB images are **exact distortion-free pinhole images** with exact `fl_x, fl_y, cx, cy, w, h`!

3. **Gravity / Z-Up Leveling & Metric Scale Calibration (`align_and_scale_poses`)**:
   - Align the arbitrary COLMAP world frame into a clean **Z-up** world frame:
     - Estimate the dominant vertical axis from the camera up-vectors (mean `-R_c2w[:, 1]` across all registered cameras, since OpenCV camera `-Y` points up when holding a phone normally!) and rotate the reconstruction so that average camera-up aligns with `+Z`!
   - Apply metric scale cleanly:
     - If `scale_meters` (explicit float > 0) is provided: multiply all translations and 3D points by `scale_meters`.
     - Else if `room_height_m` (default `2.6`) is provided and sparse 3D points span nonzero Z: compute robust 2nd–98th percentile Z span of filtered sparse 3D points and scale so `z_span == room_height_m` (clamping degenerate spans cleanly).
     - Record `scale_applied` and `scale_mode` in the returned summary JSON.

4. **CPU Calibrated Multi-View Rectified Stereo Depth (`estimate_depth_maps`)**:
   - If `--depth-dir` is supplied by the user (e.g., precomputed 16-bit depth PNGs from Depth Pro / Depth Anything V2 matching image stems): validate, resize nearest-neighbor to undistorted image size, and copy into `output_dir/depth/`.
   - Otherwise, compute clean metric depth PNGs (`uint16`, `depth_scale = 0.001` = millimetres, `0` for uncertain/missing) on CPU from the calibrated undistorted images + SfM poses:
     - For each registered frame `i`, select its best `K` (e.g. `2`–`4`) neighbor frames by baseline-to-scene-depth ratio (`0.03 <= baseline / median_depth <= 0.35`) and viewing-direction overlap (`dot(fwd_i, fwd_j) >= 0.70`), so pure-rotation frames are skipped and well-conditioned stereo baselines are chosen!
     - For each valid neighbor pair `(i, j)`:
       - Use `cv2.stereoRectify` + `cv2.initUndistortRectifyMap` + `cv2.remap` to rectify the pair at a fast working resolution (e.g. long edge `<= 480` px for crisp ~0.08 s/pair CPU speed!).
       - Run **Left-Right Consistency Checked `cv2.StereoSGBM`** (compute both left-to-right and right-to-left disparity; reject pixels where `|d_L(x) + d_R(x - d_L(x))| > 1.5` px or `d <= 0` — strictly preferring `0` / missing depth over noisy hallucinated spikes!).
       - Convert valid disparity to metric depth `z = f_rect * baseline / disp`, warp back from rectified coordinates into frame `i`'s exact undistorted pinhole pixel coordinates!
     - Fuse depth estimates across the `K` neighbors for frame `i` using **multi-pair consistency** (when >= 2 pairs observe a pixel, keep pixels where estimates agree within 10% and take the median; filter out depths outside `[0.2 m, 12.0 m]`).
     - Also optionally anchor/validate against frame `i`'s visible COLMAP sparse 3D points (and record sparse-vs-dense median agreement error in metrics!).
     - Save as `uint16` PNG (`np.rint(depth_m * 1000).clip(0, 65535).astype(np.uint16)`).

5. **Standard PlayLatch Output (`transforms.json`)**:
   - Write `output_dir/transforms.json` with:
     - `coordinate_convention: "opencv"`
     - `depth_scale: 0.001`
     - Per-frame `file_path`, `depth_file_path`, `timestamp`, `fl_x`, `fl_y`, `cx`, `cy`, `w`, `h`, `transform_matrix` (4×4 camera-to-world).
   - Must load cleanly via `playlatch.adapters.polycam.PolycamSource(output_dir)` AND pass `playlatch freeze` + `playlatch export-room --textured` with `--format auto`!

### 3. CLI Wiring (`playlatch/cli.py`)
- Add subcommand `ingest-video`:
  - `python -m playlatch ingest-video INPUT_PATH OUTPUT_DIR [--max-frames 48] [--max-edge 960] [--matcher auto|sequential|exhaustive] [--scale-meters FLOAT] [--room-height-m 2.6] [--depth-dir DIR] [--keep-sfm]`
  - Prints JSON summary (`frames_extracted`, `frames_registered`, `depth_frames`, `median_depth_coverage`, `scale_applied`, `output_dir`, `elapsed_s`) to stdout.

### 4. Verification & Acceptance Criteria (`playlatch/tests/test_video_ingest.py`)
1. **Keyframe Blur Rejection Unit Test**:
   - Create a synthetic video via `cv2.VideoWriter` alternating sharp textured frames and Gaussian-blurred frames; verify `extract_keyframes` picks the sharp frames from each bucket.
2. **Real Video (`mp4`) -> `ingest-video` -> `PolycamSource` -> `freeze` -> `export-room --textured` End-to-End Test**:
   - Build a real `.mp4` video from 24 consecutive/spaced **Replica `room0`** frames (if `outputs/playlatch/replica-room0/images` is available locally, OR synthesize a rich multi-textured 3D room sequence rendered with OpenCV if absent so the test ALWAYS runs even in clean CI!).
   - Run `python -m playlatch ingest-video <video.mp4> <out_dir> --max-frames 20 --max-edge 640 --matcher exhaustive` (pure RGB video input — **NO depth input supplied!**).
   - Verify:
     - `pycolmap` registers `>= 15` frames and writes valid `transforms.json` + undistorted `images/` + non-empty `uint16` `depth/` PNGs (`median_depth_coverage > 0.10`).
     - `PolycamSource(out_dir)` opens it via `--format auto`, `freeze --complete-holes --smooth 2` produces a non-empty mesh, and `export-room --textured --texture-size 512` exports a valid Godot room GLB with embedded texture!
3. **External `--depth-dir` Pass-Through Test**:
   - Verify `--depth-dir` cleanly bypasses stereo estimation and registers user-supplied 16-bit depth PNGs.
4. Run:
   - `PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_video_ingest playlatch.tests.test_cli playlatch.tests.test_polycam_adapter`
   - `git diff --check`
5. Write `docs/tasks/WP-5C_handoff.md` with exact measured timings, registration rates, depth coverage, and verification outputs.

# WP-6C: Reproducible Cross-Modal PlayLatch Benchmark & Verification Suite (Direction B)

## Goal
Build a single, reproducible, zero-hardcoding benchmark runner (`playlatch/checks/benchmark_suite.py`) that measures PlayLatch end-to-end across **all 4 real capture modalities** and **all 3 core pillars**, writes machine-readable JSON + formatted Markdown report + visual contact-sheet PNGs (to `--output-dir`), and produces the formal baseline report `docs/baselines/playlatch_cross_modal_benchmark.md` with 100% freshly measured numbers.

## Owned Files (ONLY touch these files)
- `playlatch/checks/benchmark_suite.py` (NEW)
- `playlatch/tests/test_benchmark_suite.py` (NEW)
- `docs/baselines/playlatch_cross_modal_benchmark.md` (NEW)
- `docs/tasks/WP-6C_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/*`
- `playlatch/frontends/*`
- `playlatch/cli.py`
- `examples/*`
- `pyproject.toml`

## Technical Specification

### 1. Reproducible Benchmark Runner (`playlatch/checks/benchmark_suite.py`)
CLI entry point: `python -m playlatch.checks.benchmark_suite --output-dir DIR [--report-md PATH] [--texture-size 1024] [--skip-transfer] [--modalities arkit tum replica video_stereo video_mono]`

Must measure **3 pillars** cleanly, gracefully marking any unavailable local dataset as `"skipped"` (with exact reason) instead of crashing on remote hosts, while running ALL available modalities locally:

1. **Pillar 1 — Multi-Modal Capture Ingestion, Reconstruction & Texture Baking 2.0**:
   - **ARKitScenes `41069021`** (`outputs/playlatch/route-trial/41069021/raw`, `256×192` iOS LiDAR):
     - Run **Baseline** (`freeze` default + `export-room` untextured vertex colors) AND **Full 2.0** (`freeze --complete-holes --complete-planes --smooth 4` + `export-room --repair --textured --exposure-align --inpaint-unbaked --texture-size 1024` + Godot 4.7.2 cold `--import-only`).
   - **TUM RGB-D `freiburg1-room`** (`outputs/playlatch/freiburg1-room/source/room.tgz`, `640×480` Kinect; use `max_seconds=3.0` or standard freeze for fast reproducible benchmark):
     - Run `freeze --complete-holes --complete-planes --smooth 4` + `export-room --textured --exposure-align --inpaint-unbaked --texture-size 1024` + Godot 4.7.2 cold `--import-only`.
   - **Meta AI Replica `room0`** (`outputs/playlatch/replica-room0`, `1200×680` HD `transforms.json` + metric depth via `polycam` adapter):
     - Run `freeze --complete-holes --complete-planes --smooth 4` + `export-room --textured --exposure-align --inpaint-unbaked --texture-size 1024` + Godot 4.7.2 cold `--import-only`.
   - **Pure RGB Phone Video (`.mp4` encoded directly from 32 Replica `room0` RGB frames with ALL depth & poses discarded!)**:
     - Run **`ingest-video --depth-backend stereo`** AND **`ingest-video --depth-backend mono-sfm`** (`--max-frames 24 --max-edge 640 --room-height-m 2.75`), followed by `freeze --complete-holes --complete-planes --smooth 4` + `export-room --textured --texture-size 1024` + Godot 4.7.2 cold `--import-only`!
   - Record per modality: `source_resolution`, `frames_registered` / `fit_frames`, `ingest_s`, `median_depth_coverage`, `sparse_dense_median_error_m`, `freeze_s`, `faces`, `export_s`, `bake_s`, `valid_texels`, `baked_texels`, `photo_coverage_pct`, `glb_bytes`, `godot_import_ok`, `godot_import_errors`.
   - Save a clean visual contact sheet PNG into `output_dir/atlases_summary.png` comparing decoded embedded UV atlases across modalities (do NOT commit binary PNGs into git; keep them in `--output-dir`!).

2. **Pillar 2 — Cross-Topology Edit Transfer Benchmark (`room_transfer`)**:
   - Invoke the existing `playlatch.checks.check_room_transfer` benchmark (or run its exact 15 perturbations across `41069021` + `42445991`: S/L/R/D/M × 3 targets = 15 cases) and parse/summarize exact comparison metrics:
     - **Exact-ID Baseline** vs **PlayLatch Source-Backed Transfer**:
       - Pass rate on S/L/R/D/M
       - Rename recovery (`R`: 0/3 baseline vs 3/3 PlayLatch)
       - Split confirmation safety (`D`: silent partial paint in baseline vs explicit `matched_split` pending confirmation in PlayLatch)
       - Merge zero-spill blocking (`M`: `23,949` / `23,714` shell faces corrupted by baseline vs `0` shell faces spilled by PlayLatch!)
       - Median replay time (seconds).

3. **Pillar 3 — Closed-Loop Automated Assetization & Multi-Round Diagnostic Self-Repair (`assetize-room` + Verifier 2.0)**:
   - Run `playlatch.frontends.assetize.assetize_room` on a fresh temp exported textured `41069021` room (`--texture-size 512`) with a generic 2-round self-repairing `CommandCandidateProvider` (Round 1 obstructed overhang -> Verifier 2.0 rejects with 3D violation centroid & red/green diagnostic strip -> Round 2 reads feedback JSON and repairs -> Verifier 2.0 accepts -> auto HD UV re-bake 1024×1024 -> `--publish` -> Godot 4.7.2 cold reopen verifying `0 errors`, `shell` texture, `table` rebaked texture, `tabletop.tres`, and live `Area3D` trigger!).
   - Record Round 1 vs Round 2 metrics (`status`, `score`, `depth_agree_ratio`, `silhouette_iou`, `tot_fs_violation_ratio`, `ext_fs_violation_ratio`, `healed_floor_faces`, `rebaked_parts`, `published`, `godot_cold_reopen_ok`).

4. **Outputs**:
   - Write `output_dir / "benchmark.json"` (full structured JSON).
   - Write formatted Markdown report to `--report-md` (or `output_dir / "benchmark.md"`) with clean tables, hardware/environment metadata from `playlatch doctor --json` (Python, OS, Godot, Blender, pycolmap, onnxruntime), exact reproduction commands, and honest caveats!

### 2. Fast Unit Tests (`playlatch/tests/test_benchmark_suite.py`)
- Test `render_markdown(results)` produces valid tables and handles skipped modalities cleanly.
- Test `run_benchmark` with missing data paths gracefully records `"status": "skipped"` without crashing and writes valid `benchmark.json` + Markdown report.
- Test CLI flag parsing (`--output-dir`, `--report-md`, `--modalities`).

### 3. Real Benchmark Run & Report Artifact
- Run the FULL real benchmark locally into a temp output directory (e.g. `/tmp/playlatch-benchmark-run`), writing the formal report to `docs/baselines/playlatch_cross_modal_benchmark.md`!
- Verify `playlatch/tests/test_benchmark_suite.py` and `git diff --check` pass cleanly!
- Write `docs/tasks/WP-6C_handoff.md` summarizing the exact command run, wall times, and key numbers.

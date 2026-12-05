# WP-5D: Minimal ONNX SfM-Anchored Dense Depth Backend (`mono-sfm`) for `ingest-video`

## Goal
Fix sparse white-wall/ceiling/furniture holes in `ingest-video` with the **most minimal and clean** design possible:
- Add a lazy-imported `onnxruntime` + **Depth Anything V2 Small ONNX** (`~95 MB` single file, CPU `~85 ms/frame`, zero PyTorch/CUDA/Transformers!) depth backend (`--depth-backend auto|mono-sfm|stereo`, `--mono-model PATH`) inside `playlatch/adapters/video_ingest.py`.
- Align each frame's dense relative inverse-depth prediction directly to `pycolmap`'s calibrated sparse 3D tracks via a **robust 2-parameter affine fit (`1/Z = a * d_mono + b`)** + light contradiction-only multi-view consistency filtering.
- Keep the existing `stereo` backend cleanly as a zero-ML fallback and keep `playlatch/core/*` 100% untouched.

## Owned Files (ONLY touch these files)
- `playlatch/adapters/video_ingest.py`
- `playlatch/cli.py`
- `playlatch/tests/test_video_ingest.py`
- `docs/tasks/WP-5D_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/arkitscenes.py`, `playlatch/adapters/tum_rgbd.py`, `playlatch/adapters/polycam.py`, `playlatch/adapters/__init__.py`
- `examples/*`
- `playlatch/README.md` (Head Coach will update after verification)

## Technical Specification

### 1. Minimal Lazy ONNX Monocular Depth (`playlatch/adapters/video_ingest.py`)
- Constants:
  - `MONO_MODEL_URL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model.onnx"`
  - `MONO_MODEL_SHA256 = "afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c"`
  - `MONO_MODEL_CACHE = Path.home() / ".cache/playlatch/depth_anything_v2_vits.onnx"`
- **Strictly lazy import**: Never import `onnxruntime` at module top level; import it only inside `_mono_session(...)`.
- **Backend selection (`depth_backend="auto"`, `mono_model=None`)**:
  - If `depth_dir is not None`: use external depth maps (`depth_backend_used = "external"`).
  - If `depth_backend == "stereo"`: use existing `_stereo_maps` (`depth_backend_used = "stereo"`).
  - If `depth_backend == "mono-sfm"`:
    - Require `onnxruntime` (raise clear `RuntimeError("mono-sfm requires onnxruntime: pip install onnxruntime")` if missing).
    - Resolve model path: explicit `mono_model` if provided, else `MONO_MODEL_CACHE` (if missing, download from `MONO_MODEL_URL` to a temp file, verify `MONO_MODEL_SHA256`, and atomically rename to `MONO_MODEL_CACHE`; use `cafile="/etc/ssl/cert.pem"` if present on macOS so Blender's bundled Python SSL works cleanly!).
  - If `depth_backend == "auto"`:
    - Check if `onnxruntime` is importable AND (`mono_model` is provided or `MONO_MODEL_CACHE.is_file()`).
    - If YES -> use `mono-sfm` (`depth_backend_used = "mono-sfm"`).
    - If NO -> cleanly fall back to `_stereo_maps` (`depth_backend_used = "stereo"`).
- **Fast CPU ONNX Inference (`_predict_mono_inv_depth`)**:
  - Create `ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])` ONCE for the whole ingest run! (CPUExecutionProvider runs ~85 ms/frame on Apple Silicon vs 1.2s with CoreML graph fragmentation, and works cleanly everywhere.)
  - Resize RGB preserving aspect ratio with long edge `518`, rounding both dimensions to multiples of `14`:
    `scale = 518 / max(h, w)`, `nh = max(14, round(h * scale / 14) * 14)`, `nw = max(14, round(w * scale / 14) * 14)`.
  - Normalize with ImageNet mean `[0.485, 0.456, 0.406]` and std `[0.229, 0.224, 0.225]`, run `session.run(None, {input_name: tensor})[0][0]`, and linearly resize back to `(w, h)`.

### 2. Robust SfM-Anchored Affine Alignment (`align_mono_inv_depth`)
- Expose a clean pure-NumPy helper `align_mono_inv_depth(pred, sparse_uv, sparse_z)` (easy to unit test directly!):
  - Filter `sparse_z > 0.1` and valid pixel coords inside `pred.shape`.
  - Sample `d = pred[v, u]` and target `y = 1.0 / sparse_z`.
  - Solve robust 2-parameter affine fit `y ≈ a * d + b` with `a > 0`:
    - Use deterministic IRLS Huber weighting (or deterministic median-pair / RANSAC seed + Huber IRLS on `[d, 1] -> y` for 8 iterations, rejecting outliers with relative depth residual > 25%) so gross SfM outliers cannot corrupt `a, b`!
    - Return `(a, b, inlier_ratio)` (or `None` if fewer than 8 valid points or `a <= 0`).
- Apply per-frame alignment across all registered views:
  - If a frame fails to have >= 12 valid SfM points (rare edge frame), borrow the median `(a, b)` of successfully aligned views.
  - Convert `inv_z = a * pred + b`; set `depth_m = np.where((inv_z > 1/12.0) & (inv_z < 1/0.2), 1.0 / np.maximum(inv_z, 1e-6), 0.0)`.
- **Contradiction-Only Multi-View Consistency Filter**:
  - For each view `i`, select up to 3 overlapping neighbor views `j` (highest viewing-direction cosine `dot(fwd_i, fwd_j) >= 0.5` with nonzero camera separation).
  - Project view `i`'s depth pixels into each neighbor `j`:
    - Count `in_frustum` (pixels landing inside `j` with `Z_proj > 0.2` and `depth_j[v, u] > 0`) and `supported` (`abs(depth_j[v, u] - Z_proj) <= max(0.10, 0.15 * Z_proj)`).
    - **Keep** pixels where `in_frustum == 0` (single-view edge, don't carve holes!) OR `supported >= 1` (agrees with at least one neighbor!). Discard only active contradictions (`in_frustum >= 1` and `supported == 0`).
  - Save as `uint16` millimetre PNG (`np.rint(depth_m * 1000).clip(0, 65535).astype(np.uint16)`).
  - Include `"depth_backend": depth_backend_used` in `estimate_depth_maps` / `ingest_video` returned dict.

### 3. CLI Wiring (`playlatch/cli.py`)
- Add `--depth-backend` (`choices=("auto", "mono-sfm", "stereo")`, `default="auto"`) and `--mono-model` (`type=Path`, `default=None`) to `ingest-video` and pass them through to `ingest_video(...)`.

### 4. Verification & Acceptance Criteria (`playlatch/tests/test_video_ingest.py`)
1. **Pure-NumPy Robust Affine Alignment Test (`test_align_mono_inv_depth_robust_to_outliers`)**:
   - Synthesize inverse depth `d` with ground-truth `a=0.12, b=0.15` plus 25% gross outliers; verify `align_mono_inv_depth` recovers `a` and `b` within `1%` relative error.
2. **Real Replica `room0` Pure-RGB MP4 with `mono-sfm` Test**:
   - Skip cleanly if `onnxruntime` or `MONO_MODEL_CACHE` is absent; on this machine BOTH are installed!
   - Run `ingest-video` with `--depth-backend mono-sfm --max-frames 20 --max-edge 640 --matcher exhaustive` on the Replica `room0` RGB-only MP4.
   - Assert:
     - `depth_backend == "mono-sfm"`
     - `frames_registered >= 18`
     - **`median_depth_coverage >= 0.75`** (huge jump over `0.15`–`0.23` stereo!)
     - **`sparse_dense_median_error_m <= 0.10`**
     - `freeze --complete-holes --smooth 2` + `export-room --textured --texture-size 512` succeeds cleanly!
3. **Fallback & CLI Routing Tests**:
   - Verify `--depth-backend stereo` still runs stereo and reports `depth_backend == "stereo"`.
   - Verify `--depth-dir` still bypasses both backends and reports `depth_backend == "external"`.
   - Verify `depth_backend="auto"` falls back cleanly to `"stereo"` when model file is missing.
4. Run:
   - `PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_video_ingest playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic`
   - `git diff --check`
5. Write `docs/tasks/WP-5D_handoff.md` with exact measured coverage, sparse-dense error, runtime, and verification output.

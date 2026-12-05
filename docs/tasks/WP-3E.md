# Task Card: WP-3E — iPhone Polycam Raw 与通用 `transforms.json` + Depth 适配器（`adapters/polycam.py`）

## Context
- 项目主线：`3 -> 2 -> 1` → Stage 3 现实采集入口拓展，最新提交 `32704ad`。
- 现状：`playlatch/adapters/` 已支持学术数据集 `arkitscenes` 与机器人基准 `tum_rgbd`，但普通开发者拿着 iPhone Pro 实拍房间时，最常用的标准导出格式是 **Polycam Raw Data Export**（`keyframes/{images,depth,confidence,cameras}`）或通用 **Nerfstudio / COLMAP `transforms.json` + depth 目录**。
- 目标：**一字不改 `playlatch/core/`**，新增 `playlatch/adapters/polycam.py` 同时支持这两种标准实拍目录结构，并通过 `--format auto|arkit|tum|polycam` 接入全部 6 条核心 CLI 命令，成为 `core/` 通用性的第 3 套真实数据格式实证。

## Owned Files (只能创建或修改以下文件)
- `playlatch/adapters/polycam.py`（新建：Polycam Raw + `transforms.json`/depth `CaptureSource` 实现及 `freeze`/`score`/`pick`/`export`/`match_room_glb`/`revise_room`）
- `playlatch/adapters/__init__.py`（扩展 `detect_format` 与 `get_adapter` 支持 `polycam`）
- `playlatch/cli.py`（将 `--format` 可选值扩展为 `("auto", "arkit", "tum", "polycam")`，保持其余参数与 `open-room` 完全不变）
- `playlatch/README.md`（补充 `--format polycam` 与 Polycam / `transforms.json` 目录格式说明）
- `playlatch/tests/test_polycam_adapter.py`（新建：覆盖 Polycam Raw 目录与 `transforms.json`+depth 目录两种输入格式的坐标变换/内参/置信度过滤、自动格式探测、完整 `freeze -> score -> pick -> export -> match -> revise` 闭环）
- `playlatch/tests/test_cli.py`（补充 `--format polycam` 与 `auto` 识别路由测试）
- `docs/tasks/WP-3E_handoff.md`（新建）

## Do NOT Touch
- **绝对禁止修改 `playlatch/core/*`（零行改动！）**。
- 禁止修改 `playlatch/adapters/{arkitscenes,tum_rgbd}.py`、`examples/*`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/{test_core_scene_agnostic,test_pick_room,test_room_revise,test_room_style,test_room_transfer,test_tum_adapter,test_wp2c_trial}.py`、`outputs/`。

## Requirements
1. **Polycam Raw & `transforms.json` 适配器（`playlatch/adapters/polycam.py`）**：
   - 自动识别并支持以下两种标准目录结构（及含单一根目录的 `.zip` 压缩包，可选或优先目录）：
     1. **Polycam Raw Data Export**：
        - `keyframes/images/<id>.jpg|png`（也兼容 `keyframes/corrected_images/` 优先）
        - `keyframes/depth/<id>.png`（16-bit 毫米深度 `uint16 * 0.001` 米，自动将深度图最近邻缩放对齐到 RGB 尺寸，或将 RGB 缩放至统一分辨率并同步按比例缩放内参 `fx, fy, cx, cy` 以满足方形像素与一致分辨率要求！）
        - `keyframes/confidence/<id>.png`（可选；若存在，默认过滤仅保留高置信度 `== 2`；支持 `filter_confidence=False` 用于 `match_room_glb`/`revise_room` 证据读取）
        - `keyframes/cameras/<id>.json`（标准 Polycam JSON：含 `fx, fy, cx, cy, width, height, timestamp` 以及 `t_00..t_23` 3×4 ARKit camera-to-world 矩阵，其中相机局部坐标系为 OpenGL/ARKit `+X 右, +Y 上, -Z 前`，必须正确转换到 `core.capture.ViewObservation` 的 OpenCV 相机约定 `+X 右, +Y 下, +Z 前` 即 `diag(1, -1, -1, 1) @ inv(cam_to_world_gl)`，并把世界坐标系与 `capture_to_gltf` 正确对齐，确保重投影误差为 0！）
     2. **通用 Nerfstudio / COLMAP+Depth `transforms.json` 目录**：
        - 根目录含 `transforms.json`（顶层或单帧含 `fl_x, fl_y, cx, cy, w, h`，可选 `depth_scale` 默认 `0.001`、`coordinate_convention` 默认 `"opengl"` 也支持 `"opencv"`；`frames[]` 每项含 `file_path`、`depth_file_path`、`transform_matrix` 4×4 `cam_to_world` 矩阵与可选 `timestamp`）；
        - 当存在非方形像素（`fx != fy`）时，重采样/校正至方形像素网格以完全兼容 `core.room_export.export`。
   - `PolycamSource` 实现标准 `CaptureSource` 协议（`capture_to_gltf`、`registered_stamps()`、`observation(stamp)`，返回 `ViewObservation`），并在 `filter_confidence=True/False` 下行为清晰一致。
   - 暴露与其他适配器完全同构的 6 个入口：`freeze(folder, output, *, complete_holes=False, smooth_iters=0)`、`score`、`pick`、`export`、`match_room_glb`、`revise_room`（`ROOM_PREFIX = "polycam"`，复用 `playlatch.core.*` 与 `examples/arkit_room` 模板）。

2. **统一格式自动探测与 CLI 接入（`adapters/__init__.py` + `cli.py` + `playlatch/README.md`）**：
   - `detect_format(raw_path)` 新增识别：
     - 若存在 `(path / "keyframes" / "cameras").is_dir()` 或 `(path / "transforms.json").is_file()` → 返回 `"polycam"`；
   - `get_adapter("polycam", ...)` 延迟导入 `playlatch.adapters.polycam`；
   - `cli.py` 扩展 `--format choices=("auto", "arkit", "tum", "polycam")`，不破坏已有任何参数或测试；
   - 更新 `playlatch/README.md` 补充 Polycam Raw 与 `transforms.json`+depth 使用示例。

3. **严谨测试（`test_polycam_adapter.py` + `test_cli.py`）**：
   - **`test_polycam_adapter.py`**（零外部数据依赖）：
     - 构造真实的 **Polycam Raw 目录**（`keyframes/{images,depth,confidence,cameras}`，使用真实的 ARKit/OpenGL `t_00..t_23` 旋转+平移矩阵与不同分辨率 depth PNG + confidence PNG），验证：
       1. 坐标转换与 3D 反投影 + 跨帧重投影精确吻合（像素误差 `< 1e-4`）；
       2. `confidence != 2` 过滤在默认观测生效、而在 `filter_confidence=False` 下保留全部深度；
       3. `detect_format` 准确识别为 `"polycam"`；
       4. 端到端跑通 `polycam.export`（经由 `fuse_depth` 网格）、`SelectionSession` 预览与保存、`polycam.match_room_glb`（`R` 改名返回 `matched_unique`、`M` 合并拦截）、`polycam.revise_room` 发布；在带可选 `skimage`/`fast_simplification` 依赖时同时跑通 `polycam.freeze` + `polycam.score`！
     - 构造真实的 **Nerfstudio `transforms.json` + depth 目录**（覆盖 OpenGL 矩阵与非方形像素重采样），验证 `detect_format == "polycam"`、坐标反投影与 `room_export.export` 通过。
   - **`test_cli.py`**：新增 `--format polycam` 与 `auto` 自动分派到 `polycam` 适配器的 CLI 路由测试。

## Verification (运行并如实贴入 `docs/tasks/WP-3E_handoff.md`)
1. `PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_polycam_adapter playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic`
2. 校验 `git diff playlatch/core/` 为空（零修改 `core/`，注意并发窗口内若其它 WP 修改了 `core/`，请用 `git status --short` 确认本 WP 自身未修改 `playlatch/core/*`）。
3. `git diff --check`

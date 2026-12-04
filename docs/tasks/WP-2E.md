# Task Card: WP-2E — 第二数据源 Adapter（`tum_rgbd`）与 `--format` CLI 分派实证 `core/` 通用性

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`），当前已提交检查点 `9b4e731`。
- 现状：`playlatch/core/` 已抽离为严格场景与数据集无关的 `capture` / `reconstruct` / `room_export` / `selection_picker` / `room_transfer`，但目前 `playlatch/adapters/` 下只有 `arkitscenes.py` 一个适配器。仅靠内存合成测试尚不足以在真实机器人采集格式上证明 `core/` 的零耦合复用性。
- 本地恰好已有标准的 TUM RGB-D 原始数据集存档 `outputs/playlatch/freiburg1-room/source/room.tgz`（`rgbd_dataset_freiburg1_room/`，含 `rgb.txt`、`depth.txt`、`groundtruth.txt` 及 PNG 图像；深度换算系数 `1 / 5000.0 m`；Freiburg1 默认内参及畸变可在需要去畸变或配置 `intrinsics.json` 时处理）。

## Owned Files (只能创建或修改以下文件)
- `playlatch/adapters/tum_rgbd.py`（新建：TUM RGB-D 目录/归档 `CaptureSource` 实现及 `freeze`/`score`/`pick`/`export`/`match_room_glb`/`revise_room` 接入）
- `playlatch/adapters/__init__.py`（根据目录结构自动探测或按 `--format {auto,arkit,tum}` 分派对应 adapter）
- `playlatch/cli.py`（在 `freeze`/`score`/`pick-room`/`export-room`/`transfer-room`/`revise-room` 新增可选 `--format auto|arkit|tum`，默认 `auto`，100% 保持现有位置参数兼容）
- `playlatch/README.md`（补充 `--format tum` 与 TUM RGB-D 输入说明）
- `playlatch/tests/test_tum_adapter.py`（新建：合成 TUM RGB-D 目录完整闭环测试 + `--format auto` 识别 + 若存在 `outputs/playlatch/freiburg1-room/source/room.tgz` 则做真实数据切片冻结/评分检查）
- `playlatch/tests/test_cli.py`（补充 `--format tum` 与 `--format auto` 参数调度测试）
- `docs/tasks/WP-2E_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/core/*`（一条核心代码都不能改——这正是证明 `core/` 真正数据格式无关的核心验收点！）。
- 禁止修改 `playlatch/adapters/arkitscenes.py`、`examples/*`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/test_core_scene_agnostic.py`、`playlatch/tests/test_room_revise.py`、`playlatch/tests/test_pick_room.py` 与 `outputs/`。

## Requirements
1. **TUM RGB-D 适配器实现（`playlatch/adapters/tum_rgbd.py`）**：
   - 同时支持**已解压的 TUM 目录**（含 `rgb.txt`、`depth.txt`、`groundtruth.txt` 与图像文件）以及**含单一根目录或直接包含上述文件的 `.tgz`/`.tar.gz` 压缩包或包含 `room.tgz`/`*.tgz` 的目录**（如 `outputs/playlatch/freiburg1-room/source`）。
   - 解析注释行 `#`，用最近时间戳对齐 `rgb`、`depth` 与 `groundtruth`（可设最大时间容差如 `0.02 s`，对 `freiburg1` 实测连续帧充足）；将 TUM `tx ty tz qx qy qz qw`（`cam_to_world`）正确求逆转为 `core.capture.ViewObservation` 要求的 `world_to_cam` 4×4 矩阵，深度 `uint16 * depth_scale`（默认 `1.0 / 5000.0` 米；`0` 为未测量）。
   - 内参策略：若目录/包内含可选 `intrinsics.json`（含 `k` 或 `fx/fy/cx/cy/width/height/dist/depth_scale/capture_to_gltf`），优先加载；否则支持通过文件名/目录提示识别标准 Freiburg1/2/3 默认内参或合理 pinhole 默认值，并在包含畸变参数时可选做线性去畸变（保持深度与彩色网格对齐，或在无畸变配置时直通）。
   - `TUMSource` 实现 `capture_to_gltf`（例如从 TUM Z-up 世界转换到 glTF Y-up 的 4×4 刚体变换，与 `arkitscenes.ARKIT_TO_GLTF` 类似可配置且默认 `[[1,0,0,0],[0,0,1,0],[0,-1,0,0],[0,0,0,1]]`）、`registered_stamps()` 与 `observation(stamp)`，返回标准 `playlatch.core.capture.ViewObservation`。
   - 对接并暴露与 `arkitscenes.py` 同构的入口函数：`freeze`、`score`、`pick`、`export`、`match_room_glb`、`revise_room`——全部直接复用 `playlatch.core.*` 与 `examples/arkit_room` 模板（`ROOM_PREFIX = "tum"`）。

2. **统一 Adapter 自动探测与 CLI `--format` 接入（`adapters/__init__.py` + `cli.py` + `playlatch/README.md`）**：
   - `adapters/__init__.py` 提供 `detect_format(raw_path)` 与 `get_adapter(fmt, raw_path=None)`：
     - `auto`：若 `raw_path` 为包含 `lowres_wide.zip` 的目录，返回 `arkitscenes`；若包含 `rgb.txt` 或 `.tgz`/`.tar.gz`（含 TUM 索引），返回 `tum_rgbd`；找不到明确特征时抛出带指引的 `ValueError`。
   - `cli.py` 在 `freeze`、`score`、`pick-room`、`export-room`、`transfer-room`、`revise-room` 各自参数组上新增 `--format`（可选值 `auto` / `arkit` / `tum`，默认 `auto`），不改变任何已有位置参数顺序或既有测试预期。
   - 在 `playlatch/README.md` 简洁补充 `--format tum` 与 TUM RGB-D 支持说明。

3. **完整测试覆盖（`playlatch/tests/test_tum_adapter.py` + `test_cli.py`）**：
   - **`test_tum_adapter.py`**：
     - 合成 TUM RGB-D 目录（写出真实的 `rgb.txt`、`depth.txt`、`groundtruth.txt`、16-bit 深度 PNG 与 RGB PNG，包含 `intrinsics.json` 与四元数位姿转换检验）：不依赖任何 `outputs/` 外部文件，独立跑通 `tum_rgbd.freeze`（若缺可选重网格依赖 `skimage`/`fast_simplification` 时也应至少验证 `TUMSource`、`check_reprojection`、`room_export.export`、`selection_picker.SelectionSession` 与 `room_transfer.match_room` 完整 3D 闭环，并在核心 venv 存在完整依赖时跑通 `freeze + score`！）。
     - 验证 `--format auto` 对 ARKit 目录形与 TUM 目录/归档形的自动判断以及非法目录的明确报错。
     - 若工作区存在 `outputs/playlatch/freiburg1-room/source/room.tgz`（存在则实测，缺失则 skip），在不修改 `outputs/` 的前提下，验证真实打开 `room.tgz` 解析 `rgb.txt`/`depth.txt`/`groundtruth.txt` 并用 `TUMSource` 取多帧检查重投影一致性（`check_reprojection`）以及在临时目录下采样一段短窗口（如前 15 秒 / 控制帧数上限或 `sample_trajectory` 窗口）确认端到端真实数据可用且耗时可控！
   - **`test_cli.py`**：补充 `--format tum` 与 `--format auto` 的 CLI 参数与路由测试。

## Verification (运行并如实贴入 `docs/tasks/WP-2E_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_tum_adapter playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic`
2. 校验 `git diff playlatch/core/` 为空（零修改 `core/`）。
3. `git diff --check`

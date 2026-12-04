# Task Card: WP-R1 — 抽离场景无关的 `playlatch/core/` 主线推理管线与 `playlatch/adapters/`

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 现状痛点：目前通用推理逻辑散落在 `playlatch/` 根目录、`authoring/` 与 `checks/` 中（例如 `checks/route_trial.py` 承担主线 `freeze`/`score` 且反调 `checks/prepare_arkit_facets.py` 与冻结的 `facet_partition.py`；`authoring/export_route_room.py` 与 `room_transfer.py` 直接绑定 `arkit_capture.CaptureReader`、`lowres_depth`、`Y_UP` 和 `DiningTabletop` 等特定数据/场景假设）。
- 目标：**暂不大规模搬迁/删改 legacy 文件**，优先在 `playlatch/` 中建立一套**完全场景无关（scene-agnostic）、数据集无关（dataset-agnostic）**的 `playlatch/core/` 主线推理层和 `playlatch/adapters/` 采集适配层，并通过薄兼容壳让现有全部 65 个单测、Godot 包测试和 15/15 `check_room_transfer.py` 保持 100% 通过。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/__init__.py`（新建）
- `playlatch/core/capture.py`（新建）
- `playlatch/core/visibility.py`（新建）
- `playlatch/core/glb.py`（新建）
- `playlatch/core/room_package.py`（新建）
- `playlatch/core/reconstruct.py`（新建）
- `playlatch/core/room_export.py`（新建）
- `playlatch/core/room_transfer.py`（新建）
- `playlatch/adapters/__init__.py`（新建）
- `playlatch/adapters/arkitscenes.py`（新建）
- `playlatch/authoring/glb.py`（改为兼容重导出 `core.glb`）
- `playlatch/authoring/room_package.py`（改为兼容重导出 `core.room_package`）
- `playlatch/authoring/export_route_room.py`（改为薄适配包装，调用 `core.room_export` + `adapters.arkitscenes`，保留旧测试所需全部符号与行为）
- `playlatch/repair_visibility.py`（改为兼容重导出 `core.visibility`）
- `playlatch/room_transfer.py`（改为薄适配包装，调用 `core.room_transfer` + `adapters.arkitscenes`，保留原有 API/CLI）
- `playlatch/cli.py`（主线命令接入 `core` / `adapters`，保持全部现有参数与行为，新增 `transfer-room` 子命令调用 `core.room_transfer`）
- `playlatch/tests/test_core_scene_agnostic.py`（新建：静态边界检查 + 纯内存非 ARKit 合成场景端到端测试）
- `docs/tasks/WP-R1_handoff.md`（新建）

## Do NOT Touch
- 禁止大规模移动或删除现有 legacy/experiment 文件；禁止修改 `examples/`、`docs/baselines/`、`outputs/` 下资产、以及 `facet_partition.py`、`surface_repair.py`、`lod.py`、`postprocess.py`、`build_office_route.py`、`build_hall_wall.py`。
- 禁止修改已有测试文件（`test_cli.py`, `test_room_selection.py`, `test_room_transfer.py`, `test_arkit_room_play.py` 等），从而确保向后兼容是真兼容而非靠改测试凑绿。

## Requirements
1. **建立抽象采集接口（`playlatch/core/capture.py`）**：
   - 定义 `ViewObservation(stamp, size, k, world_to_cam, rgb, depth_m, time_s=0.0)`（`depth_m` 单位为米，`<= 0` 表示无效深度）；
   - 定义 `CaptureSource` 协议/基类（提供 `capture_to_gltf` 4×4 变换矩阵、`observation(stamp)`、`registered_stamps()` 或 `iter_trajectory()` 等），并提供通用工具函数 `backproject` 与内存实现 `InMemoryCaptureSource`（便于任何非 ARKit 数据源或测试构造）。
2. **迁移并解耦核心管线到 `playlatch/core/`**：
   - `core/visibility.py`、`core/glb.py`、`core/room_package.py`：承载通用基础算子；
   - `core/reconstruct.py`：承载通用深度融合（`fuse_depth`）、外观采样（`sample_appearance`）、重投影核验（`check_reprojection`）与射线质量诊断（`predict_rays` / `depth_support`），不依赖 `checks/`、不绑定 `facet_partition.py`；
   - `core/room_export.py`：承载通用声明式拆件与平面代理修补导出，接收任意 `CaptureSource`、从 `source.capture_to_gltf` 读取坐标系转换（不再硬编码 `Y_UP` 或 `"arkit-"` 房间前缀；当 `room_prefix` 参数传入时按传入值生成 `playlatch_room`，默认通用 `"playlatch-room"`，由 ARKit adapter 传入 `"arkit"` 保持旧兼容）；把旧版 `"tabletop"`/`"screen"` 兼容逻辑留在外层兼容层或显式 `normalize_legacy_selection` 中，让 `core` 主流程只认通用 `parts[]` / `patches[]`；
   - `core/room_transfer.py`：承载 `match_room(v2_glb, selection, source, edits=None, *, v1_glb=None, capture_to_gltf=None)`，完全通过 `source.observation(stamp)` 获取 `k`, `world_to_cam`, `depth_m`（单位米）和 `source.capture_to_gltf`，彻底脱离 `arkit_capture` 与 `lowres_depth`。
3. **建立 `playlatch/adapters/arkitscenes.py`**：
   - 包装现有 `arkit_capture.CaptureReader` 实现 `CaptureSource`（返回米制 `depth_m`、`ARKIT_TO_GLTF` 4×4 矩阵与轨迹抽样/锁校验辅助）。
4. **严格边界铁律（`playlatch/core/` 必须 100% 干净）**：
   - `playlatch/core/` 下任何文件**绝对不得**出现对 `arkit_capture`、`arkitscenes`、`checks`、`authoring`、`facet_partition`、`surface_repair`、`lod` 的 import；
   - `playlatch/core/` 下任何文件**绝对不得**出现 `"arkit"`、`"lowres_depth"`、`"lowres_wide"`、`"DiningTabletop"`、`"ObservedScreen"`、`"41069021"`、`"42445991"` 等特定数据集/场景硬编码。
5. **保持薄兼容层与增强 CLI**：
   - `playlatch/authoring/export_route_room.py`、`playlatch/room_transfer.py`、`playlatch/repair_visibility.py`、`playlatch/authoring/glb.py`、`playlatch/authoring/room_package.py` 保持原有公开函数/常量名（如 `export`, `TEMPLATE`, `Y_UP`, `normalize_selection`, `fit_patch`, `split_parts`, `match_room_glb`, `depth_buffer`, `publish_room` 等）以免破坏任何既有测试或脚本（注意：`test_room_selection.py` 会 `patch.object(room, "CaptureReader", ...)` 和 `test_cli.py` 会 `stub_module("playlatch.authoring.export_route_room", ...)`，务必保持这些 patch 点继续有效！）。
   - 在 `playlatch/cli.py` 新增 `transfer-room` 子命令（参数：`v2_glb selection raw_dir [--v1-glb PATH] [--edits PATH] [--output PATH]`），通过 `core.room_transfer` + `adapters.arkitscenes` 输出迁移清单 JSON。
6. **新建 `playlatch/tests/test_core_scene_agnostic.py`**：
   - **静态架构边界断言**：用 `ast` + 文本扫描 `playlatch/core/*.py`，强校验第 4 条铁律（零禁忌 import、零数据集/场景硬编码字符串）；
   - **纯非 ARKit 端到端链路测试**：构造一个 **Y-up（`capture_to_gltf = np.eye(4)`）** 的内存 `InMemoryCaptureSource` 合成房间（包含 `RoomShell` + 自定义竖直物 `RedCrate`），走 `core.reconstruct.fuse_depth` / `core.room_export` 导出 `v1` GLB 与 Godot 包 -> 构造 `S`/`L`/`R`/`D`/`M` 五种 `v2` GLB -> 跑 `core.room_transfer.match_room` 验证全部分类正确。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic`
- `bash playlatch/checks/smoke_baseline.sh`
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch transfer-room --help`

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-R1_handoff.md`，包含：
1. `playlatch/core/` 与 `playlatch/adapters/` 新增模块结构与职责表；
2. 静态架构边界检查结果与合成非 ARKit 端到端测试说明；
3. 全量 `smoke_baseline.sh`（全部单测 + Godot）与 `check_room_transfer.py`（15/15）的完整真实输出；
4. 下一步基于 `core/` 接入 `WP-2B`（Godot 房间重导迁移与确认闭环）的接口建议。

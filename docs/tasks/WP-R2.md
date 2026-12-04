# Task Card: WP-R2 — Option A 彻底清理：收拢唯一主线并删除全部冻结/一次性旧分支

## Context
- `WP-R1` 已经建立起完全场景无关的 `playlatch/core/` 与 `playlatch/adapters/arkitscenes.py`。
- 用户明确决定采用 **Option A**（该删的删，历史实验都留在 git 历史里）：**移除所有冻结研究模块（补洞/法线分区/LOD/后处理/LLM 路由）、移除所有一次性场景剧本（Freiburg Office/Hall、RBO Laptop、Public Radio 与旧 Radio `.blend`/`godot` 演示）、去掉冗余顶层薄包装壳**，让工作树只剩清晰可维护的主线代码空间。

## Allowed Scope (本任务允许修改与删除的范围)
1. **代码与模板整合（确保无任何悬空引用）**：
   - 将 `playlatch/arkit_capture.py` 的读取器实现（`CaptureReader`, `digest`, `nearest`, `observation`）直接迁入 `playlatch/adapters/arkitscenes.py`（不再保留根目录 `arkit_capture.py`）；
   - 清理 `playlatch/adapters/arkitscenes.py` 对 `facet_partition` 与 `checks/route_trial.py` 的残留引用（`freeze` 不再强依赖 `facet_partition`，`score` 若传入 `--ffmpeg` 可直接提示或使用内置简易渲染而不依赖旧文件）；
   - 更新 `playlatch/cli.py`：移除对 `checks/route_trial.py`、`authoring/export_route_room.py`、`room_transfer.py` 兼容壳的依赖，直接调用 `playlatch.core.*` 与 `playlatch.adapters.arkitscenes`；
   - 更新 `playlatch/checks/check_route_room.py`、`playlatch/checks/check_room_transfer.py`、`playlatch/checks/smoke_baseline.sh`：
     - `check_route_room.py` 与 `check_room_transfer.py` 直接 import `playlatch.core.*` 与 `playlatch.adapters.arkitscenes`；
     - `smoke_baseline.sh` 删除对已移除 `playlatch/godot/check_radio.gd` 的调用，改为运行全量 `unittest`（其中 `test_arkit_room_play.py` 已真机覆盖 Godot 4.7.2 无头导入、物理碰撞、Walk 与重导出；确保 `smoke_baseline.sh` 支持在未安装 Godot 时显式提示或直接跑通全套检查）。
   - 更新主线单元测试使之直接对接 `playlatch.core.*` 与 `playlatch.adapters.arkitscenes`：
     - 保留并更新：`playlatch/tests/test_cli.py`, `test_core_scene_agnostic.py`, `test_room_selection.py`, `test_room_transfer.py`, `test_arkit_room_play.py`, `test_route_quality.py`, `test_route_trial_ranking.py`, `playlatch/tests/README.md`。
   - 更新 `playlatch/README.md`，只保留现行主线命令与目录说明。

2. **删除范围（Option A 彻底清理，以下文件/目录全部删除）**：
   - **根目录冗余/冻结/旧模块**：
     - `playlatch/arkit_capture.py`
     - `playlatch/capture_support.py`
     - `playlatch/facet_partition.py`
     - `playlatch/lod.py`
     - `playlatch/next_view.py`
     - `playlatch/placement.py`
     - `playlatch/postprocess.py`
     - `playlatch/registered_views.py`
     - `playlatch/repair_visibility.py`
     - `playlatch/room_transfer.py`
     - `playlatch/route_quality.py`
     - `playlatch/surface_regions.py`
     - `playlatch/surface_repair.py`
     - `playlatch/surface_review.py`
     - `playlatch/transfer.py`
     - `playlatch/view_routing.py`
   - **整个 `playlatch/authoring/` 目录**（其中通用能力已迁入 `playlatch/core/`）
   - **整个 `playlatch/godot/` 目录**（旧 Radio / Freiburg showcase）
   - **整个 `examples/hall/` 目录**（保留 `examples/arkit_room/`）
   - **`playlatch/checks/` 下所有非主线脚本**（只保留：`smoke_baseline.sh`, `check_room_transfer.py`, `apply_room_transfer.gd`, `check_route_room.py`, `capture_route_room.gd`, `check_arkit_room_package.gd`；其余如 `route_trial.py`, `prepare_*`, `compare_*`, `check_rbo_*`, `check_dial.py`, `check_hall_room.py`, `check_public_*`, `check_reimport.py`, `audit_capture_views.py`, `score_support.py`, `review_carton_trial.py`, `start_repair_trial.gd`, `local_view_agent.swift`, `hall_room_host.gd`, `capture_hall_route.gd`, `capture_views.gd`, `check_office_styles.gd`, `check_repair.gd`, `check_transfer.gd` 全部删除）
   - **`playlatch/tests/` 下对应的冻结/旧测试**：
     - `test_capture_support.py`, `test_facet_partition.py`, `test_lod.py`, `test_next_view.py`, `test_placement.py`, `test_postprocess.py`, `test_room_export.py`, `test_surface_repair.py`, `test_transfer.py`
   - **`playlatch/reference/` 下旧参考文件**（只保留 `arkit_41069021_selection.json` 与 `arkit_42445991_selection.json`；删除 `surface-repair/`, `hall_carton.json`, `rbo_*`, `public_radio*`, `radio_edits.json`, `edits.json`, `cameras.json`, `heldout_*`, `source_*`）。

3. **绝对不要触碰**：
   - `docs/baselines/`（保留 Stage 0 基线与探针）、`docs/execution_plan.md`、`docs/product_direction_plan.md`、`docs/agentic_scene_authoring_research.md`、`examples/arkit_room/`、`outputs/`。

## Verification (交付前必须运行并记录真实输出)
1. 列出清理后的完整 `find playlatch -maxdepth 3 -not -path '*/__pycache__*' | sort`，确认顶层和各子目录清爽无残留；
2. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch --help`
3. `bash playlatch/checks/smoke_baseline.sh`（全部留存单测 + Godot 房间包测试全绿）
4. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`（15/15 通过）
5. 用只读 `41069021` 数据在临时目录跑通 `python -m playlatch export-room ... --repair --selection playlatch/reference/arkit_41069021_selection.json` + `transfer-room`，确认 CLI 全链无悬空 import。

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-R2_handoff.md`，包含：
1. 清理后 `playlatch/` 的完整目录树；
2. 删除统计与所更新的主线文件列表；
3. 以上全部 5 项验证的真实输出；
4. 下一步接入 `WP-2B` 的准备状态。

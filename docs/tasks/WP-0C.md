# Task Card: WP-0C — 统一 CLI 入口收口与冒烟环境隔离

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 目标：把当前分散在 `playlatch/checks/route_trial.py`、`playlatch/authoring/export_route_room.py`、`playlatch/checks/check_route_room.py`、`playlatch/checks/smoke_baseline.sh` 的主线流程收拢成唯一入口 `python -m playlatch`，并修复 `smoke_baseline.sh` 在受限环境里因 Godot 读写系统全局 `~/Library/Application Support/Godot` 报错的问题。
- 注意：另一个并行的 Codex Session（WP-1A）正在修改 `playlatch/authoring/export_route_room.py`，**本任务严禁修改该文件**，通过参数兼容方式调用即可。

## Owned Files (只能创建或修改以下文件)
- `playlatch/__init__.py`（新建）
- `playlatch/__main__.py`（新建）
- `playlatch/cli.py`（新建）
- `playlatch/checks/smoke_baseline.sh`
- `playlatch/tests/test_cli.py`（新建）
- `docs/tasks/WP-0C_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/authoring/export_route_room.py`、`playlatch/checks/route_trial.py`、`playlatch/checks/check_route_room.py`、`examples/`、`surface_repair.py`、`facet_partition.py`、`lod.py`、`build_office_route.py`、`build_hall_wall.py`。

## Requirements
1. 修复 `playlatch/checks/smoke_baseline.sh`：
   - 在运行 Godot 前，在 `$work_dir` 下创建隔离的临时 `HOME="$work_dir/home"`（提前建好 `"$work_dir/home/Library/Application Support/Godot"`），避免 Godot 尝试写宿主用户的 `~/Library/Application Support/Godot/editor_settings-4.7.tres`（同时注意不要影响前面已解析出的 `PYTHON` 与 `GODOT` 路径，且尽量让临时 `HOME` 仅作用于 Godot 调用阶段）。
2. 新建 `playlatch/__init__.py`、`playlatch/__main__.py`、`playlatch/cli.py`：
   - 实现 `python -m playlatch` 统一入口，使用 `argparse` 提供清晰的 subcommands，且所有重依赖（`cv2`、`scipy`、`trimesh`、`pycolmap`）必须**延迟到具体子命令执行时再导入**，确保 `python -m playlatch --help` 在任意 Python 下毫秒级启动。
   - 至少包含以下子命令：
     - `smoke`：调用 `bash playlatch/checks/smoke_baseline.sh`（支持透传 `PYTHON` / `GODOT` 环境变量或 `--python` / `--godot` 参数）。
     - `freeze <raw_dir> <frozen_dir>`：调用 `playlatch.checks.route_trial.freeze(raw_dir, frozen_dir)`。
     - `score <raw_dir> <frozen_dir> [--ffmpeg PATH]`：调用 `playlatch.checks.route_trial.score(raw_dir, frozen_dir, ffmpeg)`。
     - `export-room <frozen_dir> <raw_dir> <project_dir> [--repair] [--selection PATH]`：导入 `playlatch.authoring.export_route_room.export`；用 `inspect.signature(export)` 检查是否支持 `selection` 参数：若 `--selection` 不为 `None` 且签名支持则传入 `selection=args.selection`，若不支持则抛出清晰的 `ValueError`；然后以 `json.dumps(..., indent=2)` 打印结果。
     - `check-room <frozen_dir> <raw_dir> <output_dir> [--godot PATH] [--ffmpeg PATH]`：调用 `playlatch.checks.check_route_room` 完成房间端到端验证。
3. 新建 `playlatch/tests/test_cli.py`：
   - 测试 `--help`、所有子命令的参数解析、延迟导入特性、`export-room` 在 mock `export()`（含/不含 `selection` 参数两种签名）下的调度行为，以及 `smoke` 子命令调用参数构造。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch --help`
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch export-room --help`
- `bash playlatch/checks/smoke_baseline.sh`

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-0C_handoff.md`，包含：
1. 新增/修改文件清单；
2. CLI 子命令设计说明与和 WP-1A 的兼容方式；
3. 上述验证命令的完整真实输出（特别是 Godot 阶段是否消除了用户设置文件报错）；
4. 遗留风险或注意事项。

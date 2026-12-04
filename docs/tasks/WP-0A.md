# Task Card: WP-0A — 修复 Python 测试环境与校验基线

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 当前阻塞：`outputs/tools/playlatch-python/bin/python -m unittest discover -s playlatch/tests` 报 5 个 `ImportError`（缺少 `scipy` 与 `cv2`，因为该路径指向 Blender 5.3 内置 Python，未完整安装 `playlatch/requirements-repair.txt`）。

## Owned Files (只能创建或修改以下文件)
- `playlatch/requirements.txt`
- `playlatch/requirements-repair.txt`
- `playlatch/tests/README.md`
- `playlatch/checks/smoke_baseline.sh`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/*.py` 业务逻辑、`surface_repair.py`、`facet_partition.py`、`lod.py`、`build_office_route.py`、`build_hall_wall.py` 及任何 `examples/` 文件。

## Requirements
1. 检查本机可用的 Python 环境，明确或搭建可复现的独立虚拟环境安装路径，确保 `playlatch/requirements-repair.txt`（包含 `scipy`、`opencv-python-headless`、`trimesh`、`Pillow`、`numpy`、`pycolmap`）能正常导入。
2. 更新 `playlatch/tests/README.md`，写清创建虚拟环境、安装依赖和运行全量 `unittest` 的精确命令。
3. 新建 `playlatch/checks/smoke_baseline.sh`（支持通过 `PYTHON` 和 `GODOT` 环境变量覆盖默认可执行文件，默认 Godot 回退到 `outputs/tools/Godot.app/Contents/MacOS/Godot`），依次运行：
   - `"$PYTHON" -m unittest discover -s playlatch/tests`
   - 当 Godot 存在时，运行 `playlatch/godot` 的 `--headless --import` 与 `--headless --path playlatch/godot --script res://check_radio.gd`。

## Verification (交付前必须运行并记录真实输出)
- `bash playlatch/checks/smoke_baseline.sh`

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-0A_handoff.md`，包含：
1. 修改文件清单；
2. 选用的 Python 环境与关键包版本；
3. `smoke_baseline.sh` 的完整真实输出（不得省略或编造）；
4. 任何遗留环境问题或阻塞。

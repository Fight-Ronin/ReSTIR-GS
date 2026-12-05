# Task Card: WP-2C-ux — 新增 `open-room` 自动导入并启动 Godot，消除裸启动 `.glb` 报错

## Context
- 项目主线：`3 -> 2 -> 1`，最新代码在 `origin/dev`（commit `ba15370`）。
- 实机验证中发现的高频摩擦：开发者在运行 `export-room` 或 `revise-room` 后若直接执行 `Godot --path <room>`，Godot 4.7.2 会因尚未对新 `.glb` 生成 `.godot/imported/` 缓存而报错 `No loader found for resource: res://generated/room-*.glb (expected type: PackedScene)`。
- 目标：在 CLI 新增 `python -m playlatch open-room ROOM_DIR [--godot PATH] [--editor] [--import-only]`，自动解析本机 Godot 可执行文件，先运行 `--headless --import` 完成资源导入，再按需启动预览窗口或编辑器，并同步更新文档与 `WP-2C` 试验手册。

## Owned Files (只能创建或修改以下文件)
- `playlatch/cli.py`
- `playlatch/README.md`
- `docs/trials/WP-2C_protocol.md`
- `playlatch/tests/test_cli.py`
- `docs/tasks/WP-2C-ux_handoff.md`

## Do NOT Touch
- 禁止修改 `playlatch/core/*`、`playlatch/adapters/*`、`examples/*`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/{test_core_scene_agnostic,test_pick_room,test_room_revise,test_tum_adapter,test_wp2c_trial}.py`、`outputs/`。

## Requirements
1. **`open-room` 子命令（`playlatch/cli.py`）**：
   - 新增子命令：`python -m playlatch open-room ROOM_DIR [--godot PATH] [--editor] [--import-only]`。
   - 校验 `ROOM_DIR` 包含 `project.godot` 与 `room.tscn`（否则给出清晰错误信息并返回非零退出码）。
   - 解析 Godot 可执行文件路径（按优先级：`--godot` 显式参数 → 环境变量 `GODOT` → 仓库本地 `outputs/tools/Godot.app/Contents/MacOS/Godot` → `shutil.which("godot")`；若显式传入无效路径或全未找到则报清晰错误）。
   - 执行步骤：
     1. 先运行 `[godot_bin, "--headless", "--import", "--path", str(room_dir)]`（若在沙箱或特殊环境下需保证退出码检查：若返回非 0 则停止并返回该退出码，不继续盲目启动 GUI）；
     2. 若未指定 `--import-only`：
        - 未传 `--editor`：执行 `[godot_bin, "--path", str(room_dir)]` 启动交互预览；
        - 传入 `--editor`：执行 `[godot_bin, "--editor", "--path", str(room_dir)]` 启动 Godot 编辑器。
   - 保持 `cli.py` 无第三方依赖导入（`test_help_without_site_packages` 必须继续通过）。

2. **文档同步（`playlatch/README.md` + `docs/trials/WP-2C_protocol.md`）**：
   - 在 `playlatch/README.md` 的工作流与命令清单补充 `open-room`（说明它会自动先做 `--headless --import`，避免首次直接运行报 `.glb` 缺少加载器）。
   - 在 `docs/trials/WP-2C_protocol.md` 同步标注打开 PlayLatch 导出/修订房间时推荐使用 `python -m playlatch open-room "$room"` 或 `--editor`；保持文档内所有本地 markdown 链接完整有效。

3. **回归测试（`playlatch/tests/test_cli.py`）**：
   - 补充 `test_open_room`：
     - 验证参数解析（`--godot`、`--editor`、`--import-only`）；
     - 验证无效 `ROOM_DIR` 与无效 `--godot` 路径报错退出；
     - 用 mock `subprocess.run` 验证默认模式依次调用 `--headless --import` 再调用 `--path`，`--editor` 传入 `--editor`，`--import-only` 仅调用一次导入；
     - 若本机存在 `outputs/tools/Godot.app/Contents/MacOS/Godot` 与 `outputs/playlatch/route-trial/41069021/first`，在临时目录导出一个真实房间并用 `python -m playlatch open-room <tmp_room> --import-only` 实测导入生成 `.godot/imported/` 成功且退出码 0（设置隔离 `HOME` 兼容沙箱）！

## Verification (运行并如实贴入 `docs/tasks/WP-2C-ux_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_cli playlatch.tests.test_wp2c_trial`
2. `git diff --check`

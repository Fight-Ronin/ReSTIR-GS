# Task Card: WP-3D — Godot 4.7 原生 `EditorPlugin` 底部工作台（`addons/playlatch/`）

## Context
- 项目主线：`3 -> 2 -> 1` → Stage 3 引擎原生工作流升级，最新提交 `32704ad`。
- 现状：开发者在 Godot 编辑器里编辑 `room.tscn` 后，仍需要切去终端跑 `revise-room`、再运行游戏按 `C` 才能确认拆件或查看拦截原因。
- 目标：在 `examples/arkit_room/addons/playlatch/` 实现一套自包含的 Godot 4.7 原生 **`EditorPlugin`** 底部面板，导出房间时自动打包并启用，让开发者在 Godot 编辑器里即可直接查看迁移清单状态、一键确认待定拆件/跨姿态件（写入与 `room_sync.gd` 完全兼容的持久化 JSON）、切换预览画风，并一键选择新 `v2.glb` 触发 `revise-room` 与自动重新导入。

## Owned Files (只能创建或修改以下文件)
- `examples/arkit_room/addons/playlatch/plugin.cfg`（新建）
- `examples/arkit_room/addons/playlatch/plugin.gd`（新建：`@tool extends EditorPlugin`）
- `examples/arkit_room/addons/playlatch/panel.gd`（新建：`@tool` 底部面板控制器与核心纯逻辑，便于编辑器停靠与无头单元测试共用）
- `playlatch/core/room_export.py`（在模板导出时若 `template / "addons/playlatch"` 存在则自动复制到导出房间 `addons/playlatch/`，并在导出后的 `project.godot` 按需附加 `[editor_plugins]` 启用配置；保持合成最小模板兼容且 100% 通过 `test_core_scene_agnostic.py` AST 检查！）
- `playlatch/tests/test_editor_plugin.py`（新建：在真实 Godot 4.7.2 导出与修订后的房间上验证插件随包导出、无头 `--import` 零报错、面板解析 `generated/transfer-*.json`、编辑器内一键确认写入 `confirmed_split`/`confirmed_relocated` 并与 `room_sync.gd` 冷重开互通、拦截合件展示告警）
- `docs/tasks/WP-3D_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `examples/arkit_room/{room_sync.gd,review.gd,review.tscn,room.tscn,room_collision.gd,room_style.gd,room_postprocess.gdshader,project.godot.in,README.md}`、`playlatch/core/{capture,glb,reconstruct,room_package,room_transfer,selection_picker,surface_completion,visibility}.py`、`playlatch/adapters/*`、`playlatch/cli.py`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/{test_cli,test_core_scene_agnostic,test_pick_room,test_room_revise,test_room_style,test_room_transfer,test_tum_adapter,test_wp2c_trial}.py`、`outputs/`。
- `playlatch/core/room_export.py` 必须严格通过 `test_core_scene_agnostic.py` 的 AST 边界检查。

## Requirements
1. **Godot 4.7 原生 `EditorPlugin` 与底部面板（`examples/arkit_room/addons/playlatch/`）**：
   - `plugin.cfg`：标准 Godot 4 插件配置（`name="PlayLatch"`、`script="plugin.gd"`）。
   - `plugin.gd`（`@tool extends EditorPlugin`）：
     - `_enter_tree()` 实例化 `panel.gd` 并通过 `add_control_to_bottom_panel(panel, "PlayLatch")` 停靠在底部工作台；
     - `_exit_tree()` 通过 `remove_control_from_bottom_panel(panel)` 与 `panel.queue_free()` 干净释放，绝不泄漏节点或孤立信号。
   - `panel.gd`（`@tool extends VBoxContainer`）：
     - 自动定位当前项目根目录（`res://`）下的 `generated/layout.tscn`，解析当前活跃 `manifest_name`（`generated/transfer-*.json`）、`room_id`（`metadata/playlatch_room`）、`repair_store_path`（缺省回退 `"user://playlatch_repairs/%s.json" % room_id.validate_filename()`，与 `room_sync.gd` 完全一致！）；
     - **核心共享契约（与 `WP-3C` / `room_sync.gd` 对齐）**：
       - 待确认状态包括 `matched_split`（对应确认记录 `decision = "confirmed_split"`）和 `matched_relocated`（对应确认记录 `decision = "confirmed_relocated"`）；
       - 确认记录 JSON 数组条目格式严格为：`{"v2_sha256": manifest.v2_sha256, "part_name": part.name, "decision": decision_name, "recipients": part.source_backed.recipients}`；
       - 原子写入（同目录临时文件 + `DirAccess.rename_absolute`），幂等不重复追加；
     - **UI 功能**：
       - 顶部状态栏：显示 `room_id`、当前 `v2_sha256` 前 12 位（或 `v1 initial room`）、**Refresh** 按钮；
       - 部件列表：逐条显示部件名、`status`（`matched_unique` / `matched_split` / `matched_relocated` / `rejected_overscope` / `unresolved`）、接收节点名、原因摘要；
         - 对 `matched_split` / `matched_relocated` 且尚未确认的部件，提供一键 **Confirm** 按钮（点击后直接调用 `confirm_part(part_name)` 落盘并刷新徽章为 `Confirmed`）；
         - 对 `rejected_overscope` / `unresolved` 部件清晰标出阻塞/保护告警（无误确认按钮）；
       - **Revise from GLB...** 交互区：提供 `v2.glb`、`selection.json`、`raw_dir` 路径选择（含 `EditorFileDialog` / `FileDialog`）与 `python` 可执行路径配置，提供构建命令行并执行 `python -m playlatch revise-room ...` 的方法 `run_revise(...)`（执行成功后若处于编辑器则调用 `EditorInterface.get_resource_filesystem().scan()` 触发自动重新导入并刷新面板状态，若返回退出码 1 / blocked 则刷新显示最新生成的 `transfer-*.json` 阻塞报告！）。
     - 所有核心方法（`refresh(project_root)`、`part_summaries()`、`confirm_part(part_name)`、`build_revise_args(...)`）均不硬依赖活跃编辑器 UI 句柄，既可在 Godot Editor 里交互使用，也可在 `--headless --script` 下直接实测。

2. **导出包自动打包插件（`playlatch/core/room_export.py`）**：
   - 在 `export(...)` 的模板复制阶段，检查 `(template / "addons/playlatch").is_dir()`：若存在，递归复制到 `staged / "addons/playlatch"`，并在 `staged / "project.godot"` 追加（若尚无 `[editor_plugins]` 段）：
     ```ini
     [editor_plugins]
     enabled=PackedStringArray("res://addons/playlatch/plugin.cfg")
     ```
   - 保持对缺少 `addons/` 的合成模板（如 `test_core_scene_agnostic.py`）100% 兼容，且不破坏现有任何 `test_arkit_room_play.py`、`test_room_selection.py`、`test_room_revise.py`、`test_room_style.py` 断言！

3. **真实 Godot 4.7.2 验证（`playlatch/tests/test_editor_plugin.py`）**：
   - 导出真实 `41069021` 房间到仓库外临时目录，确认 `addons/playlatch/{plugin.cfg, plugin.gd, panel.gd}` 被正确复制且 `project.godot` 已启用插件；
   - 运行真实 Godot 4.7.2 `--headless --import` 验证零脚本/解析报错；
   - 在拆件修订（`matched_split`）的真实房间上通过无头 Godot 脚本加载 `panel.gd`：
     1. 校验 `part_summaries()` 准确报告 `DiningTabletop` 为待确认拆件；
     2. 调用 `panel.confirm_part("DiningTabletop")` 写入确认记录；
     3. **跨模块冷重开互通验证**：紧接着实例化真实 `room.tscn`（`room_sync.gd`），验证 `room.pending_confirmations()` 为空（`0` 项待确认！），证明编辑器面板写出的确认记录被运行时 `room_sync.gd` 100% 识别生效！
   - 另构造一份包含 `matched_relocated` 与 `rejected_overscope` 的清单测试：验证面板确认 `matched_relocated` 写入 `decision == "confirmed_relocated"`，且拒绝确认 `rejected_overscope` 并正确展示告警；验证 `build_revise_args(...)` 生成合法 CLI 参数。

## Verification (运行并如实贴入 `docs/tasks/WP-3D_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_editor_plugin playlatch.tests.test_arkit_room_play`
2. `git diff --check`

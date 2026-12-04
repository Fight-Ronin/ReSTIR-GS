# Task Card: WP-2D — 开发者自定义玩法子节点跨版本迁移与拦截（`room_sync.gd`）

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`），当前已提交检查点 `9b4e731`（含 `WP-2B` 跨拓扑修订闭环与 `WP-1C` `pick-room`）。
- 现状：`room_sync.gd` 在重导 `v2` 时已经保住了部位位移、外置材质、RGBA 着色、静态碰撞体和拆件确认持久化，但在 `room_sync.gd` 末尾执行 `$RoomGeometry.free()` 时，**开发者在 `room.tscn` 给部件挂接的自定义玩法子节点（如 `Area3D` 触发器、`CollisionShape3D`、`Marker3D`、拾取/音效子节点及其信号连接）会随占位节点一起被销毁**。
- 目标：让开发者挂在 `$RoomGeometry/<PartName>` 下的玩法子节点在 `v1 -> v2` 迁移中严格遵循 PlayLatch 安全护栏：**单解自动迁移并保活信号与局部变换、拆件挂起禁用直至 `C` 确认、合件越界绝对不误绑到房壳**。

## Owned Files (只能创建或修改以下文件)
- `examples/arkit_room/room_sync.gd`
- `examples/arkit_room/review.gd`
- `examples/arkit_room/README.md`
- `playlatch/tests/test_room_revise.py`
- `docs/tasks/WP-2D_handoff.md`

## Do NOT Touch
- 禁止修改 `playlatch/core/*`、`playlatch/adapters/*`、`playlatch/cli.py`、`playlatch/README.md`、`examples/arkit_room/room.tscn`、`examples/arkit_room/selection.json`、`examples/arkit_room/tabletop.tres`、`playlatch/checks/*`、`playlatch/tests/test_cli.py`、`playlatch/tests/test_core_scene_agnostic.py`、`playlatch/tests/test_pick_room.py` 与 `outputs/`。

## Requirements
1. **自定义子节点提取与安全迁移（`examples/arkit_room/room_sync.gd`）**：
   - 在 `_ready()` 释放 `$RoomGeometry` 之前，检查 `$RoomGeometry` 下对应每个清单部件 `part.reference_node` 锚点节点（例如 `RoomGeometry/DiningTabletop`）的全部直接子节点 `anchor.get_children()`；注意保持场景树中原本的连接（不要 `queue_free` 再新建副本，直接 `anchor.remove_child(child)` + `add_child(child)` 以 **100% 保留开发者在 `room.tscn` 连好的 GDScript 信号、脚本实例与导出属性**）。
   - 同时保留该部位的所有局部自定义变化（位移 `anchor.position` 与 `anchor.material_override`）与既有行为完全兼容：
     - **`matched_unique`（含 `S`/`L`/`R`）**：
       - 将 `anchor` 的自定义子节点在执行 `_move(group)` **之前** 重挂载到唯一接收节点 `targets[0]`（保持原本 `child.transform`），随后 `_move(group)` 平移 `targets[0]` 时，所有玩法子节点随之平移到位，信号与碰撞监测保持激活。
     - **`matched_split`（`D`）**：
       - 若多片接收者需承载该挂件：若子节点局部 `position` 非零且接收者有可用中心/AABB 偏移，优先选质心最接近 `child.position` 的接收节点（否则选 `targets[0]`），保持子节点与该接收节点的相对空间位置（在 `_move(group)` 前完成重挂载）；
       - **未确认前**：给这些玩法子节点打上 `playlatch_pending = true` 元数据并安全挂起其主动触发能力（保存原本值到临时字典：对于 `Area3D` 暂设 `monitoring = false` / `monitorable = false`；对于 `CollisionShape3D` 暂设 `disabled = true`；对于含脚本/音频的节点可按需暂设 `process_mode = Node.PROCESS_MODE_DISABLED` 并在确认时精确恢复原本状态，避免确认前静默触发或误碰）；
       - **调用 `confirm_part(part_name)`（如按 `C`）或冷重开读取到已确认记录时**：恢复玩法子节点被挂起前保存的原本属性、清除 `playlatch_pending`，并在 `_move(group)` 后一起处于正确世界位姿与激活状态。
     - **`rejected_overscope` / `unresolved`（含审计发布 `--allow-blocked`）**：
       - **绝对不能把玩法子节点挂到越界合件（如包含 24,000 面房壳的节点）上！**
       - 把这些原本挂在 `anchor` 下的子节点转移到 `Room` 下的安全隔离容器节点（例如按需创建的 `$BlockedAttachments`），保持停用与 `playlatch_blocked = true`，并在 `_alerts` 增加清晰诊断文本（如 `"%s · held %d attachment(s) (%s)"`）。
   - 提供干净查询辅助方法（如 `held_attachments()` 或 `diagnostics()` 中明确暴露状态），方便宿主和 HUD 检查。

2. **HUD 可观测性（`examples/arkit_room/review.gd` + `examples/arkit_room/README.md`）**：
   - 在 `review.gd` 保持所有既有按键契约（`F/R/P/E/C/Space/←/→`）不变的前提下，HUD 状态/目标栏能清晰体现挂件处于 pending 还是 blocked（直接从 `diagnostics()` / 节点元数据读取，不破坏既有测试断言）。
   - 在 `examples/arkit_room/README.md` 简明补充一段说明：在 `room.tscn` 给可编辑部件添加 `Area3D`/`Marker3D` 等子节点后，如何随 `revise-room` 迁移或在拆件/合件时受保护。

3. **真实 Godot 4.7.2 回归测试（`playlatch/tests/test_room_revise.py`）**：
   - 保留现有全部测试不削弱；在 `GodotRevisionTests` 新增真实 Godot 4.7.2 无头集成测试：向继承的 `room.tscn` 中 `RoomGeometry/DiningTabletop` 下挂载一个带 `CollisionShape3D` 的 `Area3D`（连接信号到测试监听器脚本）与一个 `Marker3D` 子节点，然后跑通以下场景：
     - **`R`（改名并删 ID）**：`$RoomGeometry` 被释放后，`Area3D` 与 `Marker3D` 存活在重命名后的 `DiningTabletop_renamed` 下，世界坐标随编辑移动 `+0.5 m`，信号与 `monitoring` 仍激活并可触发。
     - **`D`（拆件）**：首次打开时 `Area3D` 处于挂起禁用状态（`monitoring == false`, `monitorable == false`, `playlatch_pending == true`），未平移；在确认 (`confirm_part` / `C`) 后立即恢复激活且随目标平移 `+0.625 m`；冷重开与同哈希重发布后保持激活与正确世界坐标；新 GLB 哈希变更后重新挂起直至再次确认。
     - **`M`（审计 `--allow-blocked`）**：`Area3D` **不会**挂在 24,000 面的房壳合件下，保持禁用且在 `BlockedAttachments` / `diagnostics()` 中告警记录，0 误触发、0 壳面污染。

## Verification (运行并如实贴入 `docs/tasks/WP-2D_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_revise playlatch.tests.test_arkit_room_play`
2. `bash playlatch/checks/smoke_baseline.sh`
3. `git diff --check`

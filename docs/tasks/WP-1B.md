# Task Card: WP-1B — 将 examples/arkit_room 升级为带碰撞与可试玩的 10 分钟体验包

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 现状：`WP-1A` 已让 `playlatch/authoring/export_route_room.py` 支持声明式选区拆分部件，并给 GLB 节点写入 `extras.part_id` 与 `extras.visual_only`。但 `examples/arkit_room` 目前只有只读相机预览（`review.gd`），**没有物理碰撞体**，也没有把 `visual_only: true` 的修补片排除在碰撞之外，还缺少面向外部项目的安装说明与可走动试玩体验。
- 关键兼容性约束：`playlatch/checks/capture_route_room.gd` 和 `playlatch/checks/check_route_room.py` 依赖 `review.gd` / `review.tscn` 的现有节点名与快捷键（`R` 重放、`F` 自由视角物理键 `A`/`D` 以 `1.4 m/s` 平移、`Space`/`←`/`→`、`frames`、`source_size`、`index`、`playing`、`free`、`camera`、`set_view`、`seek`）。**必须 100% 保持这些现有契约不被破坏。**

## Owned Files (只能创建或修改以下文件)
- `examples/arkit_room/room_collision.gd`（新建）
- `examples/arkit_room/review.gd`
- `examples/arkit_room/review.tscn`
- `examples/arkit_room/README.md`（新建）
- `playlatch/authoring/export_route_room.py`
- `playlatch/checks/check_route_room.py`
- `playlatch/checks/check_arkit_room_package.gd`（新建）
- `playlatch/tests/test_arkit_room_play.py`（新建）
- `docs/tasks/WP-1B_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `examples/arkit_room/room.tscn`（保持首次导出对现有 `check_route_room.py` 的兼容）、`examples/arkit_room/selection.json`、`examples/arkit_room/tabletop.tres`、`playlatch/checks/capture_route_room.gd`、`playlatch/cli.py`、`examples/hall/*`、以及冻结模块（`surface_repair.py`、`facet_partition.py`、`lod.py`、`build_office_route.py`、`build_hall_wall.py`）。

## Requirements
1. 新建 `examples/arkit_room/room_collision.gd`（参考 `examples/hall/room_collision.gd` 的极简风格）：
   - 遍历 `RoomGeometry` 下的 `MeshInstance3D`；
   - 读取节点（或其直接父节点）的 `get_meta("extras", {})`：若 `extras.get("visual_only", false) == true`，**跳过生成碰撞体**并记录 `set_meta("playlatch_visual_only", true)`；
   - 对非 `visual_only` 网格，生成 `StaticBody3D` + `CollisionShape3D`（`mesh.create_trimesh_shape()`，`backface_collision = true`）挂在该 `MeshInstance3D` 下（这样设计师在 `room.tscn` 移动拆出来的家具节点时，碰撞体会跟着节点一起走），并在 `StaticBody3D` 上写入 `set_meta("part_id", extras.get("part_id", part.name))` 与分组 `"playlatch_collider"`；避免重复挂碰撞体。
2. 更新 `playlatch/authoring/export_route_room.py`：
   - 像 `examples/hall` 一样将 `room_collision.gd` 以带内容哈希的文件名（如 `collision-<hash>.gd`）发布进 `generated/`，并在 `generated/layout.tscn` 的 `RoomGeometry` 根节点挂载 `script = ExtResource("collision")`；这样**任何宿主游戏工程只需实例化 `room.tscn` 或 `generated/layout.tscn` 就能自动获得安全碰撞**，且重导时不会覆盖用户的 `room.tscn`！
   - 若同时把 `room_collision.gd` 纳入 `generated/`，则 `check_route_room.py` 中的 `authored` 文件列表保持原 5 个不变（验证重导出不会改动 authored 资源）。
3. 升级 `examples/arkit_room/review.gd`（不破坏 `capture_route_room.gd` 的录制/自由视角回归测试）：
   - 保留 `F`（自由飞行相机，`1.4 m/s`）、`R`、`Space`、`←`/`→` 原有行为与公共属性/方法；
   - 新增 **Walk 试玩模式（按 `P` 切换）**：在当前视角附近（若靠近地面则自动落地，或用 `CharacterBody3D` + 细胶囊体如 radius `0.16`、height `1.45`）以 `WASD` + 右键视角转动、重力与 `move_and_slide()` 实际走动并受 `StaticBody3D` 碰撞阻挡（跳过 `visual_only` 节点）；
   - 新增准星射线识别：Walk 模式下实时在 HUD 显示正瞄准部件的 `part_id`（区分可碰撞物体与 `[visual-only]`）；对于除 `RoomShell` 与 `visual_only` 以外的可编辑拆件，支持按 `E` 临时沿视向/水平面拖拽或恢复原位，便于开发者在导出包内立刻测试“把障碍物挪开后人物走过去”。
4. 新建 `examples/arkit_room/README.md`：说明如何把导出的整个房间目录复制到仓库外任意独立 Godot 4.7.2 工程中打开、如何在 `room.tscn` 中移件/改材质、如何在后续重导出时保留改动。
5. 编写独立包与碰撞验证：
   - 新建 `playlatch/checks/check_arkit_room_package.gd` 与 `playlatch/tests/test_arkit_room_play.py`（若无 Godot 则按环境跳过或走传入路径，但在交付前必须用仓库内 `outputs/tools/Godot.app/Contents/MacOS/Godot` 实际跑通）：
     - 验证把导出的 `41069021` 房间（含 `--repair`）复制到**仓库外的临时目录**后，Godot `--headless --import` 成功；
     - 断言 `RoomShell` 与 `DiningTabletop` 均生成了 `StaticBody3D`，`ObservedScreen`（`visual_only: true`）**没有生成碰撞体**；
     - 断言移动 `DiningTabletop` 节点后其碰撞体随之移动、原位射线放空而新位命中；
     - 验证重导出新 GLB 到同一目录后，`authored` 资源（含用户对 `room.tscn` 移动节点或修改 `tabletop.tres`）保留、碰撞依然正确。
   - 检查 `playlatch/checks/check_route_room.py` 是否仍与新版 `layout.tscn` / `review.gd` 完全兼容，如有需要同步小修。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest discover -s playlatch/tests`
- `bash playlatch/checks/smoke_baseline.sh`
- 使用 `outputs/playlatch/route-trial/41069021/first` 与 `raw` 跑通新包独立复制 + headless Godot 碰撞/移件/重导检查（写出真实输出）。

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-1B_handoff.md`，包含：
1. 修改/新增文件清单；
2. 碰撞过滤（`visual_only`）、可走动 Walk 模式与宿主复用结构说明；
3. 全部单测、`smoke_baseline.sh` 与独立房间包 Godot 碰撞验收的完整真实输出；
4. 遗留边界或问题。

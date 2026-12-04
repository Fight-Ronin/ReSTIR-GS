# Task Card: WP-2B — 将跨拓扑迁移（`core.room_transfer`）接入房间重导与 Godot 确认持久化闭环

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 现状：`WP-R1` 与 `WP-R2` 已建立起场景无关的 `playlatch/core/`、`playlatch/adapters/arkitscenes.py` 与 `python -m playlatch` 主线 CLI，`core/room_transfer.py` 也已在 15/15 真实房间扰动上证明能够正确区分 `matched_unique`（`S/L/R`）、`matched_split`（`D`）和 `rejected_overscope`（`M`）。
- 目前缺口：`core/room_transfer.py` 还没有真正接入**房间包的实际重导出（`revise-room`）与 Godot 运行时/重开持久化循环**；同时仓库根目录 `README.md` 仍指向已被清理掉的旧 Hall/Radio 文档。
- 关键防坑提示：Blender 拆分网格时会自动命名如 `DiningTabletop.001`，而 Godot 4.7 导入 glTF 时会把节点名里的 `.` 转为 `_`（或重整命名），因此清单节点定位不能只靠字符串 `node.name` 匹配，应记录/利用结构化路径或子节点索引映射，并在真实 headless `--import` 后的 Godot 场景上实测验证！

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/room_transfer.py`（按需补充节点索引/层级路径字段，保持 `core/` 100% 场景无关）
- `playlatch/core/room_export.py`（补充基于已安装房间包的安全修订发布流程 `revise_room(...)`）
- `playlatch/adapters/arkitscenes.py`（补充适配 `revise_room` 的入口）
- `playlatch/cli.py`（新增 `revise-room` 子命令）
- `examples/arkit_room/room_sync.gd`（新建：在 Godot 房间实例化时按版本化清单与持久化记录应用迁移、处理待确认拆件并拦截越界合件）
- `examples/arkit_room/review.gd`（在 Walk/Preview HUD 展示迁移状态，按 `C` 一键确认待定拆件并实时更新位置与碰撞，不破坏原有 `F/R/P/E/Space/←/→` 契约）
- `examples/arkit_room/README.md`（补充 `revise-room` 与 `C` 确认工作流）
- `playlatch/README.md`（补充 `revise-room` 命令说明）
- `README.md`（更新仓库根 README，移除指向已删除 Hall/Radio/authoring 目录的失效链接，指向新主线结构并保留 `archive/restir-gs` 说明）
- `playlatch/tests/test_room_revise.py`（新建：覆盖 Python 单测 + 真实 Godot 4.7.2 无头重导、冷重开确认持久化、版本哈希变更失效以及 `M` 拦截防错绑）
- `playlatch/tests/test_cli.py`（补充 `revise-room` 参数与调度测试）
- `docs/tasks/WP-2B_handoff.md`（新建）

## Do NOT Touch
- 禁止破坏 `examples/arkit_room/room.tscn`、`selection.json`、`tabletop.tres` 现有行为，禁止破坏 `playlatch/checks/capture_route_room.gd`、`check_route_room.py`、`check_arkit_room_package.gd`、`check_room_transfer.py`、`test_core_scene_agnostic.py`、`docs/baselines/` 与 `outputs/` 下已有正式结果。
- `playlatch/core/` 下依然必须严格通过 `test_core_scene_agnostic.py` 的 AST 边界检查（零 ARKit / 数据集 / 特定场景硬编码）。

## Requirements
1. **完善清单节点定位与修订发布（`core/room_transfer.py` + `core/room_export.py` + `cli.py`）**：
   - 在 `core/room_transfer.py` 的 `nodes[]` 条目中补充可靠的 glTF 子树定位信息（例如根节点下的子节点索引路径 `path_indices` 或对应唯一识别信息），确保 Godot `--import` 后的场景树（即使节点名含 `.001` 被 Godot 改写）也能 100% 精准定位对应 `MeshInstance3D`；
   - 在 `core/room_export.py` 新增场景无关的 `revise_room(room_dir, v2_glb, selection, source, edits=None, *, allow_blocked=False, repair_store_path=None, ...)`：
     - 校验目标 `room_dir` 是合法的已导出 PlayLatch 房间包；
     - 从当前房间包（如存在 `v1` GLB）提取参考并调用 `core.room_transfer.match_room(...)` 生成版本化清单 `generated/transfer-<hash>.json`；
     - **核心安全护栏**：当任一被编辑部件判定为 `rejected_overscope` 或 `unresolved`（即 `blocked == True`）且 `allow_blocked=False` 时，**拒绝覆盖活跃的 `generated/layout.tscn`**（仅输出报告并保持旧版 `v1` 完整可玩，返回 `published=False`）；当 `allow_blocked=True`（用于审计或人工处理模式）或全部部件可安全发布（`matched_unique` / `matched_split`）时，原子发布 `v2` GLB、`generated/transfer-<hash>.json`、`generated/sync-<hash>.gd`（来自模板 `room_sync.gd`）并挂载到 `generated/layout.tscn`（同时保持 `room_collision.gd` 正常挂载与 `authored` 文件不被修改）。
   - 在 `playlatch/cli.py` 增加 `revise-room <room_dir> <v2_glb> <selection> <raw_dir> [--edits PATH] [--allow-blocked]` 子命令，默认通过 `adapters.arkitscenes` 接入。
2. **Godot 运行时同步、确认与持久化（`examples/arkit_room/room_sync.gd` + `review.gd`）**：
   - `room_sync.gd` 挂在 `generated/layout.tscn` 中（注意执行顺序要在 `room_collision.gd` 建立碰撞之前或协同更新碰撞）：
     - 读取 `generated/transfer-*.json` 与持久化存储（默认读取 `user://playlatch_repairs/<room_id>.json` 或房间属性指定的 JSON 路径，便于隔离测试）；
     - **`matched_unique`（`S/L/R`）**：自动把对应编辑（材质颜色/外置材质与位移 delta）应用到唯一目标节点；
     - **`matched_split`（`D`）**：未确认前只预览材质、**禁止位移**并将待确认项暴露给 `pending_confirmations()`；调用 `confirm_part(part_name)`（或在 `review.gd` 按 `C` 键）后，将 `{v2_sha256, part_name, decision: "confirmed_split", recipients}` 写入持久化 JSON，并**立即把位移应用到全部拆出子节点**（同步碰撞体）；
     - **冷重开与版本哈希失效**：再次冷启动同一个 `v2`（或对相同 `v2` 重新运行 `revise-room`）时，命中 `v2_sha256` 自动幂等回放已确认的 `D` 拆件编辑；若导入了哈希不同的新 `v3` GLB，旧确认自动失效并按新清单重新判定；
     - **`rejected_overscope`（`M`，当 `--allow-blocked` 载入测试时）**：拒绝施加位移与材质，并在诊断接口/HUD 明确告警（`0` 个房壳三角面被错染或错移）。
   - 在 `examples/arkit_room/review.gd` 的 HUD 中显示简洁迁移状态提示（当存在待确认拆件或被拦截合件时），支持按 `C` 确认所有待确认拆件并刷新物理/HUD，保持原有的 `F/R/P/E/Space/←/→` 测试契约 100% 不变。
3. **更新根 `README.md` 与文档**：
   - 将仓库根目录 `README.md` 更新为与当前 `core/` + `adapters/` + `examples/arkit_room/` 一致的简洁说明，去掉所有指向已删除 `authoring/`、`godot/`、`examples/hall/` 的死链接。
4. **新建端到端测试 `playlatch/tests/test_room_revise.py`**：
   - Python 单测覆盖 `revise_room` 的安全发布/`blocked` 默认拦截保留 `v1`、`--allow-blocked` 与 `test_cli.py` 新命令；
   - 真实 Godot 4.7.2 无头端到端测试（使用临时目录和独立 `HOME`，基于 `41069021` 导出的房间包及 `Blender` 或 `glb` 生成的 `R` 改名、`D` 拆成 `DiningTabletop` + `DiningTabletop.001`、`M` 对抗合件三套 `v2`）：
     1. `R` 自动迁移并重开保持；
     2. `D` 首次导入时材质覆盖两半但位移为 0 -> 按 `C`/确认后两半同步移位 + 碰撞跟随 -> **保存/冷重开以及对同 `v2` 再次执行 `revise-room` 后零确认自动幂等回放** -> **换用新哈希 `v3` 后旧确认失效**；
     3. `M` 默认被 `revise-room` 拦截保留 `v1` 完整可玩，且在 `--allow-blocked` 载入 Godot 时对 `RoomShell` 造成 `0` 错染 `0` 错移。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_revise playlatch.tests.test_cli`
- `bash playlatch/checks/smoke_baseline.sh`
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
- 检查根 `README.md` 与 `playlatch/README.md` 中的所有本地文件链接均真实存在。

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-2B_handoff.md`，包含：
1. 新增与修改文件清单；
2. `revise-room`、`room_sync.gd` 持久化结构与节点路径解析说明；
3. 全部验证命令（单测、`smoke_baseline.sh`、`check_room_transfer.py`、链接存在性检查）的完整真实输出；
4. 下一阶段（`WP-1C` 交互式选区或 `WP-2C` 外部开发者实测）的准备状态。

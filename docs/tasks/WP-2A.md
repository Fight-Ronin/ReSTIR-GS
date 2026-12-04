# Task Card: WP-2A — Stage 2 核心：基于源图证据的跨拓扑房间编辑迁移（S / L / R / D / M）

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 问题已经由 `WP-0B`（`docs/baselines/stage0_benchmark.md` 与 `docs/baselines/probe_tabletop.py`）在真实 Blender 5.3 + Godot 4.7.2 上实测钉死：
  - 原样 `S`、减面 `L`、改名 `R` 时，按唯一 `part_id` 精确匹配可通过；
  - **真拆件 `D`**（如桌面沿 X 轴一拆二，两半共享 `part_id`）时，原生继承材质只保住 26/51 面，唯一 ID 匹配暂停，**位移 0/2 完成**；
  - **真合件 `M`**（桌面并入 23,949 面房壳且对抗性保留桌面 `part_id`）时，唯一 ID 检查仍然命中 1 个节点，结果把材质和 `+0.50 m` 位移**静默错绑污染到整屋 24,000 面**（2/2 静默错绑）。
- 本任务要在不依赖 `part_id` 唯一性的前提下，用**源拟合帧选区投影（Precision × Recall）+ 3D 空间包含检查**实现跨拓扑编辑迁移器，并直接在真实房间 `41069021` 和 `42445991` 的 Blender + Godot 扰动流水线上验证！
- 注意：另一个并行的 Codex Session（WP-1S）正在修改 `route_trial.py`、`export_route_room.py` 和 `cli.py`，**本任务严禁修改这些文件**；如需读取 `selection.json` 或 GLB，请直接读取 JSON 与复用 `playlatch/arkit_capture.py`、`playlatch/authoring/glb.py`、`playlatch/repair_visibility.py`。

## Owned Files (只能创建或修改以下文件)
- `playlatch/room_transfer.py`（新建）
- `playlatch/checks/apply_room_transfer.gd`（新建）
- `playlatch/checks/check_room_transfer.py`（新建）
- `playlatch/tests/test_room_transfer.py`（新建）
- `docs/tasks/WP-2A_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/authoring/export_route_room.py`、`playlatch/checks/route_trial.py`、`playlatch/cli.py`、`examples/`、`docs/baselines/`、`outputs/` 下已有正式结果，以及所有冻结模块。

## Requirements
1. 新建 `playlatch/room_transfer.py`：
   - 实现核心匹配器（提供清晰的 Python API 与 CLI，例如 `match_room_glb(v2_glb, selection_path, raw_dir, edits, *, v1_glb=None, ...)` -> 生成版本化 JSON 清单，含 `v2_sha256`、`baseline_exact_id` 对照和 `source_backed` 结果）：
   - **源证据准备**：读取声明式（或旧版 `tabletop/screen`）选区 JSON，在每个被编辑 `part` 对应的 `fit_stamp` 相机（来自 `CaptureReader`）下建立 2D 源掩膜 `M_src`（`outline` 扣除 `exclude`，结合有效传感器深度 `z > 0`），并可选结合 `v1_glb` 计算该部件的源 3D 包围盒/面积作辅助校验。
   - **整体场景遮挡投影**：解析 `v2_glb`（正确应用 glTF 节点树变换矩阵与 `Y_UP` 逆变换回采集坐标系，跳过标记 `extras.visual_only == true` 的视觉补丁），用 `playlatch.repair_visibility.depth_buffer` 在 `fit_stamp` 视角把**整个 `v2_glb`** 一起光栅化，统计每个候选网格节点 `c`：
     - `visible_px(c)`：节点 `c` 在该视角下的可见像素总数；
     - `inside_px(c)`：落在 `M_src` 内且与拟合深度兼容（如 `abs(z * 0.001 - mesh_z) <= 0.08`）的像素数；
     - `precision(c) = inside_px(c) / visible_px(c)`（衡量节点是否溢出源选区，专杀 `M` 合件越界）；
     - `recall(c) = inside_px(c) / denom`（占源选区被候选覆盖总像素或有效像素的比例）。
     - 若 `v1_glb` 存在且在某个特写视角无法充分暴露溢出，也结合候选网格相对于 `v1` 源部件的 3D 包围盒扩展比例（或第二拟合视角投影）来防止特写帧漏检 `M` 合件！
   - **四态决策状态机**（必须与 `exact_id` 结果并列记录，方便对比）：
     - `matched_unique`：存在唯一高纯度候选（如 `precision >= 0.70` 且 `recall >= 0.50`，无其他高 `recall` 竞争者）-> 建议自动应用材质与变换（`S / L / R`）；
     - `matched_split`：存在 2 个及以上高纯度候选（各自 `precision >= 0.70`、满足最小有效像素数，合并覆盖源选区主体）-> 提议将材质同步给**全部拆出子节点**、将位移挂到共享组或需一次确认后统一步进（解决 `D` 拆半漏涂/拒移）；
     - `rejected_overscope`：存在高 `recall` 候选但 `precision < 0.50`（或 3D 体积/范围严重溢出 `v1` 部件），**即使它的 `extras.part_id` 与源部件相同**，也必须判定为越界合件并**拦截自动应用**（`blocked: true`，解决 `M` 静默错绑）；
     - `unresolved`：无有效可见支持。
2. 新建 `playlatch/checks/apply_room_transfer.gd` 与 `playlatch/checks/check_room_transfer.py`：
   - 用本机 Blender 5.3.0 + Godot 4.7.2（参考 `docs/baselines/probe_tabletop.py` 的内存管道导出思路或临时目录，绝不破坏已有正式文件）对以下两间真实房间的真实 GLB 跑 `S / L / R / D / M` 五重扰动实测：
     - **房间 1（`41069021` 客厅）**：目标部件 `DiningTabletop`（来自 `outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb`，配合 `playlatch/reference/arkit_41069021_selection.json`）；
     - **房间 2（`42445991` 餐厅）**：分别测试 `DiningTable` 和非水平部件 `WickerBasket`（来自 `outputs/playlatch/route-trial/42445991/room/generated/` 对应 GLB，配合 `playlatch/reference/arkit_42445991_selection.json`）。
   - 对每种扰动（`S` 原样、`L` 50% Decimate、`R` 改名且删除或保留 `part_id`、`D` 沿 X 轴真拆成 2 个独立 Mesh 对象、`M` 与 `RoomShell` 合并且**对抗性保留原 `part_id`**），在 Godot 4.7.2 headless 中同时执行并对比 **Baseline（`exact_id`）** 与 **PlayLatch（`room_transfer.py` 清单）**：
     - 检查实际着色的三角形总数、实际移动的节点与三角形总数、是否错染/错移 `RoomShell`。
     - 验收门槛：`S / L / R` 全部自动正确落地；`D` 覆盖两半且双半共同位移（0 漏涂）；`M` 被拦截，**`RoomShell` 错染/错移 = 0（静默错绑 = 0）**。
3. 新建 `playlatch/tests/test_room_transfer.py`：
   - 纯内存合成几何 + 虚拟相机测试（无需 Blender/Godot 也能在 CI 快速跑），覆盖 `S / L / R / D / M`（含对抗保留 `part_id` 的 `M`）以及 `unresolved`。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_transfer`
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`（使用本机 `/Applications/Blender.app/Contents/MacOS/Blender` 与 `outputs/tools/Godot.app/Contents/MacOS/Godot` 跑通 `41069021` 和 `42445991` 的完整 `S/L/R/D/M` 对照表）

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-2A_handoff.md`，包含：
1. 新增文件清单与 `room_transfer.py` 决策阈值设计；
2. `test_room_transfer.py` 完整输出；
3. `check_room_transfer.py` 在 `41069021` 与 `42445991` 上 **Baseline（`exact_id`） vs PlayLatch（`room_transfer`）** 的 `S / L / R / D / M` 实测对照表与完整运行日志；
4. 边界限制或下一步接 `WP-2B`（Godot UI 持久化与确认交互）的建议。

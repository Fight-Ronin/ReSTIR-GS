# Task Card: WP-3C — 跨姿态刚体 ICP 配准候选（`matched_relocated`）与确认闭环

## Context
- 项目主线：`3 -> 2 -> 1` → Stage 3 鲁棒性深化，最新提交 `32704ad`。
- 现状：`playlatch/core/room_transfer.py` 在部件保持拍摄原位（`S/L/R/D/M`）时表现完美（15/15 基准通过，0 房壳误绑），但如果美术在 Blender 里顺手把家具**平移（如 `+0.8 m`）或旋转（如绕 Y 轴转 `35°`）**后再导出 `v2.glb`，原始源视角射线打空会落入 `unresolved`。
- 目标：在严格坚持“**零静默误绑、绝不误吸房壳、同款多件歧义必拒**”的前提下，当源视角判定为 `unresolved` 且具备 `v1_glb` 参考几何时，执行基于 **PCA 主轴 + 截断双向 Kabsch ICP** 的跨姿态刚体匹配，产生新状态 **`matched_relocated`**，强制进入确认队列（与 `matched_split` 同等级保护），确认后持久化为 `confirmed_relocated`。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/room_transfer.py`（严格保持 100% 场景无关，通过 `test_core_scene_agnostic.py` AST 边界检查）
- `examples/arkit_room/room_sync.gd`
- `playlatch/tests/test_room_transfer.py`
- `playlatch/tests/test_room_revise.py`
- `docs/tasks/WP-3C_handoff.md`

## Do NOT Touch
- 禁止修改 `playlatch/core/{capture,glb,reconstruct,room_export,room_package,selection_picker,surface_completion,visibility}.py`、`playlatch/adapters/*`、`playlatch/cli.py`、`examples/arkit_room/{review.gd,review.tscn,room.tscn,room_collision.gd,room_style.gd,room_postprocess.gdshader,project.godot.in}`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/{test_cli,test_core_scene_agnostic,test_pick_room,test_room_style,test_tum_adapter,test_wp2c_trial}.py`、`outputs/`。

## Requirements
1. **跨姿态刚体配准（`playlatch/core/room_transfer.py`）**：
   - 仅当 `source_backed` 初步判定 `status == "unresolved"` 且提供了 `v1_glb`（即 `originals[0]` 存在）时触发跨姿态候选搜索（对已命中 `matched_unique` / `matched_split` 或已被拦截的 `rejected_overscope` **绝不覆盖**）。
   - **严格候选过滤（防误吸房壳 / 防噪声）**：
     - 仅考虑未被本次 `match_room` 中任何其它部件（原位已匹配）认领的 `v2` 物理节点；
     - 用参考网格 $P_1$ 与候选节点 $P_2$ 的表面积比与排序后主轴包围盒尺度比过滤掉明显过大的节点（例如面积比超出 `[0.45, 2.2]` 或最长边比超出 `[0.65, 1.55]` 直接排除——确保 24,000 面合件绝无可能通过过滤！）。
   - **PCA 4 旋转初值 + 截断双向 Kabsch ICP（复用 `scipy.spatial.cKDTree` + NumPy SVD）**：
     - 在 $P_1$ 与 $P_2$ 表面按面积确定性均匀采样（如固定随机种子 `np.random.default_rng(0)` 采样至多 400 点）；
     - 计算两者的质心与 PCA 主轴基 $U_1, U_2$，枚举 4 组右手系正交符号翻转（$\det R = +1$）初始化刚体变换 $(R, t)$，再迭代执行至多 25 轮截断 Kabsch ICP（每轮剔除超出距阈的异常对应并重算 SVD）；
     - 在最佳刚体对齐下计算**双向内点覆盖率**：$r_{1\to 2} = \text{mean}(d(R X_1 + t, X_2) \le \tau)$ 与 $r_{2\to 1} = \text{mean}(d(X_2, R X_1 + t) \le \tau)$（$\tau = \max(0.04, 0.06 \cdot \text{diag}_1)$）以及对称内点 RMS 误差；
     - **唯一性护栏（防同款家具互换）**：要求最佳候选满足 `min(r12, r21) >= 0.78` 且 `rms_m <= 0.035`，且与次优候选得分之差至少 `>= 0.15`（若存在两件同形体竞争，必须保持 `unresolved`，绝不猜测！）；同时确认候选本身在原始位姿上确实发生了显著刚体移动（平移 `>= 0.05 m` 或旋转 `>= 5°`），避免静默吞掉无意义的近零错配。
   - **统一契约输出**：
     - 命中时返回 `source_backed`：
       - `status = "matched_relocated"`
       - `blocked = False`
       - `recipients = [best_node.index]`
       - `translation_requires_confirmation = True`
       - `relocation = dict(translation_m=[...], rotation_deg=float, inlier_12=float, inlier_21=float, rms_m=float, runner_up_gap=float)`
       - `reason` 写明几何配准摘要。
   - 保持 `check_room_transfer` 现有 15/15 案例（`S/L/R/D/M`）100% 行为不变。

2. **Godot 运行时确认与持久化（`examples/arkit_room/room_sync.gd`）**：
   - 将 `matched_relocated` 纳入与 `matched_split` 同级的确认闭环：
     - 确认记录的 `decision` 字段按状态区分：`matched_split -> "confirmed_split"`，`matched_relocated -> "confirmed_relocated"`（保持 `{"v2_sha256", "part_name", "decision", "recipients"}` 结构统一，供 `WP-3D` 编辑器插件共用）；
     - 未确认前：在候选网格预览材质，挂起位移编辑与自定义 `Area3D`/脚本挂件（打 `playlatch_pending = true` 并保存原本属性），加入 `pending_confirmations()`；
     - 确认后（`confirm_part` / 按 `C`）及冷重开读到已保存 `confirmed_relocated` 记录时：应用位移、恢复玩法挂件并清除 `playlatch_pending`；当 `v2` 哈希变更时失效并重新要求确认。

3. **严谨测试（`test_room_transfer.py` + `test_room_revise.py`）**：
   - `test_room_transfer.py`：
     - 部件平移 + 旋转（如 `+0.8 m` + 绕轴转 `35°` 且改名删 `part_id`）→ 识别为 `matched_relocated`、`translation_requires_confirmation=True`，且精确还原位移与旋转角度；
     - 两把几何完全相同的复制家具同时出现在 `v2` → 因次优竞争边距不足，必须保持 `unresolved`（0 静默误绑）；
     - 合并房壳后再整体移动 → 因面积/包围盒尺度比超标，保持 `unresolved` 或 `rejected_overscope`（绝不匹配房壳）。
   - `test_room_revise.py`：
     - 注意审视现有 `test_unresolved_audit_holds_attachments_without_a_recipient`：该用例原用“移出选区”制造 `unresolved`——请将其改为通过**删除/严重形变或双复制歧义**制造真正的 `unresolved`（保留对其隔离断言的完整强度！），并**新增真实 Godot 4.7.2 用例 `test_relocated_confirm_cold_reopen_and_gameplay_attachment`**：把 `DiningTabletop` 在 `v2` 中改名、删 ID、平移 `+0.8 m` 并旋转 `30°`，验证 `revise-room` 发布为 `matched_relocated`、首次打开挂起位移与 `Area3D`、按 `C` 确认写入 `confirmed_relocated` 后位移与触发器生效、冷重开保持确认、换哈希重确认！

## Verification (运行并如实贴入 `docs/tasks/WP-3C_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_transfer playlatch.tests.test_room_revise`
2. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
3. `git diff --check`

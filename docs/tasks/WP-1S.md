# Task Card: WP-1S — Stage 1 收尾：体检主指标修正、内置叠加检查图与动态房间 README

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 刚刚在全新房间 `42445991` 跑通 Stage 1 时暴露了三处细节摩擦：
  1. `playlatch/checks/route_trial.py` 的 `risk`（多视角 5°/5 cm 规则）在新房间 Spearman 跌到 `0.0418`，把白墙天花板误判为弱支持并误杀 `24.1%` 正确射线；而简单的 `hit_only_risk`（网格未命中率）在 `41069021`（`0.9608`）和 `42445991`（`0.9736`）两间房都稳定有效；
  2. `export_route_room.py` 目前不输出选区叠加图与部件 Z 轴跨度，切进椅背/地面时不易第一时间发现；
  3. 导出房间内的 `README.md` 目前直接复制 `examples/arkit_room/README.md`，里面写死了 `DiningTabletop` / `tabletop.tres`，导出 `42445991` 等新房间时会误导使用者。
- 注意：另一个并行的 Codex Session（WP-2A）正在新建 `playlatch/room_transfer.py` 等 Stage 2 模块，**本任务严禁修改或触碰 `room_transfer` 相关文件**。

## Owned Files (只能创建或修改以下文件)
- `playlatch/checks/route_trial.py`
- `playlatch/authoring/export_route_room.py`
- `playlatch/cli.py`
- `playlatch/tests/test_cli.py`
- `playlatch/tests/test_room_selection.py`
- `docs/tasks/WP-1S_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `examples/arkit_room/*`（保持原有参考示例不变）、`playlatch/room_transfer.py`、`playlatch/checks/check_room_transfer.py`、`playlatch/checks/apply_room_transfer.gd`、`playlatch/tests/test_room_transfer.py`、`playlatch/checks/check_route_room.py`、以及所有冻结模块。

## Requirements
1. 更新 `playlatch/checks/route_trial.py`：
   - 将跨房间稳定的 `hit_only_risk` 提升为主排序与风险定位指标：
     - `freeze()` 结尾同时输出 `Frozen worst hit-only second`（保留原有 `Frozen worst supported second` 诊断输出以免破坏旧日志解析）；
     - `score()` 在保留 `ranks`、`ranking_goal_met` 等原有字段的基础上，新增 `hit_only_ranking_goal_met`（基于 `ranks["hit_only_risk"]` 判断 `spearman > 0.5 and in_worst_quartile`），并将 `route-check.jpg` 的代表秒选帧改为同时覆盖 `ranks["hit_only_risk"]["predicted_worst"]`、`ranks["hit_only_risk"]["actual_worst"]` 与最低 `hit_only_risk` 秒段（不再只围绕失效的 `risk` 挑帧）。
2. 更新 `playlatch/authoring/export_route_room.py` 与 `playlatch/cli.py`：
   - 扩展 `export(frozen, raw_dir, output, *, repair=False, selection=None, overlay=None)`（以及 `export_route_room.py` `__main__` 和 `cli.py` `export-room` 的 `--overlay PATH` 可选参数，注意 `cli.py` 只在 `overlay is not None` 时透传或检测签名）；
   - 当传入 `overlay` 路径时，生成类似 `selection_overlay.jpg` 的高可读校验板：对每个拆出的 `part`，并排画出 `fit_stamp` 原图+多边形选区（含 `exclude`）以及经过整房深度遮挡后该部件实际导出三角面的绿色覆盖投影与 `inside / visible` 像素比例；若 `parts` 为空，生成一条简洁的 `RoomShell` 说明图或跳过提示；
   - 在 `export()` 返回的 JSON 中新增 `part_bounds` 字段：记录每个导出节点（不含空节点）在 glTF Y-up 坐标下的 `min_m`、`max_m`、`size_m`（含高度跨度 `y_span_m`），方便一眼识别垂直越界漏切；
   - 在 `export()` 打包 `staged / "README.md"` 时动态生成适配当前导出内容的使用说明：
     - 若包含 `DiningTabletop` 且使用了 `tabletop.tres`（`tabletop_index is not None`），可继续说明 `tabletop.tres` 材质编辑；
     - 否则根据实际导出的 `parts` 与 `patches` 动态列出各部件名称、`visual_only` 状态与标准 `python -m playlatch export-room` 复现命令（绝对不能再对 `42445991` 出现 `DiningTabletop` / `ObservedScreen`）。
3. 补充单测到 `playlatch/tests/test_cli.py` 与 `playlatch/tests/test_room_selection.py`：
   - 验证 `export-room --overlay` CLI 解析与透传；
   - 验证 `export()` 返回 `part_bounds`、生成动态 `README.md`（不含错配房间名称）以及 `--overlay` 成功输出有效图片；
   - 验证 `route_trial.score` 输出 `hit_only_ranking_goal_met`（可用轻量合成测试或调用测试函数）。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_cli playlatch.tests.test_room_selection`
- 使用 `outputs/playlatch/route-trial/42445991/first` 与 `outputs/playlatch/arkitscenes-42445991` 通过 `python -m playlatch export-room ... --selection playlatch/reference/arkit_42445991_selection.json --overlay ...` 导出到临时目录，校验 `part_bounds`、动态 `README.md` 和生成的 `overlay` 图片，然后清理临时目录。
- `bash playlatch/checks/smoke_baseline.sh`

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-1S_handoff.md`，包含：
1. 修改文件清单；
2. `route_trial.py`、`export_route_room.py` 与 `cli.py` 的改动摘要；
3. 上述测试与 `42445991` `--overlay` 实跑的完整真实输出。

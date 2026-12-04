# Task Card: WP-2C-prep — `WP-2C` 外部开发者对照试验包制备、文档收口与 `pick-room` 关服按钮

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`），当前最新提交为 `7b9239a`。
- 前期所有技术工作包（`WP-0A/0B/0C`、`WP-1A/1B/1S/1C`、`WP-2A/2B/2D/2E`、`WP-R1/R2`）均已交付且 62 项全量回归 + 15/15 跨拓扑迁移基准全绿。
- 当前只差最后一道产品门禁：**`WP-2C`（3 位外部开发者 × 2 场景对照试验）**。在此之前，需要：
  1. 在 `pick-room` 前端 UI 暴露一键关闭按钮（调用后端已实现的 `/api/shutdown`），免去开发者保存后还得切回终端按 `Ctrl-C` 的小摩擦；
  2. 把 `docs/execution_plan.md` 与 `docs/README.md` 更新对齐到当前真实代码与模块结构；
  3. 制作可直接交给外部试用者与主试人的 `WP-2C` 试验手册、交叉分组与计时/错绑计分表，并实现一个无外部写入污染的可复现试用包制备脚本 `playlatch/checks/prepare_wp2c_trial.py`。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/selection_picker.py`（仅补充页面 `Done & close` 按钮直连已有 `/api/shutdown` 及相应 JS 提示，保持 100% 场景无关与 AST 边界合规）
- `docs/execution_plan.md`（刷新状态表与当前文件引用，标记已完成 WP 并聚焦下一里程碑 `WP-2C`）
- `docs/README.md`（清理旧 hall/office/radio 描述，收录 `docs/trials/WP-2C_protocol.md` 与 `docs/baselines/stage0_benchmark.md`）
- `docs/trials/WP-2C_protocol.md`（新建：3 人 × 2 场景外部开发者交叉对照试验方案、环境准备说明、对照组 vs PlayLatch 任务步骤与通过判据）
- `docs/trials/WP-2C_scorecard.csv`（新建：标准试验采集记录表，拆分机器耗时、人工有效工时、错绑数、拆件确认、留存意愿）
- `playlatch/checks/prepare_wp2c_trial.py`（新建：自包含试用工作区生成与冒烟自检工具，可在 `--output DIR` 构建两套对照场景的清晰任务目录并可生成真实 Blender/示例修订）
- `playlatch/tests/test_wp2c_trial.py`（新建：校验 `Done & close` 与 `/api/shutdown`、文档本地链接完整性，以及 `prepare_wp2c_trial` 生成的 trial workspace 结构与修订检查）
- `docs/tasks/WP-2C-prep_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/core/{capture,glb,reconstruct,room_export,room_package,room_transfer,visibility}.py`、`playlatch/adapters/*`、`examples/*`、`playlatch/cli.py`、`playlatch/README.md`、`playlatch/reference/*`、`playlatch/tests/test_core_scene_agnostic.py`、`playlatch/checks/{apply_room_transfer.gd,capture_route_room.gd,check_arkit_room_package.gd,check_room_transfer.py,check_route_room.py,smoke_baseline.sh}`、`outputs/`。
- 禁止改写 `docs/execution_plan.md` 中已经记录的真实历史实测数值（如 `Spearman 0.961–0.984`、`92.4%`、`0` 面、`26` 面、`5.11 s`）。

## Requirements
1. **`pick-room` 一键关服 UX 完善（`playlatch/core/selection_picker.py`）**：
   - 在页脚 `#actions` 增加 `<button id="finish">Done &amp; close</button>`（不改变现有 `Preview` / `Save selection.json` 行为与快捷键）；
   - 点击时：如果前端发现存在未保存改动（即 `revision > savedRevision` 或从未保存），先温和提示 `"Unsaved changes in editor. Save first or click Done & close again to exit."`（二次确认后才关服，避免误点丢失选区！）；若无未保存改动或已确认退出，调用 `POST /api/shutdown`，并在页面显示可安全关闭标签页的明确提示（包含下一步 `export-room` 命令）。
   - 注意在后端 `/api/shutdown` 处理中确保 HTTP 响应刷新完成后再触发 `server.shutdown()`（例如在独立 daemon thread 中调用 `server.shutdown()`，避免 `serve_forever` 线程或当前请求处理线程死锁，并在 `test_wp2c_trial.py` 中实际测试不死锁返回 200 JSON 后服务 cleanly 退出 `serve_forever()`！）。

2. **主计划与文档索引同步（`docs/execution_plan.md` + `docs/README.md`）**：
   - 检查并移除 `docs/execution_plan.md` 与 `docs/README.md` 中已不存在的旧文件链接（如 `export_route_room.py`、`repair_store.gd`、`surface_repair.py`、`examples/hall` 等），改用当前 `playlatch/core/*`、`playlatch/adapters/*`、`examples/arkit_room/*` 等真实存在的文件路径，确保全部本地 markdown 链接存在有效；
   - 在 `docs/execution_plan.md` 增加清晰的状态一览（`WP-0A/0B/0C`、`WP-1A/1B/1S/1C`、`WP-2A/2B/2D/2E`、`WP-R1/R2` 已完成，当前激活里程碑为 `WP-2C`）。

3. **`WP-2C` 外部试验方案与试跑包生成器（`docs/trials/` + `playlatch/checks/prepare_wp2c_trial.py`）**：
   - `docs/trials/WP-2C_protocol.md`：
     - **实验设计（3 位开发者 × 2 场景交叉对照）**：
       - **Scene A（`42445991` 餐厅）**：首次导出带可移动餐桌 `DiningTable` + 篮子 `WickerBasket`，开发者在 `room.tscn` 给餐桌挂接材质编辑与 `Area3D` 拾取/触发子节点；随后把导出 `.glb` 在 Blender 里改名/拆分（模拟真实减面拆件修订）并检验触发器与材质跟随迁移；
       - **Scene B（`41069021` 餐桌 + 电视墙补洞 + 对抗合件）**：使用 `pick-room` 标出 `DiningTabletop` 与缺损屏幕区域导出 `--repair`，在 Blender 分别产出正常修订与意外合进房壳的对抗 `v2.glb`，验证默认护栏保护 `v1` 与按 `C` 确认持久化；
       - 明确 **对照组（原生 Blender + Godot 手工流程）** vs **实验组（PlayLatch `pick-room -> export-room -> Blender -> revise-room -> C`）** 的交叉平衡分配矩阵（P1/P2/P3），清晰规定只计 **Human Active Time**（单列 `machine_wait_s` 不算人工修复时间）、记录 **Silent Misbindings** 与 **Would Export v2** 真实留存判断；
       - 明确写出 `requirements-repair.txt` 与额外 `freeze` 依赖（`scikit-image==0.26.0`, `fast-simplification==0.2.0`）的清晰安装指令与验证命令。
   - `docs/trials/WP-2C_scorecard.csv`：含干净 CSV 表头（`participant_id,order,scene_id,method,machine_wait_s,pick_or_prepare_s,authoring_edit_s,reimport_rebind_s,human_active_total_s,silent_misbindings,blocked_safely,gameplay_attachment_survived,exported_v2_voluntarily,notes`）和示例占位行。
   - `playlatch/checks/prepare_wp2c_trial.py`：
     - `python -m playlatch.checks.prepare_wp2c_trial --output DIR [--verify]`：
     - 不在仓库 `outputs/` 下写临时文件；在用户指定的 `--output DIR` 构建 `scene_a_42445991/` 与 `scene_b_41069021/` 的试用工作区（复制 `README` 指引、参考 `selection.json`、示例 `edits.json`，并在本地 `outputs/playlatch/route-trial/` 存在时一键导出干净的自包含 `v1` 房间模板 `room_native/` 与 `room_playlatch/`，同时可用真实 Blender 5.3.0 生成 1 个拆分 `v2_split.glb` 与 1 个合并 `v2_merge.glb` 供快速对照或 `--verify` 模式直接跑一遍 `revise-room` 验证）；若本地无 Blender 或 `outputs/`，优雅给出清晰提示或仅验证结构（测试可分别验证合成夹具 + 本地真实资产）。

4. **全链路自测与文档链接检验（`playlatch/tests/test_wp2c_trial.py`）**：
   - 测试 `selection_picker` 的 `Done & close` 按钮存在于 HTML、`/api/shutdown` 在真实服务器线程（或沙箱 socketpair fallback 下）触发时干净退出且无死锁（真实 TCP 可用时验证 `serve_forever()` 返回）；
   - 测试 `docs/execution_plan.md`、`docs/README.md`、`docs/trials/WP-2C_protocol.md` 内所有相对 markdown 本地链接全部指向存在的文件；
   - 测试 `docs/trials/WP-2C_scorecard.csv` 可被 Python `csv.DictReader` 无错误解析且列齐；
   - 测试 `prepare_wp2c_trial` 在临时输出目录的运行与校验逻辑（在合成数据及存在真实局部产物时均可跑通）。

## Verification (运行并如实贴入 `docs/tasks/WP-2C-prep_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_pick_room playlatch.tests.test_wp2c_trial`
2. 使用 `${TMPDIR%/}/playlatch-repair-venv/bin/python -m playlatch.checks.prepare_wp2c_trial --output <tmp_dir> --verify` 在临时目录端到端验证试用包制备（含 Blender + `revise-room` 校验）。
3. `bash playlatch/checks/smoke_baseline.sh`
4. `git diff --check`

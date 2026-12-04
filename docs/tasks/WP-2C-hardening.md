# Task Card: WP-2C-hardening — 1-Click RGB-D 魔棒选区（`/api/wand`）与单指令安装收口

## Context
- 项目主线：`3 -> 2 -> 1`，最新代码已在 GitHub `origin/dev`（commit `13ab09a`）。
- 现阶段痛点（外测前最后一次产品磨合）：
  1. 在 `pick-room` 里手工逐点勾勒多边形（10–25 个点）对首次接触 PlayLatch 的开发者偏慢；其实当下我们已有当前 fit 帧的对齐 RGB + 公制深度图与相机内参，完全可以零新权重依赖实现 **1-Click RGB-D 魔棒选区**（点击一下物体或桌面，自动给出可继续微调的闭合 `outline` 多边形）。
  2. `scikit-image==0.26.0` 与 `fast-simplification==0.2.0` 仍游离在 `requirements-repair.txt` 之外，导致 `WP-2C` 指南需要两次 `pip install`，且测试默认环境会跳过真实 `freeze` 检查。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/selection_picker.py`（增加场景无关的 `wand_outline(...)` 方法、`POST /api/wand` 路由及前端点击模式开关；严格通过 `test_core_scene_agnostic.py`）
- `playlatch/tests/test_pick_room.py`（增加合成捕获与真实 `41069021`/`42445991` 的魔棒 `object`/`plane` 测试、`POST /api/wand` HTTP 测试、空深度像素报错测试与接续预览测试）
- `playlatch/tests/test_wp2c_trial.py`（如前端脚本模拟 DOM 需要新增元素兼容或回归补充则更新）
- `pyproject.toml`（新建：标准轻量打包配置，`playlatch` CLI 入口与可选 extras）
- `playlatch/requirements-repair.txt`（纳入 `scikit-image==0.26.0` 与 `fast-simplification==0.2.0`，消除分步安装）
- `playlatch/tests/README.md`（更新为单条 `pip install -r playlatch/requirements-repair.txt`）
- `docs/trials/WP-2C_protocol.md`（简化环境配置为单步 `requirements-repair.txt` 安装）
- `playlatch/checks/prepare_wp2c_trial.py`（确保分发的 `runtime/` 指南与依赖清单同步）
- `docs/tasks/WP-2C-hardening_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/core/{capture,glb,reconstruct,room_export,room_package,room_transfer,visibility}.py`、`playlatch/adapters/*`、`examples/*`、`playlatch/cli.py`、`playlatch/reference/*`、`playlatch/tests/test_core_scene_agnostic.py`、`playlatch/checks/{apply_room_transfer.gd,capture_route_room.gd,check_arkit_room_package.gd,check_room_transfer.py,check_route_room.py,smoke_baseline.sh}`、`outputs/`。
- `playlatch/core/selection_picker.py` 严禁出现任何数据集、场景或 ARKit 相关字面量与导入。

## Requirements
1. **场景无关 1-Click RGB-D 魔棒选区（`playlatch/core/selection_picker.py`）**：
   - 新增纯几何、零新外部权重依赖的函数 `wand_outline(view: ViewObservation, x: int, y: int, *, mode="object", depth_tol_m=0.05, normal_deg=28.0) -> dict` 以及 `SelectionSession.wand_outline(stamp, x, y, *, mode="object")`：
     - 校验 `(x, y)` 在图像范围内且 `view.depth_m[y, x] > 0`；无有效深度时抛出带清晰英文提示的 `ValueError`。
     - 将有效像素反投影到相机空间三维点 `P`：
       - **`mode == "object"`（三维空间连通分量）**：计算相邻 4 邻域像素间的三维欧氏跳变距离，按自适应阈值（例如 `max(depth_tol_m, 0.03 * local_z)`）构建 `(2h-1, 2w-1)` 键网格并用 `cv2.connectedComponents` 一次精确提取与 `(x, y)` 连通的三维表面连通域（仅需毫秒级且能被前景/背景深度跃迁清晰断开）。
       - **`mode == "plane"`（共面区域生长）**：以种子点周围有效邻域估算局部位面法线 `n0` 与原点 `p0`（若有效点不足则报 `ValueError`），筛选满足有效深度、点到平面距离 `<= depth_tol_m` 且局部法线与 `n0` 夹角在 `normal_deg` 内的像素并取包含 `(x, y)` 的 4-邻域连通分量。
     - 对提取的掩码计算外轮廓 `cv2.findContours(..., cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)` 并用 `cv2.approxPolyDP` 简化为顶点数适中（>= 3 个有效整数 `[x, y]` 对、像素面积非零）的可编辑多边形 `outline`；确保返回的 `outline` 可直接通过 `room_export.polygon(...)` 校验。
     - 返回 `{"outline": [[x, y], ...], "pixels": int(area), "mode": mode}`。
   - HTTP API 新增 `POST /api/wand`：
     - 校验同源 `Origin` 与 `application/json`，接收 `{"stamp": ..., "x": ..., "y": ..., "mode": "object"|"plane"}`，成功返回 200 JSON，非法帧/坐标/空深度/无效 mode 返回 400 `{"error": ...}`。
   - 自包含 HTML5 Canvas 前端增强：
     - 在 `#partFields` 增加直观的点击工具下拉（`Click tool`: `Draw vertices` 默认 / `Wand · connected 3D object` / `Wand · planar surface`）以及操作提示（支持 `Shift+Click` 快速魔棒）；
     - 若选中 `Outline` 模式并用魔棒点击：调用 `/api/wand` 后把返回的 `outline` 填入当前 Part（若该 Part 尚无任何顶点，允许直接对齐到当前浏览帧 `fit_stamp` 后写入，十分符合新上手操作直觉！），保存前一条 `outline` 或通过标准撤销/重绘可修改，不破坏原有逐点点击、`Undo point`、`Clear polygon`、`Done & close` 与全部前端单测。

2. **完整依赖与包入口收口（`pyproject.toml` + `playlatch/requirements-repair.txt` + 文档同步）**：
   - 创建根目录 `pyproject.toml`：定义 `playlatch` 包（`[project]` + `playlatch.cli:main` 入口，依赖对齐 `requirements-repair.txt`）。
   - 更新 `playlatch/requirements-repair.txt` 纳入 `scikit-image==0.26.0` 与 `fast-simplification==0.2.0`。
   - 同步精简 `playlatch/tests/README.md`、`docs/trials/WP-2C_protocol.md` 与 `playlatch/checks/prepare_wp2c_trial.py` 内的环境准备脚本，改为单步安装；保持文档中所有相对本地链接有效，不破坏 `test_wp2c_trial.py` 任何校验逻辑。

3. **全面测试（`test_pick_room.py` + `test_wp2c_trial.py`）**：
   - 在 `test_pick_room.py` 测试：
     - 合成场景点击前景 `RedCrate` 中心使用 `object` 与 `plane` 模式均能产出合法闭合轮廓，且经 `preview_selection` 命中正确面片、不溢出到背景墙；点击无深度像素抛出 `ValueError` / HTTP 400；
     - 在本地真实冻结数据（`41069021` `DiningTabletop` 与 `42445991` `DiningTable`/`WickerBasket` 区域内部点）分别实测 `POST /api/wand`（支持 `plane` 与 `object`），验证返回的轮廓直接传入 `POST /api/preview` 能正确选中目标部位而不吞并整屋房壳！

## Verification (运行并如实贴入 `docs/tasks/WP-2C-hardening_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_pick_room playlatch.tests.test_wp2c_trial`
2. `PYTHONPATH=/private/tmp/playlatch-region-deps bash playlatch/checks/smoke_baseline.sh`
3. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
4. `git diff --check`

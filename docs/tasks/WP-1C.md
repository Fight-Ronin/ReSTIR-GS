# Task Card: WP-1C — 交互式选区拾取器（`pick-room`）打通陌生房间 10 分钟上手闭环

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`），当前刚完成 `WP-2B` 与检查点提交 `c524dd8`。
- 当前缺口：Stage 1 要求任意陌生房间在约 10 分钟内完成 `freeze -> score -> selection -> export-room`，但目前 `selection.json`（如 `playlatch/reference/arkit_41069021_selection.json`、`playlatch/reference/arkit_42445991_selection.json`）仍依赖手工填写 `fit_stamp` 与像素多边形坐标。
- 目标：在不引入任何重型第三方 UI/Web 框架的前提下，基于 Python 标准库 `http.server` + 单文件本地 HTML5 Canvas 与 `playlatch.core.room_export` 现有选区/拟合函数，实现场景无关的 `pick-room` 交互式选区拾取与实时 3D 预览保存工具。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/selection_picker.py`（新建：场景无关的 `SelectionSession`、帧与风险提示摘要、实时反投影预览与覆盖图生成、纯标准库 `ThreadingHTTPServer` 与自包含 HTML5 Canvas 前端）
- `playlatch/adapters/arkitscenes.py`（新增 `pick(...)` 适配入口）
- `playlatch/cli.py`（新增 `pick-room` 子命令）
- `playlatch/README.md`（在工作流与命令列表补充 `pick-room` 说明）
- `playlatch/tests/test_pick_room.py`（新建：覆盖合成 Y-up 与真实冻结房间选区预览三角面数一致性、零件先后遮挡互斥、patch 平面预览、HTTP API 往返、原子保存校验与异常输入报错）
- `playlatch/tests/test_cli.py`（补充 `pick-room` 参数解析与调度测试）
- `docs/tasks/WP-1C_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/core/room_export.py`、`playlatch/core/room_transfer.py`、`playlatch/core/reconstruct.py`、`playlatch/core/capture.py`、`playlatch/core/glb.py`、`playlatch/core/room_package.py`、`playlatch/core/visibility.py`。
- 禁止修改 `examples/`、`playlatch/checks/`、`playlatch/reference/`、`playlatch/tests/test_core_scene_agnostic.py`、`docs/baselines/` 与 `outputs/`。
- `playlatch/core/selection_picker.py` 必须严格通过 `test_core_scene_agnostic.py` 的 AST 边界检查（禁止出现 `arkit`、`arkitscenes`、`adapters`、`checks`、`lowres_*`、`diningtabletop`、`observedscreen`、`41069021`、`42445991` 等导入或字面量）。

## Requirements
1. **场景无关交互选区核心与实时预览（`playlatch/core/selection_picker.py`）**：
   - 构建核心类 `SelectionSession(mesh, route, source, capture_id, output_path, *, score=None, freeze=None, initial_selection=None)`：
     - `mesh`、`route`（含 `fit_stamps` / `world_to_cam` / `k` / `size`）、`source: CaptureSource` 均为场景无关接口；不直接硬编码文件布局，也不依赖外部数据集名称。
     - 从 `fit_stamps` 生成帧列表 `frames_summary()`：包含序号 `index`、时间戳 `stamp`、相对时刻 `time_s`、深度有效像素比例 `depth_valid_fraction`、分辨率 `[width, height]`，以及若提供了 `score` / `freeze` 时基于视域或相邻评审段的风险摘要（标出高风险帧区间提示用户关注潜在缺洞区域）。
     - `frame_png(stamp)`：输出按需编码的 RGB 帧 PNG 字节；可附带深度无效区域提示图或独立参数返回深度掩码预览，辅助判断哪些区域缺深度。
     - `preview_selection(config)`：
       - 直接调用并复现 `playlatch.core.room_export` 的 `normalize_selection`、`fit_frame`、`selected_faces`（注意按顺序扣减已分配给前面 `parts` 的面，与 `room_export.split_parts` 完全一致！）、`fit_patch` 与 `overlay_row` 逻辑；
       - 支持仅预览 `parts`、仅预览 `patches`，或完整 `selection`（`parts` 为空时也应能单独预览 `patches`）；
       - 为每个 `part` 返回 `name`、`fit_stamp`、`faces`（实际分到的三角面数）、`coverage`、`containment`、`bounds`（min/max/span）以及 base64 编码 PNG 预览图（左图显示金色 `outline` 与粉色 `exclude`，右图高亮选中三角面覆盖，标注三角面数与覆盖率）；
       - 为每个 `patch` 返回 `name`、`fit_stamps`、`faces`、`vertices`、合法深度采样点数，以及 base64 编码 PNG 预览图（在首个选定帧上绘制框/多边形及拟合平面网格重投影）；
       - 若选区格式非法、跨时间戳、无有效深度或零面积多边形，抛出带明确报错文本的 `ValueError`，不崩掉服务。
     - `save_selection(config)`：
       - 先通过 `preview_selection(config)` 校验并确认至少结构合法且所有配置项可成功拟合/选取；
       - 将规范化后的 clean JSON-serializable 对象（保留整数像素点、`fit_stamp(s)`、`boxes_xyxy` / `polygons`、`exclude`、`normal_filter`、`editable_material`、`visual_only`、`min_rgb`/`max_rgb`）通过同目录临时文件 + `os.replace` 原子写入 `output_path`。
   - 提供纯标准库 `ThreadingHTTPServer` 与自包含 HTML5 Canvas 单页界面（**零外部 CDN / 外部 JS 依赖**）：
     - HTTP API：
       - `GET /`：返回单页 HTML（支持在浏览器画布上：浏览全部 `fit_stamps` 缩略/帧切换；Part 模式点击多边形 `outline`、切换绘制 `exclude` 排除多边形、设置部位名称、`normal_filter` 预设与 `editable_material`；Patch 模式跨帧框选 `boxes_xyxy` 并设置 `max_rgb`/`min_rgb`/`visual_only`；管理已有部位/补丁列表的增删改顺序；点击「Preview」实时展示每个 Part/Patch 的命中三角面数与覆盖图；点击「Save selection.json」原子保存并显示下一步 `export-room` 命令）。
       - `GET /api/state`：返回 `capture_id`、当前已加载选区（若 `output_path` 已存在且合法则预加载）、帧元数据与风险摘要。
       - `GET /api/frame?stamp=...`：返回对应 fit 帧 PNG。
       - `POST /api/preview`：接收候选 selection JSON，返回 200 JSON 预览结果；校验失败返回 400 `{"error": ...}`。
       - `POST /api/save`：接收候选 selection JSON，原子写入并返回 200 `{"saved": str(output_path), "preview": ...}`；校验失败返回 400 `{"error": ...}`。
       - `POST /api/shutdown`（或键盘/页面退出通知）：可选优雅关闭服务端，方便脚本化或自动化生命周期管理。

2. **Adapter 与 CLI 接入（`playlatch/adapters/arkitscenes.py` + `playlatch/cli.py` + `playlatch/README.md`）**：
   - 在 `playlatch/adapters/arkitscenes.py` 新增 `pick(frozen, raw_dir, output_selection, *, capture_id=None, host="127.0.0.1", port=0, open_browser=True, serve=True)`（或拆分 `create_picker_server(...)` 便于测试与运行）：
     - 使用 `verify_lock(frozen, raw_dir)` 加载 `mesh.npz`、`prediction.npz` 与可选 `score.json`/`freeze.json`；
     - `capture_id` 默认取 `raw_dir.name`（若与实际编号不同可通过 `--capture-id` 覆盖）；
     - 若 `output_selection` 已存在，尝试预加载（via `normalize_legacy_selection` 兼容已有示例格式）；
     - 启动服务时向标准输出打印实际绑定 URL（例如 `http://127.0.0.1:<port>/`），`open_browser=True` 时调用 `webbrowser.open(...)`。
   - 在 `playlatch/cli.py` 新增子命令：
     - `python -m playlatch pick-room FROZEN_DIR RAW_DIR OUTPUT_SELECTION [--capture-id ID] [--host 127.0.0.1] [--port 0] [--no-browser]`
   - 更新 `playlatch/README.md`，说明新增的 `pick-room` 步骤位于 `score` 与 `export-room` 之间。

3. **严格测试覆盖（`playlatch/tests/test_pick_room.py` + `test_cli.py`）**：
   - `test_pick_room.py`：
     - 用合成 Y-up `InMemoryCaptureSource` 启动真实的本地 HTTP 服务，验证 `GET /`、`GET /api/state`、`GET /api/frame`、`POST /api/preview`（Part + Patch + 顺序叠加互斥 + 空洞/坏多边形 400 错误）、`POST /api/save` 原子落盘，并直接把保存出来的 `selection.json` 喂给 `room_export.export(...)` 跑通导出；
     - 用真实冻结数据（若本地存在 `outputs/playlatch/route-trial/41069021/first` 与 `42445991/first`，或跳过缺失时给出明确断言——在当前工作区两者均真实存在！请实测 `SelectionSession.preview_selection` 加载 `playlatch/reference/arkit_41069021_selection.json` 与 `arkit_42445991_selection.json` 返回精确一致的三角面数：`DiningTabletop == 51`、`DiningTable == 155`、`WickerBasket == 130`，且 `ObservedScreen` patch 拟合成功！）；
     - 注意：任何依赖本地 `outputs/` 文件夹的测试，若在干净 CI 目录缺失 `outputs/` 可仅在存在时运行真机对照，核心合成与 HTTP 测试必须在零外部数据环境下 100% 运行通过。
   - `test_cli.py`：补充 `pick-room` 参数默认值、自定义 flag 调度与退出码测试。

## Verification (运行并如实贴入 `docs/tasks/WP-1C_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_pick_room playlatch.tests.test_cli`
2. 针对 `41069021` 与 `42445991` 实跑 `pick-room` 会话/HTTP 预览并导出临时 `selection.json -> export-room --repair` 端到端验证。
3. `bash playlatch/checks/smoke_baseline.sh`
4. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
5. `git diff --check`

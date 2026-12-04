# Task Card: WP-1A — 将房间拆件与代理修补抽离为声明式选区配置

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 现状：`playlatch/authoring/export_route_room.py` 目前硬编码读取 `examples/arkit_room/selection.json`，并在源码中写死了 `"tabletop"`（水平法线 `abs(z) > 0.8`、`DiningTabletop`）与 `"screen"`（暗像素 `rgb.max < 55`、`ObservedScreen`），无法直接用于其他物体或新 ARKitScenes 房间。
- 注意：另一个并行的 Codex Session（WP-0C）正在新增 `playlatch/cli.py`，本任务严禁修改 `cli.py` 或 `examples/`。请保证 `export(frozen, raw_dir, output, *, repair=False, selection=None)` 保持向后兼容。

## Owned Files (只能创建或修改以下文件)
- `playlatch/authoring/export_route_room.py`
- `playlatch/reference/arkit_41069021_selection.json`（新建）
- `playlatch/tests/test_room_selection.py`（新建）
- `docs/tasks/WP-1A_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `playlatch/cli.py`、`playlatch/__main__.py`、`playlatch/checks/smoke_baseline.sh`、`playlatch/checks/check_route_room.py`、`examples/` 下所有文件（`examples/arkit_room/selection.json` 与 `room.tscn` 只读参考）、`outputs/` 下已有正式结果，以及冻结模块（`surface_repair.py`、`facet_partition.py`、`lod.py`、`build_office_route.py`、`build_hall_wall.py`）。

## Requirements
1. 改造 `playlatch/authoring/export_route_room.py`：
   - 更新 `export(frozen, raw_dir, output, *, repair=False, selection=None)` 签名与 `__main__` 参数（新增 `--selection PATH`）。`selection is None` 时默认加载 `TEMPLATE / "selection.json"`。
   - **兼容旧格式**（含 `"tabletop"` / `"screen"` 键）：内部标准化为通用配置后执行，保证旧配置导出的 `RoomShell` 位于节点 index 0、`DiningTabletop` 位于节点 index 1，与 `examples/arkit_room/room.tscn` 及 `check_route_room.py` 100% 兼容。
   - **支持通用声明式格式**（`{"capture": "...", "parts": [...], "patches": [...]}`）：
     - `parts` 列表支持提取 0 个、1 个或多个独立物体，每个条目字段：
       - `name`（必填，非空且不能重复或为 `"RoomShell"`）
       - `fit_stamp`（fit 帧时间戳）
       - `outline`（2D 多边形顶点列表）
       - `exclude`（可选，排除多边形列表或单个多边形）
       - `normal_filter`（可选，例如 `{"axis": [0, 0, 1], "min_abs_dot": 0.8}`；为 `null` 或省略时不按法线过滤，以支持非水平/任意朝向物体）
       - `editable_material`（可选 bool，默认 `true`；为 `false` 的件在 `layout.tscn` 中保留 `"captured"` 顶点色材质覆盖）
       - **互斥分配**：多个 `parts` 按顺序从“尚未被前面部件占用的三角面”中提取，确保每个源三角面至多归属一个导出部件或留在 `RoomShell` 中；每个有效部件至少命中有效面片，否则报错。
     - `patches` 列表支持拟合 0 个或多个平面代理修补，每个条目字段：
       - `name`（必填）
       - `fit_stamps` 与 `boxes_xyxy`（或 `polygons`）
       - `max_rgb` / `min_rgb`（可选 0–255 阈值；省略时不再硬编码 `< 55`，仅按区域框与有效深度点拟合）
       - `visual_only`（可选 bool，默认 `true`）
   - 在 `write_mesh(...)` 中为每个导出 GLTF 节点写入 `extras`:
     - 所有部件节点均写入 `{"part_id": name}`（当为 `visual_only=true` 的代理补丁时额外写入 `"visual_only": True`）。
   - 若旧格式中的 `"tabletop"` 存在，继续保留 `route.tres` 中的 `metadata/tabletop_view`；若为新格式且存在 `parts`，写为 `metadata/part_views` 字典或首件视角（同时如存在名为 `DiningTabletop` 的件也可保留 `tabletop_view`）。
2. 新建 `playlatch/reference/arkit_41069021_selection.json`，用上述通用声明式格式完整表达 `41069021` 的 `DiningTabletop`（带 `normal_filter`）和 `ObservedScreen`（带 `max_rgb: 55`、`visual_only: true`）。
3. 新建 `playlatch/tests/test_room_selection.py`（仅用内存合成网格与虚拟相机，不依赖外部大数据集），覆盖：
   - 旧格式标准化兼容；
   - 多个 `part` 互斥拆件（含无 `normal_filter` 的倾斜面/竖直面提取）；
   - 带/不带 `max_rgb` 的 `patch` 拟合；
   - 导出的 GLB 节点 JSON 中确实包含 `extras.part_id` 与 `extras.visual_only`；
   - 重复部件名、空选区等错误输入检查。
4. 真实数据回归验证（写入临时目录，验证完清理，不要覆盖 `outputs/playlatch/route-trial/41069021/room`）：
   - 使用 `outputs/playlatch/route-trial/41069021/first` 与 `raw`，分别以默认旧 `selection.json`（含 `--repair`）和新 `playlatch/reference/arkit_41069021_selection.json`（含 `--repair`）导出到临时目录，校验两者输出的 `faces` 一致且 GLB 解析出预期节点与 `extras`。

## Verification (交付前必须运行并记录真实输出)
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest discover -s playlatch/tests`
- 使用 `outputs/playlatch/route-trial/41069021/first` 与 `raw` 对比默认旧配置与 `playlatch/reference/arkit_41069021_selection.json` 导出到临时目录的真实输出及 GLB `extras` 检查结果。

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-1A_handoff.md`，包含：
1. 修改/新增文件清单；
2. 通用选区 JSON Schema 说明与 `extras` 契约字段；
3. 单测及 `41069021` 对比导出验证的完整真实输出；
4. 遗留边界或下一步接 WP-1B 的建议。

# Task Card: WP-3B — Godot 4 非破坏式多画风后处理引擎与 `freeze` 补洞平滑接线

## Context
- 项目主线：`3 -> 2 -> 1` → Stage 3 几何质量与视觉表现增强，最新提交 `d495b6d` 已交付 `open-room` 与 `WP-3A` 变分 SDF 补洞 + Taubin 去噪。
- 目标：
  1. 在 `examples/arkit_room/` 落地**非破坏式 4 风格实时后处理与环境切换引擎**，让同一个重建房间在不修改 `.glb`、不重导、不破坏 `room_sync.gd` 作者材质/拆件确认/`Area3D` 触发器的前提下，一键（按键 `1/2/3/4` 或脚本 API）适配不同游戏画风；
  2. 把 `WP-3A` 的 `--complete-holes` 与 `--smooth N` 接到 `freeze` CLI / 适配器，方便从原始采集直接产出补洞+无收缩去噪的房间包。
- **关键渲染器约束（必读）**：
  - `examples/arkit_room/project.godot.in` 使用 **`renderer/rendering_method="mobile"`**。
  - Godot 4 Mobile 渲染器支持 `hint_screen_texture` 与 `hint_depth_texture`，但**不支持 `hint_normal_roughness_texture`**。因此边缘描边所需法线必须从 `hint_depth_texture` + `INV_PROJECTION_MATRIX` 重建视空间坐标并通过相邻像素有限差分求叉积得到，确保在 Mobile 与 Forward+ 上均零 shader 报错！
  - Godot 4.3+ 使用 reversed-Z 深度缓冲，全屏后处理 `QuadMesh`（`size = Vector2(2, 2)`、`flip_faces = true` 或 `cull_disabled` + `depth_test_disabled` + `depth_draw_never` + `unshaded`）务必在真实 Godot 4.7.2 上实测确认 4 套风格渲染出明显不同的有效画面（非黑屏、非白屏、无着色器报错）。

## Owned Files (只能创建或修改以下文件)
- `examples/arkit_room/room_postprocess.gdshader`（新建：兼容 Godot 4.7 Mobile 的单 pass 屏幕空间后处理 shader）
- `examples/arkit_room/room_style.gd`（新建：4 套非破坏式画风预设与 `WorldEnvironment` / `DirectionalLight3D` / 后处理 quad 控制器）
- `examples/arkit_room/review.tscn`（接入 `room_style.gd` 或后处理节点，保持原有节点路径 `$Room`/`$Camera`/`$Walker`/`$Environment`/`$Light`/`$HUD` 完全兼容）
- `examples/arkit_room/review.gd`（支持按键 `1/2/3/4` 实时切换 4 套画风，在 HUD 状态行展示当前画风；保持 `F/R/P/E/C/Space/←/→` 所有既有行为不变）
- `examples/arkit_room/README.md`（补充 `1/2/3/4` 画风切换与非破坏式原理说明）
- `playlatch/core/room_export.py`（仅在模板复制阶段，若模板目录包含 `room_style.gd` / `room_postprocess.gdshader` 则一并复制到导出包；不破坏合成小模板，严格通过 `test_core_scene_agnostic.py`）
- `playlatch/core/reconstruct.py`（在 `freeze_route` 接受并透传可选 `complete_holes=False`、`smooth_iters=0`，并将配置与补洞统计写入 `freeze.json`；默认行为 100% 保持不变）
- `playlatch/adapters/arkitscenes.py`（在 `freeze(...)` 接受并透传 `complete_holes=False`、`smooth_iters=0`）
- `playlatch/adapters/tum_rgbd.py`（在 `freeze(...)` 接受并透传 `complete_holes=False`、`smooth_iters=0`）
- `playlatch/cli.py`（在 `freeze` 子命令新增 `--complete-holes` 与 `--smooth INT` 可选参数）
- `playlatch/README.md`（补充 `freeze --complete-holes --smooth` 与画风热键说明）
- `playlatch/tests/test_room_style.py`（新建：Godot 4.7.2 实测 4 套画风切换、shader 无报错、导出自包含复制、与 `room_sync.gd` 材质覆盖/玩法节点零冲突，以及 `freeze --complete-holes --smooth` 透传验证）
- `playlatch/tests/test_cli.py`（补充 `freeze --complete-holes --smooth` 参数解析与调度测试）
- `docs/tasks/WP-3B_handoff.md`（新建）

## Do NOT Touch
- 禁止修改 `examples/arkit_room/{room.tscn, room_collision.gd, room_sync.gd, selection.json, tabletop.tres, project.godot.in}`、`playlatch/core/{capture,glb,room_package,room_transfer,selection_picker,surface_completion,visibility}.py`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/test_core_scene_agnostic.py`、`docs/baselines/`、`docs/trials/`、`outputs/`。
- `playlatch/core/room_export.py` 与 `playlatch/core/reconstruct.py` 必须严格通过 `test_core_scene_agnostic.py` AST 边界检查。

## Requirements
1. **4 套非破坏式实时游戏画风（`room_postprocess.gdshader` + `room_style.gd` + `review.tscn` + `review.gd`）**：
   - 定义 4 套清晰可辨识的风格（`0..3`，分别绑定数字键 `1`/`2`/`3`/`4`）：
     - **`0`（快捷键 `1`）· Clean PBR（默认）**：关闭全屏后处理 quad（`visible = false`），保持干净中性光照与当前默认渲染完全一致，确保所有既有测试零回归；
     - **`1`（快捷键 `2`）· Cel / Toon**：开启后处理 quad，屏幕空间 3–4 阶亮度量化色阶 + 饱和度微提 + 基于 `hint_depth_texture` 与深度重建法线的 Sobel 墨线描边（在物体边缘与折痕处勾出清晰线条，天空/背景不乱描边），配合柔和方向光；
     - **`2`（快捷键 `3`）· Painterly / Kuwahara**：开启后处理 quad，采用 $r=2$（或 $r=3$）的 4 象限保边缘 **Kuwahara 滤波**（选取 4 个重叠子窗口中方差最小者的均值），有效抹平 RGB-D 低分顶点色噪点并保留轮廓，叠加轻微暖色纸纹/画布调色；
     - **`3`（快捷键 `4`）· Retro PS1 / Lo-Fi**：开启后处理 quad，低分辨率像素化采样 + $4\times 4$ **Bayer 有序抖动（Ordered Dithering）** + 颜色位深量化（例如每通道 5-bit / 32 级或 16 级） + 基于线性深度的复古氛围距离雾。
   - **非破坏契约**：
     - `room_style.gd` 提供清晰方法：`set_style(index: int)`、`current_style() -> int`、`style_name(index: int) -> String`、`style_count() -> int`；
     - 切换画风时**绝不改动 `$Room` 子树内任何 `MeshInstance3D.material_override`、节点路径、碰撞体或挂接的 `Area3D` 触发器**。
   - `review.gd` 在 `_unhandled_input` 响应 `KEY_1`–`KEY_4` 调用风格切换并刷新 HUD 状态栏（如末尾追加 `·   1–4 style: Clean PBR`），并在脚本上转发 `set_style(index)` 便于自动化测试调用。

2. **导出包模板复制与 `freeze` CLI 接线（`room_export.py` + `reconstruct.py` + `adapters/*` + `cli.py`）**：
   - `room_export.py` 复制模板时，若 `template / "room_style.gd"` 或 `template / "room_postprocess.gdshader"` 存在则自动复制至 `staged/`，确保导出到仓库外独立目录的房间完整自包含。
   - `reconstruct.freeze_route(..., complete_holes=False, smooth_iters=0)`：
     - 当两者均为默认值时，输出与原实现完全一致；
     - 当 `complete_holes=True` 或 `smooth_iters > 0` 时，调用 `fuse_depth(..., complete_holes=complete_holes, smooth_iters=smooth_iters, return_provenance=True)`，并用 `complete_face_colors` 补全缺色面，把 `completion` 摘要（`complete_holes`、`smooth_iters`、`synthesized_faces`、`filled_voxels`、`free_space_voxels` 等）记录进 `freeze.json`；
   - `arkitscenes.freeze`、`tum_rgbd.freeze` 与 `cli.py` 的 `freeze` 子命令新增 `--complete-holes`（`action="store_true"`）与 `--smooth`（`type=int, default=0`，校验 `>= 0`）。

3. **真实 Godot 4.7.2 验证与回归（`playlatch/tests/test_room_style.py` + `test_cli.py`）**：
   - 在 `test_room_style.py` 中：
     - 导出真实 41069021 房间到仓库外临时目录，验证 `room_style.gd` 与 `room_postprocess.gdshader` 已被自动复制且自包含；
     - 运行真实 Godot 4.7.2 无头导入（`--headless --import`）与脚本探针：实例化 `review.tscn`，逐一切换 `set_style(0)` / `set_style(1)` / `set_style(2)` / `set_style(3)`，断言无 shader 编译报错、无 GDScript 错误、HUD 状态更新正确、`$Room` 下的 `DiningTabletop` `material_override` 与 `Area3D` 节点未受任何篡改；
     - 若本机 Godot 支持离屏渲染截图（或在可用渲染后端下对 4 套风格各渲染 1 帧检查），额外记录 4 套风格渲染像素差异（若 `--headless` 下无渲染设备则明确在交接报告注明，并至少完成 shader 语法/管线加载与属性切换实测；若可在非 `--headless` 或 `--rendering-driver` 下渲染四联对比图，可保存到临时目录并报告每套风格的像素差异统计！）；
     - 测试 `freeze_route` 启用 `complete_holes=True, smooth_iters=2` 在合成场景上生成 `freeze.json["completion"]` 字段且缺色面显著减少。
   - 在 `test_cli.py` 补充 `freeze --complete-holes --smooth 6` 参数解析、负值校验与适配器透传测试。

## Verification (运行并如实贴入 `docs/tasks/WP-3B_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_style playlatch.tests.test_cli`
2. `PYTHONPATH=/private/tmp/playlatch-region-deps bash playlatch/checks/smoke_baseline.sh`
3. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
4. `git diff --check`

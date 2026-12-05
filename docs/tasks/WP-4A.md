# Task Card: WP-4A — 路线 B：外部 AI-3D / 美术候选自动配准审查与 Godot 编辑器一键升级闭环

## Context
- 项目主线：Stage 3 路线 B（基于最新提交 `47c6963`）。
- 当前缺口：
  1. `playlatch/core/room_upgrade.py` 已有 `load_candidate_glb` 与多视角自由空间/深度评分器，但目前假设外部 `--candidate PART=PATH.glb` 已经放在精准的采集世界坐标和真实米制尺度上。实际中，从 **Trellis / Hunyuan3D / Tripo / Meshy / Sketchfab / 资产库** 导出的外部 3D 模型几乎总是**位于原点 `(0, 0, 0)`、归一化单位盒 `[-0.5, 0.5]` 且带任意水平偏航角（0°/90°/180°/270°）**，直接传入会被 0 召回拒绝；同时 `load_candidate_glb` 目前只读取材质 `baseColorFactor`，忽略外部 GLB 自带的顶点色 `COLOR_0`。
  2. Godot 4.7 原生底部面板 `examples/arkit_room/addons/playlatch/panel.gd` 目前只支持 `Revise from GLB...`，尚未打通在编辑器内直接一键运行 `upgrade-room [--candidate] [--heal-floor]` 并自动发布修订与重新导入的完整闭环。

## Owned Files (只能创建或修改以下文件)
- `playlatch/core/room_upgrade.py`（严格通过 `test_core_scene_agnostic.py` AST 边界检查，零数据集/场景硬编码）
- `examples/arkit_room/addons/playlatch/panel.gd`
- `playlatch/README.md`
- `playlatch/tests/test_room_upgrade.py`
- `playlatch/tests/test_editor_plugin.py`
- `docs/tasks/WP-4A_handoff.md`

## Do NOT Touch
- 禁止修改 `playlatch/core/{capture,glb,reconstruct,room_export,room_package,room_transfer,selection_picker,surface_completion,visibility}.py`、`playlatch/adapters/*`、`playlatch/cli.py`、`examples/arkit_room/{review.gd,review.tscn,room.tscn,room_collision.gd,room_sync.gd,room_style.gd,room_postprocess.gdshader,project.godot.in,README.md}`、`examples/arkit_room/addons/playlatch/{plugin.cfg,plugin.gd}`、`playlatch/checks/*`、`playlatch/reference/*`、`playlatch/tests/{test_cli,test_core_scene_agnostic,test_pick_room,test_room_revise,test_room_style,test_room_transfer,test_surface_completion,test_tum_adapter,test_polycam_adapter,test_wp2c_trial}.py`、`outputs/`。

## Requirements
1. **外部规范资产（Canonical AI-3D / Asset Library GLB）自动配准与审查（`playlatch/core/room_upgrade.py`）**：
   - 增强 `load_candidate_glb(...)`：若原语携带 `COLOR_0` 顶点色（VEC3/VEC4 浮点或归一化整数），按面平均转换为 sRGB `uint8` 每面颜色（当同时无材质基色或优先保留顶点色，兼容仅有 `baseColorFactor` 的多材质模型）。
   - 新增场景无关函数 `align_external_candidate(candidate, v1_node, shell_node, part, capture_to_gltf) -> list[UpgradeCandidate]`：
     - **保持原位兼容**：若外部候选网格的包围盒本身已与 `v1_node` 高度重合（中心距离 `<= 0.6 * ref_diag` 且尺度比在 `[0.45, 2.2]`），保留其原始未变换版本作为首选候选之一（保证既有已对齐 Blender 外部候选测试 100% 不退化）；
     - **重力竖直约束的 `Sim(3)` 自动对齐候选集**（专攻原点/归一化/任意偏航角的 AI-3D 资产）：
       - 使用 `_up_basis(capture_to_gltf)` 建立捕获世界竖直坐标系 `(u, v, up)`，计算 `v1_node` 的 2D OBB `(obb_center, obb_w, obb_h, ax_x, ax_y)`、顶部高度 `z_top` 与局部地面 `_estimate_local_floor`（若检测到支撑地面且 `is_floor_standing` 合理，目标高度包络为 `[z_floor, z_top]`，否则为 `[z0, z1]`）；
       - 计算外部候选在 `(u, v, up)` 坐标系下的 2D OBB 主轴与高度跨度，生成 **4 组竖直偏航旋转初值**（将候选水平主轴对齐到目标 OBB 主轴的 `0° / 90° / 180° / 270°`）：
         - 统一按均匀等比缩放（匹配目标水平足迹或高度包络，防止把桌子拉变形；亦可同时尝试贴合 `z_floor` 落地与贴合 `z_top` 顶面对齐）；
         - 用 `scipy.spatial.cKDTree` 在 2D/3D 水平面上对 `v1_node` 实测点做少量迭代（如 8–12 轮）的**纯竖直轴偏航 + 水平平移微调**（保持物体竖直不歪斜、落地不悬空）；
       - 为每个去重后的对齐假设返回 `UpgradeCandidate`（`recipe` 保留原名并附对齐标签如 `external:<stem>@yaw90`，`metadata` 记录 `alignment=dict(mode="auto_sim3", scale=float, yaw_deg=float, translation_m=[...], grounded=bool)`）；
     - 将上述自动对齐候选全部送入现有的 `_score_candidate`（同一套多视角 RGB-D 深度一致性 + 自由空间防穿墙/防阻塞通道验证 + `room_transfer.decide_part` 门禁）：
       - 几何合理的 AI-3D 模型自动选出最佳朝向与尺度通过验收；
       - 存在大块幻觉突起、比例严重失调、穿入可行走自由空间的劣质 AI-3D 模型**必须被拒绝（`accepted=False`）**，并在报告中如实给出 `tot_fs_violation_ratio` / `ext_fs_violation_ratio`。

2. **Godot 4.7 底部面板一键「Upgrade & Publish」（`examples/arkit_room/addons/playlatch/panel.gd`）**：
   - 在现有底部面板（不破坏 `Refresh`、`3D preview`、`Confirm`、`Revise from GLB...` 任何已有 UI 与公开方法）增加轻量升级控制区：
     - 可选字段：`Candidate GLB`（文件选择，留空表示直接跑无训练参数化低模升级）、`Part`（可选部位名，留空升级全部物理部件）、`Heal floor` 复选框（默认勾选）；
     - 按钮 **`Upgrade & Publish`**：
       - 提供可无头测试的纯参数构造方法 `build_upgrade_args(v1_glb_path, selection_path, raw_dir, output_glb, part_name="", candidate_glb="", heal_floor=true)`；
       - 提供 `run_upgrade_and_revise(python_bin, selection_path, raw_dir, part_name="", candidate_glb="", heal_floor=true)`：
         1. 自动定位当前安装房间的原始 `v1` 参考 GLB（优先 `layout.tscn` 的 `metadata/playlatch_reference`，缺省回退活动 `mesh` ext_resource）；
         2. 把升级后的临时 `v2.glb` 写到系统临时目录（避免污染 `generated/`），执行 `python -m playlatch upgrade-room ... --report <tmp_report.json>`；
         3. 若升级成功且 `upgraded_parts` 非空，立即串联调用现有 `run_revise(python_bin, upgraded_glb, selection_path, raw_dir)` 发布修订、触发 `EditorFileSystem.scan()`（若在编辑器中）并刷新面板与提示（展示升级成功的配方名与修补地板面数）；
         4. 若外部候选被自由空间验证拒绝（退出码非 0 或 `upgraded_parts` 为空），清晰在面板 `_notice` 提示拒绝原因且**不覆盖活跃房间**。

3. **全面回归测试（`test_room_upgrade.py` + `test_editor_plugin.py`）**：
   - **`test_room_upgrade.py`**：
     - **规范 AI-3D 模型自动对齐测试**：构造一个位于原点 `(0, 0, 0)`、归一化尺寸 `~1.0`、绕竖直轴旋转 `90°` 的带桌腿多面体低模餐桌 GLB（含 `COLOR_0` 顶点色），经 `upgrade_room(..., extra_candidates={part: [canonical_glb]}, heal_floor=True)` 验证自动恢复尺度/朝向/落地、通过多视角自由空间审查（`accepted=True`）、记录 `metadata["alignment"]`、生成带修补地板的 `v2.glb`，并且该 `v2.glb` 经 `room_transfer.match_room` 判定为 `matched_unique`！
     - **幻觉 AI-3D 穿入自由空间拒绝测试**：构造一个带巨大水平突刺/膨胀块穿入相机观测自由空间的原点归一化 GLB，经 `upgrade_room` 验证该外部候选被**明确拒绝（`accepted=False`）**，不会被错误采纳污染可走空间！
     - **Polycam 适配 `upgrade_room` 端到端测试**：验证 `playlatch.adapters.polycam.upgrade_room` 结合 `--candidate` 正常工作。
   - **`test_editor_plugin.py`**：
     - 保留既有全部测试不削弱；新增真实 Godot 4.7.2 无头测试：在导出的 `41069021` 房间（带 `Area3D` 玩法子节点）上调用 `panel.build_upgrade_args(...)` 与 `panel.run_upgrade_and_revise(...)`（测试参数化升级 + 规范外部候选升级），验证自动串联 `upgrade-room -> revise-room`、重新导入、冷重开房间且原 `Area3D` 玩法触发器与外置材质完好存活！

## Verification (运行并如实贴入 `docs/tasks/WP-4A_handoff.md`)
1. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_upgrade playlatch.tests.test_editor_plugin`
2. `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer`
3. `git diff --check`

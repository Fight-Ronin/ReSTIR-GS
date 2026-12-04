# WP-2C-hardening 交接

在 `pick-room` 中新建 Part，选择 **Wand · planar surface** 或 **Wand · connected 3D object**，点击有深度的像素即可生成闭合轮廓。默认工具仍是 **Draw vertices**，在该工具下 Shift+Click 调用物体魔棒。空 Part 可以在当前浏览帧开始选区。有顶点或排除区的 Part 绑定原帧。魔棒成功后可用 **Undo point**、**Clear polygon** 或排除区修整，再预览和保存。

## 实测选区

下表使用冻结数据上的真实 HTTP 请求。每次将 `POST /api/wand` 返回的原始 `outline` 连同名称和帧时间戳提交给 `POST /api/preview`，两个请求均返回 200。参考面来自该帧的人工选区，包含其排除区和法线过滤。表中的交集按原网格三角面索引计算。

| Capture / Part | Fit stamp | 点击 (x, y) | 模式 | 连通像素 | 轮廓顶点 | 预览面 | 命中参考面 / 参考面总数 |
| --- | ---: | --- | --- | ---: | ---: | ---: | ---: |
| 41069021 / DiningTabletop | 401.471 | (100, 105) | plane | 16,161 | 18 | 80 | 50 / 51 |
| 42445991 / DiningTable | 75331.727 | (50, 111) | plane | 12,099 | 22 | 190 | 143 / 155 |
| 42445991 / WickerBasket | 75307.337 | (150, 110) | object | 3,591 | 21 | 114 | 80 / 130 |

三次预览各选中原网格不到 1% 的面。篮筐选区漏掉了 50 个参考面，并选入了 34 个参考区外的面。外轮廓会包住内部孔洞或遮挡物，试用时应以预览决定是否补画顶点或排除区。合成 RedCrate 的两种模式都精确覆盖 49 × 49 个前景像素，预览选中全部 4 个前景面，墙面命中数为 0。

## 实现与安装

- 物体模式在水平、垂直像素之间按相机空间欧氏距离建边，在交错网格上做一次四连通标记。距离阈值另受 2.5 倍局部像素间距约束，减少近距离表面跨过窄缝的情况。平面模式由种子附近的有效点拟合平面，按默认 5 cm 距离与 28° 局部法线夹角筛选，再提取种子连通域。两种模式均返回通过 `room_export.polygon` 校验的整数轮廓。
- 对三张 256 × 192 的已加载帧各预热一次，再重复 30 次。按上表顺序，几何函数的中位耗时为 1.35、1.39 和 0.96 ms。计时范围只含选区计算。
- 开发环境运行 `python -m pip install -r playlatch/requirements-repair.txt`。收到试用包后，从包根目录运行 `python -m pip install -r runtime/playlatch/requirements-repair.txt`。生成器分发相同的两份 requirements 文件，试用指南各使用一条安装指令。
- 包入口为 `playlatch.cli:main`，完整依赖可用 `python -m pip install '.[repair]'` 安装。在临时源码副本中构建 wheel，使用已有环境安装 wheel（`--no-deps`），核对了试用协议和全部 8 个直接依赖的版本约束。在仓库外通过已安装的入口运行 `playlatch pick-room --help` 和 `playlatch export-room … --repair`。后者使用包内参考选区与模板导出 `room-819efa863aea1926a3ec.glb`，其中 RoomShell、DiningTabletop、ObservedScreen 分别为 23,949、51、54 面。
- 本机 pip 索引在额外的安装 dry-run 中未提供 `scikit-image==0.26.0`，因此未验证从索引全新安装。按任务卡提供的本地依赖路径，已成功导入 `marching_cubes` 与 `simplify`，对应包版本分别为 `0.26.0` 和 `0.2.0`。

## 验证记录

基线提交为 `13ab09a`。运行时设置了 `PYTHONDONTWRITEBYTECODE=1`，并将本机已有的 Node.js 目录加入 `PATH` 以执行浏览器事件测试。沙箱使用 socketpair 承载 HTTP，由实际的请求处理器完成路由、校验与响应。

### 1. 定向测试

20 项全部通过，退出码 0。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_pick_room playlatch.tests.test_wp2c_trial
```

<details>
<summary>定向测试输出</summary>

```text
....127.0.0.1 - - [04/Dec/2026 18:42:06] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:06] "POST /api/wand HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:06] "POST /api/preview HTTP/1.1" 200 -
DiningTabletop plane (100,105): 16161 pixels, 18 vertices, 80 preview faces, 50/51 reference faces
127.0.0.1 - - [04/Dec/2026 18:42:06] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:06] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
.127.0.0.1 - - [04/Dec/2026 18:42:19] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:19] "POST /api/wand HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:19] "POST /api/preview HTTP/1.1" 200 -
DiningTable plane (50,111): 12099 pixels, 22 vertices, 190 preview faces, 143/155 reference faces
127.0.0.1 - - [04/Dec/2026 18:42:19] "POST /api/wand HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:19] "POST /api/preview HTTP/1.1" 200 -
WickerBasket object (150,110): 3591 pixels, 21 vertices, 114 preview faces, 80/130 reference faces
127.0.0.1 - - [04/Dec/2026 18:42:20] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:20] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
.127.0.0.1 - - [04/Dec/2026 18:42:24] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/save HTTP/1.1" 400 -
....127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 403 -
127.0.0.1 - - [04/Dec/2026 18:42:24] "POST /api/wand HTTP/1.1" 400 -
....127.0.0.1 - - [04/Dec/2026 18:42:25] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:25] "POST /api/shutdown HTTP/1.1" 200 -
...Picker shutdown (socketpair): 200 JSON, serve_forever returned
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTable
scene_a_42445991 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_a_42445991: Both v1 projects and Blender revisions ready.
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTabletop
scene_b_41069021 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_b_41069021 v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
scene_b_41069021: Both v1 projects and Blender revisions ready.
..scene: Both v1 projects ready. Blender unavailable; create the revisions manually or set BLENDER.
scene v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
.
----------------------------------------------------------------------
Ran 20 tests in 63.173s

OK
```

</details>

### 2. 全量 smoke

74 项全部通过，退出码 0。真实 Freiburg freeze/score 用例已执行。scikit-image 在 NumPy 2.5 下发出了两条数组 shape 赋值弃用提示。

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps bash playlatch/checks/smoke_baseline.sh
```

<details>
<summary>完整输出</summary>

```text
test_relocated_room_edits_and_reimport (test_arkit_room_play.ArkitRoomPlayTests.test_relocated_room_edits_and_reimport) ... ok
test_check_room (test_cli.CliTests.test_check_room) ... ok
test_export_options (test_cli.CliTests.test_export_options) ... ok
test_help_without_site_packages (test_cli.CliTests.test_help_without_site_packages) ... ok
test_pick_room (test_cli.CliTests.test_pick_room) ... ok
test_revise_room (test_cli.CliTests.test_revise_room) ... ok
test_route_commands (test_cli.CliTests.test_route_commands) ... ok
test_score_reports_independent_ranking_goals (test_cli.CliTests.test_score_reports_independent_ranking_goals) ... ok
test_smoke_inherits_environment_and_prefers_flags (test_cli.CliTests.test_smoke_inherits_environment_and_prefers_flags) ... ok
test_tum_format_routing (test_cli.CliTests.test_tum_format_routing) ... ok
test_unknown_auto_format (test_cli.CliTests.test_unknown_auto_format) ... ok
test_core_boundary (test_core_scene_agnostic.CoreSceneTests.test_core_boundary) ... ok
test_metric_ray_evidence (test_core_scene_agnostic.CoreSceneTests.test_metric_ray_evidence) ... ok
test_translated_capture_frame_round_trip (test_core_scene_agnostic.CoreSceneTests.test_translated_capture_frame_round_trip) ... ok
test_y_up_room_revisions (test_core_scene_agnostic.CoreSceneTests.test_y_up_room_revisions) ... ok
test_41069021 (test_pick_room.FrozenPickerTests.test_41069021) ... 127.0.0.1 - - [04/Dec/2026 18:42:36] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:36] "POST /api/wand HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:36] "POST /api/preview HTTP/1.1" 200 -
DiningTabletop plane (100,105): 16161 pixels, 18 vertices, 80 preview faces, 50/51 reference faces
127.0.0.1 - - [04/Dec/2026 18:42:37] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:37] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
ok
test_42445991 (test_pick_room.FrozenPickerTests.test_42445991) ... 127.0.0.1 - - [04/Dec/2026 18:42:50] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:50] "POST /api/wand HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:50] "POST /api/preview HTTP/1.1" 200 -
DiningTable plane (50,111): 12099 pixels, 22 vertices, 190 preview faces, 143/155 reference faces
127.0.0.1 - - [04/Dec/2026 18:42:50] "POST /api/wand HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:50] "POST /api/preview HTTP/1.1" 200 -
WickerBasket object (150,110): 3591 pixels, 21 vertices, 114 preview faces, 80/130 reference faces
127.0.0.1 - - [04/Dec/2026 18:42:50] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:50] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
ok
test_http_round_trip (test_pick_room.PickerTests.test_http_round_trip) ... 127.0.0.1 - - [04/Dec/2026 18:42:55] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/save HTTP/1.1" 400 -
ok
test_independent_selections_and_failed_replace (test_pick_room.PickerTests.test_independent_selections_and_failed_replace) ... ok
test_wand_distinguishes_a_fold_within_plane_tolerance (test_pick_room.PickerTests.test_wand_distinguishes_a_fold_within_plane_tolerance) ... ok
test_wand_four_connected_and_sparse_depth (test_pick_room.PickerTests.test_wand_four_connected_and_sparse_depth) ... ok
test_wand_http_validation (test_pick_room.PickerTests.test_wand_http_validation) ... 127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 403 -
127.0.0.1 - - [04/Dec/2026 18:42:55] "POST /api/wand HTTP/1.1" 400 -
ok
test_wand_selects_front_faces (test_pick_room.PickerTests.test_wand_selects_front_faces) ... ok
test_audit_merge_quarantines_gameplay_nodes (test_room_revise.GodotRevisionTests.test_audit_merge_quarantines_gameplay_nodes) ... ok
test_merge_keeps_v1_playable_and_audit_has_zero_spill (test_room_revise.GodotRevisionTests.test_merge_keeps_v1_playable_and_audit_has_zero_spill) ... ok
test_renamed_gameplay_nodes_keep_transform_and_live_signal (test_room_revise.GodotRevisionTests.test_renamed_gameplay_nodes_keep_transform_and_live_signal) ... ok
test_renamed_replays_color_and_move_on_cold_open (test_room_revise.GodotRevisionTests.test_renamed_replays_color_and_move_on_cold_open) ... ok
test_split_confirm_cold_reopen_republish_and_invalidate (test_room_revise.GodotRevisionTests.test_split_confirm_cold_reopen_republish_and_invalidate) ... ok
test_split_gameplay_nodes_obey_saved_confirmation (test_room_revise.GodotRevisionTests.test_split_gameplay_nodes_obey_saved_confirmation) ... ok
test_unresolved_audit_holds_attachments_without_a_recipient (test_room_revise.GodotRevisionTests.test_unresolved_audit_holds_attachments_without_a_recipient) ... ok
test_blocked_report_only_and_explicit_audit (test_room_revise.PublishTests.test_blocked_report_only_and_explicit_audit) ... ok
test_corrupt_preexisting_revision_cannot_replace_active_layout (test_room_revise.PublishTests.test_corrupt_preexisting_revision_cannot_replace_active_layout) ... ok
test_republish_same_geometry_with_changed_edits (test_room_revise.PublishTests.test_republish_same_geometry_with_changed_edits) ... ok
test_validate_destination_and_edit_before_publication (test_room_revise.PublishTests.test_validate_destination_and_edit_before_publication) ... ok
test_exclusions_and_normal_filter (test_room_selection.RoomSelectionTests.test_exclusions_and_normal_filter) ... ok
test_export_writes_multiselection_png (test_room_selection.RoomSelectionTests.test_export_writes_multiselection_png) ... ok
test_exported_ids_materials_and_views (test_room_selection.RoomSelectionTests.test_exported_ids_materials_and_views) ... ok
test_invalid_marks_and_empty_hits (test_room_selection.RoomSelectionTests.test_invalid_marks_and_empty_hits) ... ok
test_legacy_normalization (test_room_selection.RoomSelectionTests.test_legacy_normalization) ... ok
test_overlap_assigns_visible_vertical_faces_once_in_order (test_room_selection.RoomSelectionTests.test_overlap_assigns_visible_vertical_faces_once_in_order) ... ok
test_overlay_respects_occlusion_and_earlier_parts (test_room_selection.RoomSelectionTests.test_overlay_respects_occlusion_and_earlier_parts) ... ok
test_readme_refreshes_after_tabletop_is_replaced (test_room_selection.RoomSelectionTests.test_readme_refreshes_after_tabletop_is_replaced) ... ok
test_rgb_bounds_and_polygon_footprints (test_room_selection.RoomSelectionTests.test_rgb_bounds_and_polygon_footprints) ... ok
test_shell_only_and_fully_assigned_source (test_room_selection.RoomSelectionTests.test_shell_only_and_fully_assigned_source) ... ok
test_calibrated_nonidentity_world_to_camera (test_room_transfer.RoomTransferTests.test_calibrated_nonidentity_world_to_camera) ... ok
test_competing_partial_node_blocks_a_unique_match (test_room_transfer.RoomTransferTests.test_competing_partial_node_blocks_a_unique_match) ... ok
test_deleted_and_empty (test_room_transfer.RoomTransferTests.test_deleted_and_empty) ... ok
test_image_spill_without_reference (test_room_transfer.RoomTransferTests.test_image_spill_without_reference) ... ok
test_merge_with_adversarial_id (test_room_transfer.RoomTransferTests.test_merge_with_adversarial_id) ... ok
test_occlusion_exclusion_and_sensor_depth (test_room_transfer.RoomTransferTests.test_occlusion_exclusion_and_sensor_depth) ... ok
test_old_and_new_selection (test_room_transfer.RoomTransferTests.test_old_and_new_selection) ... ok
test_scene_hierarchy_instances_and_visual_only (test_room_transfer.RoomTransferTests.test_scene_hierarchy_instances_and_visual_only) ... ok
test_sparse_or_missing_depth_cannot_authorize_a_move (test_room_transfer.RoomTransferTests.test_sparse_or_missing_depth_cannot_authorize_a_move) ... ok
test_split (test_room_transfer.RoomTransferTests.test_split) ... ok
test_stable_decimated_and_renamed (test_room_transfer.RoomTransferTests.test_stable_decimated_and_renamed) ... ok
test_conflicting_or_missing_depth_cannot_confirm (test_route_quality.RouteQualityTests.test_conflicting_or_missing_depth_cannot_confirm) ... ok
test_repeated_camera_does_not_supply_parallax (test_route_quality.RouteQualityTests.test_repeated_camera_does_not_supply_parallax) ... ok
test_translated_depth_support (test_route_quality.RouteQualityTests.test_translated_depth_support) ... ok
test_mesh_misses_rank_seconds_when_support_does_not (test_route_trial_ranking.RouteRankingTests.test_mesh_misses_rank_seconds_when_support_does_not) ... ok
test_real_freeze_score (test_tum_adapter.FreiburgRoomTests.test_real_freeze_score) ... /private/tmp/playlatch-region-deps/skimage/measure/_marching_cubes_lewiner.py:237: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
As an alternative, you can create a new view using np.reshape (with copy=False if needed).
  ar.shape = shape
/private/tmp/playlatch-region-deps/skimage/measure/_marching_cubes_lewiner.py:213: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
As an alternative, you can create a new view using np.reshape (with copy=False if needed).
  faces.shape = -1, 3
Freiburg1 first 3 s: 31 fit, 3 review, 10166 faces, 6/19 fit checks passed, 45207/57600 measured rays, 41526 correct hit-only predictions
ok
test_real_registered_frames (test_tum_adapter.FreiburgRoomTests.test_real_registered_frames) ... Freiburg1: 1362 registered frames, 47/90 adjacent pairs passed, median of pair medians 1.917 px
ok
test_detect_formats_and_archive_layouts (test_tum_adapter.TumAdapterTests.test_detect_formats_and_archive_layouts) ... ok
test_filename_calibration_defaults (test_tum_adapter.TumAdapterTests.test_filename_calibration_defaults) ... ok
test_rectification (test_tum_adapter.TumAdapterTests.test_rectification) ... ok
test_registered_observation (test_tum_adapter.TumAdapterTests.test_registered_observation) ... ok
test_room_pipeline (test_tum_adapter.TumAdapterTests.test_room_pipeline) ... ok
test_unsaved_confirmation_and_inflight_save (test_wp2c_trial.PickerBrowserTests.test_unsaved_confirmation_and_inflight_save) ... ok
test_wand_clicks_and_manual_editing (test_wp2c_trial.PickerBrowserTests.test_wand_clicks_and_manual_editing) ... ok
test_close_returns_json_and_stops_serving (test_wp2c_trial.PickerExitTests.test_close_returns_json_and_stops_serving) ... 127.0.0.1 - - [04/Dec/2026 18:43:54] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:43:54] "POST /api/shutdown HTTP/1.1" 200 -
ok
test_local_links (test_wp2c_trial.TrialDocumentTests.test_local_links) ... ok
test_scorecard (test_wp2c_trial.TrialDocumentTests.test_scorecard) ... ok
test_local_room_packages (test_wp2c_trial.TrialWorkspaceTests.test_local_room_packages) ... Picker shutdown (socketpair): 200 JSON, serve_forever returned
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTable
scene_a_42445991 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_a_42445991: Both v1 projects and Blender revisions ready.
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTabletop
scene_b_41069021 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_b_41069021 v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
scene_b_41069021: Both v1 projects and Blender revisions ready.
ok
test_missing_assets_and_existing_work (test_wp2c_trial.TrialWorkspaceTests.test_missing_assets_and_existing_work) ... ok
test_synthetic_package_and_revision_oracle (test_wp2c_trial.TrialWorkspaceTests.test_synthetic_package_and_revision_oracle) ... scene: Both v1 projects ready. Blender unavailable; create the revisions manually or set BLENDER.
scene v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
ok

----------------------------------------------------------------------
Ran 74 tests in 147.994s

OK
```

</details>

### 3. Blender 与 Godot 迁移基准

三个部件共 15 个扰动案例全部通过，退出码 0。拆分进入确认流程，并入房壳的合并被拒绝。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

<details>
<summary>完整输出</summary>

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.360 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.340 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.335 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.340 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.347 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.366 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.365 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.368 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.369 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.366 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.376 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.365 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.363 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.354 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.364 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

</details>

### 4. 差异检查

```sh
git diff --check
```

退出码 0，无输出。另行检查了新增的打包配置和本报告的行尾空白。仓库内本次写入的路径均在任务卡的 Owned Files 清单中。

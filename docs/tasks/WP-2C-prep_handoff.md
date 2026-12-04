# WP-2C-prep 交接报告

2026-12-04，基于 `7b9239a`。两间真实房间均已制备。Blender 5.3.0 生成的拆件修订在两个场景中均成功发布并要求确认。场景 B 的越界合件被拦截，原 v1 布局逐字节一致。三位外部开发者的人工耗时、错绑与留存观察仍待采集。

## 交付与使用

| Owned File | 交付 |
| --- | --- |
| [selection_picker.py](../../playlatch/core/selection_picker.py) | 页脚增加 Done & close。新建或已修改的选区须再次点击才能退出，继续编辑会重置确认。保存请求按提交时的版本记账。服务先刷新 200 JSON 响应，再由独立线程关闭。页面保留下一步导出命令。 |
| [execution_plan.md](../execution_plan.md) | 更新阶段状态、当前模块路径与归档决策，保留历史实测数值，标出 WP-2C 的产品门槛。 |
| [文档索引](../README.md) | 收录当前房间流程、Godot 指南、Stage 0 基线与外测试验入口。 |
| [WP-2C_protocol.md](../trials/WP-2C_protocol.md) | 规定环境、试验顺序、原生和 PlayLatch 操作、逐件验收、确认持久化与计时口径。 |
| [WP-2C_scorecard.csv](../trials/WP-2C_scorecard.csv) | 预填参与者、顺序、场景和方法，其余观测值留空。 |
| [prepare_wp2c_trial.py](../../playlatch/checks/prepare_wp2c_trial.py) | 将原始输入、冻结数据、试验用 CLI 和 Godot 模板复制进指定目录。生成两份相同的 v1 对照工程、原生分件用整壳 GLB、参考选区、编辑示例及可用的 Blender 修订。 |
| [test_wp2c_trial.py](../../playlatch/tests/test_wp2c_trial.py) | 覆盖点击与保存并发、HTTP 退出、本地链接、CSV、缺失输入与 Blender、合成和真实资产、错误修订导致自检失败。 |
| 本报告 | 记录验证命令、输出与试验边界。 |

主持人可直接使用本次生成的临时工作区 `${TMPDIR%/}/wp2c-prep.Npw8bSTJUs/trial`（约 1.7 GiB），也可按手册重新制备。两个场景各包含 `v2_split.glb`，场景 B 另含 `v2_merge.glb`。所有修订自检使用临时房间副本。另将四个 v1 工程分别复制到仅包含该工程的临时位置，Godot `4.7.2.stable.official.ed1daf0bf` 全部通过 headless 导入及启动。

采用同人同景配对设计。3 位开发者分别在 2 个场景使用 2 种方法，共 12 条测量、6 对比较。机器等待单列。主要门槛使用配对的 `reimport_rebind_s` 汇总，另报全部人工有效工时。拆件首次确认和重开结果写入指定表头的 `notes`。选用额外自愿导出的实际行为记录留存，并单独保存口头回答。

## 验证环境

命令从仓库根目录执行并合并记录 stdout/stderr。设置 `PYTHONDONTWRITEBYTECODE=1`，将本机 Node.js 可执行文件所在目录加入 PATH，以执行页面点击处理器测试。全量 smoke 通过 `PYTHONPATH=/private/tmp/playlatch-region-deps` 加载已有的两项 freeze 依赖。沙箱限制 TCP 监听，本机 HTTP 验证使用 socketpair，实际执行请求处理线程和 `serve_forever()` 的完整关闭流程。测试在允许监听的环境优先使用 TCP。

开发期间，合成选区省略可选字段 `patches` 时曾触发 `KeyError`。生成器已按空补片列表处理，合成拆件与合件两条路径均已重跑。HTTP 日志中的 400 对应无效帧或选区的负向测试。

### 1. 核心边界、选区与 WP-2C 定向回归

退出码 0。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_pick_room playlatch.tests.test_wp2c_trial
```

```text
....127.0.0.1 - - [04/Dec/2026 18:10:46] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:10:46] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:10:46] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
.127.0.0.1 - - [04/Dec/2026 18:10:59] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:10:59] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:10:59] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
.127.0.0.1 - - [04/Dec/2026 18:11:04] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/save HTTP/1.1" 400 -
..127.0.0.1 - - [04/Dec/2026 18:11:04] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:04] "POST /api/shutdown HTTP/1.1" 200 -
....Picker shutdown (socketpair): 200 JSON, serve_forever returned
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
Ran 15 tests in 59.233s

OK
```

### 2. 临时目录全链路制备

退出码 0。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.prepare_wp2c_trial --output "${TMPDIR%/}/wp2c-prep.Npw8bSTJUs/trial" --verify
```

```text
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTable
scene_a_42445991 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_a_42445991: Both v1 projects and Blender revisions ready.
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTabletop
scene_b_41069021 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_b_41069021 v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
scene_b_41069021: Both v1 projects and Blender revisions ready.
```

### 3. 全量 smoke

69 项测试全部通过，退出码 0。scikit-image 在真实 freeze 测试中输出两条 NumPy 弃用提示。

```sh
bash playlatch/checks/smoke_baseline.sh
```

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
test_41069021 (test_pick_room.FrozenPickerTests.test_41069021) ... 127.0.0.1 - - [04/Dec/2026 18:11:17] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:17] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:17] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
ok
test_42445991 (test_pick_room.FrozenPickerTests.test_42445991) ... 127.0.0.1 - - [04/Dec/2026 18:11:30] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:30] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:30] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
ok
test_http_round_trip (test_pick_room.PickerTests.test_http_round_trip) ... 127.0.0.1 - - [04/Dec/2026 18:11:34] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 18:11:34] "POST /api/save HTTP/1.1" 400 -
ok
test_independent_selections_and_failed_replace (test_pick_room.PickerTests.test_independent_selections_and_failed_replace) ... ok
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
test_close_returns_json_and_stops_serving (test_wp2c_trial.PickerExitTests.test_close_returns_json_and_stops_serving) ... 127.0.0.1 - - [04/Dec/2026 18:12:30] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 18:12:30] "POST /api/shutdown HTTP/1.1" 200 -
ok
test_unsaved_confirmation_and_inflight_save (test_wp2c_trial.PickerExitTests.test_unsaved_confirmation_and_inflight_save) ... ok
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
Ran 69 tests in 141.179s

OK
```

### 4. 差异检查

```sh
git diff --check
```

退出码 0，无输出。另行检查新增文件的尾随空白和结尾换行。仓库内交付范围为表中八个文件，原任务卡保持原样。

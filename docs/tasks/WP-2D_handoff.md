# WP-2D 交付报告

开发者挂在 `RoomGeometry/DiningTabletop` 下的玩法子树会在占位节点释放前迁出。运行时直接重挂原节点，保留脚本实例、导出属性、信号连接和子树层级。

## 真实房间回归

在 Godot 4.7.2 无头进程中打开 41069021 的继承场景。测试给桌面两端分别挂上 Area3D 触发器和 Marker3D 监听器，并在场景文件中连接 `area_entered`。探针在房间入树前取得这两个对象的引用，每次把独立的物理区域放到触发器处，等待五个物理帧。一次有效进入使监听器按导出属性加 17 分。

| 修订 | 观测 |
| --- | --- |
| 改名并删除 ID（R） | 原占位树已释放。触发器和监听器均位于 `DiningTabletop_renamed` 下，世界 X 坐标各增加 0.5 m。触发器保持原朝向，监测开启，一次重叠加 17 分。 |
| 拆件待确认（D） | 低 X 端的触发器挂在 `DiningTabletop_001`，另一端的监听器挂在 `DiningTabletop`。两者位移均为 0。HUD 显示 2 个 pending 挂件。触发器的两项监测属性均关闭，碰撞形状和脚本处理停用，重叠得分为 0。 |
| 拆件确认与重开 | 按 C 后两端各移动 0.625 m，pending 元数据清除。触发器恢复监测，监听器恢复原处理模式，原本禁用的备用形状仍禁用。确认后、冷重开及同哈希重发布后，每次重叠均加 17 分。更换 GLB 哈希后再次挂起，重新确认后恢复。 |
| 越界合件审计（M） | 两个挂件均隔离在 `Room/BlockedAttachments` 下。按 C 后仍停用，重叠得分为 0。HUD 和诊断报告隔离数量及 `rejected_overscope`。与独立导入的 GLB 对照，24,000 面合件错移 0 面、错染 0 面。 |
| 无法匹配的审计 | 将修订几何移出原选区，验证 `unresolved`。两个挂件进入同一隔离容器，诊断包含部件、数量和原因，重叠得分为 0。 |

## 实现位置

- `examples/arkit_room/room_sync.gd` 按清单逐部件迁出挂件。拆件在未施加编辑位移的坐标系中比较各接收网格的 AABB 中心，并将挂件位姿换算到接收者局部坐标。确认写入成功后，先移动网格，再按节点逐项恢复处理模式、区域监测与形状状态。
- `examples/arkit_room/review.gd` 在状态栏逐行显示 `diagnostics()` 返回的待确认数量及隔离原因，并将瞄准目标栏置于诊断下方。操作键沿用原契约。
- `examples/arkit_room/README.md` 补充了挂件的创作位置、拆件选择与审计隔离行为。
- `playlatch/tests/test_room_revise.py` 新增上述挂件回归。带信号的继承场景、监听器、修订 GLB 和确认记录均在临时目录中生成。

## 验证记录

三项命令均从仓库根目录运行，退出码均为 0。定向测试通过 12 项，完整 smoke 通过 55 项，均无跳过。定向测试设置了 `PYTHONDONTWRITEBYTECODE=1`。以下为两次运行的合并标准输出和标准错误。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_revise playlatch.tests.test_arkit_room_play
```

```text
............
----------------------------------------------------------------------
Ran 12 tests in 58.126s

OK
```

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
test_41069021 (test_pick_room.FrozenPickerTests.test_41069021) ... 127.0.0.1 - - [04/Dec/2026 17:48:46] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:48:46] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:48:46] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
ok
test_42445991 (test_pick_room.FrozenPickerTests.test_42445991) ... 127.0.0.1 - - [04/Dec/2026 17:48:58] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:48:58] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:48:58] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
ok
test_http_round_trip (test_pick_room.PickerTests.test_http_round_trip) ... 127.0.0.1 - - [04/Dec/2026 17:49:02] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:49:02] "POST /api/save HTTP/1.1" 400 -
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

----------------------------------------------------------------------
Ran 55 tests in 78.429s

OK
```

```sh
git diff --check
```

无输出。

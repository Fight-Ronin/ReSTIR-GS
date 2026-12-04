# WP-1C 交接报告

`pick-room` 已接入 `freeze → score → pick-room → export-room`。两个真实冻结房间均通过 HTTP 预览、原子保存和 `export-room --repair` 导出，逐件预览面数与最终 GLB 导出计数一致。仓库改动限于任务卡列出的七个 Owned Files。所有验证使用临时选区和临时 Godot 工程。

| 冻结房间 | fit 帧 | 拆件三角面 | 拟合补片三角面 | RoomShell 三角面 |
| --- | ---: | --- | --- | ---: |
| 41069021 | 395 | DiningTabletop 51 | ObservedScreen 54 | 23,949 |
| 42445991 | 190 | DiningTable 155，WickerBasket 130 | 无配置补片 | 23,714 |

## 使用与实现

从仓库根目录执行以下命令。打开打印的地址，画好选区后点 **Preview**。确认重投影和面数后点 **Save selection.json**，按 Ctrl-C 结束会话，再执行页面提供的导出命令。对名为 `raw` 的目录显式指定采集编号。

```sh
work=$(mktemp -d)
trial=outputs/playlatch/route-trial/41069021
python -m playlatch pick-room "$trial/first" "$trial/raw" "$work/selection.json" --capture-id 41069021
python -m playlatch export-room "$trial/first" "$trial/raw" "$work/room" --selection "$work/selection.json" --repair
```

- Part 固定在一个 fit 帧上。在画布点击轮廓顶点，可增加多个排除多边形。预览沿用导出器的完整网格深度测试与顺序分配，并把拟合补片纳入最终遮挡计算。覆盖率以有效选区像素为分母，包含率以拆件可见像素为分母。包围盒使用导出坐标系，单位为米。
- Patch 可跨帧拖框，也可载入和编辑已有多边形。有效采样数统计所有框或多边形内通过深度和 RGB 条件的像素，顶点数统计最终三角面实际引用的不同顶点。绿色网格重投影在首个选定视图上。
- 帧列表给出相对时刻、分辨率、有效深度比例和关联评审段。每段用中间时刻的路线相机寻找位置和朝向最接近的 fit 帧。多个段对应同一帧时显示风险最大的一段。优先使用实测风险，只有预测时使用冻结风险。高风险表示该房间评审段风险的最高四分位且数值大于零。可切换粉色缺深度提示，直接查看当前帧的测量空洞。
- 打开已有文件会载入选区，适配器也支持旧的 tabletop/screen 格式。保存前重新预览，在目标目录内写入临时 JSON，再用 `os.replace` 发布。合成测试验证了校验失败和替换失败时，磁盘与会话都保留上次保存的选区。

实现和使用说明见 [选区会话与 Canvas 编辑器](../../playlatch/core/selection_picker.py)、[采集适配器](../../playlatch/adapters/arkitscenes.py)、[CLI](../../playlatch/cli.py) 和 [工作流](../../playlatch/README.md)。回归用例见 [拾取、HTTP 与导出测试](../../playlatch/tests/test_pick_room.py) 和 [CLI 测试](../../playlatch/tests/test_cli.py)。

## 验证环境与边界

两个采集都直接运行了 `python -m playlatch pick-room FROZEN RAW TEMP_SELECTION --capture-id ID --no-browser`。本环境禁止绑定回环 TCP，两次都在启动监听时退出。实际末行分别为

```text
41069021 exit 1 PermissionError: [Errno 1] Operation not permitted
42445991 exit 1 PermissionError: [Errno 1] Operation not permitted
```

测试默认启动真实的 `ThreadingHTTPServer` 和 TCP 客户端。遇到系统拒绝绑定时，测试用已连接的本地 `socketpair` 将 HTTP 客户端接到同一服务器的 `process_request`。下文的 HTTP 状态、PNG、预览和落盘均来自实际处理器。两次真实导出均由独立的 CLI 子进程读取刚保存的文件。

另用系统 JavaScriptCore 和模拟 DOM/API 驱动页面脚本，验证画点、排除区、法线设置、列表操作、跨帧拖框、预览和保存后的导出提示。无头 Chrome 在空白页启动探针中退出 134。可见浏览器与 TCP 监听的联调，以及陌生使用者十分钟内完成选区的用时，仍待实机验证。

```text
PASS editor events: frame switching, outline, exclusion, normal preset, reorder/delete, two-frame boxes, preview, save
```

## 规定验证的命令与输出

从仓库根目录运行，设置 `PYTHONDONTWRITEBYTECODE=1` 以避免生成仓库内的字节码。以下各测试命令均退出 0。

### 定向单测与核心边界

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_pick_room playlatch.tests.test_cli
```

```text
....127.0.0.1 - - [04/Dec/2026 17:36:38] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:38] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:39] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
.127.0.0.1 - - [04/Dec/2026 17:36:49] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:49] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:49] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
.127.0.0.1 - - [04/Dec/2026 17:36:53] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:36:53] "POST /api/save HTTP/1.1" 400 -
..........
----------------------------------------------------------------------
Ran 16 tests in 22.567s

OK
```

### 两间房的独立 HTTP 预览与修复导出

独立运行中，两个空白会话分别接收仓库中的参考选区，先 GET 状态和 RGB 帧，再 POST 预览与保存。新进程从临时 selection.json 导出，逐项核对面数并检查生成的 GLB 存在。42445991 使用的 raw 路径为 `outputs/playlatch/arkitscenes-42445991`。下面是该次独立运行的标准输出。可通过同一组真实房间回归用例复跑保存和导出。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest -v playlatch.tests.test_pick_room.FrozenPickerTests
```

```text
41069021 socketpair, fit frames=395, RGB PNG=59550 bytes
{"name": "DiningTabletop", "fit_stamp": 401.471, "faces": 51, "bounds": {"min": [-2.8589, 0.1, -0.7661], "max": [-2.1188, 0.1438, 0.0005], "span": [0.7401, 0.0438, 0.7666]}, "coverage": 0.8892948007045469, "containment": 0.990409764603313}
{"name": "ObservedScreen", "fit_stamps": [340.563, 340.963, 341.363, 341.762, 342.162], "faces": 54, "vertices": 64, "valid_depth_samples": 11489}
PASS export-room --repair, faces={'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54}, GLB=room-819efa863aea1926a3ec.glb
42445991 socketpair, fit frames=190, RGB PNG=86661 bytes
{"name": "DiningTable", "fit_stamp": 75331.727, "faces": 155, "bounds": {"min": [2.642, -0.8012, -1.5901], "max": [3.7616, -0.755, 0.8448], "span": [1.1197, 0.0462, 2.4349]}, "coverage": 0.8539835040333544, "containment": 0.9364874266971474}
{"name": "WickerBasket", "fit_stamp": 75307.337, "faces": 130, "bounds": {"min": [1.6, -1.08, 0.6918], "max": [2.0579, -0.7868, 1.38], "span": [0.4579, 0.2932, 0.6882]}, "coverage": 0.77805776313239, "containment": 0.9906219151036525}
PASS export-room --repair, faces={'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130}, GLB=room-4da623b8d2748c798d49.glb
```

### 完整 smoke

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
test_core_boundary (test_core_scene_agnostic.CoreSceneTests.test_core_boundary) ... ok
test_metric_ray_evidence (test_core_scene_agnostic.CoreSceneTests.test_metric_ray_evidence) ... ok
test_translated_capture_frame_round_trip (test_core_scene_agnostic.CoreSceneTests.test_translated_capture_frame_round_trip) ... ok
test_y_up_room_revisions (test_core_scene_agnostic.CoreSceneTests.test_y_up_room_revisions) ... ok
test_41069021 (test_pick_room.FrozenPickerTests.test_41069021) ... 127.0.0.1 - - [04/Dec/2026 17:37:30] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:30] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:30] "POST /api/save HTTP/1.1" 200 -
41069021 HTTP (socketpair), 395 fit frames, export {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} -> room-819efa863aea1926a3ec.glb
ok
test_42445991 (test_pick_room.FrozenPickerTests.test_42445991) ... 127.0.0.1 - - [04/Dec/2026 17:37:41] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:41] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:41] "POST /api/save HTTP/1.1" 200 -
42445991 HTTP (socketpair), 190 fit frames, export {'RoomShell': 23714, 'DiningTable': 155, 'WickerBasket': 130} -> room-4da623b8d2748c798d49.glb
ok
test_http_round_trip (test_pick_room.PickerTests.test_http_round_trip) ... 127.0.0.1 - - [04/Dec/2026 17:37:45] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "GET /api/frame?stamp=0 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "GET /api/frame?stamp=0&depth=1 HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "GET /api/frame?stamp=10 HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/preview HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/save HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "GET /api/state HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/save HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/preview HTTP/1.1" 400 -
127.0.0.1 - - [04/Dec/2026 17:37:45] "POST /api/save HTTP/1.1" 400 -
ok
test_independent_selections_and_failed_replace (test_pick_room.PickerTests.test_independent_selections_and_failed_replace) ... ok
test_merge_keeps_v1_playable_and_audit_has_zero_spill (test_room_revise.GodotRevisionTests.test_merge_keeps_v1_playable_and_audit_has_zero_spill) ... ok
test_renamed_replays_color_and_move_on_cold_open (test_room_revise.GodotRevisionTests.test_renamed_replays_color_and_move_on_cold_open) ... ok
test_split_confirm_cold_reopen_republish_and_invalidate (test_room_revise.GodotRevisionTests.test_split_confirm_cold_reopen_republish_and_invalidate) ... ok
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
Ran 49 tests in 66.832s

OK
```

### 两间房的 Blender/Godot 迁移基准

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.507 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.382 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.396 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.398 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.404 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.379 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.409 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.380 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.387 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.393 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.383 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.388 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.370 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.487 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.644 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

### 差异检查

```sh
git diff --check
```

退出码 0，无输出。另逐行检查三个新增文件的尾随空白与文件末尾换行。

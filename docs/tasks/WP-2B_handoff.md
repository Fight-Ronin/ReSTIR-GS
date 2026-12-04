# WP-2B 交付报告

`revise-room` 已接入已安装的房间包。Godot 4.7.2 在真实导入的 41069021 房间中验证了改名、拆件和越界合件。合件默认只生成报告，v1 仍可运行。显式发布合件用于审计时，合入的 23,949 个房壳三角面中，错染 0 面、错移 0 面。

## 实际重导与冷启动结果

| 41069021 修订 | Godot 中的观测 |
| --- | --- |
| R，改名并移除 ID | 51 个桌面三角面自动变为青色，沿 X 移动 0.5 m。外置材质的粗糙度 0.35 得到保留。两次独立启动结果相同。 |
| D，拆为两件 | Blender 输出的两件各有 26 和 25 面。Godot 把第二件命名为 `DiningTabletop_001`。首次打开时两件均绑定原 `tabletop.tres`，位移都是 0。Preview 和 Walk 均显示 C 提示。 |
| D，确认和重开 | 在 Walk 按 C 后，两件各移动 0.625 m，物理服务器中的静态碰撞体与对应网格的世界变换一致。再按 C 没有叠加位移。冷重开、对同一 GLB 重新发布并再次导入后，均有 0 项待确认。 |
| D，新哈希 | 只改 GLB 的生成器字段，保留相同几何及接收者。重新发布后，两件仍预览材质，位移均恢复为 0，桌面重新进入确认队列。 |
| M，对抗合件 | 默认拦截后，活跃布局逐字节一致，v1 的桌面位移、外置材质和碰撞均可在 Godot 中读取。审计发布后，含 24,000 面的合件相对独立导入的 GLB 无材质或位移变化，HUD 显示 `rejected_overscope`。 |

测试用独立进程打开真实的 `review.tscn` 和继承的 `room.tscn`，以另一个原始 GLB 实例作对照。面数真值来自 Blender 的合并前面归属。导出目录、引擎缓存、日志和用户数据均使用临时目录。

## 文件清单

| 文件 | 变更 |
| --- | --- |
| `playlatch/core/room_transfer.py` | 为物理网格记录结构路径、局部包围盒，以及编辑对应的 v1 节点。 |
| `playlatch/core/room_export.py` | 校验包和输入，暂存修订，按匹配结果发布报告或原子切换布局。 |
| `playlatch/adapters/arkitscenes.py` | 连接原始观测、旧版选区和房间模板。 |
| `playlatch/cli.py` | 新增 `revise-room` 及两个可选参数。 |
| `examples/arkit_room/room_sync.gd` | 新增清单解析、编辑回放、拆件确认、存储及诊断。 |
| `examples/arkit_room/review.gd` | 在 HUD 显示待确认和拦截信息，支持 C 确认，Walk 中标记受限部件。 |
| `examples/arkit_room/README.md` | 补充导入、确认、重开和嵌入说明。 |
| `playlatch/README.md` | 说明命令、编辑文件、退出状态和审计发布。 |
| `README.md` | 更新主线入口、目录说明及本地链接，保留渲染器归档入口。 |
| `playlatch/tests/test_room_revise.py` | 新增发布护栏、损坏资源、真实 Godot 重导与冷启动回归测试。 |
| `playlatch/tests/test_cli.py` | 覆盖帮助、参数分派、报告输出及拦截退出码。 |
| `docs/tasks/WP-2B_handoff.md` | 本报告与完整验证输出。 |

## 发布、定位与持久化契约

```sh
python -m playlatch revise-room ROOM_DIR V2.glb SELECTION.json RAW_DIR \
    --edits EDITS.json
```

命令校验房间标记、采集标识和内容寻址的生成资源。首次修订使用活跃布局中的 v1 GLB，后续修订沿用布局保存的原始参考。这使重命名或拆分后的 v2 也能继续修订。待发布的 GLB 在暂存目录中完成匹配与哈希计算。报告名取清单内容的哈希，因此同一 GLB 使用不同编辑时可以保留各自的报告。

任一编辑结果为 `unresolved` 或 `rejected_overscope` 时，默认仅写入 `generated/transfer-<hash>.json`，返回 `published=false`，CLI 退出码为 1。`--allow-blocked` 允许载入该几何进行审计。成功时先安装按内容命名的 GLB、清单和同步脚本，再用一次重命名切换 `generated/layout.tscn`。已有同名资源必须通过内容比对。房间可独立运行，也可安装于宿主工程的子目录。

生成的布局保留原导出包的部件层级和顺序，用空网格节点承接继承场景中的 authored 属性。实际 v2 网格位于单独的 `Geometry/Revision` 子树。启动时从 v1 对应节点取出材质和位移，执行匹配决定，然后移除这些空节点。这防止 Godot 在执行匹配前就把旧的桌面材质绑定到同名合件上。`room_collision.gd` 在实际几何上建立子碰撞体，确认时物理体随父网格一起移动。

`nodes[].index` 标识当前 GLB 中的节点，`path_indices` 从导入场景根开始记录各层子节点序号。序号计算包含视觉补片及其他兄弟，保持原始顺序。运行时按序号定位，核对网格类型、三角数、局部包围盒和已提供的部件 ID。资源哈希或导入结构不符时停止回放并提供诊断。默认使用作者在包装场景设置的平移和外置材质，编辑文件中的 `translation_world_m`、`material_path`、`material_rgba` 可逐项覆盖。着色在材质副本上完成。

默认存储路径为 `user://playlatch_repairs/<room_id>.json`。也可在房间实例或 Python 的 `repair_store_path` 参数中指定路径。以下是记录格式，索引取自对应版本的清单。

```json
[
  {
    "v2_sha256": "<完整的 64 位十六进制 SHA-256>",
    "part_name": "DiningTabletop",
    "decision": "confirmed_split",
    "recipients": [0, 1]
  }
]
```

`pending_confirmations()` 返回待确认部件名。`confirm_part(name)` 重新读取记录，先写同目录临时文件并原子替换，再移动整组接收者。保存失败时保留待确认状态。重开时按 GLB 哈希、部件名、决定及有序接收者列表匹配。`diagnostics()` 向宿主和 HUD 提供拦截原因。

## 后续工作准备状态

WP-1C 可直接生成当前选区 JSON，使用 CLI 的清单检查覆盖与溢出，再在房间实例中确认拆件。WP-2C 已有可重复的修订样本、独立宿主安装路径和冷重开基线，可开始外部开发者实测。人工工时、错绑与留存意愿仍需在该阶段采集。

修订保留已安装的 authored 预览脚本。旧包若要用本次的 C 键 HUD，需要采用新版预览模板或把相应处理合入自定义预览。宿主可直接调用房间确认接口。Godot 打包独立游戏时需把生成的清单 JSON 纳入非资源导出过滤器。

## 规定验证的完整输出

四项验证均从仓库根目录运行，退出码均为 0。定向测试通过 18 项，完整 smoke 通过 44 项，均无跳过。独立迁移基准通过 15/15，两个 README 中的 12 个本地链接均存在。以下保留各命令的完整标准输出和标准错误。Python 使用 `PYTHONDONTWRITEBYTECODE=1`，smoke 脚本自行设置该变量。

### 定向单测与真实导入

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_revise playlatch.tests.test_cli
```

```text
..................
----------------------------------------------------------------------
Ran 18 tests in 20.479s

OK
```

### 全套 smoke

```sh
bash playlatch/checks/smoke_baseline.sh
```

```text
test_relocated_room_edits_and_reimport (test_arkit_room_play.ArkitRoomPlayTests.test_relocated_room_edits_and_reimport) ... ok
test_check_room (test_cli.CliTests.test_check_room) ... ok
test_export_options (test_cli.CliTests.test_export_options) ... ok
test_help_without_site_packages (test_cli.CliTests.test_help_without_site_packages) ... ok
test_revise_room (test_cli.CliTests.test_revise_room) ... ok
test_route_commands (test_cli.CliTests.test_route_commands) ... ok
test_score_reports_independent_ranking_goals (test_cli.CliTests.test_score_reports_independent_ranking_goals) ... ok
test_smoke_inherits_environment_and_prefers_flags (test_cli.CliTests.test_smoke_inherits_environment_and_prefers_flags) ... ok
test_core_boundary (test_core_scene_agnostic.CoreSceneTests.test_core_boundary) ... ok
test_metric_ray_evidence (test_core_scene_agnostic.CoreSceneTests.test_metric_ray_evidence) ... ok
test_translated_capture_frame_round_trip (test_core_scene_agnostic.CoreSceneTests.test_translated_capture_frame_round_trip) ... ok
test_y_up_room_revisions (test_core_scene_agnostic.CoreSceneTests.test_y_up_room_revisions) ... ok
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
Ran 44 tests in 47.448s

OK
```

### 两间房的迁移基准

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.369 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.351 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.346 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.349 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.352 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.380 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.382 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.377 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.375 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.371 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.394 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.401 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.378 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.383 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.390 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

### 本地链接

```sh
python3 - <<'PY'
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

count = 0
for doc in map(Path, ["README.md", "playlatch/README.md"]):
    for href in re.findall(r'\[[^\]]*\]\(([^)]+)\)', doc.read_text()):
        url = urlsplit(href)
        if url.scheme or url.netloc:
            continue
        path = doc.parent / unquote(url.path) if url.path else doc
        assert path.exists(), f"Missing {path} in {doc}"
        print(f"{doc} -> {path} OK")
        count += 1
print(f"PASS {count} local links")
PY
```

```text
README.md -> playlatch/README.md OK
README.md -> examples/arkit_room/README.md OK
README.md -> playlatch/core OK
README.md -> playlatch/adapters OK
README.md -> examples/arkit_room OK
README.md -> playlatch/reference OK
README.md -> playlatch/tests/README.md OK
README.md -> playlatch/checks OK
README.md -> docs/README.md OK
playlatch/README.md -> playlatch/tests/README.md OK
playlatch/README.md -> playlatch/../examples/arkit_room/README.md OK
playlatch/README.md -> playlatch/../examples/arkit_room/README.md OK
PASS 12 local links
```

## 额外实测：旧包嵌入宿主

将既有 41069021 导出包的包装场景、材质和生成资源复制到临时宿主的 `levels/dining/`。该版本没有生成碰撞脚本。通过实际 `python -m playlatch revise-room` 发布 Blender 拆件，随后在宿主运行 headless `--import` 并实例化 `res://levels/dining/room.tscn`。CLI 输出如下。

```text
{
  "published": true,
  "blocked": [],
  "manifest": "generated/transfer-db75d7051dc7daa55f08.json",
  "v2_sha256": "47b47b3f8d81d093234c2869f5b92a7e89f15126ce7c804d200105736926d730",
  "glb": "room-47b47b3f8d81d093234c.glb"
}
```

运行时探针读取 Godot 重命名后的第二件、材质资源路径及待确认队列，退出码为 0。日志中的系统证书读取错误来自沙箱中的 macOS Godot 启动过程。

```text
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
relocated room · pending=["DiningTabletop"] · finish=res://levels/dining/tabletop.tres · diagnostics=[]
```

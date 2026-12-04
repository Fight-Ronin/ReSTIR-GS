# WP-R2 · Option A 清理交付

2026-12-04。五项规定验证全部通过。36 项留存测试全部执行，Godot 4.7.2 真机覆盖独立房间、外部宿主、碰撞、Walk 和重导出。Blender 5.3.0 / Godot 的两房间编辑迁移基准通过 15/15。采集 41069021 的修复导出包含 51 个桌面三角形和 54 个屏幕补片三角形，迁移清单将桌面编辑唯一匹配到节点 2。

## 删除统计

按删除前工作树中的实际文件计数。源码、场景、资产及其导入描述共 142 个。

| 删除位置 | 文件数 |
| --- | ---: |
| `playlatch/` 顶层旧模块 | 16 |
| `playlatch/authoring/` | 18 |
| `playlatch/godot/` | 49 |
| `examples/hall/` | 6 |
| `playlatch/checks/` 非主线脚本 | 28 |
| `playlatch/tests/` 旧测试 | 9 |
| `playlatch/reference/` 旧参考文件 | 16 |
| **合计** | **142** |

另清理随整目录删除的 67 个缓存文件，以及保留目录中已失去对应源码的 52 个 Python 字节码文件。142 个文件中，清理前有 47 个在 Git 索引内，95 个未被索引。为保留未提交版本，删除前已将指定文件与整目录原样归档到临时目录。归档路径如下，系统清理临时目录后可能失效。

```text
/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-wp-r2.RL5B6f/retired-files.tar.gz
SHA-256 9b9f247d4dbc151a488d250606168fd06e5273bea56341f563ef33945c5fc597
```

## 更新的主线文件

| 文件 | 变更 |
| --- | --- |
| `playlatch/adapters/arkitscenes.py` | 收纳归档读取、标定、时间戳选择、哈希与 RGB-D 观测。保留 ARKitScenes 模板、旧标注兼容、原始输入校验和迁移深度策略。冻结使用核心默认三角面法线，评分接受 `--ffmpeg` 时在标准错误提示静态预览路径。 |
| `playlatch/cli.py` | 六个子命令连接保留的适配层和检查入口，移除旧路由回退与导出器签名探测。 |
| `playlatch/checks/check_route_room.py` | 通过适配器导出房间，通过核心模块读 GLB、计算深度缓冲和写报告。 |
| `playlatch/checks/check_room_transfer.py` | 基准通过适配器匹配、通过核心模块读取 GLB。 |
| `playlatch/checks/smoke_baseline.sh` | 全量发现测试并显示每项结果；缺少 Godot 时由房间测试显示跳过原因。 |
| `playlatch/tests/test_cli.py` | 覆盖六个命令的帮助、新入口、导出参数、评分输出与预览提示。 |
| `playlatch/tests/test_core_scene_agnostic.py` | 核心依赖边界检查覆盖适配器包。 |
| `playlatch/tests/test_room_selection.py` | 直接验证核心几何选择与遮挡，使用适配器验证房间导出及旧标注格式。 |
| `playlatch/tests/test_room_transfer.py` | 以米为单位直接测试核心匹配，显式传入坐标变换。 |
| `playlatch/tests/test_arkit_room_play.py` | Godot 房间包测试使用适配器导出。 |
| `playlatch/tests/test_route_quality.py` | 以米制观测直接测试核心射线支持。 |
| `playlatch/tests/test_route_trial_ranking.py` | 在内存观测源上验证核心评分、排序与预览帧选择。 |
| `playlatch/README.md`、`playlatch/tests/README.md` | 记录现行命令、目录、环境依赖及测试入口。 |

## WP-2B 接入状态

下一步可以从 `core/room_transfer.py` 的 `match_room` 接入多视角消歧，用 `checks/apply_room_transfer.gd` 验证引擎中的接收节点、材质和位移。在当前基准中，三个部件的拆分都要求确认位移，三个合并都因范围过大而阻止迁移。WP-2B 仍需验证相似邻居和遮挡场景中的静默误绑率，以及人工确认后的跨重导入确定性回放。

本次遵守任务卡的写入范围。仓库根 `README.md` 仍有指向旧 Hall、Radio 与 authoring 目录的链接，受保护的执行计划也沿用旧模块名。当前使用说明以 `playlatch/README.md` 为准。

## 规定验证记录

命令从仓库根目录执行，以下为实际输出。两项工具验证使用本机 Blender、Godot 和已有只读采集。生成的房间、清单及基准项目均位于临时目录。

### 1. 完整目录树

```sh
find playlatch -maxdepth 3 -not -path '*/__pycache__*' | sort
```

```text
playlatch
playlatch/README.md
playlatch/__init__.py
playlatch/__main__.py
playlatch/adapters
playlatch/adapters/__init__.py
playlatch/adapters/arkitscenes.py
playlatch/checks
playlatch/checks/apply_room_transfer.gd
playlatch/checks/capture_route_room.gd
playlatch/checks/check_arkit_room_package.gd
playlatch/checks/check_room_transfer.py
playlatch/checks/check_route_room.py
playlatch/checks/smoke_baseline.sh
playlatch/cli.py
playlatch/core
playlatch/core/__init__.py
playlatch/core/capture.py
playlatch/core/glb.py
playlatch/core/reconstruct.py
playlatch/core/room_export.py
playlatch/core/room_package.py
playlatch/core/room_transfer.py
playlatch/core/visibility.py
playlatch/reference
playlatch/reference/arkit_41069021_selection.json
playlatch/reference/arkit_42445991_selection.json
playlatch/requirements-repair.txt
playlatch/requirements.txt
playlatch/tests
playlatch/tests/README.md
playlatch/tests/test_arkit_room_play.py
playlatch/tests/test_cli.py
playlatch/tests/test_core_scene_agnostic.py
playlatch/tests/test_room_selection.py
playlatch/tests/test_room_transfer.py
playlatch/tests/test_route_quality.py
playlatch/tests/test_route_trial_ranking.py
```

### 2. CLI 帮助

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch --help
```

```text
usage: python -m playlatch [-h]
                           {smoke,freeze,score,export-room,check-room,transfer-room} ...

Freeze and score a capture route, export a room, or verify a Godot project.

positional arguments:
  {smoke,freeze,score,export-room,check-room,transfer-room}
    smoke               Run the test suite, including the Godot room package
                        check
    freeze              Freeze a route and its predictions
    score               Score frozen predictions against the capture
    export-room         Export a frozen room as a Godot project
    check-room          Verify a room through edit, reopen and re-export
    transfer-room       Match room edits against a revised GLB

options:
  -h, --help            show this help message and exit
```

### 3. 全量 smoke

```sh
bash playlatch/checks/smoke_baseline.sh
```

```text
test_relocated_room_edits_and_reimport (test_arkit_room_play.ArkitRoomPlayTests.test_relocated_room_edits_and_reimport) ... ok
test_check_room (test_cli.CliTests.test_check_room) ... ok
test_export_options (test_cli.CliTests.test_export_options) ... ok
test_help_without_site_packages (test_cli.CliTests.test_help_without_site_packages) ... ok
test_route_commands (test_cli.CliTests.test_route_commands) ... ok
test_score_reports_independent_ranking_goals (test_cli.CliTests.test_score_reports_independent_ranking_goals) ... ok
test_smoke_inherits_environment_and_prefers_flags (test_cli.CliTests.test_smoke_inherits_environment_and_prefers_flags) ... ok
test_core_boundary (test_core_scene_agnostic.CoreSceneTests.test_core_boundary) ... ok
test_metric_ray_evidence (test_core_scene_agnostic.CoreSceneTests.test_metric_ray_evidence) ... ok
test_translated_capture_frame_round_trip (test_core_scene_agnostic.CoreSceneTests.test_translated_capture_frame_round_trip) ... ok
test_y_up_room_revisions (test_core_scene_agnostic.CoreSceneTests.test_y_up_room_revisions) ... ok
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
Ran 36 tests in 26.039s

OK
```

### 4. 房间迁移基准

```sh
PYTHONDONTWRITEBYTECODE=1 "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.446 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.319 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.304 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.299 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.312 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.352 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.343 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.351 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.357 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.349 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.372 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.357 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.378 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.365 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.363 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

### 5. 只读 41069021 导出与迁移

从已冻结的 `first/` 导出新房间，用已有 v1 GLB 作为参考，把位移与材质编辑迁移到刚生成的 v2。下列命令中的临时目录为本次运行位置。

```sh
run_dir="${TMPDIR%/}/playlatch-wp-r2.RL5B6f"
trial=outputs/playlatch/route-trial/41069021
selection=playlatch/reference/arkit_41069021_selection.json
py="${TMPDIR%/}/playlatch-repair-venv/bin/python"
export PYTHONDONTWRITEBYTECODE=1
"$py" -m playlatch export-room "$trial/first" "$trial/raw" "$run_dir/room" --repair --selection "$selection" > "$run_dir/export.log" 2>&1
```

```json
{
  "glb": "room-819efa863aea1926a3ec.glb",
  "frames": 141,
  "faces": {
    "RoomShell": 23949,
    "DiningTabletop": 51,
    "ObservedScreen": 54
  },
  "part_bounds": {
    "RoomShell": {
      "min": [
        -3.404,
        -0.76,
        -3.688
      ],
      "max": [
        1.9822,
        1.7404,
        3.4758
      ],
      "min_m": [
        -3.404,
        -0.76,
        -3.688
      ],
      "max_m": [
        1.9822,
        1.7404,
        3.4758
      ],
      "size_m": [
        5.3862,
        2.5004,
        7.1638
      ],
      "y_span_m": 2.5004,
      "world_size_xyz_m": [
        5.3861725548109884,
        7.163758130300912,
        2.500392824411392
      ],
      "gltf_size_xyz_m": [
        5.386172533035278,
        2.50039279460907,
        7.163758039474487
      ],
      "z_span_m": 2.500392824411392
    },
    "DiningTabletop": {
      "min": [
        -2.8589,
        0.1,
        -0.7661
      ],
      "max": [
        -2.1188,
        0.1438,
        0.0005
      ],
      "min_m": [
        -2.8589,
        0.1,
        -0.7661
      ],
      "max_m": [
        -2.1188,
        0.1438,
        0.0005
      ],
      "size_m": [
        0.7401,
        0.0438,
        0.7666
      ],
      "y_span_m": 0.0438,
      "world_size_xyz_m": [
        0.7401417972709612,
        0.7665681818554748,
        0.04380536274048921
      ],
      "gltf_size_xyz_m": [
        0.7401418685913086,
        0.04380536079406738,
        0.7665681846265215
      ],
      "z_span_m": 0.04380536274048921
    },
    "ObservedScreen": {
      "min": [
        -3.0849,
        0.4995,
        -1.7798
      ],
      "max": [
        -3.0128,
        1.0096,
        -1.424
      ],
      "min_m": [
        -3.0849,
        0.4995,
        -1.7798
      ],
      "max_m": [
        -3.0128,
        1.0096,
        -1.424
      ],
      "size_m": [
        0.0721,
        0.5101,
        0.3558
      ],
      "y_span_m": 0.5101,
      "world_size_xyz_m": [
        0.07208880278697816,
        0.35580534524202534,
        0.5101292096860008
      ],
      "gltf_size_xyz_m": [
        0.07208871841430664,
        0.5101292729377747,
        0.3558053970336914
      ],
      "z_span_m": 0.5101292096860008
    }
  },
  "export_s": 0.061,
  "mesh_sha256": "3ace2fbd337dd573abb2379bd248a17a7422fd339f0bfdebab64186105eae2f9"
}
```

```sh
glb=$("$py" -c 'import json,sys; print(json.load(open(sys.argv[1]))["glb"])' "$run_dir/export.log")
echo '{"DiningTabletop":{"translation_world_m":[0.5,0,0],"material_rgba":[0,1,1,1]}}' > "$run_dir/edits.json"
"$py" -m playlatch transfer-room "$run_dir/room/generated/$glb" "$selection" "$trial/raw" --v1-glb "$trial/room/generated/room-2383ca21c65b0111aa1b.glb" --edits "$run_dir/edits.json" > "$run_dir/transfer.log" 2>&1
```

```json
{
  "schema_version": 1,
  "v2_sha256": "819efa863aea1926a3ecb5c86d749b929f562256d2dd9a3e56deae2513f691c2",
  "capture": "41069021",
  "nodes": [
    {
      "index": 1,
      "name": "RoomShell",
      "part_id": "RoomShell",
      "faces": 23949
    },
    {
      "index": 2,
      "name": "DiningTabletop",
      "part_id": "DiningTabletop",
      "faces": 51
    }
  ],
  "parts": [
    {
      "name": "DiningTabletop",
      "part_id": "DiningTabletop",
      "fit_stamp": 401.471,
      "reference": {
        "bbox_min": [
          -2.85890793800354,
          -0.00045555902761407197,
          0.09999996423721313
        ],
        "bbox_max": [
          -2.1187660694122314,
          0.7661126255989075,
          0.14380532503128052
        ],
        "surface_area_m2": 0.3679047642581404
      },
      "baseline_exact_id": {
        "matches": [
          2
        ],
        "recipients": [
          2
        ],
        "blocked": false
      },
      "source_backed": {
        "status": "matched_unique",
        "blocked": false,
        "recipients": [
          2
        ],
        "reason": "One pure node covers the selection.",
        "translation_requires_confirmation": false,
        "metrics": [
          {
            "node": 1,
            "inside_px": 906,
            "visible_px": 35275,
            "recall": 0.05910365972992367,
            "precision": 0.025683912119064494,
            "bbox_spillover_ratio": 0.995998574963128,
            "bbox_excess_m": 4.0209230613708495,
            "outside_reference": true,
            "normal_match_ratio": 0.19757174392935983
          },
          {
            "node": 2,
            "inside_px": 13632,
            "visible_px": 13764,
            "recall": 0.8892948007045469,
            "precision": 0.990409764603313,
            "bbox_spillover_ratio": 0.0,
            "bbox_excess_m": 0.0,
            "outside_reference": false,
            "normal_match_ratio": 1.0
          }
        ],
        "mask_px": 15329,
        "total_src_covered_px": 14538
      },
      "edits": {
        "translation_world_m": [
          0.5,
          0,
          0
        ],
        "material_rgba": [
          0,
          1,
          1,
          1
        ]
      }
    }
  ]
}
```

另外逐项断言 v2 的 SHA-256、唯一接收节点名及编辑参数与输入一致。输出为

```text
Verified the exported GLB digest, DiningTabletop recipient and requested edits.
```

## 补充验证

在同一只读采集上重新运行 `freeze` 和 `score --ffmpeg ffmpeg`，使用 `PYTHONPATH=/private/tmp/playlatch-region-deps` 加载本机既有的 marching cubes 与简化依赖。新冻结和评分均返回 0，静态预览已生成，预测最差秒为 15，观测最差秒为 16。两个排序目标均达到。评分中的 `acceptance_goal_met` 为 false：在已接受射线中，多视角支持将误差比例从 10.54% 降至 9.12%，低于评分器要求的 5 个百分点改善。此指标衡量重建质量。另以 AST 检查留存 Python 文件，未发现导入已删除模块的语句。

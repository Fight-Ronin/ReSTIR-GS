# WP-1S 交付报告

在 42445991 的 69 帧冻结路线上，网格未命中率准确定位到实测最差的第 5 秒，Spearman 为 0.9736。多视角规则选中第 9 秒，Spearman 为 0.0418。两项排序判断现可分别读取。完整 smoke 运行通过 54 项 Python 测试和 48 项 Godot radio 检查。

## 修改文件

| 文件 | 变更 |
| --- | --- |
| `playlatch/checks/route_trial.py` | 打印两种指标的最差秒段，更新评分与诊断图选帧。 |
| `playlatch/authoring/export_route_room.py` | 输出遮挡检查图、三维包围盒及按实际导出内容生成的 README。 |
| `playlatch/cli.py` | `export-room --overlay PATH` 透传检查图路径，省略选项时兼容旧导出函数。 |
| `playlatch/tests/test_cli.py` | 覆盖命令行参数、旧签名和排序诊断。 |
| `playlatch/tests/test_room_selection.py` | 验证遮挡、选区重叠、多部件 PNG、GLB 顶点边界以及 README。 |
| `playlatch/tests/test_route_trial_ranking.py` | 合成数据模拟网格未命中率达标、多视角规则失效，验证评分入口和预览秒段。本次会话开始时此文件已存在，随四模块回归一并验证。 |
| `docs/tasks/WP-1S_handoff.md` | 本交付报告。 |

## 指标与导出接口

- `freeze()` 依次打印 `Frozen worst hit-only second` 和 `Frozen worst supported second`。评分使用至少有 3 帧且有有效观测的秒段。主指标的 Spearman 须大于 0.5，且预测最差段须落入实测最差四分位。`ranking_goal_met` 与 `hit_only_ranking_goal_met` 同值，`multiview_ranking_goal_met` 使用原多视角判据。`ranks` 仍包含两组统计，射线接受率由 `acceptance_goal_met` 单独报告。
- `route-check.jpg` 依时间排序，取网格未命中率最高、最低以及实测最差秒段的中间帧，同一秒只展示一次。
- `--overlay PATH` 按选区顺序纵向排列每个部件。左栏在 fit 原图上绘制金色外框和粉色排除区。右栏以完整导出几何做深度测试，含壳、其他部件和启用的补片，并将该部件的可见像素染绿。两项百分比分别以有效选区像素数和部件可见像素数为分母，分子均为二者的交集。
- `part_bounds` 以非空导出节点名索引。`min_m`、`max_m`、`size_m` 按 glTF 的 X、Y、Z 排列，`y_span_m` 为高度，均取四位小数。`min`、`max` 是相同边界的别名。全精度尺寸见 `world_size_xyz_m`、`gltf_size_xyz_m`；采集世界系的竖直跨度见 `z_span_m`。尺寸只使用节点实际引用的三角形顶点。
- 房间 README 记录 capture、实际节点、补片配置及启用状态、`visual_only`、使用方法与复现命令。只有导出了对应的可编辑桌面且包中存在材质资源时，才提供其材质编辑说明。Godot 重导入测试通过了对五个 authored 文件的逐字节检查。

## 42445991 人工与文件核验

| 部件 | 三角面 | glTF 高度 | 选区被可见部件覆盖 | 可见部件位于选区内 |
| --- | ---: | ---: | ---: | ---: |
| DiningTable | 155 | 0.0462 m | 85.4% | 93.65% |
| WickerBasket | 130 | 0.2932 m | 77.8% | 99.06% |

已解码并查看两行双栏 JPEG，分辨率为 640 × 576。已核对 README 中的房间号、部件名、关闭修复状态与复现命令，并检查其中没有引用 41069021 的桌面、屏幕或专用材质。高度跨度供人工识别误切，本次桌面跨度约 4.62 cm。

## 验证记录

命令从仓库根目录执行，均以 0 退出。合并 stdout 与 stderr，仅去除 Godot 终端着色码。

```sh
export PYTHONDONTWRITEBYTECODE=1
work=$(mktemp -d "${TMPDIR%/}/wp-1s-verification.XXXXXX")
```

### CLI 与房间选区

````sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_cli playlatch.tests.test_room_selection
````

````text
.................
----------------------------------------------------------------------
Ran 17 tests in 0.662s

OK
````

### 评分与 Godot 重导入

````sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_cli playlatch.tests.test_room_selection playlatch.tests.test_route_trial_ranking playlatch.tests.test_arkit_room_play
````

````text
...................
----------------------------------------------------------------------
Ran 19 tests in 36.983s

OK
````

### 42445991 冻结副本评分

````sh
frozen=outputs/playlatch/route-trial/42445991/first
mkdir "$work/score"
cp "$frozen"/{mesh.npz,prediction.npz,freeze.json} "$work/score/"
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch score outputs/playlatch/arkitscenes-42445991 "$work/score"
````

````text
{
  "freeze_sha256": "1b5aab278519f67ad9fa2eba02019c663c49469409d83d80e7c1921ac6a104c6",
  "sensor_rays": 195834,
  "grid_rays": 211968,
  "hit_only": {
    "correct_accept": 177647,
    "false_accept": 8695,
    "false_reject": 0,
    "correct_reject": 9492,
    "accepted_fraction": 0.9515303777689268,
    "bad_fraction_of_accepted": 0.04666151484904101,
    "rejected_fraction_of_good": 0.0
  },
  "supported": {
    "correct_accept": 134829,
    "false_accept": 5186,
    "false_reject": 42818,
    "correct_reject": 13001,
    "accepted_fraction": 0.7149677788330934,
    "bad_fraction_of_accepted": 0.03703888869049745,
    "rejected_fraction_of_good": 0.2410285566319724
  },
  "ranks": {
    "risk": {
      "spearman": 0.04175824175824176,
      "predicted_worst": 9,
      "actual_worst": 5,
      "in_worst_quartile": false
    },
    "hit_only_risk": {
      "spearman": 0.9736263736263736,
      "predicted_worst": 5,
      "actual_worst": 5,
      "in_worst_quartile": true
    }
  },
  "acceptance_goal_met": false,
  "ranking_goal_met": true,
  "hit_only_ranking_goal_met": true,
  "multiview_ranking_goal_met": false
}
````

### 42445991 导出

````sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch export-room outputs/playlatch/route-trial/42445991/first outputs/playlatch/arkitscenes-42445991 "$work/final-room" --selection playlatch/reference/arkit_42445991_selection.json --overlay "$work/final-overlay.jpg" > "$work/export.log"
cat "$work/export.log"
````

````text
{
  "glb": "room-4da623b8d2748c798d49.glb",
  "mesh_sha256": "02622db194b5b5065fefec5ac4cc304512ea7e7729379ce0cd77f83e6ab8b487",
  "frames": 69,
  "faces": {
    "RoomShell": 23714,
    "DiningTable": 155,
    "WickerBasket": 130
  },
  "part_bounds": {
    "RoomShell": {
      "min": [
        -1.2548,
        -1.5694,
        -3.3441
      ],
      "max": [
        6.464,
        1.2,
        2.2104
      ],
      "min_m": [
        -1.2548,
        -1.5694,
        -3.3441
      ],
      "max_m": [
        6.464,
        1.2,
        2.2104
      ],
      "size_m": [
        7.7188,
        2.7694,
        5.5545
      ],
      "y_span_m": 2.7694,
      "world_size_xyz_m": [
        7.718833069378835,
        5.554500684142113,
        2.7693838328123093
      ],
      "gltf_size_xyz_m": [
        7.718833069378835,
        2.7693838328123093,
        5.554500684142113
      ],
      "z_span_m": 2.7693838328123093
    },
    "DiningTable": {
      "min": [
        2.642,
        -0.8012,
        -1.5901
      ],
      "max": [
        3.7616,
        -0.755,
        0.8448
      ],
      "min_m": [
        2.642,
        -0.8012,
        -1.5901
      ],
      "max_m": [
        3.7616,
        -0.755,
        0.8448
      ],
      "size_m": [
        1.1197,
        0.0462,
        2.4349
      ],
      "y_span_m": 0.0462,
      "world_size_xyz_m": [
        1.1196856498718262,
        2.434880141459379,
        0.0462127427693404
      ],
      "gltf_size_xyz_m": [
        1.1196856498718262,
        0.0462127427693404,
        2.434880141459379
      ],
      "z_span_m": 0.0462127427693404
    },
    "WickerBasket": {
      "min": [
        1.6,
        -1.08,
        0.6918
      ],
      "max": [
        2.0579,
        -0.7868,
        1.38
      ],
      "min_m": [
        1.6,
        -1.08,
        0.6918
      ],
      "max_m": [
        2.0579,
        -0.7868,
        1.38
      ],
      "size_m": [
        0.4579,
        0.2932,
        0.6882
      ],
      "y_span_m": 0.2932,
      "world_size_xyz_m": [
        0.4578624675441296,
        0.6882427965255511,
        0.29320102951123306
      ],
      "gltf_size_xyz_m": [
        0.4578624675441296,
        0.29320102951123306,
        0.6882427965255511
      ],
      "z_span_m": 0.29320102951123306
    }
  },
  "export_s": 5.377
}
````

### 核对实际 GLB、JPEG 与 README

````sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" - "$work" <<'PY'
from pathlib import Path
import json, sys
from PIL import Image
import numpy as np
from playlatch.authoring.glb import load_glb, array

work = Path(sys.argv[1])
export = json.loads((work / "export.log").read_text())
room = work / "final-room"
doc, binary = load_glb(room / "generated" / export["glb"])
for mesh in doc["meshes"]:
    accessor = mesh["primitives"][0]["attributes"]["POSITION"]
    xyz = array(doc, binary, accessor).astype(float)
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    bounds = export["part_bounds"][mesh["name"]]
    assert bounds["min_m"] == low.round(4).tolist() == bounds["min"]
    assert bounds["max_m"] == high.round(4).tolist() == bounds["max"]
    assert bounds["size_m"] == (high - low).round(4).tolist()
    assert bounds["y_span_m"] == bounds["size_m"][1]
    print(f'{mesh["name"]}: GLB bounds verified, Y span {bounds["y_span_m"]:.4f} m')

overlay = work / "final-overlay.jpg"
with Image.open(overlay) as board:
    board.load()
    assert board.format == "JPEG" and board.size == (640, 576)
    print(f"Overlay: {board.format}, {board.width} x {board.height}, {overlay.stat().st_size} bytes")
readme = (room / "README.md").read_text()
for token in ("42445991", "DiningTable", "WickerBasket", "visual_only", "python -m playlatch export-room", "--selection", "--overlay"):
    assert token in readme
for token in ("DiningTabletop", "tabletop.tres", "ObservedScreen"):
    assert token not in readme
print(readme, end="")
PY
````

````text
RoomShell: GLB bounds verified, Y span 2.7694 m
DiningTable: GLB bounds verified, Y span 0.0462 m
WickerBasket: GLB bounds verified, Y span 0.2932 m
Overlay: JPEG, 640 x 576, 140436 bytes
# ARKitScenes room 42445991

Open `project.godot` in Godot 4.7.2. Wait for the mesh to import, then press F5 to run the preview.
Space plays or pauses the recorded route. Left and Right step through frames. R restarts playback.
Press F for the free camera or P to walk. Use WASD to move and hold the right mouse button to look around.
In free camera mode, Q/E lowers or raises the camera. Press F or P again to return from that mode.

## Exported geometry

- Captured shell: `RoomShell`. Extracted parts: `DiningTable`, `WickerBasket`.
- Planar repair is disabled. Configured patches: none.
- Included patches: none.

| Exported node | visual_only |
| --- | --- |
| `RoomShell` | `false` |
| `DiningTable` | `false` |
| `WickerBasket` | `false` |

In Walk mode, aim at a solid part and press E to move it and its collider 1.5 metres.
Press E again to restore it. Leaving Walk also restores the part.

## Install and edit

To install in a host game, copy the package into its own folder inside the project. Remove the copied
`project.godot` and any `.godot/` cache, then instance `room.tscn` in your level.
Save permanent part transforms and material overrides in `room.tscn`. Re-export to the same folder
to refresh the geometry in `generated/`. Keep part names stable so authored overrides still apply.

Run this command from the original export working directory to reproduce the package.

```sh
python -m playlatch export-room outputs/playlatch/route-trial/42445991/first outputs/playlatch/arkitscenes-42445991 /var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/wp-1s-verification.VGYDEA/final-room --selection playlatch/reference/arkit_42445991_selection.json --overlay /var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/wp-1s-verification.VGYDEA/final-overlay.jpg
```
````

### 完整 smoke baseline

````sh
bash playlatch/checks/smoke_baseline.sh
````

````text
......................................................
----------------------------------------------------------------------
Ran 54 tests in 37.943s

OK
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ERROR: Could not create ObjectDB Snapshots directory: user://private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-smoke.yto5Lf/godot
   at: _get_and_create_snapshot_storage_dir (modules/objectdb_profiler/editor/objectdb_profiler_panel.cpp:162)
[   0% ] first_scan_filesystem | Started Project initialization (5 steps)
[   0% ] first_scan_filesystem | Scanning file structure...
[  16% ] first_scan_filesystem | Loading global class names...
[  33% ] first_scan_filesystem | Verifying GDExtensions...
[  50% ] first_scan_filesystem | Creating autoload scripts...
[  66% ] first_scan_filesystem | Initializing plugins...
[  83% ] first_scan_filesystem | Starting file scan...
[ DONE ] first_scan_filesystem

[   0% ] update_scripts_classes | Started Registering global classes... (10 steps)
[   0% ] update_scripts_classes | 
[   9% ] update_scripts_classes | 
[  18% ] update_scripts_classes | 
[  27% ] update_scripts_classes | 
[  36% ] update_scripts_classes | 
[  45% ] update_scripts_classes | 
[  54% ] update_scripts_classes | 
[  63% ] update_scripts_classes | 
[  72% ] update_scripts_classes | 
[  81% ] update_scripts_classes | 
[ DONE ] update_scripts_classes

[   0% ] _update_scan_actions | Started Scanning actions... (11 steps)
[   0% ] _update_scan_actions | public_radio_ordinary.glb
[   8% ] _update_scan_actions | public_radio_protected.glb
[  16% ] _update_scan_actions | public_radio_toon.glb
[  25% ] _update_scan_actions | radio_a.glb
[  33% ] _update_scan_actions | radio_a_Dial ink.png
[  41% ] _update_scan_actions | radio_b_ordinary.glb
[  50% ] _update_scan_actions | radio_b_ordinary_Dial ink.png
[  58% ] _update_scan_actions | radio_b_protected.glb
[  66% ] _update_scan_actions | radio_b_protected_Dial ink.png
[  75% ] _update_scan_actions | station_a.wav
[  83% ] _update_scan_actions | station_b.wav
[ DONE ] _update_scan_actions

[   0% ] reimport | Started (Re)Importing Assets (11 steps)
[   0% ] reimport | Preparing files to reimport...
[   8% ] reimport | Preparing files to reimport...
[  16% ] reimport | Preparing files to reimport...
[  25% ] reimport | Preparing files to reimport...
[  33% ] reimport | Preparing files to reimport...
[  41% ] reimport | Preparing files to reimport...
[  50% ] reimport | Preparing files to reimport...
[  58% ] reimport | Preparing files to reimport...
[  66% ] reimport | Preparing files to reimport...
[  75% ] reimport | Preparing files to reimport...
[  83% ] reimport | Preparing files to reimport...
[   0% ] reimport | Executing pre-reimport operations...
[   0% ] preload_reimporting_scene | Started Preparing scenes for reload (1 steps)
[   0% ] preload_reimporting_scene | Analyzing scene [empty]
[  50% ] preload_reimporting_scene | Preparation done.
[ DONE ] preload_reimporting_scene

[   0% ] reimport | radio_a_Dial ink.png
[   8% ] reimport | radio_b_ordinary_Dial ink.png
[  16% ] reimport | radio_b_protected_Dial ink.png
[  25% ] reimport | radio_a_Dial ink.png
[  33% ] reimport | radio_b_ordinary_Dial ink.png
[  41% ] reimport | public_radio_ordinary.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  50% ] reimport | public_radio_protected.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  58% ] reimport | public_radio_toon.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  66% ] reimport | radio_a.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  75% ] reimport | radio_b_ordinary.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  83% ] reimport | radio_b_protected.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  91% ] reimport | Finalizing Asset Import...
[ DONE ] reimport

[   0% ] reimport | Started (Re)Importing Assets (11 steps)
[   0% ] reimport | Executing post-reimport operations...
[ DONE ] reimport

[   0% ] loading_editor_layout | Started Loading editor (5 steps)
[   0% ] loading_editor_layout | Loading editor layout...
[  16% ] loading_editor_layout | Loading docks...
[ DONE ] loading_editor_layout

Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
PASS swap preserves current control state
PASS swap preserves level placement
PASS volume reaches mute on station A
PASS maximum volume leaves tuning unchanged
PASS left binding at authored volume pivot
PASS right binding at authored station pivot
PASS station B changes audio independently
PASS tuner rotates about its authored pivot
PASS dial support stays fixed
PASS gap misses both controls
PASS station A restored independently
PASS level placement preserved during play
PASS swap preserves current control state
PASS swap preserves level placement
PASS volume reaches mute on station A
PASS maximum volume leaves tuning unchanged
PASS left binding at authored volume pivot
PASS right binding at authored station pivot
PASS station B changes audio independently
PASS tuner rotates about its authored pivot
PASS dial support stays fixed
PASS gap misses both controls
PASS station A restored independently
PASS level placement preserved during play
PASS swap preserves current control state
PASS swap preserves level placement
PASS volume reaches mute on station A
PASS maximum volume leaves tuning unchanged
PASS left binding at authored volume pivot
PASS right binding at authored station pivot
PASS station B changes audio independently
PASS tuner rotates about its authored pivot
PASS dial support stays fixed
PASS gap misses both controls
PASS station A restored independently
PASS level placement preserved during play
PASS swap preserves current control state
PASS swap preserves level placement
PASS volume reaches mute on station A
PASS maximum volume leaves tuning unchanged
PASS left binding at authored volume pivot
PASS right binding at authored station pivot
PASS station B changes audio independently
PASS tuner rotates about its authored pivot
PASS dial support stays fixed
PASS gap misses both controls
PASS station A restored independently
PASS level placement preserved during play
````

## 遗留事项

叠加图只验证 fit 视角的可见表面。Godot 在 macOS 记录了系统 CA 读取错误和 ObjectDB 快照目录创建错误。导入、重导入及 radio 运行时检查通过。临时导出、评分副本和检查图已清理。

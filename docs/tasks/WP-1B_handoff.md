# WP-1B 交付报告

2026-12-04，使用仓库自带的 Godot 4.7.2 和真实采集 41069021 完成独立包及宿主重导验收。玩家从第一帧按 P 可以落地行走。把桌面移开后，旧位置的短射线落空，新位置的短射线命中同一个碰撞体。

## 文件清单

| 文件 | 变更 |
| --- | --- |
| `examples/arkit_room/room_collision.gd` | 新增。按 GLB 节点元数据装配碰撞。 |
| `examples/arkit_room/review.gd` | 增加 Walk、准星识别、临时移动与恢复。 |
| `examples/arkit_room/review.tscn` | 增加玩家胶囊、准星和部件标签。 |
| `examples/arkit_room/README.md` | 新增。说明独立运行、宿主安装、编辑与重导。 |
| `playlatch/authoring/export_route_room.py` | 首次打包带上说明；发布带内容哈希的碰撞脚本，把它挂到生成布局的根节点。 |
| `playlatch/checks/check_arkit_room_package.gd` | 新增。直接在 Godot 里检查场景实例、射线、Walk 和原相机契约。 |
| `playlatch/tests/test_arkit_room_play.py` | 新增。编排仓库外复制、冷导入、宿主编辑和两次重导。 |
| `docs/tasks/WP-1B_handoff.md` | 新增。本报告及验收输出。 |

原 `check_route_room.py` 的五个 authored 资源仍为 `tabletop.tres`、`room.tscn`、`review.gd`、`review.tscn`、`project.godot`。本次无需修改该检查器或原始捕获脚本。仓库中的实现与报告均在 Owned Files 范围内，构建、导入缓存与验证用编辑均发生在临时目录。

## 运行行为

- 实例化 `room.tscn` 或直接实例化 `generated/layout.tscn` 即可生成碰撞。每个实体网格持有自己的 `StaticBody3D` 和双面三角网格形状，刚体带 `part_id` 和 `playlatch_collider` 分组。脚本读取网格及其直接父节点的 `extras`，重复执行也只生成一个刚体。标为 `visual_only` 的网格记录 `playlatch_visual_only`，跳过物理形状创建。
- P 从当前视角进入 Walk。角色胶囊半径 0.16 m、高 1.45 m，靠近地面时落地，随后由重力和 `move_and_slide()` 驱动。WASD 水平移动，按住右键转向。准星取最近可见部件，实体通过物理射线识别，视觉补丁通过三角面命中并与实体命中距离比较。E 将选中的可移部件沿水平视向推开 1.5 m，再按 E 或离开 Walk 恢复其原始局部变换。
- 独立包包含预览工程。安装到现有游戏时，在副本中移除独立启动用的 `project.godot` 和编辑器缓存，再将整个目录放到宿主中。设计师在包装场景和外置材质保存编辑。重导到已安装目录时，导出器先发布带哈希的资源，最后原子切换布局。原有预览文件属于作者资源，旧包要使用新 Walk 界面，可从一次全新导出获取该界面。

## 验收范围

1. 使用 `outputs/playlatch/route-trial/41069021/first` 与 `raw` 导出含修补片的房间，将其复制到仓库外独立工程并执行 `--headless --import`。又将干净副本安装在独立宿主的 `res://levels/dining`。
2. 同时测试直接实例化的布局和预览中实例化的房间。检查 RoomShell、DiningTabletop 各有一个双面碰撞体，ObservedScreen 只有视觉标记，没有碰撞对象。移动桌面 8 m，验证原位射线落空、新位命中、刚体同步移动，恢复后原位重新命中。
3. 在宿主包装场景把桌面沿 X 移动 0.4 m，材质粗糙度设为 0.35。依次发布基线 GLB 和修补 GLB，两次逐字节核对五份作者文件，并从新 Godot 进程验证场景实际加载了对应几何、位置、材质和碰撞。
4. 用实际物理帧检查开场落地、站在桌面、E 移开桌面、按 W 走进腾出的空间并下落、E 恢复，以及视觉补丁的 HUD 标识和编辑过滤。回归检查覆盖 141 帧重放、独立包的相机投影误差阈值 0.15 源像素、Space 和方向键、F 模式物理 A/D 在 0.25 秒内横移 0.35 m，以及返回原视角。

## 边界

扫描覆盖范围以外可能有地面缺口，按 P 可返回记录视角。临时移动的部件仅在当前预览中生效。壳体和视觉补丁保持固定。

本次验收使用 headless 物理与相机投影检查。额外尝试以图形模式运行原 `capture_route_room.gd` 的 candidate 捕获时，进程以状态 134 退出且没有输出，未复验像素截图与电影编码。Godot 在此 macOS 环境报告系统证书读取诊断，完整输出保留在下方。

Smoke 基线导入另报告 ObjectDB 编辑器快照目录创建失败。该命令退出码为 0，完成了全部单测，收音机检查输出 48 条 PASS。独立房间的四次导入及对应的冷启动物理检查全部完成。

## 命令与完整输出

三个命令均以状态 0 退出。以下仅去除终端 ANSI 着色控制符。

### 全部 Python 单测

```sh
PYTHONDONTWRITEBYTECODE=1 "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest discover -s playlatch/tests
```

```text
.................................................
----------------------------------------------------------------------
Ran 49 tests in 25.665s

OK
```

### Smoke 基线

```sh
bash playlatch/checks/smoke_baseline.sh
```

```text
.................................................
----------------------------------------------------------------------
Ran 49 tests in 24.352s

OK
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ERROR: Could not create ObjectDB Snapshots directory: user://private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-smoke.MwxW3J/godot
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
```

### 独立包与宿主碰撞验收

```sh
PYTHONDONTWRITEBYTECODE=1 GODOT="$PWD/outputs/tools/Godot.app/Contents/MacOS/Godot" ARKIT_CHECK_VERBOSE=1 "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest -v playlatch.tests.test_arkit_room_play
```

```text
test_relocated_room_edits_and_reimport (playlatch.tests.test_arkit_room_play.ArkitRoomPlayTests.test_relocated_room_edits_and_reimport) ... $ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/standalone --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --import
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
[   0% ] first_scan_filesystem | Started Project initialization (5 steps)
[   0% ] first_scan_filesystem | Scanning file structure...
[  16% ] first_scan_filesystem | Loading global class names...
[  33% ] first_scan_filesystem | Verifying GDExtensions...
[  50% ] first_scan_filesystem | Creating autoload scripts...
[  66% ] first_scan_filesystem | Initializing plugins...
[  83% ] first_scan_filesystem | Starting file scan...
[ DONE ] first_scan_filesystem

[   0% ] update_scripts_classes | Started Registering global classes... (2 steps)
[   0% ] update_scripts_classes | 
[  33% ] update_scripts_classes | 
[ DONE ] update_scripts_classes

[   0% ] reimport | Started (Re)Importing Assets (1 steps)
[   0% ] reimport | Preparing files to reimport...
[   0% ] reimport | Executing pre-reimport operations...
[   0% ] reimport | room-819efa863aea1926a3ec.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  50% ] reimport | Finalizing Asset Import...
[ DONE ] reimport

[   0% ] reimport | Started (Re)Importing Assets (1 steps)
[   0% ] reimport | Executing post-reimport operations...
[ DONE ] reimport

[   0% ] loading_editor_layout | Started Loading editor (5 steps)
[   0% ] loading_editor_layout | Loading editor layout...
[  16% ] loading_editor_layout | Loading docks...
[ DONE ] loading_editor_layout

$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/standalone --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --script /Users/henry/Documents/ReSTIR-GS/playlatch/checks/check_arkit_room_package.gd -- res:// repaired original
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ARKIT_ROOM {"authored":"original","failures":[],"folder":"res://","replayed_frames":141,"revision":"repaired","shell_faces":23949}
$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/game --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --import
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
[   0% ] first_scan_filesystem | Started Project initialization (5 steps)
[   0% ] first_scan_filesystem | Scanning file structure...
[  16% ] first_scan_filesystem | Loading global class names...
[  33% ] first_scan_filesystem | Verifying GDExtensions...
[  50% ] first_scan_filesystem | Creating autoload scripts...
[  66% ] first_scan_filesystem | Initializing plugins...
[  83% ] first_scan_filesystem | Starting file scan...
[ DONE ] first_scan_filesystem

[   0% ] update_scripts_classes | Started Registering global classes... (2 steps)
[   0% ] update_scripts_classes | 
[  33% ] update_scripts_classes | 
[ DONE ] update_scripts_classes

[   0% ] reimport | Started (Re)Importing Assets (1 steps)
[   0% ] reimport | Preparing files to reimport...
[   0% ] reimport | Executing pre-reimport operations...
[   0% ] reimport | room-819efa863aea1926a3ec.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  50% ] reimport | Finalizing Asset Import...
[ DONE ] reimport

[   0% ] reimport | Started (Re)Importing Assets (1 steps)
[   0% ] reimport | Executing post-reimport operations...
[ DONE ] reimport

[   0% ] loading_editor_layout | Started Loading editor (5 steps)
[   0% ] loading_editor_layout | Loading editor layout...
[  16% ] loading_editor_layout | Loading docks...
[ DONE ] loading_editor_layout

$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/game --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --script /Users/henry/Documents/ReSTIR-GS/playlatch/checks/check_arkit_room_package.gd -- res://levels/dining repaired edited
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ARKIT_ROOM {"authored":"edited","failures":[],"folder":"res://levels/dining","replayed_frames":141,"revision":"repaired","shell_faces":23949}
$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/game --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --import
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
[   0% ] first_scan_filesystem | Started Project initialization (5 steps)
[   0% ] first_scan_filesystem | Scanning file structure...
[  16% ] first_scan_filesystem | Loading global class names...
[  33% ] first_scan_filesystem | Verifying GDExtensions...
[  50% ] first_scan_filesystem | Creating autoload scripts...
[  66% ] first_scan_filesystem | Initializing plugins...
[  83% ] first_scan_filesystem | Starting file scan...
[ DONE ] first_scan_filesystem

[   0% ] reimport | Started (Re)Importing Assets (1 steps)
[   0% ] reimport | Preparing files to reimport...
[   0% ] reimport | Executing pre-reimport operations...
[   0% ] reimport | room-61e81e858eed3949b36c.glb
[   0% ] import | Started Import Scene (104 steps)
[   0% ] import | Importing Scene...
[   1% ] import | Running Custom Script...
[  99% ] import | Saving...
[ DONE ] import

[  50% ] reimport | Finalizing Asset Import...
[ DONE ] reimport

[   0% ] reimport | Started (Re)Importing Assets (1 steps)
[   0% ] reimport | Executing post-reimport operations...
[ DONE ] reimport

[   0% ] loading_editor_layout | Started Loading editor (5 steps)
[   0% ] loading_editor_layout | Loading editor layout...
[  16% ] loading_editor_layout | Loading docks...
[ DONE ] loading_editor_layout

$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/game --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --script /Users/henry/Documents/ReSTIR-GS/playlatch/checks/check_arkit_room_package.gd -- res://levels/dining baseline edited
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ARKIT_ROOM {"authored":"edited","failures":[],"folder":"res://levels/dining","replayed_frames":141,"revision":"baseline","shell_faces":23949}
Re-export room-61e81e858eed3949b36c.glb · {'RoomShell': 23949, 'DiningTabletop': 51} · five authored files byte-identical
$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/game --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --import
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
[   0% ] first_scan_filesystem | Started Project initialization (5 steps)
[   0% ] first_scan_filesystem | Scanning file structure...
[  16% ] first_scan_filesystem | Loading global class names...
[  33% ] first_scan_filesystem | Verifying GDExtensions...
[  50% ] first_scan_filesystem | Creating autoload scripts...
[  66% ] first_scan_filesystem | Initializing plugins...
[  83% ] first_scan_filesystem | Starting file scan...
[ DONE ] first_scan_filesystem

[   0% ] loading_editor_layout | Started Loading editor (5 steps)
[   0% ] loading_editor_layout | Loading editor layout...
[  16% ] loading_editor_layout | Loading docks...
[ DONE ] loading_editor_layout

$ /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot --headless --fixed-fps 60 --path /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/game --log-file /private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/arkit-room-play-gewk0jzg/godot.log --script /Users/henry/Documents/ReSTIR-GS/playlatch/checks/check_arkit_room_package.gd -- res://levels/dining repaired edited
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ARKIT_ROOM {"authored":"edited","failures":[],"folder":"res://levels/dining","replayed_frames":141,"revision":"repaired","shell_faces":23949}
Re-export room-819efa863aea1926a3ec.glb · {'RoomShell': 23949, 'DiningTabletop': 51, 'ObservedScreen': 54} · five authored files byte-identical
ok

----------------------------------------------------------------------
Ran 1 test in 25.460s

OK
```

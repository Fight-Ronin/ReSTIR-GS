# WP-0C 交付报告

`python -m playlatch` 已接入五个子命令。三条指定验证命令均以 0 退出。冒烟测试通过 41 项 Python 测试和 48 项 Godot 收音机交互断言。Godot 4.7.2 的日志中没有用户设置文件写入错误。另一次实跑在清理临时目录前确认 `editor_settings-4.7.tres` 已生成于 `$work_dir/home/Library/Application Support/Godot/`。

## 文件变更

| 文件 | 变更 |
| --- | --- |
| `playlatch/__init__.py` | 新增。标识 Python 包。 |
| `playlatch/__main__.py` | 新增。将模块入口接到 CLI 并传回退出码。 |
| `playlatch/cli.py` | 新增。解析参数，按子命令导入并调用已有实现。 |
| `playlatch/checks/smoke_baseline.sh` | 修改。在临时工程旁预建 Godot 设置目录，仅给两次 Godot 调用传入临时 HOME。 |
| `playlatch/tests/test_cli.py` | 新增。覆盖无第三方包时的帮助、五条命令的参数分派、新旧导出签名、冒烟环境变量优先级和退出码。 |
| `docs/tasks/WP-0C_handoff.md` | 新增。本交付记录。 |

## CLI 行为与 WP-1A 兼容

| 子命令 | 调用及默认行为 |
| --- | --- |
| `smoke [--python PATH] [--godot PATH]` | 用 Bash 运行已有基线脚本并传回其退出码。显式选项覆盖对应的 `PYTHON`、`GODOT` 环境变量，其他值继承自调用者。脚本在切换 HOME 前选定可执行文件并运行 Python 测试。 |
| `freeze <raw_dir> <frozen_dir>` | 按此顺序将两个路径交给 `route_trial.freeze`。 |
| `score <raw_dir> <frozen_dir> [--ffmpeg PATH]` | 调用 `route_trial.score`。省略 FFmpeg 时传入 `None`，只在显式指定时编码风格对比视频。 |
| `export-room <frozen_dir> <raw_dir> <project_dir> [--repair] [--selection PATH]` | 调用 `export_route_room.export`，默认关闭修补。以 `json.dumps(result, indent=2)` 输出导出结果。 |
| `check-room <frozen_dir> <raw_dir> <output_dir> [--godot PATH] [--ffmpeg PATH]` | 调用 `check_route_room.verify` 验证编辑、重开和重导。两个程序名分别默认为 `godot`、`ffmpeg`。 |

省略 `--selection` 时，CLI 省略对应关键字，保留导出器自己的默认选区。显式指定时，CLI 用 `inspect.signature(export)` 检查 `selection` 参数。支持该参数的 WP-1A 实现会收到 `selection=Path(...)`。旧签名会在调用导出器前抛出说明原因的 `ValueError`。两种签名均通过模拟测试。

帮助路径只加载 Python 标准库。测试使用禁用 site 初始化的独立解释器运行顶层和全部子命令的 `--help`。本机另起进程测量顶层帮助 5 次，耗时中位数为 21.1 ms。

## 验证输出

以下为仓库根目录执行时的完整标准输出与标准错误。两条帮助命令继承 `PYTHONDONTWRITEBYTECODE=1`。记录仅移除 Godot 终端颜色控制码。

```console
$ "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch --help
usage: python -m playlatch [-h]
                           {smoke,freeze,score,export-room,check-room} ...

Freeze and score a capture route, export a room, or verify a Godot project.

positional arguments:
  {smoke,freeze,score,export-room,check-room}
    smoke               Run the Python tests and Godot radio check
    freeze              Freeze a route and its predictions
    score               Score frozen predictions against the capture
    export-room         Export a frozen room as a Godot project
    check-room          Verify a room through edit, reopen and re-export

options:
  -h, --help            show this help message and exit
```

```console
$ "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch export-room --help
usage: python -m playlatch export-room [-h] [--repair] [--selection PATH]
                                       frozen_dir raw_dir project_dir

positional arguments:
  frozen_dir
  raw_dir
  project_dir

options:
  -h, --help        show this help message and exit
  --repair          Include the observed screen patch
  --selection PATH  Use this selection file
```

```console
$ bash playlatch/checks/smoke_baseline.sh
.........................................
----------------------------------------------------------------------
Ran 41 tests in 0.230s

OK
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ERROR: Could not create ObjectDB Snapshots directory: user://private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-smoke.WsQkGg/godot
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

## 遗留事项

本机受限环境中，两次 Godot 启动均报告系统 CA 证书读取错误，编辑器导入还报告 ObjectDB 快照目录创建失败。资源导入和交互断言均执行完毕。此次验证覆盖命令分派和收音机基线。真实采集数据上的路线评分、选区导出及整房渲染未在本任务中实跑。

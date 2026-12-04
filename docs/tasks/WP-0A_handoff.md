# WP-0A 交付报告

2026-12-04 在项目根目录运行 `bash playlatch/checks/smoke_baseline.sh`，退出码为 0。当前工作树共发现 35 个 Python 单测，全部通过。Godot 完成了资源导入，随后收音机交互脚本输出 48 条 `PASS`。

## 修改文件

| 文件 | 内容 |
| --- | --- |
| `playlatch/tests/README.md` | 记录创建隔离环境、安装并验证六个依赖、运行全量单测和选择冒烟测试可执行文件的命令。 |
| `playlatch/checks/smoke_baseline.sh` | 依次运行全量单测、Godot 无缓存导入和收音机交互检查。Godot 在临时项目副本中运行，退出时清理副本。 |
| `docs/tasks/WP-0A_handoff.md` | 本次环境、结果与完整输出。 |

## 验证环境

主机为 macOS 27.2.1 arm64。新虚拟环境位于 `${TMPDIR%/}/playlatch-repair-venv`，基于 Blender 5.3 提供的 CPython 3.13.13 创建，独立安装依赖，`include-system-site-packages = false`。本次从 pip 本地缓存取得兼容的 wheel，以 `pip install --no-index --find-links` 安装现有 `playlatch/requirements-repair.txt`。该文件通过 `-r requirements.txt` 引入基础包，两份清单已覆盖全部依赖。

| 包 | 实测安装版本 |
| --- | --- |
| numpy | 2.5.5 |
| opencv-python-headless | 5.1.0.95 |
| trimesh | 5.2.2 |
| Pillow | 13.0.0 |
| pycolmap | 4.2.1 |
| scipy | 1.18.1 |

六个模块 `scipy, cv2, trimesh, PIL, numpy, pycolmap` 在新环境中均可导入。`pip check` 输出 `No broken requirements found.`。Godot 使用仓库内的 `outputs/tools/Godot.app/Contents/MacOS/Godot`，版本为 `4.7.2.stable.official.ed1daf0bf`。

## 遗留环境问题

- 两次 Godot 启动均在读取 macOS 系统 CA 证书时输出错误。导入阶段还报告无法写入当前用户的 Godot 编辑器设置，该路径位于沙箱可写范围以外。两个进程均返回 0。
- 本机虚拟环境位于系统临时目录。若系统清理该目录，可按 [测试说明](../../playlatch/tests/README.md) 重建。原 `outputs/tools/playlatch-python` 仍缺少部分依赖，冒烟脚本默认选择新环境或已激活的虚拟环境。

## 完整验证输出

以下为验收命令的标准输出和标准错误，按合并捕获顺序逐行保留，仅移除终端 ANSI 颜色控制码。

```text
...................................
----------------------------------------------------------------------
Ran 35 tests in 0.119s

OK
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

ERROR: Cannot save file '/Users/henry/Library/Application Support/Godot/editor_settings-4.7.tres'.
   at: save (scene/resources/resource_format_text.cpp:1768)
ERROR: Error saving editor settings to /Users/henry/Library/Application Support/Godot/editor_settings-4.7.tres
   at: save (editor/settings/editor_settings.cpp:1525)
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

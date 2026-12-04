# WP-R1 交付报告

四项规定验证均以退出码 0 结束。原有 65 项测试与新增 4 项测试全部通过。Godot 完成房间迁移重开、重导测试及 48 项收音机运行时断言。Blender 5.3.0 和 Godot 4.7.2 在两间真实房间、三个选区上通过 15/15 个迁移案例。

## 模块与调用契约

| 模块 | 职责 |
| --- | --- |
| `playlatch/core/__init__.py` | 声明推理包，导入包本身无需打开数据或加载引擎。 |
| `core/capture.py` | 定义 `CaptureSource`、`ViewObservation`、`InMemoryCaptureSource` 和 `backproject`。相机采用针孔模型，`size` 为宽和高，`depth_m` 为相机光轴方向的米制深度。非正值表示缺测。 |
| `core/visibility.py` | 裁剪近面，光栅化三角形，返回每像素的深度与可见面索引。 |
| `core/glb.py` | 读写内嵌二进制 glTF、访问器及顶点颜色，计算文件 SHA-256。 |
| `core/reconstruct.py` | 融合 TSDF、抽取网格、采样颜色、核验 RGB 重投影，按源深度与视角间距诊断射线。冻结阶段只使用 fit 观测和 review 相机标定，评分阶段再读取 review 深度。 |
| `core/room_export.py` | 按声明顺序从可见面中拆出 `parts[]`，在 `patches[]` 的实测足迹内拟合平面。网格、法线、包围盒及 Godot 相机均使用源提供的坐标变换。调用方提供 Godot 模板目录。 |
| `core/room_package.py` | 首次发布整个房间目录，重导时先安装带内容哈希的资源，再原子切换生成的布局。 |
| `core/room_transfer.py` | `match_room(v2_glb, selection, source, edits=None, *, v1_glb=None, capture_to_gltf=None)` 在源坐标系中比较遮挡、深度、选区覆盖和 v1 几何范围，生成绑定到 v2 哈希的清单。 |
| `playlatch/adapters/__init__.py` | 声明采集适配包。 |
| `adapters/arkitscenes.py` | 包装调用方管理的 `CaptureReader`，转换深度单位和坐标系，抽样轨迹、验证冻结锁、翻译旧选区。导出使用置信度过滤，重导匹配沿用原匹配器的原始实测深度口径。 |

通用导出的默认房间标记为 `playlatch-room`。传入前缀时写入 `<room_prefix>-<capture>`。ARKit 包仍使用 `arkit-<capture>`，保留旧材质、相机元数据、公开函数及补丁入口。原有 GLB、房间发布与深度光栅化模块重导出 core 实现。新增 CLI 命令支持标准输出和 `--output` 文件两种清单出口。

首次在规定 venv 中做融合验证时缺少 `skimage`。通用 `fuse_depth` 现在默认用 NumPy marching tetrahedra 从八角均有观测支持的体素中提面。历史冻结路径显式选择 `method="cubes"`，继续使用原版本的 marching cubes 和网格简化，以保留冻结产物。提面方法由调用决定。四项规定验证使用原 venv，无需补装依赖。ARKit 适配层为旧冻结格式的 `merged` 预览法线通道调用既有面片分区，指定 `--ffmpeg` 时沿用旧视频编码入口。已有自定义读取器仍可经旧路线命令分派。

## 架构边界与合成房间

静态测试逐个解析 `playlatch/core/*.py`。8 个模块中，任务卡列出的禁用 import 为 0 处，禁用数据集、资产名和捕获 ID 的文本命中为 0 处。另有测试覆盖无效深度、跨视角射线支持、低纹理重投影报告，以及带旋转和平移的 capture ↔ glTF 变换往返。

合成采集在内存中生成三个横向分离的标定视角，使用 Y-up 坐标及单位导出矩阵。墙在世界 Z = −3 m，红色竖直箱面在 Z = −2 m。测试从米制深度融合网格、采样红色外观，按 fit 图像多边形分出 `RedCrate` 和剩余的 `RoomShell`，在临时目录发布 v1 GLB 和 Godot 包。五种 v2 均直接从这份 v1 改写。断言覆盖实际节点索引、GLB 哈希、编辑载荷和位移确认标志。

| v2 改动 | 预期及实测决定 | 编辑接收者 |
| --- | --- | --- |
| S，保留几何与 ID | `matched_unique` | 原箱体节点 |
| L，用箱面测得的外轮廓重新三角化，减少面数 | `matched_unique` | 减面箱体 |
| R，改名并移除 ID | `matched_unique` | 改名节点，精确 ID 命中数为零 |
| D，将箱面按位置分到两个节点 | `matched_split` | 两个片段，整体位移要求确认 |
| M，合入房壳并保留箱体 ID | `rejected_overscope` | 接收者为空，编辑被阻止 |

## 真实 CLI 复跑

另用只读的 `41069021/raw` 输入，在临时目录执行 `freeze → score → export-room --repair → transfer-room --output`。该冻结命令使用项目已记录的 `scikit-image==0.26.0` 和 `fast-simplification==0.2.0`，通过 `PYTHONPATH=/private/tmp/playlatch-region-deps` 加载本机已有安装。没有改动 venv 或基线资产。

395 个 fit 观测生成了 24,000 个三角形和 141 帧路线预测。两个重建文件的 SHA-256 与原冻结输入逐字节一致。

| 产物 | SHA-256 |
| --- | --- |
| `mesh.npz` | `3ace2fbd337dd573abb2379bd248a17a7422fd339f0bfdebab64186105eae2f9` |
| `prediction.npz` | `643f4a171d941503112ad1b816f327f447487684e49821fb0e1e1ea22456573c` |

两组排名与原评分一致，hit-only Spearman 为 0.960812，跨视角支持 Spearman 为 0.984127。评分保留原有的 `acceptance_goal_met=false`。部分重投影误差末位存在浮点差异，因此 `freeze.json` 自身的哈希有变化。修补包导出 23,949 个房壳面、51 个桌面三角形和 54 个屏幕代理面。同一 GLB 经新 CLI 回读，桌面的 source-backed 结果为 `matched_unique`，接收者为节点 2。

## WP-2B 接口建议

1. Godot 读取 `schema_version` 并核对待导入 GLB 的 `v2_sha256`。以该文件内的 `nodes[].index` 建立到 Godot 实例的映射，使重名和网格复用都可以定位。
2. 用 `parts[].source_backed` 驱动动作。`matched_unique` 可对唯一接收者重放编辑。`matched_split` 可分别预览材质，`translation_requires_confirmation` 为真时暂存整体位移。`blocked` 为真时进入人工队列，向用户展示 `fit_stamp`、原图选区、各候选的覆盖、外溢和参考包围盒。
3. 将接受或拒绝的决定、源 `part_id`、编辑内容、目标索引集合和 v2 哈希一起交给修复存储。相同版本重开时幂等重放，版本变化时重新匹配。用拆件待确认、确认后重开、误合件阻止三条路径验收。

## 规定验证的完整输出

以下均在仓库根目录执行，设置 `PYTHONDONTWRITEBYTECODE=1` 以避免测试在源码树生成字节码。每个命令的退出码均为 0。保留全部 stdout 和 stderr 行，移除了 Godot 的 ANSI 颜色控制符。Godot 启动时报告 macOS 系统证书读取和编辑器 ObjectDB 快照目录错误，导入及运行时断言均完成。

### 独立 core 测试

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic
```

```text
....
----------------------------------------------------------------------
Ran 4 tests in 0.175s

OK
```

### 全量 smoke 与 Godot

```sh
bash playlatch/checks/smoke_baseline.sh
```

```text
.....................................................................
----------------------------------------------------------------------
Ran 69 tests in 24.921s

OK
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ERROR: Could not create ObjectDB Snapshots directory: user://private/var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-smoke.TdzG6Q/godot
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

### 两间真实房间的迁移重放

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.327 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.307 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.297 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.302 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.309 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.351 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.345 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.349 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.346 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.344 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.363 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.341 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.339 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.341 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.340 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

### 新子命令帮助

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch transfer-room --help
```

```text
usage: python -m playlatch transfer-room [-h] [--v1-glb V1_GLB]
                                         [--edits EDITS] [--output OUTPUT]
                                         v2_glb selection raw_dir

positional arguments:
  v2_glb
  selection
  raw_dir

options:
  -h, --help       show this help message and exit
  --v1-glb V1_GLB
  --edits EDITS    JSON object keyed by source part name
  --output OUTPUT  default: stdout
```

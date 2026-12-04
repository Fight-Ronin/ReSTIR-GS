# WP-42445991 交接报告

餐厅 `42445991` 已通过 Stage 1 房间包验收。用 Godot 4.7.2 打开 [project.godot](../../outputs/playlatch/route-trial/42445991/room/project.godot)，等待导入后按 F5。R 回放路线，P 从当前帧进入 Walk，瞄准桌面或藤篮后按 E 移开，再按 E 复位。

三个场景均为房间壳、桌面和藤篮生成了带正确 `part_id` 的双面三角网格碰撞体。69 帧回放的最大投影误差为 **0.0000551 px**，低于 0.15 px。两个拆件各移动 **1.500 m**，短射线实测碰撞位置随之移动并复位。本场景原有的 `route_trial` 两项评分门槛均未通过。

## 交付与选区

| 交付 | 用途 |
| --- | --- |
| [声明式选区](../../playlatch/reference/arkit_42445991_selection.json) | 两个 fit 帧的多边形、桌面排除区和法线条件 |
| [选区与最终 GLB 重投影图](../../outputs/playlatch/route-trial/42445991/selection_overlay.jpg) | 左侧原图上的选区，右侧整房深度遮挡后可见的拆件三角面 |
| [房间包](../../outputs/playlatch/route-trial/42445991/room/) | 独立工程。可复用入口为 `room.tscn`，试玩入口为 `review.tscn` |
| [Godot 验收指标](../../outputs/playlatch/route-trial/42445991/godot_check.json) | 三个场景的碰撞标识、全路线投影、逐件移动、行走与恢复 |

| 部件 / 碰撞标识 | 导出面数 | fit 时间戳 | 选取依据 |
| --- | ---: | ---: | --- |
| RoomShell | 23,714 | — | 扣除两个拆件后的原网格 |
| DiningTable | 155 | 75331.727 | 桌面可见水平区域，Z 轴法线绝对点积大于 0.8。排除桌上物和左侧椅面 |
| WickerBasket | 130 | 75307.337 | 椅上藤篮可见的内面、前壁与侧边。`normal_filter: null` |
| **合计** | **23,999** | | 与冻结网格面数一致 |

核对了冻结输入与原采集，190 个 fit 帧，69 个 review 帧，冻结网格 13,412 个顶点。导出器校验了 lock 中全部原始输入及网格、预测文件的摘要。`score.json` 记录的 freeze 摘要与现有文件一致。指定 Python 环境中 `fast_simplification` 不可用，统一 CLI 仍直接完成导出。

叠加图从最终 GLB 的 POSITION 数据读取三角面，对完整房间做深度测试，绿色覆盖保留超出多边形的真实边缘。桌面 10,061 个可见拆件像素中有 9,422 个在有效选区内（93.65%），藤篮为 4,014 / 4,052（99.06%）。目检显示桌面沿长边展开，藤篮覆盖前壁和内面，两者都没有大片延伸到地面或墙面。桌上纸张与桌面近乎共面，现有三角面会跨过部分排除边界。篮沿、前壁右下和背面也没有被完整提取。这两个部件适合验证可见表面的拆分和交互。

本次选用 `"patches": []`。餐厅在有效传感器射线上的 hit-only 接受率为 95.15%。对照 fit 照片及网格未命中的像素，局部缺口多在椅子细杆、桌边和篮沿。检查的视角中没有确认一块边界清楚且有两视角一致深度支持的平面缺口。

## 路线评分对照

下表读取两间房的冻结评分。分段 `hit_only_risk` 统计网格未命中的比例，`risk` 统计未达到多视角支持条件的比例。Spearman ρ 衡量预测风险与实测分段风险的排序相关性。“最差段”列使用 score 中从 0 开始的秒段编号。[餐厅评分](../../outputs/playlatch/route-trial/42445991/first/score.json) · [客厅评分](../../outputs/playlatch/route-trial/41069021/first/score.json)

| 房间 | hit-only / supported 接受率 | 已接受射线错误率（同序） | hit_only_risk ρ / 最差段 | risk ρ / 最差段 | 实测最差段 | 接受 / 排序目标 |
| --- | --- | --- | --- | --- | ---: | --- |
| 42445991 餐厅 | 95.15% / 71.50% | 4.67% / 3.70% | 0.9736 / 5 | 0.0418 / 9 | 5 | 否 / 否 |
| 41069021 客厅 | 71.86% / 65.18% | 10.54% / 9.12% | 0.9608 / 15 | 0.9841 / 15 | 16 | 否 / 是 |

餐厅第 5 段实测风险 21.04%，hit-only 正确定位了这一段。第 9 段的 supported 风险为 60.90%，实测风险仅 9.87%。多视角门槛在这间房剔除了 24.10% 的正确射线，降低了对最差段的定位能力。客厅两种指标都把第 15 段排第一，落在实测最差四分位。两间房在加门槛后，已接受射线的错误率降幅都小于验收要求的 5 个百分点。

## Godot 实测

- 分别实例化 `generated/layout.tscn`、`room.tscn` 和 `review.tscn`。每个实例的三个网格各有一个直接挂在自身下的 `StaticBody3D`，属于 `playlatch_collider` 组。其 `part_id` 与上表逐项一致。碰撞面的数量等于各自渲染面的数量。
- 通过 R 启动实际回放，用冻结时间戳逐帧驱动播放器至第 68 帧并检查停播。每帧在三个不同深度从冻结相机反投影生成世界坐标探针，将 Godot 相机投影换算回 256 × 192 源像素（含半像素中心约定）。207 个探针的 RMS 为 0.0000180 px，最大误差出现在第 33 帧。这测量的是导出相机对冻结标定的还原误差。
- 分别从第 0 帧和第 68 帧按 P 落地，在原房间内从落点对准可见拆件三角面。HUD 识别目标后，按 E 移动。在旧位置和新位置各打一条穿过对应三角面的短射线。两件的旧位置均落空，新位置均命中正确的 `part_id`。再次按 E 后原位置重新命中，新位置不再命中该部件。最后按 P 回到对应路线相机。

| 目标 | 落地脚底 Y | 网格 / 碰撞体位移 | 碰撞跟随误差 | 移开后的 12 个物理帧 | 恢复 |
| --- | ---: | ---: | ---: | --- | --- |
| DiningTable | −1.519 m | 1.500 / 1.500 m | 0.000 m | S 后退 0.279 m，保持接地 | 网格、碰撞与相机均复位 |
| WickerBasket | −1.512 m | 1.500 / 1.500 m | 0.000 m | A 横移 0.259 m，保持接地 | 网格、碰撞与相机均复位 |

## 迁移中暴露的问题

1. 初选桌面时，左侧椅面有两个三角面同时通过了像素和水平法线筛选。增加一处小排除区后，桌面垂直包围范围从 0.404 m 降至 0.046 m。这个变化比单看选区像素比例更容易发现误切。
2. 初次 Walk 检查在开场视角朝桌面按 W，12 个物理帧的水平位移为 0.000 m。同一落点按 S 能后退。藤篮视角按 W 可前进 0.280 m，但脚底下降 0.212 m，结束时离地。按 A 可横移并保持接地。移动拆件会留下原先未观测的表面，路线附近各方向的可走性有差异。
3. 导出包内的模板 README 仍使用旧房间 `41069021`、`DiningTabletop`、`tabletop.tres` 和屏幕补片做示例。复现本次导出应使用下方命令及本报告中的部件名。建议后续让导出说明读取当前 selection。
4. 本机隔离 HOME 默认读取 macOS CA 时，Godot 会输出 `get_system_ca_certificates` 错误。给隔离的编辑器设置指定系统 CA 文件后，最终房间从空导入缓存完成导入，退出码 0，日志无异常。运行时也单独用临时 CA 配置做了一次无异常验收。移除配置后，原包再次运行时出现同一条 CA 错误，全部验收指标逐字节一致。交付房间没有机器专属 CA 路径。

## 命令与完整验收输出

命令均从仓库根目录运行。下文保留最终导出、结构检查、干净导入和两次运行时验收的合并 stdout/stderr，仅移除终端 ANSI 颜色码。临时脚本、参考探针、隔离 HOME、导入缓存和 CA 配置已清理。

```sh
out=outputs/playlatch/route-trial/42445991
godot=outputs/tools/Godot.app/Contents/MacOS/Godot
work="$PWD/$out/.wp-check"
```


### 统一 CLI 导出

```sh
PYTHONDONTWRITEBYTECODE=1 "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch export-room "$out/first" outputs/playlatch/arkitscenes-42445991 "$out/room" --selection playlatch/reference/arkit_42445991_selection.json
```

退出码 0。

```text
{
  "glb": "room-4da623b8d2748c798d49.glb",
  "mesh_sha256": "02622db194b5b5065fefec5ac4cc304512ea7e7729379ce0cd77f83e6ab8b487",
  "frames": 69,
  "faces": {
    "RoomShell": 23714,
    "DiningTable": 155,
    "WickerBasket": 130
  },
  "export_s": 3.472
}
```

### 交付目录

```sh
find "$out/room" -type f | sort
```

退出码 0。

```text
outputs/playlatch/route-trial/42445991/room/README.md
outputs/playlatch/route-trial/42445991/room/generated/collision-5042b0546c02b08d91b1.gd
outputs/playlatch/route-trial/42445991/room/generated/collision-5042b0546c02b08d91b1.gd.uid
outputs/playlatch/route-trial/42445991/room/generated/layout.tscn
outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb
outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb.import
outputs/playlatch/route-trial/42445991/room/generated/route-749d980fd9d1e75389b8.tres
outputs/playlatch/route-trial/42445991/room/project.godot
outputs/playlatch/route-trial/42445991/room/review.gd
outputs/playlatch/route-trial/42445991/room/review.gd.uid
outputs/playlatch/route-trial/42445991/room/review.tscn
outputs/playlatch/route-trial/42445991/room/room.tscn
```

### 无头导入

在临时 HOME 的 Godot editor_settings-4.7.tres 中设置 network/tls/editor_tls_certificates 为 /etc/ssl/cert.pem。此时最终工程目录首次导入，包含 GLB 的实际导入与保存。

```sh
env HOME="$work/home" NO_COLOR=1 "$godot" --headless --path "$out/room" --log-file "$work/engine.log" --import
```

退出码 0。

```text
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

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
[   0% ] reimport | room-4da623b8d2748c798d49.glb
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
```

### 无头场景、路线与 Walk 验收

此轮临时在工程根目录放置 override.cfg，内容如下。该文件仅给运行时指定本机系统证书。

```ini
[network]
tls/certificate_bundle_override="/etc/ssl/cert.pem"
```

```sh
env HOME="$work/home" NO_COLOR=1 "$godot" --headless --fixed-fps 60 --path "$out/room" --log-file "$work/engine.log" --script "$work/accept.gd" -- "$work/probes.json" "$PWD/$out/godot_check.json"
```

退出码 0。

```text
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ROOM_ACCEPT {"failures":[],"replay":{"frames":69,"max_px":0.0000550163458683528,"probes":207,"rms_px":0.0000180060957471379,"threshold_px":0.15,"worst_frame_zero_based":33},"scenes":{"generated/layout.tscn":{"DiningTable":{"part_id":"DiningTable","static_bodies":1,"trimesh_faces":155,"two_sided":true},"RoomShell":{"part_id":"RoomShell","static_bodies":1,"trimesh_faces":23714,"two_sided":true},"WickerBasket":{"part_id":"WickerBasket","static_bodies":1,"trimesh_faces":130,"two_sided":true}},"review.tscn":{"DiningTable":{"part_id":"DiningTable","static_bodies":1,"trimesh_faces":155,"two_sided":true},"RoomShell":{"part_id":"RoomShell","static_bodies":1,"trimesh_faces":23714,"two_sided":true},"WickerBasket":{"part_id":"WickerBasket","static_bodies":1,"trimesh_faces":130,"two_sided":true}},"room.tscn":{"DiningTable":{"part_id":"DiningTable","static_bodies":1,"trimesh_faces":155,"two_sided":true},"RoomShell":{"part_id":"RoomShell","static_bodies":1,"trimesh_faces":23714,"two_sided":true},"WickerBasket":{"part_id":"WickerBasket","static_bodies":1,"trimesh_faces":130,"two_sided":true}}},"walk":{"DiningTable":{"body_move_m":1.5,"body_restored":true,"body_tracking_error_m":0.0,"feet_y_m":-1.51856303215027,"grounded_after_walk":true,"hud_before":"DiningTable   ·   E move aside","landed":true,"mesh_move_m":1.5,"mesh_restored":true,"new_ray_after_move":"DiningTable","old_ray_after_move":"","original_ray":"DiningTable","restored_ray":"DiningTable","route_frame_zero_based":0,"route_restored":true,"walk_key":"S","walk_xz_m":0.279436647891998,"walk_y_m":0.00465118885040283},"WickerBasket":{"body_move_m":1.5,"body_restored":true,"body_tracking_error_m":0.0,"feet_y_m":-1.51240932941437,"grounded_after_walk":true,"hud_before":"WickerBasket   ·   E move aside","landed":true,"mesh_move_m":1.5,"mesh_restored":true,"new_ray_after_move":"WickerBasket","old_ray_after_move":"","original_ray":"WickerBasket","restored_ray":"WickerBasket","route_frame_zero_based":68,"route_restored":true,"walk_key":"A","walk_xz_m":0.259345918893814,"walk_y_m":0.0167199373245239}}}
```

### 清除运行时配置后复验

清除 override.cfg 后，使用相同脚本重新实例化全部三个场景。两轮 JSON 用 cmp 比对，退出码 0。

```sh
env HOME="$work/home" NO_COLOR=1 "$godot" --headless --fixed-fps 60 --path "$out/room" --log-file "$work/engine.log" --script "$work/accept.gd" -- "$work/probes.json" "$work/no_override_metrics.json"
```

退出码 0。

```text
Godot Engine v4.7.2.stable.official.ed1daf0bf - https://godotengine.org

ERROR: Condition "ret != noErr" is true. Returning: ""
   at: get_system_ca_certificates (platform/macos/os_macos.mm:1035)
ROOM_ACCEPT {"failures":[],"replay":{"frames":69,"max_px":0.0000550163458683528,"probes":207,"rms_px":0.0000180060957471379,"threshold_px":0.15,"worst_frame_zero_based":33},"scenes":{"generated/layout.tscn":{"DiningTable":{"part_id":"DiningTable","static_bodies":1,"trimesh_faces":155,"two_sided":true},"RoomShell":{"part_id":"RoomShell","static_bodies":1,"trimesh_faces":23714,"two_sided":true},"WickerBasket":{"part_id":"WickerBasket","static_bodies":1,"trimesh_faces":130,"two_sided":true}},"review.tscn":{"DiningTable":{"part_id":"DiningTable","static_bodies":1,"trimesh_faces":155,"two_sided":true},"RoomShell":{"part_id":"RoomShell","static_bodies":1,"trimesh_faces":23714,"two_sided":true},"WickerBasket":{"part_id":"WickerBasket","static_bodies":1,"trimesh_faces":130,"two_sided":true}},"room.tscn":{"DiningTable":{"part_id":"DiningTable","static_bodies":1,"trimesh_faces":155,"two_sided":true},"RoomShell":{"part_id":"RoomShell","static_bodies":1,"trimesh_faces":23714,"two_sided":true},"WickerBasket":{"part_id":"WickerBasket","static_bodies":1,"trimesh_faces":130,"two_sided":true}}},"walk":{"DiningTable":{"body_move_m":1.5,"body_restored":true,"body_tracking_error_m":0.0,"feet_y_m":-1.51856303215027,"grounded_after_walk":true,"hud_before":"DiningTable   ·   E move aside","landed":true,"mesh_move_m":1.5,"mesh_restored":true,"new_ray_after_move":"DiningTable","old_ray_after_move":"","original_ray":"DiningTable","restored_ray":"DiningTable","route_frame_zero_based":0,"route_restored":true,"walk_key":"S","walk_xz_m":0.279436647891998,"walk_y_m":0.00465118885040283},"WickerBasket":{"body_move_m":1.5,"body_restored":true,"body_tracking_error_m":0.0,"feet_y_m":-1.51240932941437,"grounded_after_walk":true,"hud_before":"WickerBasket   ·   E move aside","landed":true,"mesh_move_m":1.5,"mesh_restored":true,"new_ray_after_move":"WickerBasket","old_ray_after_move":"","original_ray":"WickerBasket","restored_ray":"WickerBasket","route_frame_zero_based":68,"route_restored":true,"walk_key":"A","walk_xz_m":0.259345918893814,"walk_y_m":0.0167199373245239}}}
```

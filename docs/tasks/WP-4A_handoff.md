# WP-4A 交接报告

基线为 `47c6963`。规范外部 GLB 可在采集坐标系中自动配准并通过 RGB-D 审查。Godot 面板的 **Upgrade & Publish** 已在房间 41069021 完成参数化升级和外部 GLB 升级、自动导入及冷重开。

## 实测结果

| 场景 | 验收结果 |
| --- | --- |
| 原点、归一化、水平转过 90° 的带双色顶点色的四腿桌 | 获选配方 `external:studio table@yaw0-footprint`。均匀缩放 1.8000，实际偏航 −90.00°，采集坐标平移约为 [1.600, 0.700, −0.375] m。桌脚落在 −0.750 m，两项自由空间违规率均为 0。输出保留两种面色，新增 2 个地板面，复核为 `matched_unique`。 |
| 原点规范化的横向大块突起 | 8 个外部姿态全部 `accepted=false`。总违规率为 0.6748–0.7490，扩展区违规率为 0.6748–0.7560。独立 CLI 评分选中 `rect_four_leg_table`。 |
| 外包围盒内填实的桌下空间 | 顶视图能唯一匹配；侧视深度将其中两个初步匹配姿态的总违规率测为 0.4905。所有外部姿态均被拒绝。 |
| 已对齐的带腿椅子 | 保留原位配方 `external:agent_chair`，完成件仍获 `matched_unique`。 |
| Polycam | 通过磁盘上的 `transforms.json`、RGB 图像、毫米深度和相机位姿调用真实 CLI 与适配器。获选规范 GLB 的配方记录在 `--report` 中。 |
| Godot 4.7.2，41069021 | 连续从安装的 v1 发布两次。两次均生成导入缓存，冷重开后 `Area3D` 可探测真实物理重叠，桌面继续引用 `res://tabletop.tres`。随后提交不合格外部 GLB，面板显示违规率，安装目录中全部生成文件的清单及内容哈希均保持一致。 |

## 实现与使用

- `playlatch/core/room_upgrade.py` 以重力方向约束姿态。对齐候选从源和目标的水平 OBB 出发，尝试四个偏航初值、足迹和高度缩放，对可见参考点执行最多十次最近邻迭代。迭代只调整偏航和水平位置。配方标签的角度是相对 OBB 的初值，最终的物理偏航记录在 `metadata.alignment.yaw_deg`。
- 外部候选必须唯一匹配目标节点，并通过多视角自由空间检查。报告逐姿态保留 `accepted`、原因、两项违规率及变换。深度证据来自已观测视角。物体需在 glTF 中保持 Y 轴向上，水平朝向及均匀比例可未知。
- `COLOR_0` 优先于材质基色。按顶点索引聚合线性 RGB 后转为每面 sRGB 字节。回归覆盖浮点、归一化 U8/U16、交错步长、VEC3/VEC4，以及相邻原语只提供材质基色的情况。
- `panel.gd` 优先使用布局中的 v1 引用，初次升级回退到活动 mesh。GLB 和评分 JSON 存在系统临时目录，发布复用 `run_revise` 及编辑器扫描。部位留空会处理所有物理部件；如指定了外部文件，会将其提交到每个物理部件。若所有外部姿态都被拒绝，即使 CLI 找到参数化备选，面板也会停止发布。
- 操作说明见 `playlatch/README.md`。新增回归在 `playlatch/tests/test_room_upgrade.py` 和 `playlatch/tests/test_editor_plugin.py`。工作包的项目文件写入限于 Owned Files。

## 验证记录

使用任务卡指定的修复虚拟环境，并设置 `PYTHONDONTWRITEBYTECODE=1`。以下为合并的标准输出和标准错误。

### 1. 场景边界、升级和编辑器测试

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_upgrade playlatch.tests.test_editor_plugin
```

退出码 0，18 项通过。输出末尾的 JSON 来自既有 CLI 路由测试。

```text
..................
----------------------------------------------------------------------
Ran 18 tests in 30.899s

OK
{
  "schema_version": 1,
  "upgraded_parts": [
    "DiningTabletop"
  ],
  "healed_floor_faces": 2,
  "parts": []
}
```

### 2. Blender / Godot 房间迁移回放

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

退出码 0。两个房间、三个目标部件的 15 项扰动全部通过。

<details>
<summary>完整回放输出</summary>

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.466 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.366 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.336 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.339 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.335 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.375 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.369 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.376 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.374 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.418 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.372 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.394 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.387 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.385 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.370 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

</details>

### 3. 差异格式

```sh
git diff --check
```

退出码 0，无输出。

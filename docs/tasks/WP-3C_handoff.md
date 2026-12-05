# WP-3C 交接报告

真实房间 `41069021` 中，Blender 导出的 `DiningTabletop_renamed` 已移除 `part_id`。再沿 X 轴平移 0.8 m、绕 Y 轴旋转 30° 后，修订发布为 `matched_relocated`。Godot 4.7.2 首次打开时可预览材质。按 C 后，原场景的 0.625 m 位移编辑生效，随桌面旋转和平移的触发器通过真实物理重叠触发已连接脚本，得分增加 17。冷重开复用确认，换 GLB 哈希后重新挂起。原有两房间基准通过 15/15，源视角匹配路径涂色或移动的房壳面数均为 0。

## 匹配与数据契约

- `playlatch/core/room_transfer.py` 先完成源视角分类，仅对有唯一 v1 参考且仍为 `unresolved` 的部件做刚体配准。候选取自尚未被原位匹配认领的物理节点。指定部分编辑时也检查选区中其他部件的认领情况。若多个参考最终提出同一接收节点，全部保留为待解决。
- 面积比限于 [0.45, 2.2]，PCA 包围盒最长边比限于 [0.65, 1.55]。包围盒使用全部三角形顶点，能拦住面积很小、位置很远的合并碎片。通过筛选后，每个表面按面积确定性采样 400 点，从四个右手 PCA 初值分别迭代至多 25 次。每次在两个方向剔除距离超过 `max(0.04 m, 0.06 × 参考包围盒对角线)` 的对应点，再进行 Kabsch 更新。
- 候选得分取较低的单向内点率，同分取较小的对称内点 RMS。命中要求得分 ≥ 0.78、RMS ≤ 0.035 m、领先次优 ≥ 0.15。无次优候选时以 0 为比较分。显著位移按面积加权质心移动 ≥ 0.05 m 或转角 ≥ 5° 判定。对质心接近的对称件，还核对全部顶点是否支持近原位解释，防止仅改变面序就报出半周旋转。
- `source_backed.relocation.translation_m` 是 glTF/Godot 坐标下刚体映射 `p2 = R × p1 + t` 的平移项。除任务卡规定的转角、双向覆盖率、RMS 和次优差距外，清单还提供 `rotation_quat_xyzw`，供运行时恢复挂件的方向和位置。作者保存的位移编辑仍由确认操作单独应用。
- `examples/arkit_room/room_sync.gd` 通过 `pending_confirmations()` 暴露候选。首次挂起时记录脚本处理模式、Area3D 监听标志和碰撞形状状态。确认时先原子写入记录，再应用位移并恢复原属性。持久化条目的四个字段为 `v2_sha256`、`part_name`、`decision`、`recipients`。拆件写入 `confirmed_split`，跨姿态件写入 `confirmed_relocated`。现有 HUD 在这两种情况下都显示 `C confirm split`，该文字位于任务卡禁止修改的 `review.gd`。

## 回归覆盖

| 用例 | 验证结果 |
| --- | --- |
| 改名、删 ID、平移 0.8 m 并旋转 35° | 唯一候选，双向内点率均为 1，平移误差小于 0.1 µm，RMS 小于 0.1 µm，需确认 |
| 两个相同的移动实例 | `unresolved`，接收列表为空 |
| 大面积房壳或远端小碎片并入后移动 | 均被拦截；真实 Blender 合件移出视野后源像素命中数为 0，修订拒绝发布 |
| 只编辑已删除的家具，房中保留原位同款 | 原位节点受保护，已删除件继续为 `unresolved` |
| 无有效深度、近零移动或原位对称网格重排面序 | 保留 `unresolved`；单独达到 0.05 m 或 5° 的边界用例进入确认 |
| Godot 首开、按 C、冷重开与换哈希 | 核对材质、网格位移、挂件父节点及世界位姿、真实信号、原本禁用的备用碰撞形状、持久化记录与重新挂起 |
| 删除桌面后发布审计场景 | 两个玩法挂件在 `BlockedAttachments` 中保持隔离，监测、碰撞形状和脚本状态均受检查 |

实现及测试仅写入任务卡列出的四个源码与测试文件，另新增本报告。测试生成的 GLB、Godot 项目和用户确认记录均置于临时目录。

## 验证记录

以下命令从仓库根目录执行，设置了 `PYTHONDONTWRITEBYTECODE=1`。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_transfer playlatch.tests.test_room_revise
```

```text
....................................
----------------------------------------------------------------------
Ran 36 tests in 35.567s

OK
```

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

<details>
<summary>Blender / Godot 基准完整输出</summary>

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.320 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.365 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.323 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.308 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.322 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.426 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.358 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.373 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.368 exact_matches=2 source=matched_split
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
42445991 WickerBasket L target_faces=65 replay_s=0.384 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.375 exact_matches=0 source=matched_unique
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
42445991 WickerBasket M target_faces=130 replay_s=0.415 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

</details>

```sh
git diff --check
```

退出码 0，无输出。

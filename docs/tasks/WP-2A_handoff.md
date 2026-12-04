# WP-2A 交付报告 · 跨拓扑房间编辑迁移

两间真实房间、三个目标部件的 **15/15** 组 Blender 5.3.0 → Godot 4.7.2 无界面回放通过。三组真拆件均在确认前完成两半着色，确认一次后两半共同沿 Godot 世界 X 轴移动 0.50 m，目标面漏涂、漏移均为 0。三组合件均被拦截，房壳错染、错移均为 0。相同输入下，精确 ID 基线在三个合件上各找到一个节点，分别误染并误移 23,949、23,714、23,714 个房壳三角形。

## 文件与接口

接手时四个任务实现文件已在工作树。本次复用并修订这些文件，新增本报告。以下五项均属于任务卡的 Owned Files。

| 文件 | 职责 |
|---|---|
| `playlatch/room_transfer.py` | 解析物理网格、投影原始深度选区、计算四态匹配并输出版本化清单。 |
| `playlatch/checks/apply_room_transfer.gd` | 核对 GLB 哈希，在真实继承场景中分别回放基线、源证据与拆件确认，读取各材质表面与世界变换。 |
| `playlatch/checks/check_room_transfer.py` | 在临时目录用 Blender 生成扰动与三角形归属真值，调用 Godot 逐节点验收。 |
| `playlatch/tests/test_room_transfer.py` | 11 个内存测试覆盖四态、深度/遮挡、选区孔洞、歧义、离屏合件、相机姿态、节点变换与视觉补丁。 |
| `docs/tasks/WP-2A_handoff.md` | 实测对照、完整验证输出及 WP-2B 接入边界。 |

Python 接口为 `match_room_glb(v2_glb, selection_path, raw_dir, edits, *, v1_glb=None)`。CLI 等价调用为 `python -m playlatch.room_transfer V2.glb SELECTION.json RAW_DIR --v1-glb V1.glb --edits EDITS.json --output MANIFEST.json`。编辑按源部件名索引，可携带 `material_rgba` 和 `translation_world_m`。清单包含 `schema_version=1`、`v2_sha256`、节点索引清单，以及每个部件的 `fit_stamp`、参考包围盒与面积、`baseline_exact_id`、`source_backed` 和编辑内容。接收者用该 v2 文件中的 glTF 节点索引标识。

## 源证据和决策阈值

从 `CaptureReader` 读取拟合时间戳的内参、深度及最近轨迹姿态。有效源掩膜为 `(outline − exclude) ∩ (z > 0)`。支持声明式 `parts` 以及旧格式的 `tabletop`；旧版 `screen` 和声明式视觉补丁不作为物理编辑目标。网格按活动 glTF 场景展开，累乘父子矩阵或 TRS，把 Y-up 顶点还原为采集坐标 `(x, -z, y)`，跳过 `extras.visual_only == true` 的子树。整场物理网格共享同一深度缓冲，每个像素至多归属一个节点。

| 量或状态 | 实际判据 |
|---|---|
| `inside_px` | 节点赢得深度测试、位于有效源掩膜内，且传感器深度与网格深度差的绝对值 ≤ 0.08 m。 |
| `precision` / `recall` | 分别为 `inside_px / 节点全帧可见像素数` 和 `inside_px / 有效源掩膜像素数`。无支持记 0。 |
| v1 三维越界 | 将源部件轴对齐包围盒向外放宽 0.08 m。如果至少一顶点越界的三角形占候选总面积 > 30%，或任一轴超过放宽边界的距离 > 源盒对角线的 30%，则标为越界。平面部件无需除以体积。 |
| `rejected_overscope` | 优先检查。任一候选有 ≥ 25 个支持像素、recall ≥ 0.30，且 precision < 0.50 或三维越界，则整项拦截，接收列表为空。 |
| `matched_unique` | 高纯度候选须有 ≥ 25 个支持像素、precision ≥ 0.70 且未在三维越界。仅一个此类候选且 recall ≥ 0.55，同时所有其余候选 recall < 0.12，自动回放。 |
| `matched_split` | 至少两个高纯度候选，合计 recall ≥ 0.55，且所有未入选候选 recall < 0.12。所有接收者同步材质；`translation_requires_confirmation=true`，一次确认覆盖整个接收列表。 |
| `unresolved` | 包括无可见支持、遮挡、有效像素不足或候选竞争。接收列表为空，`blocked=true`。 |

v2 的节点名、`part_id` 和 Blender 真值均不参与源证据分类。有 v1 时用源 ID 或源名称定位参考部件。法线匹配率仅供诊断，非水平藤篮与桌面使用同一组决策阈值。

## 两间真实房间的逐项对照

每个目标从同一 v1 独立生成五种输入。S 保持网格几何；L 用 0.5 比例 Decimate；R 改名并删除 ID；D 按面心 X 排序分离成共享 ID 的两个实际对象；M 把 RoomShell 合入目标并保留目标 ID。客厅旧 GLB 缺少节点 ID，基线在临时 Blender 对象上补种目标 ID。餐厅在临时 v1 场景为各目标分别设置继承材质。

两种方法在同一 v2 字节上分别实例化房间。基线保留 Godot 原生继承材质，仅在 ID 唯一时重放编辑；源证据方法先撤下本次被迁移的继承材质，再只向接收列表重放。Godot 按表面读取生效材质与三角形数，按相对于原布局的世界变换核对位移。Blender 的面归属在导出前统计，所以即使合件后 RoomShell 节点消失，也能核算其误染和误移的面数。

下表“回放”三项依次为**着色三角形数 / 移动节点数 / 移动三角形数**。房壳两项为**错染 / 错移三角形数**。D 行的源证据位移取一次模拟确认后的实测；确认前两半的位移均为 0，见日志中的 `source_pending_confirmation`。M 行的目标面数仅计合并前的可编辑部分。

| 房间 | 目标 | 扰动 | 目标面数 | 基线回放 | 源证据回放 | 基线房壳 | 源证据房壳 | 源证据决策 |
|---|---|---|---:|---|---|---|---|---|
| 41069021 | DiningTabletop | S | 51 | 51 / 1 / 51 | 51 / 1 / 51 | 0 / 0 | 0 / 0 | `matched_unique` |
| 41069021 | DiningTabletop | L | 25 | 25 / 1 / 25 | 25 / 1 / 25 | 0 / 0 | 0 / 0 | `matched_unique` |
| 41069021 | DiningTabletop | R | 51 | 0 / 0 / 0 | 51 / 1 / 51 | 0 / 0 | 0 / 0 | `matched_unique` |
| 41069021 | DiningTabletop | D | 51 | 26 / 0 / 0 | 51 / 2 / 51 | 0 / 0 | 0 / 0 | `matched_split` |
| 41069021 | DiningTabletop | M | 51 | 24000 / 1 / 24000 | 0 / 0 / 0 | 23949 / 23949 | 0 / 0 | `rejected_overscope` |
| 42445991 | DiningTable | S | 155 | 155 / 1 / 155 | 155 / 1 / 155 | 0 / 0 | 0 / 0 | `matched_unique` |
| 42445991 | DiningTable | L | 77 | 77 / 1 / 77 | 77 / 1 / 77 | 0 / 0 | 0 / 0 | `matched_unique` |
| 42445991 | DiningTable | R | 155 | 0 / 0 / 0 | 155 / 1 / 155 | 0 / 0 | 0 / 0 | `matched_unique` |
| 42445991 | DiningTable | D | 155 | 78 / 0 / 0 | 155 / 2 / 155 | 0 / 0 | 0 / 0 | `matched_split` |
| 42445991 | DiningTable | M | 155 | 23869 / 1 / 23869 | 0 / 0 / 0 | 23714 / 23714 | 0 / 0 | `rejected_overscope` |
| 42445991 | WickerBasket | S | 130 | 130 / 1 / 130 | 130 / 1 / 130 | 0 / 0 | 0 / 0 | `matched_unique` |
| 42445991 | WickerBasket | L | 65 | 65 / 1 / 65 | 65 / 1 / 65 | 0 / 0 | 0 / 0 | `matched_unique` |
| 42445991 | WickerBasket | R | 130 | 0 / 0 / 0 | 130 / 1 / 130 | 0 / 0 | 0 / 0 | `matched_unique` |
| 42445991 | WickerBasket | D | 130 | 65 / 0 / 0 | 130 / 2 / 130 | 0 / 0 | 0 / 0 | `matched_split` |
| 42445991 | WickerBasket | M | 130 | 23844 / 1 / 23844 | 0 / 0 / 0 | 23714 / 23714 | 0 / 0 | `rejected_overscope` |

减面后的藤篮最接近匹配阈值，其 5,159 个有效源像素中有 2,894 个获得支持，recall 为 0.561。三个合件的 recall 均超过 0.83，但 precision 分别降到 0.296、0.238、0.099，且全部触发三维越界。另有内存用例专门将合并几何置于视野外，验证即使 precision 为 1，v1 包围盒也能拦截。

## 完整验证输出

两条命令均在仓库根目录运行并以退出码 0 结束。运行时设置 `PYTHONDONTWRITEBYTECODE=1` 及 `PYTHONUNBUFFERED=1`。Blender 写入临时 GLB；Godot 在临时项目内实例化，回放结束后清理。下列内容为这两条验证命令的完整输出。

```console
$ "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_transfer
...........
----------------------------------------------------------------------
Ran 11 tests in 0.008s

OK
```

```console
$ "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
INPUT 41069021 outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb sha256=2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b raw=outputs/playlatch/route-trial/41069021/raw
41069021 DiningTabletop S target_faces=51 replay_s=0.333 exact_matches=1 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop L target_faces=25 replay_s=0.311 exact_matches=1 source=matched_unique
  evidence node=0 inside=10866 visible=10955 mask=15329 precision=0.992 recall=0.709 outside_reference=False
  evidence node=1 inside=1373 visible=37953 mask=15329 precision=0.036 recall=0.090 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop"], "moved_faces": 25, "painted": 25, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop R target_faces=51 replay_s=0.297 exact_matches=0 source=matched_unique
  evidence node=0 inside=13632 visible=13764 mask=15329 precision=0.990 recall=0.889 outside_reference=False
  evidence node=1 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop_renamed"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop D target_faces=51 replay_s=0.359 exact_matches=2 source=matched_split
  evidence node=0 inside=6589 visible=6597 mask=15329 precision=0.999 recall=0.430 outside_reference=False
  evidence node=1 inside=7043 visible=7167 mask=15329 precision=0.983 recall=0.459 outside_reference=False
  evidence node=2 inside=906 visible=35275 mask=15329 precision=0.026 recall=0.059 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 26, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTabletop", "DiningTabletop.001"], "moved_faces": 51, "painted": 51, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 51, "shell_moved": 0, "shell_painted": 0}
41069021 DiningTabletop M target_faces=51 replay_s=0.316 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=14538 visible=49039 mask=15329 precision=0.296 recall=0.948 outside_reference=True
  baseline_exact_id {"moved": ["DiningTabletop"], "moved_faces": 24000, "painted": 24000, "shell_moved": 23949, "shell_painted": 23949}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
INPUT 42445991 outputs/playlatch/route-trial/42445991/room/generated/room-4da623b8d2748c798d49.glb sha256=4da623b8d2748c798d4974db2114b60f001a331450befb95380ba3463b6d93c0 raw=outputs/playlatch/arkitscenes-42445991
42445991 DiningTable S target_faces=155 replay_s=0.352 exact_matches=1 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable L target_faces=77 replay_s=0.337 exact_matches=1 source=matched_unique
  evidence node=0 inside=7720 visible=8200 mask=11033 precision=0.941 recall=0.700 outside_reference=False
  evidence node=1 inside=1163 visible=35595 mask=11033 precision=0.033 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable"], "moved_faces": 77, "painted": 77, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable R target_faces=155 replay_s=0.342 exact_matches=0 source=matched_unique
  evidence node=0 inside=9421 visible=10061 mask=11033 precision=0.936 recall=0.854 outside_reference=False
  evidence node=1 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable_renamed"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable D target_faces=155 replay_s=0.341 exact_matches=2 source=matched_split
  evidence node=0 inside=6603 visible=7049 mask=11033 precision=0.937 recall=0.598 outside_reference=False
  evidence node=1 inside=2818 visible=3012 mask=11033 precision=0.936 recall=0.255 outside_reference=False
  evidence node=2 inside=1157 visible=34384 mask=11033 precision=0.034 recall=0.105 outside_reference=True
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 78, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["DiningTable", "DiningTable.001"], "moved_faces": 155, "painted": 155, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 155, "shell_moved": 0, "shell_painted": 0}
42445991 DiningTable M target_faces=155 replay_s=0.341 exact_matches=1 source=rejected_overscope
  evidence node=0 inside=10578 visible=44445 mask=11033 precision=0.238 recall=0.959 outside_reference=True
  baseline_exact_id {"moved": ["DiningTable"], "moved_faces": 23869, "painted": 23869, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket S target_faces=130 replay_s=0.344 exact_matches=1 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket L target_faces=65 replay_s=0.339 exact_matches=1 source=matched_unique
  evidence node=1 inside=310 visible=39395 mask=5159 precision=0.008 recall=0.060 outside_reference=True
  evidence node=2 inside=2894 visible=2926 mask=5159 precision=0.989 recall=0.561 outside_reference=False
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket"], "moved_faces": 65, "painted": 65, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket R target_faces=130 replay_s=0.336 exact_matches=0 source=matched_unique
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=4003 visible=4052 mask=5159 precision=0.988 recall=0.776 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket_renamed"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket D target_faces=130 replay_s=0.336 exact_matches=2 source=matched_split
  evidence node=1 inside=298 visible=39372 mask=5159 precision=0.008 recall=0.058 outside_reference=True
  evidence node=2 inside=1537 visible=1561 mask=5159 precision=0.985 recall=0.298 outside_reference=False
  evidence node=3 inside=2466 visible=2491 mask=5159 precision=0.990 recall=0.478 outside_reference=False
  baseline_exact_id {"moved": [], "moved_faces": 0, "painted": 65, "shell_moved": 0, "shell_painted": 0}
  source_backed {"moved": ["WickerBasket", "WickerBasket.001"], "moved_faces": 130, "painted": 130, "shell_moved": 0, "shell_painted": 0}
  source_pending_confirmation {"moved": [], "moved_faces": 0, "painted": 130, "shell_moved": 0, "shell_painted": 0}
42445991 WickerBasket M target_faces=130 replay_s=0.337 exact_matches=1 source=rejected_overscope
  evidence node=1 inside=4301 visible=43424 mask=5159 precision=0.099 recall=0.834 outside_reference=True
  baseline_exact_id {"moved": ["WickerBasket"], "moved_faces": 23844, "painted": 23844, "shell_moved": 23714, "shell_painted": 23714}
  source_backed {"moved": [], "moved_faces": 0, "painted": 0, "shell_moved": 0, "shell_painted": 0}
PASS 15/15 perturbations, both methods verified in Godot.
```

## 边界与 WP-2B

- 每个目标只使用一个拟合视角。无 v1 参考时，完全离屏的外延无法由单视角发现。近邻、深度相似且位于相同包围盒内的表面也可能难以区分。当前结果适用于这两间房和列出的扰动。
- 匹配器针对已配准、静态、嵌入式 GLB 物理网格。全局坐标系变化需先配准。可见面积不足 25 个支持像素的碎片可能漏检，拆件候选的联合覆盖阈值也不能证明离屏几何已全部找到。
- 清单可含多个部件；Godot 验收脚本逐目标回放材质与平移。WP-2B 可按 v2 哈希、源部件和有序接收者列表保存一次确认，将整组位移作为一个可撤销操作。哈希变化时重新匹配；对歧义或越界项展示投影指标与三维范围，等候人工处理。

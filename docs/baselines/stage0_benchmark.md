# Stage 0 基线｜重导后，桌面编辑还落在原处吗？

2026-12-04 · ARKitScenes 客厅 `41069021` · 每次复验两项编辑：桌面局部材质、桌面位移。

在本机 Blender 5.3.0 和 Godot 4.7.2 的只读探针中，桌面从 51 面减到 25 面，两项编辑仍能落到桌面。真拆件后，原生继承材质只覆盖 26/51 面，重复 ID 使精确匹配停止。把桌面并进房壳且保留桌面 ID 后，唯一匹配把两项编辑都施加到 24,000 面。由此值得实测的切入点是**合件后确认接收区域**，以及**拆件后一次确认并持久保存多个接收者**。四路线的操作员工时尚未采集。

## 可复验的输入与判分

从仓库根目录定位以下只读输入。该 GLB 已分件，应从「已有可编辑资产」开始计时。若测从扫描到首次可编辑交付，另开一行记录准备与重建。

| 输入 | 用途 |
| --- | --- |
| `outputs/playlatch/route-trial/41069021/raw` | RGB、深度、轨迹、内参及置信度压缩包。此目录没有 RoomPlan USDZ。 |
| `outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb` | v1 母本。SHA-256 为 `2383ca21c65b0111aa1bf20e6c775eb861109f76d7b6b79869372faae7a6366b`。RoomShell 有 23,949 个三角形，DiningTabletop 有 51 个。两者共享源材质，原始节点均无 part_id。 |
| `outputs/playlatch/route-trial/41069021/room/room.tscn`、`outputs/playlatch/route-trial/41069021/room/tabletop.tres` | 已有继承场景和桌面专属材质覆盖。保留其层级及外部材质，避免修改共享的源材质而染到房壳。 |
| `examples/arkit_room/selection.json` | 以 401.471 秒源帧的桌面轮廓和排除区核对编辑前目标。给评审保留一张带轮廓图及两处房壳对照点。 |
| `outputs/playlatch/route-trial/41069021/room-review/checks.json` | 既有记录中，桌面材质改变了 123,836 像素，保存重开、追加屏幕代理后重导的画面均相同。该次 human_cleanup_s 为空，屏幕代理也没有拆开桌面。 |

**操作单。** 每条路线使用独立的实验副本。开跑前记录输入哈希、软件或仓库版本、路线、操作者和冷启动状态。原生与 Blendot 用同一 GLB。Restruct 可接同一份带单位和轴向的几何及标定图，转换和手工建模算在准备或首次交付中。LiteReality 若需要其采集格式，用官方 office_room，先标出一个可移动桌面和对照背景。不同房间仅报告同类任务的完成度及断点，不作同输入耗时排名。[LiteReality 官方扫描样例](https://github.com/LiteReality/example-scans)

1. **v1 做两笔编辑。** Blender 对象上写字符串 `part_id=tabletop`，GLB 导出启用 Custom Properties（`export_extras=True`），先核对导入后的 ID。各路线保留自己的原生身份信息，并记录另加标签的工时。在 Godot 的继承场景内只把桌面材质改为青色，关闭顶点色调制；沿场景 +X 平移桌面 0.50 m。记录编辑前后变换、接收网格、材质和同机位画面；保存、关闭、重开确认两项。v2 始终从未搬动的 DCC 源生成，以免位移叠加。
2. **v2 分别替换同一资产再重导。** 每个条件从同一份 v1 继承场景重新开始。S 原样重导；L 仅对桌面应用 Decimate 0.5，保留名、父级和 ID；R 只将桌面改名为 TableRenamed，保留 ID；D 以 Blender 局部 X 上的面心排序，将前 25 面 Separate 为新对象，余 26 面留在旧名对象，保留复制出的两个相同 ID；M 合并桌面与房壳，以桌面为活动对象，保留桌面名、ID 和原点。至少跑 S 与 D，其余条件分别定位面数、路径和身份冲突的影响。
3. **先观察，再修复。** 重导完成后，先记录继承层自动带回了什么，再记录路线自己的重绑结果。原生精确匹配遍历 mesh 的 `get_meta("extras", {}).get("part_id")`，唯一命中才重放材质与位移，零或多命中列为待确认。用编辑前的源坐标重放一次；已继承的位移直接核对，不再加一次。允许手工改绑、拆面或增加父节点，逐项计时。保存并重开，再重导一次，检查材质范围与位移均不漂移。
4. **按几何判定。** 材质只能覆盖全部目标桌面，房壳必须保持原外观。桌面各部分在世界坐标相对未搬动的 v2 应有同一 +0.50 m 位移，误差 ≤1 cm，房壳对照点位移 ≤1 cm。拆后两半皆为真值；合后必须只作用于原桌面区域，可人工重新分件。用对齐原机位的画面与分件面集、变换交叉核对。每轮分母固定为两项编辑。某项作用到任何非目标面即记一次错绑；仅漏涂、漏移或主动暂停记未完成。分别保留**首次重导、修复后重开**两次判分，另记工具是否对该错绑发出针对目标的警告。

## 四条路线的边界与开跑条件

| 路线与本机条件 | v0 → v1 / 稳定结构 | 改名、拆件、合件时怎样复验 |
| --- | --- | --- |
| **Blender + Godot 原生**。本机后台实际导出并读入 GLB，未用外部模型。 | Blender 导出对象属性；Godot 继承场景保存路径上的覆盖。精确 ID 查找与重放是显式基线步骤。稳定结构和仅减面见下表。 | 保留 ID 的改名仍可精确查回，旧路径的覆盖已落空。拆合实测见下表。若采用按源材质名提取外部材质，源材质改名还需手工重新关联。[Godot 继承场景](https://docs.godotengine.org/en/stable/tutorials/assets_pipeline/importing_3d_scenes/import_configuration.html) · [外部材质](https://docs.godotengine.org/en/stable/tutorials/assets_pipeline/importing_3d_scenes/advanced_import_settings.html) |
| **Blendot**。Asset Library 标示 0.1.2、Godot ≥4.4、Blender ≥4.2。本机版本满足；当前房间工程没有插件。在实验副本启用插件并用 Connect Blender 选择本机程序。 | 在场景树对 MeshInstance3D 用 Edit in Blender，保存即更新原节点的网格；新增 Blender 对象可成为子节点。记录使用节点模式；文件模式会写回模型并触发普通重导。 | 上游说明节点模式用对象 ID 跟随改名、保留 Godot 添加的脚本和子节点，按同名保留材质。重点查新增子件是否继承正确材质、是否随父件移动，以及合件是否扩大作用域。Save as .blend Asset 转换另有已知限制，已有信号连接需重接。本机拆合结果待测。[插件发行页](https://godotengine.org/asset-library/asset/5504) · [作者操作说明](https://github.com/Rufussed/Blendot#nodes-scene-tree) |
| **HomeSpatial Restruct**。本机已启动 Python 3.12.16 和 Blender 5.3，检查的 Python 环境无 indoor_recon，PATH 未找到 restruct。需上游源码、运行配置和 Blender 集成；上游验证 Blender 5.1.2。 | 先用官方合成房间跑 validate 和两次 build，验证参数、修订与 GLB。核心建模可不用 GPU；真实扫描可用标定照片、点云/网格组织家具与部件，需人工或 agent 修正。选择 SpatialLM / Boxer 感知才需各自环境、GPU 与权重。 | 对同一对象 ID 做参数修订，再在 Godot 复验。另做保 ID 改名、由一个家具参数生成两件或将两件合并；核对导出 ID 是否还唯一、Godot 覆盖能否重放。公开修订历史本身未验证这些游戏编辑。公开实景展示经修正，仓库未附其原始扫描；合成样例单列。[上游输入与能力](https://github.com/HomeSpatial/restruct#capabilities-and-limits) · [可执行的两版样例](https://github.com/HomeSpatial/restruct/blob/main/docs/quickstart.md) |
| **LiteReality-Agent**。本机为 Apple Silicon，Blender 5.x 可运行，PATH 找到 codex / claude，未找到 uv / litereality。登录状态、图像 API 和远端推理服务未验证。 | 从含 RoomPlan、RGB-D、位姿的扫描初始化，agent 编辑场景程序、材质和布局，可导出 GLB/Blender。按上游说明配置 uv、已登录的 agent CLI、图像生成 API 以及 TRELLIS / GroundingDINO 的 Modal 部署或 Linux ≥24 GB NVIDIA GPU。用官方 office_room 跑 seed 和 author 后，将 GLB 接入同一 Godot 编辑步骤。 | 先用同一场景程序重建，再仅改名、拆成两个生成物或合为一个；逐版比较导出节点、材质槽与本地编辑。输出有关节、碰撞体也仍需在 Godot 验证编辑作用域。公开资料未给出旧 Godot 绑定跨重建的保证，本机未测。[安装与运行入口](https://github.com/LiteReality/LiteReality-Agent#requirements) · [项目演示](https://litereality.github.io/agent/) |

本机核查范围为当前项目、房间工程插件、PATH、项目 Python 环境和本机 3.12 解释器。系统报告 Apple M6、Metal GPU；本次没有验证可用的 Linux CUDA 主机、服务令牌或模型部署。既有 Blender 合成件实验还记录了关闭 extras 时保留 0/3 个 ID、开启时 3/3，详见 `docs/agentic_scene_authoring_research.md`。

## 本机原生探针实测

从仓库根目录运行。Python 端在 Blender 内存中修改网格并导出 GLB 到内存流；Godot 端由 `docs/baselines/probe_tabletop.gd` 读入实际字节，用进程内资源缓存提供本轮的基场景，实例化同一份磁盘继承场景。先查它的桌面材质覆盖，再按唯一 ID 重放青色材质与位移。每轮启动新的 headless Godot；不落盘保存编辑，也不调用编辑器文件监视重导。

```sh
PYTHONDONTWRITEBYTECODE=1 /Applications/Blender.app/Contents/MacOS/Blender \
  --background --factory-startup --offline-mode --python-exit-code 1 \
  --python docs/baselines/probe_tabletop.py -- \
  outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb \
  outputs/tools/Godot.app/Contents/MacOS/Godot
```

| 条件 | 精确命中 / 命中三角形 | 继承材质实际覆盖 | 重放后的位移 | 错绑 / 未完成（各以两项为分母） | 单次机器秒 |
| --- | --- | --- | --- | --- | ---: |
| S 原样 | 1 / 51 | 整块桌面 | 桌面 +0.50 m | 0 / 0 | 0.555 |
| L 减面 | 1 / 25 | 整块低模桌面 | 桌面 +0.50 m | 0 / 0 | 0.170 |
| R 改名 | 1 / 51 | 无，Godot 提示旧路径消失；精确匹配后补回 | 改名后的桌面 +0.50 m | 0 / 0 | 0.170 |
| D 真拆件 | 2 / 51 | 留旧名的 26 面，另一块 25 面漏涂 | 唯一性检查暂停，两块均未移 | 0 / 2 | 0.170 |
| M 真合件 | 1 / 24,000 | 整个合并网格 | 桌面连同房壳 +0.50 m | 2 / 0；两项均需返工 | 0.172 |

M 出现房壳旧路径消失的通用警告，但唯一 ID 检查没有提示桌面编辑已越界。各秒数是一次 GLB 导出开始至对应 Godot 进程退出的墙钟时间，含进程启动；不含人工操作、生成修订网格或编辑器保存重开。运行退出码为 0。Godot 向 stderr 报告禁写的文件日志路径及系统 CA 读取错误，探针在五个条件下都读到了场景结果。

## 统一人机计时表

现场每位操作者按「路线 × 输入 × 条件 × 次数」填一行；表内为这次实际进度。准备从首次取得输入/安装依赖到能打开可编辑 v1，记墙钟分钟；进入 v1 后启动两只互斥计时器：选取、操作、判断、修复和验收算人工，导出、推理、导入及等待重开算机器。遇阻记录最后一步、已花时间和剩余项。用时到修复后重开验收或操作者停止为止。保留首轮和重复轮的原值，表中「—」表示未采集。

| 路线 / 状态 | 准备 min | 人工 min（v1 / v2含修复） | 机器等待 min | 错绑数（首轮 → 修复后） | 未完成项 |
| --- | ---: | --- | --- | --- | --- |
| 原生 / 41069021，自动探针 | — | — / — | 五条件合计 0.0206，仅探针 | S/L/R/D/M 各 0/0/0/0/2 → — | D 两笔未完整落地，M 两笔错绑待修；编辑器保存重开、人工修复计时待测 |
| Blendot / 41069021，工程缺插件 | — | — / — | — | — → — | 启用并连接 Blender，节点往返、两项重导判分与重开 |
| Restruct / 未配置核心工具链 | — | — / — | — | — → — | 样例双版本构建、实景输入适配、Godot 两项复验 |
| LiteReality-Agent / 未配置推理链 | — | — / — | — | — → — | 官方扫描生成、导出、Godot 两项复验 |

**下一次只测一个案例。** 让同一操作者在两份独立的 41069021 副本上分别走原生和 Blendot 节点模式，执行 S 对照后各做一次 D 拆桌面。记录自动恢复了几面、两半是否一起移动、修复及再次重开用了多少人工分钟。这个案例能直接检验 Blendot 自带的子节点同步是否已经解决探针里暴露的返工。

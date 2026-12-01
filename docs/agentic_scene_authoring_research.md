# 从扫描到可编辑游戏场景：竞品、可复用技术与研究机会

2026-12-01 · 技术与产品调研。面向已有扫描、在 Blender 和游戏引擎之间反复迭代的小型游戏团队。

**建议投入两周做一个实验。** 从同一份书桌扫描生成两版风格化资产，要求第二版能继承美术师在第一版做的局部修改和游戏交互。第一轮复用现成分割模型、建模软件和引擎导入流程。让 agent 选择工具、处理例外。用同一组工具的固定脚本做对照，实际测量 agent 省下的时间。

## 1. 已经有人做到了哪一步

调研覆盖公开论文、作者仓库、软件发行说明、游戏引擎文档和用户讨论。下表的外部能力来自作者的实现说明或实验；本次独立运行的范围在第 4 节。我们也查找了分件后的重新生成、引擎重新导入、局部风格保护和功能编辑等近邻工作。检索结果能推翻“没人做过扫描加 agent”，无法证明某个细分组合全球首创。

| 工作 | 与我们直接重叠的地方 | 对立项的含义 |
| --- | --- | --- |
| LiteReality-Agent | 从带位姿的 RGB-D 与 RoomPlan 扫描出发，agent 修改场景程序、渲染对照、生成可动资产。作者展示了通过语言改材质和布局，可导出 Blender、glTF 与仿真场景。 | 最重要的整套方案对照。它已经覆盖“扫描 → agent → 可编辑、可开合的房间”。其示例扫描可作公共输入。部署还涉及 agent 服务、视觉模型和本地或托管 GPU。 [项目与演示](https://litereality.github.io/agent/) · [依赖和样例](https://github.com/LiteReality/LiteReality-Agent) |
| HomeSpatial Restruct | 从室内扫描、点云和标定照片建立参数模型，支持投影证据查询、家具分件、稳定对象 ID、版本记录和 Blender/GLB。作者明确说明其真实场景展示经过修正，跨场景质量仍需检验。 | “稳定 ID + 查看扫描证据”已有实现。值得先试它的输出能否接上我们的游戏编辑任务。核心、Blender 插件与可选模型的许可条款不同。 [仓库与已知局限](https://github.com/HomeSpatial/restruct) |
| Vitrine | 直接面向捕获素材、3DGS 和 Unreal。公开的 55 帧手机案例生成了房间 splat 及独立的带纹理物件；文档也记录了物体掩膜粗、精细定位仍需改进。 | “用 GS 收集场景信息，再输出游戏资产”也有先例。作者实测的单个物件和整条 Unreal 产品路线应分开看。 [案例与实现状态](https://github.com/DreamLab-AI/Vitrine) |
| AHa-3D | 从室内视频生成可编辑 Blender 场景，提供办公室视频、操作步骤和渲染反馈。基础模型估计几何，agent 建模并修正接触关系。 | 从普通视频出发也有可跑的对照。作者列出模型、Blender 和 GPU 条件，值得计入上手成本。 [代码与运行条件](https://github.com/KevinXu02/aha-3d) |
| ScanEdit 与 FUN-REC | 前者在已分解的真实扫描上把语言指令转成物体重排及物理约束；后者从包含真实互动的 RGB-D 视频恢复运动部件和关节参数。 | 语言改布局、生成可动部件都已有研究。可动抽屉的建模应优先利用一次真实开合拍摄。 [ScanEdit](https://aminebdj.github.io/scanedit/) · [FUN-REC](https://functionalscenes.github.io/) |
| 原生工具与商业替代 | Apple RoomPlan 能输出带组件类别、尺寸和位置的 USD/USDZ；Blender 5.3 原生支持 Gaussian splats；Blendot 能在 Blender 编辑 Godot 资产并更新原节点；Meshy 提供目标面数重建，StyleGaussian 已展示参考图驱动的 3DGS 风格迁移。 | 用户可以自由拼装现成工具。首轮必须对标熟练用户的现有做法。普通格式转换、网格减面、来回同步或参考图换风格，单独拿出来的差异化都弱。 [RoomPlan](https://developer.apple.com/augmented-reality/roomplan/) · [Blender 5.3](https://www.blender.org/download/releases/5-3/) · [Blendot](https://godotengine.org/asset-library/asset/5504) · [Meshy](https://docs.meshy.ai/en/webapp/guides/3d-model/remesh) · [StyleGaussian](https://kunhao-liu.github.io/StyleGaussian/) |

LiteReality-Agent 给出了支持专用工具链的一条定量证据。在作者的实验中，13 位参与者贡献了 65 次配对场景评价，按整体相似度，其方法对通用 agent 加扫描输入取得 53 胜、11 平、1 负。作者讨论了样本小、重复评分和场景覆盖不均的问题。该结果衡量视觉相似度；美术师花多久完成一次可用的修改，需要我们另外测。 [作者实验与局限](https://arxiv.org/html/2610.01863v1)

## 2. 哪些技术真正能省人工

| 人现在花时间的事 | 优先采用 | 需要补的部分 |
| --- | --- | --- |
| 在十几个视角里重复圈出同一盏灯 | 人在一两帧给点或框，SAM 2 推理传播掩膜；已有标定图像和 splat 时，可参照 Lifting by Gaussians 将多视角掩膜归到 3D Gaussian，无需为每个新场景训练分割器。 | 遮挡检查、跨视角冲突提示、漏选时允许刷回。论文方法和现成可调用的推理接口应分别评估。 [SAM 2](https://github.com/facebookresearch/sam2) · [Lifting by Gaussians，WACV 2025](https://arxiv.org/abs/2502.00173) |
| 为墙、桌板和复杂摆件分别找建模方法 | 有原始网格时直接取用。Open3D 的 RANSAC 可拟合桌面等平面；有标定深度时可用 TSDF 融合；ƒVDB Reality Capture 提供基于多视角 splat 深度的网格提取。 | agent 根据可见范围选平面、现有部件或局部重建。桌板被灯挡住时可延伸平面；缺失的灯座背面应提示补拍或让用户选替代件。 [Open3D 平面拟合](https://www.open3d.org/docs/release/tutorial/geometry/pointcloud.html) · [RGB-D 融合](https://www.open3d.org/docs/release/tutorial/pipelines/rgbd_integration.html) · [ƒVDB API](https://fvdb-reality-capture.readthedocs.io/latest/api/tools.html) |
| 反复调低模，保住标签和关键折线 | meshoptimizer 已支持带属性的简化和指定顶点/接缝保护。卡通明暗、描边和调色板用游戏引擎中的材质；普通游戏 mesh 可以共用。 | 保存美术师指的是哪个部件、哪一块表面，再把保护范围翻译为每一版资产的顶点、贴图区域或材质槽。 [meshoptimizer 简化与保护](https://github.com/zeux/meshoptimizer#simplification) |
| 重新导出资产后重接材质和交互 | Blender 原生导出 GLB；Godot 通过外部材质及用户自己的场景保存覆盖；Blendot 已能更新节点网格。Godot 文档还明确写到源材质改名后需要重新关联。 | 首版沿用这些原生通路。重点处理重新分件产生的歧义、用户手改网格，以及局部修订的预览与撤销。 [Godot 高级导入](https://docs.godotengine.org/en/stable/tutorials/assets_pipeline/importing_3d_scenes/advanced_import_settings.html) · [Blendot](https://godotengine.org/asset-library/asset/5504) |

**Agent 的合理边界。** 用户说“把桌子做成纸模型，留住抽屉编号和开合动作”时，agent 可以选证据机位，提出部件划分，调用数值工具，检查失败项，只重做受影响的部分。投影、网格简化、碰撞检查和引擎测试由确定性代码执行。产出是可检查的部件、材质和编辑清单；下次打开项目可以直接手改。首版只用预训练推理。记录模型调用、GPU 时间、等待时间和人工修正时间。固定步骤始终成功时，用普通批处理就够了。

## 3. 可能属于我们的技术贡献

### 优先研究：原始扫描能否帮助用户的编辑跨版本存活？

考虑桌上两个相邻抽屉。第一版把左侧面板和把手做成一个物件；美术师给把手加点击触发，把贴花放在编号处，并设了抽屉沿哪条轴移动。第二版降低面数，又将把手拆成独立物件。期望结果是点击目标跟把手走，编号跟面板走，滑动行为留在带着两者一起移动的父节点。简单继承旧 ID 无法同时表达这三个决定。

相关难题已有扎实的先例。OpenUSD 的分层覆盖支持已知路径上的非破坏性修改；FreeCAD 讨论拓扑变化后的持久命名；Blender Data Transfer 可以跨网格做几何邻近插值；3RScan/RIO 研究变化场景里的物体对应。EditBench3D 已评测目标编辑、区域保持和多视角一致性。**候选研究问题是从带标定的扫描中恢复局部对应，把不同种类的游戏编辑迁移到新的表示，并验证动作仍然成立。** 这是有待实验证实的贡献假设。 [OpenUSD 覆盖](https://openusd.org/release/tut_referencing_layers.html) · [FreeCAD 持久命名](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Topological_naming_problem.md) · [Blender Data Transfer](https://docs.blender.org/manual/en/5.3/modeling/modifiers/modify/data_transfer.html) · [RIO](https://github.com/WaldJohannaU/3RScan) · [EditBench3D](https://arxiv.org/abs/2609.14899)

1. **记录编辑指向什么。** 对象级记录移动和脚本，表面级记录贴花或受保护笔画，关系级记录父子连接、铰链和滑动轴。保留局部坐标和少数源图像里的可见区域。同一份固定 splat 上还可记录对这些区域有较大贡献的 Gaussians。重新训练 splat 后，原 Gaussian 的数组下标失效，因此保留标定图像作为回退依据。
2. **在新版本中找接收者。** 将候选新部件投影回原始机位，比较可见掩膜重叠、深度吻合、局部几何和支撑/父子关系。对拆分和合并允许多个候选。用户刻意更改过的世界位置与原扫描位置可能不同，应在共同的扫描坐标系里建立对应，然后重放用户变换。
3. **执行一次实际编辑来验证。** 推动抽屉，看把手和面板是否同步，点击射线是否命中正确把手，贴花是否落在编号处。左右两个相似抽屉证据不足时，展示有歧义的两个候选，接受一次点选。分别记录自动处理覆盖率、错误自动迁移率和人工确认时间，防止用全部转人工换取表面准确率。
4. **做可以否定自己的对照。** 比较稳定 ID/节点路径、最近表面转移、多视角 RGB-D 对应，再加入 GS 可见性贡献，最后才加 agent 的择视角与工具路由。若 RGB-D 已经同样准确，保留通用方法。只有在相同询问次数下提升正确率或降低修正成本，才把 GS 或 agent 算作技术贡献。

### 第二候选：按玩法决定哪里值得保留细节

给两种方法相同的三角形和贴图预算。普通简化保护几何与纹理误差；实验方法额外接收用户指定的用途，例如编号必须能读、把手必须能点、抽屉开合不能穿帮。根据相机距离和动作轨迹，在关键面保留轮廓、空间和文字，其余表面可以更粗。与“手画保护区域 + meshoptimizer”对比。若同等人工下，两者在可读性、点击命中和碰撞测试中无差异，直接采用现有工具。先做一个关卡级小实验，再决定它是否配得上单独的研究方向。 [现有简化基线](https://github.com/zeux/meshoptimizer#simplification) · [功能性扫描重建的先例](https://functionalscenes.github.io/)

**可以先贡献一个小型公开测试集。** 每个案例包括可再分发的扫描、第一版普通资产、美术编辑、一个改变拓扑或分件的第二版，以及可执行的 Godot 验收场景。固定相机图像衡量外观，移动、点击、替换材质和再次导入检验功能。现有 BlenderGym 与 EditBench3D 是设计评测时的对照。一个测试集的价值取决于它能否复现真实制作问题、被其他方法使用。 [BlenderGym](https://blendergym.github.io/) · [EditBench3D](https://arxiv.org/abs/2609.14899)

## 4. 本次本地验证

在本机 Blender 5.3.0 的后台模式创建了三个合成网格，分别写入 `part_id` 和命名材质。三次导出均解析 GLB 的节点 JSON，再清空 Blender 场景并重新导入。确切结果如下。

| 条件 | 重新导入后保留部件 ID | 灯具结果 |
| --- | --- | --- |
| 关闭自定义属性导出 | 0 / 3 | 名字和材质仍在，自定义 ID 丢失 |
| 开启 `export_extras` | 3 / 3 | `Lamp` 对应 `part-lamp`，导入网格 72 个顶点 |
| 开启属性，重新创建网格并显式沿用 ID，灯具改名和改拓扑 | 3 / 3 | `TaskLight` 仍对应 `part-lamp`，导入网格变为 120 个顶点 |

这说明有明确身份时，普通 GLB 足以传递它。实验使用合成物体和已知 ID；第二次生成时自动找回对应、真实扫描质量、Godot 脚本存活和用户节时都还没有实测。当前检出的仓库已有相机、深度和近似法线，适合做多视角对应；当前数据目录没有可用于验证的混合实拍场景。 [项目的相机与深度实现](https://github.com/Fight-Ronin/ReSTIR-GS/blob/e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb/restir_gs/render/gbuffer.py)

## 5. 前景与两周决策

**首选用户**是已经用自己的实拍素材，在 Blender 与 Godot 间反复改关卡的小团队。第一次导出之后，美术和交互仍会变化，这给局部重做带来重复使用的理由。现有需求信号包括 Godot 用户具体询问如何从一个 GLB 分开使用多个物件、同时接收后续更新，以及社区已有 Blendot 解决高频往返。它们佐证工作流存在，也意味着相当一部分问题可能已经解决。目前没有目标群体的访谈、采用率或付费意愿数据。只做单次展示或主要使用现成素材库的人，受益可能很小。 [用户的一手讨论](https://forum.godotengine.org/t/glb-as-inherited-scene-or-as-a-mesh-resource/141202) · [现有替代方案](https://godotengine.org/asset-library/asset/5504)

| 时段 | 实验与对照 | 决定什么 |
| --- | --- | --- |
| 第 1–2 天 | 收集一个有灯、两个相似把手和抽屉的混合扫描，拍一次开合和移灯后的台面。用 Blender + Godot/Blendot 手工作业。另用 Restruct 或 LiteReality 的公开样例检验它们的输出能直接承担哪些任务；输入类型不同则记录差异，避免直接比较重建质量。 | 若现成组合已能完成二次改件并保住交互，优先贡献适配器或样例。 |
| 第 3–5 天 | 做改名、重新减面、拆件、合件、相似物体和删除部件六类变化。手工标正确绑定。为廉价基线及多视角方法使用相同的资产与编辑，记录每种失败。 | 若困难集中在拆分或局部表面，先只解决其中一种。 |
| 第 2 周 | 请三位目标开发者带至少两份陌生场景，比较惯用工具、固定脚本、同工具加 agent。交叉安排顺序；分别记录准备、人工操作、等待、错误迁移和外部调用成本。明确分母，包含未完成任务。 | 建议的原型门槛是在至少两份陌生场景中，达到相同任务质量、人工操作时间至少减少 30%，且预设的关键触发器没有静默绑错。这个小样本只支持决定下一轮投入。 |

若固定脚本和 agent 表现相当，就发布固定工具和可选语言入口。若现有项目加一个导入插件就够用，优先向现有项目贡献。若人工修正仍然主要耗在没有拍到的表面，就改采集引导。ReSTIR 可以留作以后多动态光源的运行时研究；本次产品和技术假设都可以独立于它验证。

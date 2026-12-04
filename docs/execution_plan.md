# PlayLatch 整体执行计划与多 Session 协同规范

2026-12-04 · 现行主计划（执行口令：`3 -> 2 -> 1`）。历史实验与调研流水账保留在 [产品方向与里程碑](product_direction_plan.md) 与 [技术调研日志](agentic_scene_authoring_research.md)。

---

## 1. 产品总目标与核心架构

**一句话产品定义**：把一段真实环境的手机 RGB-D/位姿视频，在 ~10 分钟内变成 **Godot 中分件可编辑、可试玩的安全场景包（Track 2：`v0 -> v1`）**；当美术或程序后续修改拓扑、拆合部件或切换美术风格时，借助源视角与运动证据保住已有布局、局部材质与玩法绑定（Track 1：`v1 -> v2`）。

### 为什么是 `3 -> 2 -> 1`

1. **Stage 0（先做 `3`：最紧急）—— 工程收口 + 竞品基线对照**
   - 先把当前分散的脚本、Python 环境与超长文档收拢成单一可信入口，并在同一任务上亲手跑通原生工作流（Blender + Blendot + Godot）和现成竞品（HomeSpatial Restruct / LiteReality-Agent），确认哪些环节已经解决、哪些环节真正卡住开发者。
2. **Stage 1（产品底座 `2`：`v0 -> v1`）—— 陌生房间 10 分钟可编辑交付**
   - 基于手机 RGB-D（`arkit_capture.py`），用“路线覆盖体检（`route_quality.py`）+ 关键帧选区拆件/代理修补 + 自包含 Godot 工程包（`examples/arkit_room`、`examples/hall`）”打通**任意陌生房间**的首次导入与编辑闭环。
3. **Stage 2（技术壁垒 `1`：`v1 -> v2`）—— 跨版本编辑存活与零静默误绑**
   - 当资产从 `v1` 重导出为不同拓扑/分件/风格的 `v2` 时，统一迁移三类编辑（物体位姿与父子关系、表面材质/贴花、交互绑定），遇到遮挡或相似件歧义时触发源图/运动消歧与人工点选修复。

---

## 2. 资产剪枝与边界锁定（Stop / Keep 清单）

在进入多 Session 并行开发前，所有成员与 Codex Session 必须遵守以下范围约束，避免在低收益分支上继续投入：

| 方向 / 模块 | 当前实测信号 | 现行决策 |
| --- | --- | --- |
| [arkit_capture.py](../playlatch/arkit_capture.py)、[route_quality.py](../playlatch/route_quality.py) | 餐厅与客厅 `41069021` 上 Spearman `0.961–0.984` 准确定位最差秒段（如电视墙 `92.4%` 错误率） | **Keep & 主力化**：作为标准采集接入与风险体检入口 |
| [export_route_room.py](../playlatch/authoring/export_route_room.py)、[room_package.py](../playlatch/authoring/room_package.py)、[examples/](../examples) | 已支持原子发布与 Godot 重开后保留 `tabletop.tres` 与 `clue_card` 状态 | **Keep & 主力化**：作为标准 Godot 工程包格式 |
| [transfer.py](../playlatch/transfer.py)、[placement.py](../playlatch/placement.py)、[surface_regions.py](../playlatch/surface_regions.py)、[repair_store.gd](../playlatch/godot/repair_store.gd) | 已验证 `exact_id` / `nearest_surface`、拾取迁移与撤销/重做持久化 | **Keep & 整合**：升级为统一编辑迁移层 |
| [check_rbo_motion.py](../playlatch/checks/check_rbo_motion.py)、[next_view.py](../playlatch/next_view.py) | 运动轨迹成功将 RBO 徽章静默误绑转为确认请求；视差选帧优于纯共视点选帧 | **Keep**：用于 Stage 2 消歧与多视角引导 |
| 稀疏点自动补洞（[surface_repair.py](../playlatch/surface_repair.py) `--automatic-only`） | 办公室接受 `0` 面、大厅仅 `26` 面 | **Freeze**：不再写启发式自动补洞；缺损由 `route_quality` 标出后走选区平面/箱体代理拟合 |
| 仅改法线的面片分区（[facet_partition.py](../playlatch/facet_partition.py)） | `41069021` 盲评无明显偏好，易被纹理/颜色边界打断 | **Freeze**：保留单元测试，不作为 Stage 1/2 主流程前置 |
| LLM 纯数字路由（[compare_view_routing.py](../playlatch/checks/compare_view_routing.py)） | 固定策略 `<1 ms` 零误绑；本地模型 `5.11 s` 且出现无依据猜测 | **Freeze**：固定策略负责路由判定；VLM 仅用于视觉选框与语义代理提议 |
| 自定义 LOD（[lod.py](../playlatch/lod.py)）与纯手写场景（[build_office_route.py](../playlatch/authoring/build_office_route.py)） | Godot 默认 1 px 已够用；手写房间不可迁移到陌生视频 | **Archive / Showcase Only**：只保留回归，不再迭代 |

---

## 3. 分阶段工作包（Work Packages）

### Stage 0：工程收口与外部基线（对应 `3`，最高优先级）

| ID | 工作包 | 目标与交付物 | 完成判据（Exit Gate） |
| --- | --- | --- | --- |
| **WP-0A** | 环境与测试基线修复 | 解决当前 `outputs/tools/playlatch-python` 缺少 `scipy` / `cv2` 导致 5 个单测 `ImportError` 的问题；统一本地运行 Python venv 说明与验证脚本 | `python -m unittest discover -s playlatch/tests` 全量 21 个测试 0 error / 0 fail；补充 headless Godot 基础冒烟命令 |
| **WP-0B** | 竞品与原生工作流实测对照 | 选定 1 个统一任务（基于 `41069021` 或带可移动家具的桌面片段：移开物件 + 改局部材质 + 拓扑改变后重导并保住交互），实测 **Blender+Blendot+Godot 原生** 与 **Restruct / LiteReality-Agent**（使用其公开输入/样例） | 产出一份对比记录：标明两者在 `v0->v1` 与 `v1->v2` 各自已完成的能力、断点和实际人工耗时，锁定 PlayLatch 不可替代的 1–2 个具体切入点 |
| **WP-0C** | 陌生场景唯一 CLI 入口收口 | 将分散在 `checks/` 与 `authoring/` 的步骤收拢为统一入口（`ingest -> diagnose -> export_room -> apply_revision`），把旧的 Freiburg 一次性脚本与新主线分层 | 对 `41069021` 和一个新 ARKitScenes ID（不改代码硬编码）都能通过同一 CLI 参数跑通体检与自包含 Godot 导出 |

### Stage 1：陌生房间 `v0 -> v1` 可编辑闭环（对应 `2`）

| ID | 工作包 | 目标与交付物 | 完成判据（Exit Gate） |
| --- | --- | --- | --- |
| **WP-1A** | 风险路段驱动的选区拆件与代理修补 | 基于 `route_quality.py` 输出的高风险时段/帧，把 `export_route_room.py` 中硬编码在代码里的桌面多边形/电视框选抽离为**外部可编辑的声明式选区清单**，支持通用：1) 分出独立可移动 Mesh 节点；2) 贴合平面的简单代理体替换破损区域；3) 标记“仅视觉/未观测背面”避免误生成碰撞体 | 无需修改 Python 源码，仅通过输入选区 JSON 即可在 `41069021` 上分出独立物体（如茶几/家具）并修补电视墙区域，且 `room.tscn` 中可自由拖拽移位 |
| **WP-1B** | 10 分钟首次上手 Godot 体验包 | 把 `examples/arkit_room` 升级为标准可分发包：自带基础第一人称移动/碰撞与射线拾取演示、一键重导出保留玩家和材质修改，不依赖 git-ignored 的 `outputs/` 路径 | 将导出文件夹复制到仓库外任意干净目录，用 Godot 4.7.2 直接打开并完成：移动一个物件 -> 修改一处材质 -> 保存重开 -> 玩家走过新露出的通道 |

### Stage 2：跨版本编辑迁移与开发者实测（对应 `1`）

| ID | 工作包 | 目标与交付物 | 完成判据（Exit Gate） |
| --- | --- | --- | --- |
| **WP-2A** | 统一编辑清单与跨拓扑迁移管线 | 把物体位姿/父子层级（`placement`）、表面材质/贴花（`surface_regions`）、交互节点绑定（`transfer`）合并进统一的 `.playlatch_edits.json` + `.bindings.json` 契约；支持“真拆件 / 真合件 / 降面风格化”后的自动重绑定 | 在至少 2 类真实拓扑变化（如：合并件拆分、家具减面重构）下，自动保住位移、材质覆盖与触发脚本；冲突/低置信度项全部进入确认列表 |
| **WP-2B** | 运动/多视角消歧与 Godot 确认闭环 | 将 `capture_support.py`（多视角可见性）与 `check_rbo_motion.py`（动态前后帧追踪）接入 `binding_manifest.gd` / `repair_store.gd` 的候选排序与告警逻辑 | 在含遮挡/相似邻居的测试集上，**关键交互静默误绑 = 0**；人工确认一次后重导入可 100% 确定性复现 |
| **WP-2C** | 外部开发者对比试验（3 人 × 2 场景） | 招募 3 位目标开发者，对比其惯用 Blender/Godot 流程与 PlayLatch 在 2 个陌生场景上的表现，交叉顺序并分离记录机器等待、人工工时、错绑数 | **人工修复与返工时间减少 ≥ 30%**、关键交互 0 静默误绑、记录真实留存意愿（是否主动导出第二版） |

---

## 4. Head Coach 协调规范（Multi-Session Codex 指挥协议）

为了防止多个 ChatGPT Codex session 并行工作时互相覆盖文件、破坏已有演示或偏离主线，**Antigravity（Head Coach）** 与 **Codex Sessions（Workers）** 按以下契约协作：

### 4.1 角色分工

- **Head Coach（本对话）负责**：
  1. 维护全局架构、接口契约（JSON Schema / CLI 参数 / Godot 场景节点命名）和本计划文档；
  2. 将每个 WP 拆解为 **单 Session 可在 15–45 分钟内闭环** 的原子任务卡（Codex Brief）；
  3. 控制文件写入隔离（同一时刻绝不让两个 Codex session 修改同一文件）；
  4. 在 Codex 完成后执行跨模块审查、跑全量测试与 Godot 集成验证，再决定合并或下发下一个任务。
- **Codex Session（执行者）负责**：
  1. 严格在任务卡划定的 **Owned Files** 内编码与修改；
  2. 只针对任务卡给定的 **Verification Commands** 自测并如实上报全部输出；
  3. 遇到契约需要变更或超出 Owned Files 的改动时，**停下来汇报给 Head Coach**，不擅自重构无关代码。

### 4.2 跨 Session 硬性不变量（Invariants）

所有 Codex session 的 Prompt 必须包含以下四条铁律：
1. **禁止触碰冻结模块**：除非任务卡明确要求，不修改 `surface_repair.py`、`facet_partition.py`、`lod.py`、`build_office_route.py`、`build_hall_wall.py`。
2. **禁止在代码里写死新场景坐标**：所有新功能必须通过 CLI 参数或 JSON 清单接收选区/路径，禁止再出现类似 `CORNERS = [...]` 的模块级硬编码。
3. **Godot 包自包含原则**：`examples/` 下的导出物不得引用 `../../outputs/` 或仓库外部硬编码路径，保证复制到任意路径都能 `godot --headless --import` 通过。
4. **原子输出与可复现验证**：所有新模块必须在 `playlatch/tests/` 补对应单测；脚本退出码、哈希校验和 JSON 字段保持确定性。

### 4.3 并发与文件所有权隔离矩阵（Stage 0–1 示例）

只要满足文件不重叠，以下 Session 可以安全并行：

| 并行槽位 | 任务 | 独占可写路径（Owned Files） | 只读依赖（Read-only） |
| --- | --- | --- | --- |
| **Session A（环境/CLI 收口）** | WP-0A + WP-0C | `playlatch/requirements*.txt`, `playlatch/cli.py`（新建）, `playlatch/tests/README.md`, `playlatch/tests/test_cli.py` | `playlatch/arkit_capture.py`, `playlatch/route_quality.py`, `playlatch/authoring/export_route_room.py` |
| **Session B（竞品/原生基线）** | WP-0B | `docs/baselines/`（新建调研对照记录与复现脚本） | `outputs/playlatch/route-trial/41069021/`, `docs/agentic_scene_authoring_research.md` |
| **Session C（选区配置化 + 拆件）** | WP-1A | `playlatch/authoring/export_route_room.py`, `playlatch/tests/test_room_export.py`, `playlatch/reference/arkit_*.json` | `playlatch/arkit_capture.py`, `playlatch/authoring/room_package.py` |
| **Session D（Godot 交互模板）** | WP-1B | `examples/arkit_room/*`, `playlatch/checks/check_route_room.py` | `examples/hall/*`, `playlatch/godot/repair_store.gd` |

> **注意**：Session A 若需要修改 `export_route_room.py` 的参数接口，必须等 Session C 完成后由 Head Coach 统一接力，严禁两者同时改 `export_route_room.py`。

---

## 5. 标准 Codex 任务卡模板（Head Coach 下发用）

每次让 Head Coach 生成给 ChatGPT Codex 的指令时，均采用如下结构，并在完成后把 Codex 的输出贴回本对话由 Head Coach 验收：

```markdown
### Task Card: <WP-ID> — <一句话任务目标>

**Context**:
- 当前项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 相关参考文件（只读）：<列出 1-3 个核心文件>

**Owned Files (只能创建或修改以下文件)**:
- `<path/1>`
- `<path/2>`

**Do NOT Touch**:
- 禁止修改 `surface_repair.py`, `facet_partition.py`, `lod.py`, `build_office_route.py` 及任何未列出的文件。

**Requirements**:
1. <具体要求 1，写明输入输出格式/函数签名>
2. <具体要求 2，写明边界条件与错误处理>
3. <补齐或更新对应单元测试>

**Verification (交付前必须运行并贴出完整结果)**:
- `<exact test command 1>`
- `<exact smoke/godot command 2>`

**Handoff Format**:
完成后只汇报：1) 修改文件清单；2) 关键设计或契约字段；3) 上述验证命令的真实输出（含通过数/报错）；4) 遗留风险或阻塞。
```

---

## 6. 当前立即启动的队列（Next 3 Dispatches）

1. **Dispatch #1（WP-0A 环境与测试修复）**：先让 Codex 建好独立可复现 Python 环境配置并把 `playlatch/tests/` 现有的 21 个单测全部跑绿（目前缺 `scipy` / `cv2` 报 5 个 `ImportError`）。
2. **Dispatch #2（WP-0B 竞品与原生基线实测）**：并行整理并跑通 `Blender+Blendot+Godot 原生` 与 `Restruct / LiteReality-Agent` 在同类局部修改任务上的能力与耗时对照。
3. **Dispatch #3（WP-0C 统一 CLI 骨架）**：在单测全绿后，封装 `python -m playlatch` 统一入口（`ingest` / `diagnose` / `export` / `revise`），把 `41069021` 现有流程接入标准命令，再进入 Stage 1。

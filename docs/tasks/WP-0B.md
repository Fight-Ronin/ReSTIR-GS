# Task Card: WP-0B — 建立 Stage 0 竞品与原生工作流基线对照

## Context
- 项目主线：`3 -> 2 -> 1`（见 `docs/execution_plan.md`）。
- 我们需要先确认现有外部工具（Blender 5.3 `export_extras` + Godot 原生继承场景、Blendot、HomeSpatial Restruct、LiteReality-Agent）在一个典型二次编辑任务上已经解决到哪一步、真实断点在哪。
- 只读参考：`docs/agentic_scene_authoring_research.md`、`docs/execution_plan.md`、`playlatch/README.md`。

## Owned Files (只能创建或修改以下文件)
- `docs/baselines/stage0_benchmark.md`（新建）
- `docs/baselines/` 下可新增只读检查或计时辅助脚本（如需要）

## Do NOT Touch
- 禁止修改 `playlatch/`、`examples/`、`outputs/` 下任何现有代码与资产。

## Requirements
1. 在 `docs/baselines/stage0_benchmark.md` 中制定可执行的 **Stage 0 最小对比协议**：
   - 统一任务：基于已有真实场景片段（优先 `outputs/playlatch/route-trial/41069021` 或公开可复现输入），完成“v1 改一处局部材质 + 移开一个物件/设置触发器 -> v2 换低模或拆合件重导并复验”。
2. 核对并区分以下 4 条对照路线的能力边界与本地运行条件：
   - Blender 5.3 `export_extras` + Godot 原生继承场景（`part_id` 精确匹配）；
   - Blendot；
   - HomeSpatial Restruct；
   - LiteReality-Agent。
   写明每条路线：a) 本地是否已具备运行环境或还缺什么（如 GPU / 外部模型 / 插件）；b) 在“拓扑不变” vs “拆件/合件/改名”下的已知失效点；c) 统一的人机实测计时表（准备时间、人工分钟数、机器等待、错绑数、未完成项）。

## Verification (交付前必须运行并记录真实输出)
- 运行一条文件存在性检查命令，确认 `docs/baselines/stage0_benchmark.md` 中引用的所有仓库内路径均真实存在。

## Handoff
完成后将交付汇报写入 `docs/tasks/WP-0B_handoff.md`，包含：
1. 新增文件清单；
2. 原生路线 vs Blendot vs Restruct/LiteReality 对照摘要；
3. 本机已验证可用与尚缺的外部工具清单；
4. 建议紧接着实测的 1 个最小对比案例。

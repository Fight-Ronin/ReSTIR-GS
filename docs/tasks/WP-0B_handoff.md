# WP-0B 交付｜Stage 0 二次编辑基线

**原生路线的实测断点在合件。** 对 ARKitScenes 41069021 的桌面保留唯一 `part_id` 并合入房壳后，精确匹配仍然成功，但青色材质和 0.50 m 位移同时作用到了房壳，两笔编辑均错绑。原样与仅减面时两笔均通过。此次使用真实 Blender GLB 导出、Godot 内存导入和已有磁盘继承场景，各版由独立进程加载。编辑器手工重导、修复后重开及四条路线的人工分钟数仍待测。

## 新增文件

| 文件 | 交付内容 |
| --- | --- |
| [stage0_benchmark.md](../baselines/stage0_benchmark.md) | 输入指纹、四路线条件、v1 操作与 v2 扰动、验收真值、人工/机器计时规则、探针实测表 |
| [probe_tabletop.py](../baselines/probe_tabletop.py) | Blender 5.3 只读探针。在内存中减面、改名、拆合并导出，用管道传递 GLB |
| [probe_tabletop.gd](../baselines/probe_tabletop.gd) | Godot 端检查原生继承材质、精确 ID 命中面数与位移接收者 |
| [WP-0B_handoff.md](WP-0B_handoff.md) | 本交付报告与文件存在性检查记录 |

## 路线结论与本机可运行范围

| 路线 | 已确认 | 尚缺 / 待验 |
| --- | --- | --- |
| Blender + Godot | 本机实际运行 Blender 5.3.0 与 Godot 4.7.2.stable.official.ed1daf0bf。原样 51 面、减至 25 面均通过。仅改名会丢失继承层旧路径，但唯一 ID 可定位新节点。真拆后两个 ID 命中使重放停止，原材质仅留在 26/51 面；合后一个 ID 命中 24,000 面。 | 核对实际编辑器重导、保存重开，以及修复后再次重导的持久性并计人工时间。 |
| Blendot | 本机 Blender/Godot 达到插件最低版本。作者记录了原节点网格更新、按内部身份跟随改名及新增子节点。 | 当前房间工程无插件，需在实验副本启用并连接 Blender。拆出的子节点能否完整保留材质及运动关系待实测。[作者说明](https://github.com/Rufussed/Blendot#nodes-scene-tree) |
| HomeSpatial Restruct | 本机可启动 Python 3.12.16 与 Blender。上游可用参数、稳定 ID 和修订构建 Blender/GLB，提供无需 GPU 的合成双版本样例。 | 已检查的环境未找到核心模块或 CLI。需源码安装、配置 Blender 集成；若跑感知，再配置 SpatialLM / Boxer 的环境、GPU、权重。Godot 拆合重绑待测。[上游快速开始](https://github.com/HomeSpatial/restruct/blob/main/docs/quickstart.md) |
| LiteReality-Agent | 本机 Apple M6、Metal、Blender 5.x、codex 和 claude CLI 可见。上游有 office_room 公开扫描，可从 RoomPlan、RGB-D 和位姿生成可编辑资产。 | PATH 未找到 uv 与 litereality，当前扫描输入缺 RoomPlan。需验证登录、图像 API、Modal 或 ≥24 GB NVIDIA/Linux 推理后端，再测 GLB 重导。未调用外部模型服务。[上游依赖](https://github.com/LiteReality/LiteReality-Agent#requirements) |

## 交付前检查

从仓库根目录提取基线正文及命令块中的仓库路径，逐一检查。退出码为 0。原始 GLB 的复核 SHA-256 与基线记录一致。

```sh
python3 -B - <<'PY'
from pathlib import Path
import re

report = Path("docs/baselines/stage0_benchmark.md")
pattern = r"(?<![\w/])(?:docs|examples|outputs|playlatch)/[A-Za-z0-9_./-]+"
refs = sorted(set(re.findall(pattern, report.read_text())))
missing = [p for p in refs if not Path(p).exists()]
for p in refs:
    print(("MISSING" if p in missing else "OK"), p)
print(f"{len(refs)} references, {len(missing)} missing")
raise SystemExit(not refs or bool(missing))
PY
```

实际输出：

```text
OK docs/agentic_scene_authoring_research.md
OK docs/baselines/probe_tabletop.gd
OK docs/baselines/probe_tabletop.py
OK examples/arkit_room/selection.json
OK outputs/playlatch/route-trial/41069021/raw
OK outputs/playlatch/route-trial/41069021/room-review/checks.json
OK outputs/playlatch/route-trial/41069021/room/generated/room-2383ca21c65b0111aa1b.glb
OK outputs/playlatch/route-trial/41069021/room/room.tscn
OK outputs/playlatch/route-trial/41069021/room/tabletop.tres
OK outputs/tools/Godot.app/Contents/MacOS/Godot
10 references, 0 missing
```

原生探针退出码为 0；stderr 含文件日志禁写、macOS 系统证书读取错误，以及改名、合件时 Godot 发出的旧节点消失警告。五个条件均返回了绑定结果。探针的机器时间见基线表，未计作人工时间。

## 紧接着实测的一个案例

**41069021 桌面一拆二，原生对 Blendot 节点模式。** 同一操作者在两个独立副本各做一遍：只把桌面涂青、平移 +0.50 m、保存重开，先原样重导作对照，再将桌面拆成原名的 26 面与新增的 25 面。首次重导先记两半的着色和位移；随后允许手工修复，再保存、重开、重导。交回两条路线各自的准备分钟、人工分钟、机器等待、错绑和未完成项。这样能直接回答 Blendot 的子节点同步是否省去了原生路线的实际返工。

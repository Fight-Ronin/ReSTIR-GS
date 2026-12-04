# WP-1A 交付｜声明式房间选区

41069021 的默认旧配置和新参考配置均成功完成 `--repair` 导出。两个 GLB 逐字节一致。冻结网格的 24,000 个面分配为 23,949 个房壳面和 51 个桌面面，修补另加 54 个电视屏幕面。三个节点的顶点位置、法线和颜色均与已有评审版逐项一致。全套 48 个单测通过。

## 交付文件

| 文件 | 内容 |
| --- | --- |
| [export_route_room.py](../../playlatch/authoring/export_route_room.py) | 修改。支持有序拆件、可选平面修补、GLB 身份字段与逐件视角。模块命令支持 `--selection PATH`，Python 入口为 `export(frozen, raw_dir, output, *, repair=False, selection=None)`。 |
| [arkit_41069021_selection.json](../../playlatch/reference/arkit_41069021_selection.json) | 新增。完整记录桌面轮廓、排除区、法线条件以及屏幕的五帧选框与颜色阈值。 |
| [test_room_selection.py](../../playlatch/tests/test_room_selection.py) | 新增。七个合成测试覆盖旧格式、重叠选区、竖直面、排除区、颜色阈值、非法输入，以及导出后读取 GLB 与 Godot 资源。 |
| [WP-1A_handoff.md](WP-1A_handoff.md) | 新增。配置契约与实测记录。 |

## 选区 JSON 契约

顶层 `capture` 为非空字符串，用于房间包身份 `arkit-<capture>`。`parts` 和 `patches` 均为有序数组，允许空数组，省略默认为空。只导出房壳可使用 `{"capture":"41069021","parts":[],"patches":[]}`。部件和补丁共享名称空间，`name` 需为非空、唯一、可用作 Godot 节点名的字符串。`RoomShell` 为保留名。

| `parts[]` 字段 | 类型与行为 |
| --- | --- |
| `name`、`fit_stamp` | 必填。名称与数值型 fit 曝光时间戳。按原始冻结网格计算可见性，后声明的部件仅能认领尚未分配的面。每件必须至少命中一个面。 |
| `outline` | 必填。标定 RGB-D 图像像素坐标中的多边形，至少三个 `[x,y]`，按最近整数像素栅格化，面积须非零。面须有至少两个选中像素，选中像素须超过该面可见像素的一半，并与实测深度相差至多 5 cm。 |
| `exclude` | 可选。单个多边形或多边形数组，按并集从轮廓中扣除。默认空数组。 |
| `normal_filter` | 可选。省略或 `null` 接受任意朝向。对象包含冻结世界坐标中的非零三维向量 `axis` 和范围为 [0, 1] 的 `min_abs_dot`。先归一化轴，再要求面法线与轴的点积绝对值严格大于阈值。 |
| `editable_material` | 可选布尔值，默认 `true`。设为 `false` 时，生成的 `layout.tscn` 在该节点覆盖使用 `captured` 顶点色材质。房壳和补丁也使用此覆盖。 |

| `patches[]` 字段 | 类型与行为 |
| --- | --- |
| `name`、`fit_stamps` | 必填。名称与非空、互异的数值型 fit 时间戳数组。开启 `repair=True` 或 `--repair` 后按声明顺序追加补丁。 |
| `boxes_xyxy` 或 `polygons` | 二选一，与时间戳逐项对应。框为整数像素 `[x0,y0,x1,y1]`，左上边界计入、右下边界排除，超出图像的部分裁掉。每个多边形与 `outline` 使用相同像素约定。 |
| `min_rgb`、`max_rgb` | 独立可选的 [0, 255] 标量。每个通道须满足已声明的下界（含）和上界（不含）。两者均省略时，以选区内的有效 RGB-D 深度采样拟合。 |
| `visual_only` | 可选布尔值，默认 `true`，传递到 GLB 节点。 |

部件、补丁所引用的曝光须属于冻结路段的 fit 集。平面修补沿用 2.5 cm 深度离群剔除、1.5 cm 平面网格和 3 cm 重投影深度容差。多帧选区的每个三角顶点至少需两帧支持。单帧配置仅要求该帧支持，所以单帧证据较弱。

## GLB 节点与 Godot 资源

- `RoomGeometry` 是结构根节点，`extras` 为空对象。其子节点按房壳、声明顺序的部件、启用的补丁排列。每个子节点均有 `extras.part_id`，值为节点名。即使所有源面都已分配，仍保留无 mesh 的房壳节点于子索引 0。
- 仅 `visual_only=true` 的补丁带有 `extras.visual_only: true`。其他节点省略该字段。补丁属于新增几何，源三角面的互斥分配只涉及房壳和提取部件。
- 有拆件时，`route.tres` 的 `metadata/part_views` 将名称映射至 `[时间戳, Transform3D, Vector4]`。存在 `DiningTabletop` 时，同时保留 `metadata/tabletop_view`。旧配置的桌面位于子索引 1，首次导出的 `room.tscn` 与示例逐字节相同。
- `selection=None` 继续读取 `examples/arkit_room/selection.json`。旧 `tabletop` 与 `screen` 会先转换为同样的部件和补丁，再执行公共导出流程。

## 单测

在仓库根目录执行，退出码为 0。

```sh
export PYTHONDONTWRITEBYTECODE=1
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest discover -s playlatch/tests
```

完整输出

```text
................................................
----------------------------------------------------------------------
Ran 48 tests in 0.311s

OK
```

## 41069021 回归

两次导出均通过模块 CLI 运行。检查从生成的 GLB 读取子节点顺序与 `extras`，从 `POSITION` 访问器独立统计面数，并读取已评审的 `screen-trial` GLB 对照三个网格的所有顶点属性。脚本另核对继承场景、视角元数据、两份 GLB 的文件内容与临时目录清理。正式结果目录全程只读。退出码为 0。

<details>
<summary>完整复跑命令（仓库根目录）</summary>

```sh
export PYTHONDONTWRITEBYTECODE=1
"${TMPDIR%/}/playlatch-repair-venv/bin/python" - <<'PY'
import json
from pathlib import Path
import numpy as np
import subprocess
import sys
from tempfile import TemporaryDirectory
from playlatch.authoring.glb import array, load_glb

trial = Path("outputs/playlatch/route-trial/41069021")
reference = "playlatch/reference/arkit_41069021_selection.json"
prior = json.loads((trial / "room-review/checks.json").read_text())["candidate"]
expected = [("RoomShell", {"part_id": "RoomShell"}), ("DiningTabletop", {"part_id": "DiningTabletop"}),
            ("ObservedScreen", {"part_id": "ObservedScreen", "visual_only": True})]
review, previous_bytes = load_glb(trial / "screen-trial/generated" / prior["glb"])
with TemporaryDirectory(prefix="wp-1a-") as temp:
    results = []
    for label, args in (("legacy", []), ("declarative", ["--selection", reference])):
        project = Path(temp) / label
        run = subprocess.check_output([sys.executable, "-m", "playlatch.authoring.export_route_room",
                                      trial / "first", trial / "raw", project, "--repair", *args], text=True)
        print(label, run.strip(), flush=True)
        result = json.loads(run)
        results.append(result)
        gen = project / "generated"
        doc, binary = load_glb(gen / result["glb"])
        nodes = [doc["nodes"][i] for i in doc["nodes"][0]["children"]]
        actual = [(n["name"], n["extras"]) for n in nodes]
        print("GLB children", json.dumps(actual), flush=True)
        assert actual == expected
        counts = {}
        for n in nodes:
            pos = doc["meshes"][n["mesh"]]["primitives"][0]["attributes"]["POSITION"]
            counts[n["name"]] = len(array(doc, binary, pos)) // 3
            old = next(node for node in review["nodes"] if node["name"] == n["name"])
            attrs = doc["meshes"][n["mesh"]]["primitives"][0]["attributes"]
            old_attrs = review["meshes"][old["mesh"]]["primitives"][0]["attributes"]
            assert attrs.keys() == old_attrs.keys()
            for key in attrs:
                np.testing.assert_array_equal(array(doc, binary, attrs[key]), array(review, previous_bytes, old_attrs[key]))
        assert counts == result["faces"] == prior["faces"]
        print("PASS: POSITION, NORMAL and COLOR_0 match all three reviewed meshes")
        route = next(gen.glob("route-*.tres")).read_text()
        assert "metadata/tabletop_view = " in route and "metadata/part_views = " in route
        assert (project / "room.tscn").read_bytes() == Path("examples/arkit_room/room.tscn").read_bytes()
    assert results[0]["glb"] == results[1]["glb"]
    assert (Path(temp)/"legacy/generated"/results[0]["glb"]).read_bytes() == (Path(temp)/"declarative/generated"/results[1]["glb"]).read_bytes()
    print("PASS: both GLBs byte-identical; face counts match the frozen review; views and inherited tabletop binding present")
assert not Path(temp).exists()
print("PASS: both temporary exports removed")
PY
```

</details>

完整输出

```text
legacy {
  "glb": "room-819efa863aea1926a3ec.glb",
  "mesh_sha256": "3ace2fbd337dd573abb2379bd248a17a7422fd339f0bfdebab64186105eae2f9",
  "frames": 141,
  "faces": {
    "RoomShell": 23949,
    "DiningTabletop": 51,
    "ObservedScreen": 54
  },
  "export_s": 6.793
}
GLB children [["RoomShell", {"part_id": "RoomShell"}], ["DiningTabletop", {"part_id": "DiningTabletop"}], ["ObservedScreen", {"part_id": "ObservedScreen", "visual_only": true}]]
PASS: POSITION, NORMAL and COLOR_0 match all three reviewed meshes
declarative {
  "glb": "room-819efa863aea1926a3ec.glb",
  "mesh_sha256": "3ace2fbd337dd573abb2379bd248a17a7422fd339f0bfdebab64186105eae2f9",
  "frames": 141,
  "faces": {
    "RoomShell": 23949,
    "DiningTabletop": 51,
    "ObservedScreen": 54
  },
  "export_s": 7.867
}
GLB children [["RoomShell", {"part_id": "RoomShell"}], ["DiningTabletop", {"part_id": "DiningTabletop"}], ["ObservedScreen", {"part_id": "ObservedScreen", "visual_only": true}]]
PASS: POSITION, NORMAL and COLOR_0 match all three reviewed meshes
PASS: both GLBs byte-identical; face counts match the frozen review; views and inherited tabletop binding present
PASS: both temporary exports removed
```

## WP-1B 接续边界

碰撞生成器可用 `extras.part_id` 寻址，并跳过 `extras.visual_only == true` 的补丁。该字段缺省只表示没有视觉专用标记，碰撞形状及可用性仍需由下游判定。此次验证覆盖 GLB 与序列化的 Godot 资源，未执行新的 Godot 画面回放。已有房间的发布逻辑保留作者编辑的 `room.tscn` 和外层材质；若后续改名、删除或重排部件，应在重开测试中核对外层节点绑定。

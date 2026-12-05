# WP-3E 交接报告

Polycam Raw 和 `transforms.json` + depth 已接入 `freeze`、`score`、`pick-room`、`export-room`、`transfer-room`、`revise-room`。六条命令均支持自动识别和显式 `--format polycam`。输入可以是目录，也可以是平铺或只有一层外包目录的单采集 ZIP。目录结构及可运行示例见 [PlayLatch README](../../playlatch/README.md#polycam-raw-and-transformsjson-input)。

## 采集约定

- Polycam Raw 按文件名配对 RGB、深度与相机。优先使用对应的 corrected 图像及其标定。深度为 16 位毫米值，零表示缺测。存在 confidence 时，冻结、评分、选区和导出使用等级 2，匹配和修订读取全部正深度。
- OpenGL 相机使用 `diag(1,-1,-1,1) @ inv(cam_to_world)` 得到核心所需的 OpenCV 外参。输入为 OpenCV 相机时只取逆矩阵。Raw 保留 ARKit 的 Y-up 世界坐标。通用输入采用 Nerfstudio 的 Z-up 世界坐标，导出 glTF 时映射为 `(x,z,-y)`。
- 输出网格按首个注册帧的宽高比确定，长边上限为 640 像素，以控制冻结时同时载入多个 RGB-D 帧的内存开销。主点和焦距随分辨率缩放。非方形像素绕主点校正，RGB 使用双线性采样，深度与置信度使用最近邻采样。路线保存每个 review 帧校正后的内参。
- `transforms.json` 支持逐帧覆盖标定、深度比例和相机约定。时间戳单位为秒。缺失时间戳时，在已知帧之间插值，两端或全缺失时按 30 Hz 推算。冻结最多选择 80 个 fit 帧，保留连续的独立 review 区间。

## 验收结果

测试在临时目录生成实际的 JSON、JPEG、16 位深度 PNG、置信度 PNG 和 ZIP。以下为两组文件夹样本各自经过实际 `freeze` 和 `score` 的结果。重投影列为两处标定像素反投影至世界坐标、再投影至下一帧的最大误差。此次未使用现场 iPhone 实拍样本。

| 输入 | 最大重投影误差（px） | Fit / review 帧 | 融合网格面数 | 命中且正确的预测射线 |
| --- | ---: | ---: | ---: | ---: |
| Polycam Raw | 3.178 × 10⁻¹⁴ | 15 / 3 | 1,416 | 1,215 |
| transforms.json + depth | 3.178 × 10⁻¹⁴ | 5 / 3 | 1,420 | 1,208 |

Raw 闭环中，`SelectionSession` 预览、保存和实际导出得到相同的选区面数。对导出的 GLB 改名并删除原 part ID 后，R 返回 `matched_unique` 并成功发布。将选区与房间外壳合并后，M 返回 `rejected_overscope`，写出报告并保留原布局。此项测试将匹配阶段的置信度全部降为零，验证匹配和修订确实能读取未过滤的深度。通用格式测试另行核对非方形像素的 RGB/深度条纹位置、跨分辨率内参和实际 Godot 房间导出。

### 任务卡指定测试

在仓库根目录运行，设置 `PYTHONDONTWRITEBYTECODE=1`。可选依赖 `skimage` 和 `fast_simplification` 均已载入。终端结果如下。

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_polycam_adapter playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic
```

```text
./private/tmp/playlatch-region-deps/skimage/measure/_marching_cubes_lewiner.py:237: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
As an alternative, you can create a new view using np.reshape (with copy=False if needed).
  ar.shape = shape
/private/tmp/playlatch-region-deps/skimage/measure/_marching_cubes_lewiner.py:213: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
As an alternative, you can create a new view using np.reshape (with copy=False if needed).
  faces.shape = -1, 3
........................
----------------------------------------------------------------------
Ran 25 tests in 9.772s

OK
```

移除额外依赖路径后，`HAS_MESH = False`。此时通过核心 `fuse_depth` 的四面体提面生成网格，继续验证 picker、导出、匹配和修订。最终结果如下。

```sh
env -u PYTHONPATH "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_polycam_adapter
```

```text
.....
----------------------------------------------------------------------
Ran 5 tests in 0.343s

OK
```

### 文件范围与 Git 核验

本工作包只写入任务卡列出的七个 Owned Files。对共享 CLI 的修改仅扩展六条指定命令的格式路由，同时保留并发工作包已有的 `upgrade-room` 格式范围。`open-room` 保持原行为。

执行 `git diff playlatch/core/` 后，共享工作树确有其他工作包的差异。为便于核对，以下摘录全部文件头及相应状态。第一条状态检查时已有 `room_transfer.py` 修改和未跟踪的 `room_upgrade.py`，执行期间另见 `room_export.py` 变化。本工作包对核心目录的写入为零。

```text
$ git diff playlatch/core/ | rg '^diff --git'
diff --git a/playlatch/core/room_export.py b/playlatch/core/room_export.py
diff --git a/playlatch/core/room_transfer.py b/playlatch/core/room_transfer.py
$ git status --short -- playlatch/core/
 M playlatch/core/room_export.py
 M playlatch/core/room_transfer.py
?? playlatch/core/room_upgrade.py
```

`git diff --check` 退出码为 0，无输出。

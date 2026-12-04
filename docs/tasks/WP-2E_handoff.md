# WP-2E 交接报告

TUM RGB-D 已接入六个房间命令。`freeze`、`score`、`pick-room`、`export-room`、`transfer-room` 和 `revise-room` 均支持 `--format auto|arkit|tum`，默认自动识别，位置参数顺序保持兼容。完整依赖环境下，指定的 21 个测试全部通过。

## 实现与输入约定

- `playlatch/adapters/tum_rgbd.py` 读取解压目录、平铺或单根目录的 gzip tar 归档，也接受包含归档的目录。每次打开归档时顺序解包至临时目录，在源或拾取器关闭时清理。
- 每个 RGB 时间戳分别匹配 20 ms 内最近的深度和位姿。传给核心的是求逆后的世界到相机矩阵、米制光轴深度以及相对于首个 RGB 时间戳的秒数。冻结阶段只解码拟合帧，评分阶段校验原始输入和冻结产物的 SHA-256。
- `intrinsics.json` 可覆盖内参、畸变、深度比例和世界坐标变换。默认按名称识别 Freiburg 1/2/3，其余使用缩放至输入尺寸的 ROS 针孔参数。为了满足现有 Godot 导出器的方形像素要求，非方形内参和有畸变的输入统一校正至方形像素网格。RGB 用双线性采样，深度用最近邻采样。
- `playlatch/adapters/__init__.py` 实现格式识别和按需加载。`playlatch/cli.py` 将六条命令分派至对应入口。`playlatch/README.md` 包含归档和选择文件的使用示例。导出和修订均复用现有核心及 `examples/arkit_room` 模板，房间标识使用 `tum-` 前缀。

## 实测结果

| 项目 | 结果 |
| --- | --- |
| 合成 TUM 目录 | 真实 PNG 和索引覆盖时间容差、四元数求逆、相机平移、RGB 通道顺序、零深度、默认及自定义标定。拾取器保存的选区与导出面数一致，GLB 匹配返回 `matched_unique`，修订成功发布。 |
| 真实 Freiburg1 归档 | 从 `outputs/playlatch/freiburg1-room/source/room.tgz` 注册 1,362 帧，分辨率 640 × 480。 |
| 前 3 秒重投影 | 遍历全部 90 对相邻帧，47 对通过核心的“至少 20 个轨迹且中位误差 ≤ 2 px”判定。各对中位误差的中位数为 1.917 px。 |
| 前 3 秒冻结、评分与导出 | 31 个拟合帧、3 个留出评分帧，导出的房间外壳有 10,166 个三角面。57,600 条网格射线中有 45,207 条具备实测深度，41,526 条命中预测与实测深度之差在 0.1 m 以内。 |

核心对抽样拟合帧另做了 19 次重投影检查，其中 6 次通过。该窗口只有一个可评分的秒区间，无法据此评估跨秒风险排名。真实数据的冻结、评分和房间产物均写入临时目录。

## 验证记录

运行时设置了 `PYTHONDONTWRITEBYTECODE=1`，避免在工作区写入字节码。任务卡指定命令的退出状态为 0。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_tum_adapter playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic
```

```text
sFreiburg1: 1362 registered frames, 47/90 adjacent pairs passed, median of pair medians 1.917 px
....................
----------------------------------------------------------------------
Ran 21 tests in 3.858s

OK (skipped=1)
```

指定 venv 缺少 `scikit-image` 与 `fast-simplification`，因此跳过真实冻结测试。合成闭环在该环境下使用核心的四面体提取器。将已有的两项依赖加入本次进程的导入路径后，重新运行相同测试，合成和真实数据均执行了实际的 `freeze` 与 `score`，退出状态为 0。

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_tum_adapter playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic
```

```text
/private/tmp/playlatch-region-deps/skimage/measure/_marching_cubes_lewiner.py:237: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
As an alternative, you can create a new view using np.reshape (with copy=False if needed).
  ar.shape = shape
/private/tmp/playlatch-region-deps/skimage/measure/_marching_cubes_lewiner.py:213: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
As an alternative, you can create a new view using np.reshape (with copy=False if needed).
  faces.shape = -1, 3
Freiburg1 first 3 s: 31 fit, 3 review, 10166 faces, 6/19 fit checks passed, 45207/57600 measured rays, 41526 correct hit-only predictions
.Freiburg1: 1362 registered frames, 47/90 adjacent pairs passed, median of pair medians 1.917 px
....................
----------------------------------------------------------------------
Ran 21 tests in 23.755s

OK
```

| 检查命令 | 结果 |
| --- | --- |
| `git diff playlatch/core/` | 无输出，退出状态 0 |
| `git diff --check` | 无输出，退出状态 0 |

本工作包的仓库写入限于任务卡列出的七个文件。工作区中另有 WP-2D 的改动。

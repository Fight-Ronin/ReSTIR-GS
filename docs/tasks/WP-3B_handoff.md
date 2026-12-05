# WP-3B 交接报告

房间预览现在可用 **1–4** 或 `review.set_style(0..3)` 在同一视角切换四种画风。ARKitScenes 和 TUM 的 `freeze` 均支持独立或组合使用 `--complete-holes` 与 `--smooth N`。Godot 4.7.2 已在真实 41069021 导出包上通过无头导入、着色器语法及运行时切换检查。当前会话无法获取 GPU 帧，四种画风的实际像素差异仍待验证。

## 房间预览

| 按键 | HUD 名称 | 实现 |
| --- | --- | --- |
| 1 | Clean PBR | 默认隐藏相机下的全屏 quad。切回时恢复原环境资源、方向光颜色及能量。 |
| 2 | Cel / Toon | 四阶亮度、饱和度提升及 Sobel 墨线。用逆投影将深度还原为视空间位置，用相邻位置差分的叉积求法线。跳过背景像素的描边。 |
| 3 | Painterly / Kuwahara | 半径 2 的四个重叠象限各采样 3×3 像素，输出 RGB 总方差最小象限的均值，并施加暖色与轻微纸纹。 |
| 4 | Retro PS1 / Lo-Fi | 192 行虚拟像素、4×4 Bayer 抖动、每通道 16 级及基于视空间深度的距离雾。 |

四种预设共用相机下的一个网格和一个单 pass shader。quad 使用 reversed-Z 近裁剪面。环境、方向光和 quad 均属于预览场景。模板导出按文件是否存在复制脚本和 shader，合成最小模板也通过了导出及核心 AST 边界检查。

测试将 41069021 导出至仓库外的临时目录，逐字节核对两个新资源，在包装场景的 `DiningTabletop` 上添加带碰撞形状的 `Area3D`，再用真实 `revise_room` 发布一次匹配修订。Godot 加载修订后的 `review.tscn`，依次通过脚本和按键选择全部四种画风。每次均核对 HUD 名称、quad 可见性、shader 参数、同一份 `tabletop.tres`、修订网格与触发器路径、碰撞体、形状和触发器监听状态。

## 渲染验证范围

引擎版本为 `4.7.2.stable.official.ed1daf0bf`。无头模式使用 dummy 驱动，引擎成功解析实际 shader 并反射出 `style` uniform。独立的负对照在临时 shader 中引用未声明的标识符，同一驱动报告了 `SHADER ERROR: Unknown identifier`。正式资源的导入和运行日志中没有着色器或 GDScript 错误。macOS 系统证书存储的启动诊断单独识别。

非无头 Metal 和 Vulkan 启动均在 macOS AppKit 注册应用时收到 SIGABRT。Mobile、Forward+ 的独立设备探针也均在加载房间之前退出。此次没有截图或像素统计。可用图形会话中的 `test_rendered_styles` 会在固定 tabletop 视角隐藏 HUD，逐风格检查画面亮度变化范围、同光照下启停后处理的差异，以及四种画风间全部六组平均绝对 RGB 差异。

## 冻结与补色

`freeze.json` 的可选 `completion` 中，`synthesized_faces` 对应简化前的提面结果。颜色计数对应实际写入 `mesh.npz` 的最终面。测试重新采样最终面心，核对已有观测的每个颜色及剩余灰色回退面数。

| 三视角抛物面圆洞 | 补全体素 | 新生成面 | 初始缺色面 | 重投影恢复 | 最终回退 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 仅平滑 2 轮 | 0 | 0 | 0 | 0 | 0 |
| 仅补洞 | 50 | 32 | 24 | 24 | 0 |
| 补洞并平滑 2 轮 | 50 | 32 | 24 | 24 | 0 |

三组均计入 8,484 个实测体素和 3,406 个自由空间体素。在相同合成输入上与基线提交 `d495b6d` 的 `freeze_route` 比较，默认参数生成的 `mesh.npz`、`prediction.npz` 和 `freeze.json` 均逐字节相同。CLI 测试将 `--complete-holes --smooth 6` 经过两个实际适配器传至核心入口，负数在调度前返回退出码 2。

另用真实 41069021 原始采集运行 `freeze --complete-holes --smooth 2`，再从此次冻结产物执行 `export-room --repair`。395 个 fit 帧产生 147,199 个原始面，其中 4,991 个面来自补洞，填充 8,663 个体素。简化后 23,999 个面中有 1,010 个缺色，重投影恢复 434 个，扩散恢复 566 个，剩余 10 个使用回退色。导出包位于临时目录 `/private/tmp/wp3b-freeze-XRpv9q/room`，包含 141 帧路线、45 面的可编辑桌面与 54 面的修补屏幕。

## 验证记录

命令在仓库根目录运行，设置 `PYTHONDONTWRITEBYTECODE=1`。下列为终端摘要。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_style playlatch.tests.test_cli
```

```text
Ran 22 tests in 17.362s

OK (skipped=3)
```

裸虚拟环境缺少可选重建依赖，跳过一次合成冻结检查。另两项为图形设备子测试。补充依赖后重跑，合成冻结及真实房间的无头检查均执行。

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest -v playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_style playlatch.tests.test_cli
```

```text
Ran 22 tests in 18.008s

OK (skipped=2)
```

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps bash playlatch/checks/smoke_baseline.sh
```

```text
Ran 91 tests in 201.992s

OK (skipped=4)
```

其中两项为图形设备检查，两项为原有的拾取器浏览器测试，因为默认 PATH 中没有 Node.js。使用本机已有的 Node.js v24.22.3 单独补跑拾取器两项测试。

```sh
PATH="/Applications/ChatGPT.app/Contents/Resources:$PATH" "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_wp2c_trial.PickerBrowserTests
```

```text
Ran 2 tests in 0.155s

OK
```

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.check_room_transfer
```

```text
Blender 5.3.0 Godot 4.7.2.stable.official.ed1daf0bf
PASS 15/15 perturbations, both methods verified in Godot.
```

```sh
git diff --check
```

退出码 0，无输出。新建文件另行检查了行尾空白及文件末尾换行。本次仓库改动共 14 个文件，全部列于任务卡 Owned Files。

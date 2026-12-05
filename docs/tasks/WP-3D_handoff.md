# WP-3D 交接报告

真实 41069021 房间已在 Godot `4.7.2.stable.official.ed1daf0bf` 中完成导出、修订和冷重开验证。新导出的独立项目自动启用底部的 **PlayLatch** 面板。在面板中确认拆件 `DiningTabletop` 后，新的 Godot 进程加载同一个 `room.tscn`，运行时待确认数从 **1 降到 0**，诊断列表为空。

## 使用工作台

- 打开导出项目，展开底部 **PlayLatch**。状态栏显示房间 ID 和当前修订哈希的前 12 位。初始房间显示 `v1 initial room`。**Refresh** 从磁盘重读当前布局、清单和确认记录。
- 每行列出部件名、匹配状态、接收节点名和判定原因。待确认拆件和跨姿态件可点击 **Confirm**。成功后出现 **Confirmed**。越界合件和未解析件显示 **Blocked** 及原因。
- 在 **3D preview** 中选择 Clean PBR、Cel / Toon、Painterly / Kuwahara 或 Retro PS1 / Lo-Fi。后三项将房间随附的后处理 shader 应用到编辑器第一个 3D 视口。切回 Clean PBR 或卸载插件会移除预览网格。
- 选择 v2 GLB、selection JSON、原始采集目录，以及能导入 `playlatch` 的 Python 解释器，点击 **Revise from GLB...**。命令同步执行，完成后面板刷新。发布成功会触发 Godot 文件系统扫描。退出码 1 且 CLI 返回阻塞报告时，面板展示该次尝试的报告、活动版本和候选版本。点击 **Refresh** 可返回活动版本的部件列表。

## 交付与互通

变更位于任务卡列出的六个文件。导出器仅在模板包含 `addons/playlatch/` 时递归复制，并在暂存项目缺少 `[editor_plugins]` 时添加启用配置。重导出沿用已有项目保留作者资源的发布规则。核心 AST 边界及无插件最小模板测试均通过。

面板按 `generated/layout.tscn` 的根节点读取房间 ID、活动清单和确认存储路径。缺省路径是 `user://playlatch_repairs/<经过 validate_filename 的 room_id>.json`。确认时重读活动清单和已有记录，再通过同目录临时文件和重命名提交 JSON 数组。记录使用清单中的接收节点索引，显示时才转换为节点名。

| 验证场景 | 实测结果 |
| --- | --- |
| 导出和导入 41069021 | 三个插件文件与模板逐字节相同。项目启用插件。初始及修订后的无头导入均无脚本、资源或解析错误。 |
| 真实拆件及冷重开 | `matched_split` 显示两个接收节点。点击确认及重复确认后，默认存储中只有一条 `confirmed_split`。新进程加载房间，待确认列表和诊断列表均为空。 |
| 真实越界合件 | 面板执行真实 CLI，收到退出码 1 并显示此次 `rejected_overscope` 的原因。活动布局逐字节保持一致，原拆件确认仍有效。 |
| 构造的跨姿态及拦截清单 | 自定义路径写入一条 `confirmed_relocated`，既有记录得到保留。`rejected_overscope` 和 `unresolved` 均显示告警，只有跨姿态件可确认。损坏的确认文件保持原内容。 |
| 编辑器停靠、画风与重新导入 | 从真实编辑器控件树驱动面板。三个风格分别产生 shader 参数 1、2、3，切回 Clean PBR 后预览网格消失。编辑器执行修订后自动生成新 GLB 的导入文件，随后可直接冷开房间。 |

拆件互通使用了真实运行时和独立进程。跨姿态用例验证面板的记录格式、拒绝路径与幂等性。画风检查覆盖编辑器控件、材质参数及节点生命周期。受当前会话的图形设备限制，未验证实际渲染像素。

## 验证命令

在仓库根目录设置 `PYTHONDONTWRITEBYTECODE=1`。导出、修订、引擎导入缓存和测试用确认文件均位于仓库外的临时目录。Godot 日志检查允许本机 macOS 证书存储的启动诊断。

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_editor_plugin playlatch.tests.test_arkit_room_play
```

```text
........
----------------------------------------------------------------------
Ran 8 tests in 41.577s

OK
```

```sh
git diff --check
```

退出码 0，无输出。

补充回归使用本机已有的可选重建依赖。

```sh
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_selection playlatch.tests.test_room_revise playlatch.tests.test_room_style
```

```text
Ran 25 tests in 39.770s

OK (skipped=2)
```

两项跳过分别为 Mobile 和 Forward+ 的像素检查。单独以详细模式复跑，两个图形设备探针均以 Godot 退出码 -6 结束。

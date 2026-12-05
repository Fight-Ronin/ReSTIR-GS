# WP-2C-ux 交接

导出或修订房间后，运行 `python -m playlatch open-room "$room"` 即可预览。命令先检查 `project.godot` 和 `room.tscn`，再执行 Godot 的 `--headless --import`。导入成功后默认启动预览，`--editor` 启动编辑器，`--import-only` 在导入后退出。导入失败时直接返回 Godot 的退出码。

可执行文件按 `--godot PATH`、环境变量 `GODOT`、仓库本地 Godot、系统 `PATH` 的顺序查找。显式路径无效会报错退出。README 和 WP-2C 试验手册已更新，两份文档中的 4 个本地链接均已核对。

## 真实房间导入

使用捕获 41069021 的 `first` 和 `raw` 向临时目录导出房间，将子进程的 `HOME` 设到临时目录，清除 `GODOT` 后运行 `open-room --import-only`。CLI 自动找到仓库本地 Godot，导入并生成了 883,298 字节的场景缓存。独立复核结果如下。

```text
export-room exit 0
open-room exit 0
.godot/imported/room-61e81e858eed3949b36c.glb-cc689239ed2a25727efe9bd223077fa9.scn 883298 bytes
```

预览和编辑器的启动参数、调用顺序以及导入失败时停止启动的行为由模拟子进程验证。失败用例中，导入返回 7，CLI 同样返回 7，子进程调用次数为 1。

## 验证记录

首次运行因 Node.js 不在 `PATH` 而跳过了 2 个浏览器用例。将本机已有的 Node.js 加入 `PATH` 后重跑，22 项全部通过，退出码为 0。以下为完整重跑输出。

```sh
export PYTHONDONTWRITEBYTECODE=1
export PATH="/Applications/ChatGPT.app/Contents/Resources/cua_node/bin:$PATH"
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_cli playlatch.tests.test_wp2c_trial
```

```text
................127.0.0.1 - - [04/Dec/2026 19:05:40] "GET / HTTP/1.1" 200 -
127.0.0.1 - - [04/Dec/2026 19:05:40] "POST /api/shutdown HTTP/1.1" 200 -
...Picker shutdown (socketpair): 200 JSON, serve_forever returned
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTable
scene_a_42445991 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_a_42445991: Both v1 projects and Blender revisions ready.
Blender 5.3.0 (hash 02f0899d78e3 built 2026-11-10 01:31:21) generated revisions for DiningTabletop
scene_b_41069021 v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene_b_41069021 v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
scene_b_41069021: Both v1 projects and Blender revisions ready.
..scene: Both v1 projects ready. Blender unavailable; create the revisions manually or set BLENDER.
scene v2_split: matched_split, published=True, split confirmation=True, active layout updated
scene v2_merge: rejected_overscope, published=False, split confirmation=False, active layout preserved
.
----------------------------------------------------------------------
Ran 22 tests in 38.305s

OK
```

```sh
git diff --check
```

退出码为 0，无输出。

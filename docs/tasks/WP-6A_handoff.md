# WP-6A handoff

The Godot collision script now enables vertex-color albedo only on the named `PlayLatchVertexColor` material. Ordinary revisions preserve the captured finish on untouched room-shell meshes. The existing revision tests exercise this with Blender and Godot on capture 41069021.

`doctor` reports Python, the five core packages, repair and video packages, the depth model, and executable paths. Its default exit status checks core packages. Strict mode also requires the optional packages, model, Godot and Blender. Node is informational in both modes.

`upgrade-room --library-dir DIR` combines explicit candidates with discoveries for selected physical parts, including legacy ARKit tabletop selections. `rebake-parts` checks the 64-pixel and one-view minima before opening the capture. The CLI tests cover these paths, package metadata and diagnostic exit codes. The pipeline README includes usage examples.

## Required verification

The prescribed command ran all four modules, including the original zero-spill assertions. All 43 tests passed with zero skips.

```sh
export PYTHONDONTWRITEBYTECODE=1
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_revise playlatch.tests.test_cli playlatch.tests.test_phase2_frontends playlatch.tests.test_core_scene_agnostic
```

```text
...........................................
----------------------------------------------------------------------
Ran 43 tests in 64.045s

OK
```

`git diff --check` exited 0 with empty output.

## Full suite

Discovery ran 187 tests and exited 0. It reported four skips. The two browser tests passed separately with Node on `PATH`. The two Godot rendered-style subtests require a display and rendering device and remain unverified here. Headless room import, style switching, revisions and the textured upgrade passed.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/private/tmp/playlatch-region-deps \
    "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest discover -s playlatch/tests -v
```

```text
----------------------------------------------------------------------
Ran 187 tests in 357.996s

OK (skipped=4)
```

Both browser checks ran with Node.js v24.22.3 on the test runner's search path.

```sh
PYTHONDONTWRITEBYTECODE=1 PATH="/Applications/ChatGPT.app/Contents/Resources/cua_node/bin:$PATH" \
    "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest -v playlatch.tests.test_wp2c_trial.PickerBrowserTests
```

```text
test_unsaved_confirmation_and_inflight_save (playlatch.tests.test_wp2c_trial.PickerBrowserTests.test_unsaved_confirmation_and_inflight_save) ... ok
test_wand_clicks_and_manual_editing (playlatch.tests.test_wp2c_trial.PickerBrowserTests.test_wand_clicks_and_manual_editing) ... ok

----------------------------------------------------------------------
Ran 2 tests in 0.159s

OK
```

A separate run of `playlatch.tests.test_room_style.RoomStyleTests.test_rendered_styles` reproduced both display skips.

```text
  test_rendered_styles (playlatch.tests.test_room_style.RoomStyleTests.test_rendered_styles) (method='mobile') ... skipped 'mobile display/device unavailable (Godot exit -6)'
  test_rendered_styles (playlatch.tests.test_room_style.RoomStyleTests.test_rendered_styles) (method='forward_plus') ... skipped 'forward_plus display/device unavailable (Godot exit -6)'
```

## Installed wheel

Built a non-editable wheel with setuptools 80.9.0 from a temporary copy of the sources. Installed it with pip using `--no-index --no-deps --target` and the existing Python environment. From outside the checkout, the probe verified both frontend imports, compared each listed installed asset byte-for-byte with its source, read the wheel's extras and ran the installed CLI. The probe exited 0.

```text
Built and installed playlatch-0.1.0-py3-none-any.whl
Imported playlatch.frontends.segment and playlatch.frontends.candidate_providers from the wheel
examples/arkit_room/addons/playlatch/panel.gd
examples/arkit_room/addons/playlatch/plugin.cfg
examples/arkit_room/addons/playlatch/plugin.gd
examples/arkit_room/room_postprocess.gdshader
examples/blender_addon/README.md
examples/blender_addon/playlatch_bridge.py
Provides-Extra: repair, video, all
Installed python -m playlatch doctor --json exited 0 (ok=true)
```

## Environment diagnostics

The repair virtual environment supplies the five core packages. The existing repair dependency directory and local Node executable were added to the search paths for this strict check. It exited 0.

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/private/tmp/playlatch-region-deps \
    PATH="/Applications/ChatGPT.app/Contents/Resources/cua_node/bin:$PATH" \
    "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch doctor --strict
```

```text
[OK]       python               3.13.13 /var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-repair-venv/bin/python
[OK]       numpy                2.5.5
[OK]       cv2                  5.1.0.95
[OK]       PIL                  13.0.0
[OK]       scipy                1.18.1
[OK]       trimesh              5.2.2
[OK]       skimage              0.26.0
[OK]       fast_simplification  0.2.0
[OK]       pycolmap             4.2.1
[OK]       onnxruntime          1.32.0
[OK]       mono_model           /Users/henry/.cache/playlatch/depth_anything_v2_vits.onnx (99060839 bytes)
[OK]       godot                4.7.2.stable.official.ed1daf0bf /Users/henry/Documents/ReSTIR-GS/outputs/tools/Godot.app/Contents/MacOS/Godot
[OK]       blender              /Applications/Blender.app/Contents/MacOS/Blender
[OK]       node                 /Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node
```

Running the same interpreter with `-B -S -m playlatch doctor` hid the site packages. It marked all five core packages `[MISSING]` and exited 1.

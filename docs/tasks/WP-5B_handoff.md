# WP-5B handoff

The Godot panel restores all seven fields from the room’s preferences. On first open, it reads the exported README for existing selection and capture paths and detects the Python interpreter. Revise and Upgrade save the fields atomically before validation. Closing the panel also saves edits, so a user can resume an unfinished revision.

In Blender, setting **Room Dir** and clicking **Import Installed Room GLB** fills the available selection, capture, format, and Python fields. **Auto-Fill from Room** repeats detection and reports the number of fields changed. Both actions preserve explicit overrides.

## Verification

Ran the following from the checkout root with `PYTHONDONTWRITEBYTECODE=1`. All 16 tests passed, with no skips. The Godot 4.7.2 tests exercised shell-quoted paths, interpreter precedence, both action buttons, and preference restoration in fresh processes. The Blender 5.3.0 tests exercised room-only import, manual auto-fill, preservation of overrides, and GLB export without panel settings in scene extras.

```sh
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_editor_plugin playlatch.tests.test_blender_addon
```

Exit code 0. Combined output follows.

```text
................
----------------------------------------------------------------------
Ran 16 tests in 47.118s

OK
Published room-065c182aa5f6c7d8769e.glb; transfer-a979bff9f55172835395.json; matched_unique, 51 faces
Godot 4.7.2.stable.official.ed1daf0bf; cold import and reopen: 0 errors; EditedTable uses res://tabletop.tres
Imported room-819efa863aea1926a3ec.glb: 3 meshes, 3 part_id tags; v2.glb 2,888,824 bytes; EditedTable matched_unique, 51 faces
```

`git diff --check` exited with code 0 and produced no output.

# WP-4B-blender: Blender 4.x / 5.3 PlayLatch Companion Add-on

## Goal
Build a lightweight, single-file installable Blender Companion Add-on (`examples/blender_addon/playlatch_bridge.py`) that provides a native 3D Viewport N-panel (`PlayLatch`) for editing PlayLatch exported rooms (`room-*.glb`), inspecting/tagging `part_id` custom properties, exporting glTF 2.0 `v2.glb` with guaranteed PlayLatch-compatible settings (`export_extras=True`, Y-up), and 1-click publishing back into an installed Godot room via `python -m playlatch revise-room`.

## Owned Files (ONLY touch these files)
- `examples/blender_addon/playlatch_bridge.py` (NEW)
- `examples/blender_addon/README.md` (NEW)
- `playlatch/tests/test_blender_addon.py` (NEW)
- `docs/tasks/WP-4B-blender_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/*`
- `playlatch/cli.py`
- `examples/arkit_room/*`
- `playlatch/README.md` (Head Coach will update docs after parallel merge)

## Technical Specification

### 1. Blender Add-on (`examples/blender_addon/playlatch_bridge.py`)
- Single-file Python add-on with valid `bl_info` (`"blender": (4, 0, 0)`) that cleanly registers and unregisters in both Blender 4.x and Blender 5.3.0 (tested in local `/Applications/Blender.app/Contents/MacOS/Blender`).
- **Scene Properties (`PlayLatchSettings`, `PropertyGroup` attached to `bpy.types.Scene.playlatch`)**:
  - `room_dir`: `StringProperty(subtype='DIR_PATH')` — installed Godot room directory (contains `project.godot`, `room.tscn`, `generated/`).
  - `selection_path`: `StringProperty(subtype='FILE_PATH')` — PlayLatch `selection.json`.
  - `raw_dir`: `StringProperty(subtype='DIR_PATH')` — calibrated RGB-D raw capture directory (or `.tgz`/`.zip`).
  - `v2_glb_path`: `StringProperty(subtype='FILE_PATH')` — output revised GLB path (defaults next to `room_dir` or temp if empty).
  - `python_bin`: `StringProperty(subtype='FILE_PATH', default="python3")` — Python executable with `playlatch` installed.
  - `capture_format`: `EnumProperty` (`auto`, `arkit`, `tum`, `polycam`, default `auto`).
  - `allow_blocked`: `BoolProperty(default=False)` — optional `--allow-blocked` flag for `revise-room`.
  - `last_status`: `StringProperty(default="")` — concise status/summary displayed in the N-panel.
- **Operators**:
  1. `playlatch.import_room_glb` ("Import Installed Room GLB"):
     - Finds the active `generated/room-*.glb` referenced by `room_dir/generated/layout.tscn` (preferring `metadata/playlatch_reference` or `[ext_resource ... id="mesh"]` — pure Python parser, zero dependency on `playlatch` inside Blender's bundled Python!).
     - Imports it via `bpy.ops.import_scene.gltf(filepath=...)` and reports how many mesh objects and `part_id` tags were loaded.
  2. `playlatch.tag_part_id` ("Tag Active Object part_id"):
     - Sets `obj["part_id"] = obj.name` (or user-specified string property `part_id`) on the active/selected mesh object(s), plus optional `visual_only` toggle, so Blender artists can inspect and preserve `extras.part_id` cleanly.
  3. `playlatch.export_v2_glb` ("Export v2 GLB"):
     - Exports the current scene (or selected `RoomGeometry` hierarchy) via `bpy.ops.export_scene.gltf(...)` with:
       - `filepath=bpy.path.abspath(settings.v2_glb_path)`
       - `export_format='GLB'`
       - `export_extras=True` (CRITICAL so `part_id` and `visual_only` survive!)
       - `export_yup=True`
       - `export_apply=True` (bakes modifiers cleanly; guard kwargs via `bpy.ops.export_scene.gltf.get_rna_type().properties` so it stays resilient across Blender 4.x / 5.x API changes!)
     - Updates `settings.last_status` with exported path and byte size.
  4. `playlatch.publish_revision` ("Export & Publish to Godot"):
     - Runs `playlatch.export_v2_glb`, then runs `[python_bin, "-m", "playlatch", "revise-room", room_dir, v2_glb_path, selection_path, raw_dir, "--format", capture_format]` (plus `--allow-blocked` if enabled) via `subprocess.run(..., capture_output=True, text=True)`.
     - Parses the JSON stdout (`published`, `blocked`, `manifest`, `glb`) and updates `settings.last_status` cleanly (e.g. `Published room-<hash>.glb` or `Blocked: DiningTabletop (manifest: ...)`). Never leaves half-written files; surfaces stderr cleanly on failure.
- **UI Panel (`VIEW3D_PT_playlatch`)**:
  - `bl_space_type = 'VIEW_3D'`, `bl_region_type = 'UI'`, `bl_category = 'PlayLatch'`.
  - Displays:
    - Active object `part_id` / `visual_only` inspector & quick "Tag part_id from Name" button.
    - Path fields (`Room Dir`, `Selection JSON`, `Raw Capture`, `v2 GLB`, `Python`, `Format`).
    - Buttons: **Import Installed Room GLB**, **Export v2 GLB**, **Export & Publish to Godot**.
    - Live `last_status` box.
- **Clean pure-Python helpers** (importable outside Blender too for fast unit testing, while guarding `import bpy` cleanly):
  - `find_installed_room_glb(room_dir: Path) -> Path`
  - `build_revise_command(python_bin, room_dir, v2_glb, selection_path, raw_dir, *, capture_format="auto", allow_blocked=False) -> list[str]`

### 2. Documentation (`examples/blender_addon/README.md`)
- Concise guide: Blender 4.x / 5.3 installation (*Edit → Preferences → Add-ons → Install from Disk* -> select `playlatch_bridge.py`), opening an exported room, editing meshes (subdivide/decimate/rename/split/relocate), exporting & publishing back to Godot.

### 3. Automated Real-Blender + Godot Verification (`playlatch/tests/test_blender_addon.py`)
- Pure-Python tests (always run):
  - `find_installed_room_glb` reads `metadata/playlatch_reference` and falls back to `id="mesh"` in `layout.tscn`.
  - `build_revise_command` builds exact expected CLI argv.
- Real Blender headless tests (auto-detect `/Applications/Blender.app/Contents/MacOS/Blender` or `BLENDER` env var or `shutil.which("blender")`; skip cleanly if Blender or local `41069021` trial fixture is absent):
  1. **Register / Unregister + Import + Tag + Export Round-Trip**:
     - Launch real `Blender --background --factory-startup --python ...`
     - Load and `register()` `examples/blender_addon/playlatch_bridge.py`
     - Export a fresh temp 41069021 room, run `bpy.ops.playlatch.import_room_glb()`
     - Verify `RoomShell` and `DiningTabletop` imported with their `part_id` custom properties intact
     - Rename/edit `DiningTabletop` (or add a slight geometry decimate/split AND test `bpy.ops.playlatch.tag_part_id`), run `bpy.ops.playlatch.export_v2_glb()`
     - Verify output `v2.glb` loads cleanly via `playlatch.core.glb.load_glb`, preserves `extras.part_id`, and passes `playlatch.adapters.arkitscenes.match_room_glb` (`matched_unique`)!
  2. **End-to-End `playlatch.publish_revision` Operator -> Godot Cold Reopen**:
     - Inside real Blender, run `bpy.ops.playlatch.publish_revision()` pointing to the repair venv Python and a temp copy of an exported 41069021 Godot room (with `tabletop.tres` override).
     - Verify operator returns `{'FINISHED'}`, `scene.playlatch.last_status` reports `Published`, the new versioned `generated/room-*.glb` and `generated/transfer-*.json` exist with `status == "matched_unique"`, and (when Godot is present) Godot 4.7.2 `--headless --import` imports the published room cleanly with zero errors!
     - Unregister cleanly (`unregister()`).

### 4. Verification Commands
- `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_blender_addon`
- `git diff --check`
- Write `docs/tasks/WP-4B-blender_handoff.md` with exact Blender version, command outputs, and verified metrics.

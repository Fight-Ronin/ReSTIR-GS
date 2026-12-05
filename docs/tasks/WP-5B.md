# WP-5B: Zero-Friction UX Polish (Godot EditorPlugin + Blender Companion Add-on)

## Goal
Eliminate the biggest real-world developer friction points in PlayLatch's Godot and Blender workflows so developers opening an exported room never have to hunt for the right Python venv or re-enter paths every session:
1. **Godot `EditorPlugin` Bottom Panel (`examples/arkit_room/addons/playlatch/panel.gd`)**:
   - Auto-detect a working Python executable (checking saved room config -> `VIRTUAL_ENV/bin/python` -> `$TMPDIR/playlatch-repair-venv/bin/python` -> fallback `"python3"`).
   - Auto-populate `Selection` and `Raw directory` on first open by parsing the exported room's `README.md` reproduction command (`python -m playlatch export-room <frozen> <raw_dir> <room> --selection <selection> ...`) when those paths exist on disk.
   - Persist panel fields (`Python`, `Selection`, `Raw directory`, `v2.glb`, `Candidate GLB`, `Part`, `Heal floor`) per room under `user://playlatch_panel/<room_id>.json` (configurable via `@export var prefs_store_path: String = ""` for isolated testing!) so reopening Godot restores every field immediately.
2. **Blender Companion Add-on (`examples/blender_addon/playlatch_bridge.py`)**:
   - Add a pure-Python helper `detect_room_defaults(room_dir: Path) -> dict` that parses `room_dir/README.md` (with `shlex.split`) to recover `raw_dir`, `selection_path`, and `capture_format` (`--format ...`, defaulting to `"auto"`), plus auto-detects `python_bin` (`VIRTUAL_ENV/bin/python` -> `$TMPDIR/playlatch-repair-venv/bin/python` -> `shutil.which("python3")` or `"python3"`).
   - Add operator `playlatch.autofill_paths` ("Auto-Fill from Room") and call it automatically (only filling currently blank or default `"python3"` fields — never overwriting explicit user edits!) right inside `playlatch.import_room_glb`!
   - Expose the **Auto-Fill from Room** button in `VIEW3D_PT_playlatch` right beside **Import Installed Room GLB**.

## Owned Files (ONLY touch these files)
- `examples/arkit_room/addons/playlatch/panel.gd`
- `examples/blender_addon/playlatch_bridge.py`
- `examples/blender_addon/README.md`
- `playlatch/tests/test_editor_plugin.py`
- `playlatch/tests/test_blender_addon.py`
- `docs/tasks/WP-5B_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/*`
- `playlatch/cli.py`
- `playlatch/README.md`

## Technical Specification

### 1. Godot Panel Auto-Detection & Persistence (`examples/arkit_room/addons/playlatch/panel.gd`)
- Add `@export var prefs_store_path: String = ""` (if empty, default to `"user://playlatch_panel/%s.json" % room_id.validate_filename()` once `room_id` is known).
- Add pure testable helpers on `panel.gd`:
  - `detect_python_executable() -> String`: checks `OS.get_environment("VIRTUAL_ENV").path_join("bin/python")`, `OS.get_environment("TMPDIR").rstrip("/").path_join("playlatch-repair-venv/bin/python")` (and `"/tmp/playlatch-repair-venv/bin/python"`), returning the first existing file, else `"python3"`.
  - `parse_readme_paths(root: String = "res://") -> Dictionary`: reads `root.path_join("README.md")`, locates the ` ```sh ` fenced command line starting with `python -m playlatch export-room`, tokenizes quoted/unquoted POSIX shell arguments cleanly (supporting spaces in paths!), extracts positional `raw_dir` (arg index 5 after `python -m playlatch export-room <frozen> <raw_dir> <project_dir>`) and `--selection <path>`, resolving relative paths against the checkout/current dir only if they exist on disk (or keeping existing absolute paths verbatim). Returns `{"raw_dir": ..., "selection": ...}` containing only non-empty existing paths.
  - `save_prefs()` and `load_prefs()`: atomically writes/reads JSON dict of `{"Python", "Selection", "Raw directory", "v2.glb", "Candidate GLB", "Part", "Heal floor"}` to `prefs_store_path` (creating parent dirs via `DirAccess.make_dir_recursive_absolute`).
- In `_ready()` / `refresh()`:
  - Keep ALL existing public methods (`refresh`, `build_revise_args`, `build_upgrade_args`, `run_revise`, `run_upgrade_and_revise`, `confirm_pending`, `select_style`, etc.) 100% backward compatible!
  - Populate fields in priority order: saved prefs > `parse_readme_paths` / `detect_python_executable()` > existing defaults.
  - Automatically call `save_prefs()` whenever `Revise from GLB...` or `Upgrade & Publish` is clicked (or when `save_prefs()` is called explicitly).

### 2. Blender Add-on Auto-Fill (`examples/blender_addon/playlatch_bridge.py`)
- Add pure-Python helpers (testable outside Blender):
  - `detect_python_bin() -> str`: checks `os.environ.get("VIRTUAL_ENV")`, `os.environ.get("TMPDIR")` (`playlatch-repair-venv/bin/python`), `/tmp/playlatch-repair-venv/bin/python`, then `shutil.which("python3") or "python3"`.
  - `detect_room_defaults(room_dir: Path) -> dict`: parses `room_dir / "README.md"` fenced `sh` command with `shlex.split` to extract `raw_dir`, `selection_path`, and `capture_format` (`--format arkit|tum|polycam|auto`), resolving relative paths against `Path.cwd()` / parent candidates if needed and returning only paths that exist (plus `python_bin` from `detect_python_bin()`).
- Add operator `PLAYLATCH_OT_autofill_paths` (`bl_idname = "playlatch.autofill_paths"`, `bl_label = "Auto-Fill from Room"`):
  - Fills empty `selection_path`, `raw_dir`, updates `capture_format` if currently `"auto"`, and updates `python_bin` if empty or `"python3"`, reporting how many fields were populated in `settings.last_status`.
- Inside `PLAYLATCH_OT_import_room_glb.execute`:
  - After successful GLB import, silently fill any still-empty `selection_path`/`raw_dir` (and default `"python3"`) from `detect_room_defaults` without overwriting already-set values!
- Keep `_omit_panel_settings` working so NO panel properties leak into exported glTF scene extras!
- Update `examples/blender_addon/README.md` concisely to mention automatic path detection / **Auto-Fill from Room**.

### 3. Verification & Acceptance Criteria
- In `playlatch/tests/test_editor_plugin.py`:
  - Test `parse_readme_paths` (including quoted paths with spaces!), `detect_python_executable`, and `save_prefs()` / `load_prefs()` round-trip across a fresh `panel.gd` instance in Godot 4.7.2 headless.
- In `playlatch/tests/test_blender_addon.py`:
  - Unit test `detect_room_defaults` (ARKit, TUM, Polycam `--format`, quoted paths with spaces) and `detect_python_bin`.
  - Real Blender 5.3.0 test: set ONLY `settings.room_dir`, call `bpy.ops.playlatch.import_room_glb()` / `bpy.ops.playlatch.autofill_paths()`, verify `selection_path`, `raw_dir`, and `python_bin` auto-populate accurately, and verify explicit user overrides are NOT overwritten!
- Run:
  - `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_editor_plugin playlatch.tests.test_blender_addon`
  - `git diff --check`
- Write `docs/tasks/WP-5B_handoff.md` with exact verified outputs.

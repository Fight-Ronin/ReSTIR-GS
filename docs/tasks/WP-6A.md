# WP-6A: Full-Stack Convergence — Collision Regression Fix, Packaging, `doctor`, and CLI Seam Polish

## Goal
Make the entire PlayLatch repository rock-solid, installable, self-diagnosable, and 100% green across all 182+ tests after merging parallel Phase 2 + Video Ingest + Texture Bake 2.0 streams:
1. Fix the 5 `test_room_revise.GodotRevisionTests` regressions introduced by `examples/arkit_room/room_collision.gd` duplicating `"Captured finish"` on untouched `RoomShell` meshes.
2. Complete `pyproject.toml` package discovery, `package-data`, and optional extras (`repair`, `video`, `all`) so non-editable wheel/pip installs include `playlatch.frontends`, `room_postprocess.gdshader`, `examples/arkit_room/addons/playlatch/*`, and `examples/blender_addon/*`.
3. Add `python -m playlatch doctor [--json] [--strict]` for one-command environment diagnostics.
4. Close the remaining CLI seams (`upgrade-room --library-dir DIR` wired to `LocalLibraryProvider`, `rebake-parts --texture-size >= 64` validation) and sync `playlatch/README.md`.

## Owned Files (ONLY touch these files)
- `examples/arkit_room/room_collision.gd`
- `pyproject.toml`
- `playlatch/cli.py`
- `playlatch/README.md`
- `playlatch/tests/test_cli.py`
- `docs/tasks/WP-6A_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/*`
- `playlatch/frontends/*`
- `examples/arkit_room/room_sync.gd`, `examples/arkit_room/room_style.gd`, `examples/arkit_room/addons/*`
- `examples/blender_addon/*`
- `playlatch/tests/test_room_revise.py` (keep its zero-spill invariant untouched!)

## Technical Specification

### 1. Fix `examples/arkit_room/room_collision.gd` Zero-Spill Regression
- In `room_collision.gd` lines 10-17, restricting the vertex-color material activation strictly to `mat.resource_name == "PlayLatchVertexColor"` (the matte vertex-color material created by `playlatch/core/room_upgrade.py` for upgraded low-poly parts and healed floor patches in textured rooms):
  ```gdscript
  if mat is BaseMaterial3D and mat.resource_name == "PlayLatchVertexColor" and mat.albedo_texture == null and not mat.vertex_color_use_as_albedo:
  ```
- This preserves vertex-color rendering for upgraded parts & healed floor patches while NEVER duplicating or mutating `"Captured finish"` on untouched `RoomShell` meshes during ordinary Blender revisions — restoring all 5 `test_room_revise.GodotRevisionTests` passes with zero test edits!

### 2. Complete `pyproject.toml` Packaging & Optional Extras
- In `[project.optional-dependencies]`:
  - Keep `repair = ["pycolmap>=4.2,<5", "scikit-image==0.26.0", "fast-simplification==0.2.0"]`
  - Add `video = ["pycolmap>=4.2,<5", "onnxruntime>=1.18"]`
  - Add `all = ["pycolmap>=4.2,<5", "scikit-image==0.26.0", "fast-simplification==0.2.0", "onnxruntime>=1.18"]`
- In `[tool.setuptools.packages.find]` `include`:
  - Add `"playlatch.frontends"`, `"examples.arkit_room.addons.playlatch"`, and `"examples.blender_addon"` (or `"examples.arkit_room*"`, `"examples.blender_addon"` — verify with `setuptools` or file check that all package data paths resolve!).
- In `[tool.setuptools.package-data]`:
  - Update `"examples.arkit_room"` to include `"*.gdshader"` (and `"addons/playlatch/*.cfg"`, `"addons/playlatch/*.gd"` if not a separate subpackage).
  - Add `"examples.blender_addon" = ["*.py", "README.md"]`.

### 3. Add `python -m playlatch doctor [--json] [--strict]` (`playlatch/cli.py`)
- Add `doctor` subcommand (`--json` to print machine-readable JSON; `--strict` to exit `1` if any optional check fails in addition to core checks).
- Checks to report cleanly (using `importlib.util.find_spec` / `importlib.metadata` — fast, never crashes on missing optional deps!):
  - `python`: executable path and version string (`sys.version.split()[0]`).
  - `core`: `numpy`, `cv2`, `PIL`, `scipy`, `trimesh` (boolean `ok` + version if installed).
  - `optional_repair`: `skimage`, `fast_simplification`.
  - `optional_video`: `pycolmap`, `onnxruntime`, and cached Depth Anything V2 Small ONNX model (`Path.home() / ".cache/playlatch/depth_anything_v2_vits.onnx"` or `PLAYLATCH_MONO_MODEL`, reporting `exists`, `path`, `size_bytes`).
  - `tools`:
    - `godot`: probe via `godot_executable(None)` (catching `ValueError` -> `None`), include path & version if found (optional short timeout `5s`).
    - `blender`: probe `BLENDER` env, `/Applications/Blender.app/Contents/MacOS/Blender`, `shutil.which("blender")`.
    - `node`: probe `shutil.which("node")`.
  - `ok`: `True` iff all `core` dependencies are present (and in `--strict` mode, all optional deps + `godot` + `blender` are present).
  - Return exit code `0` if `ok` else `1`.
  - Human-readable mode prints concise aligned lines with clear `[OK]` / `[MISSING]` / `[OPTIONAL]` markers and 1-line install hints when optional items are absent.

### 4. Close Remaining CLI Seams (`playlatch/cli.py`) & Sync `playlatch/README.md`
- **`upgrade-room --library-dir DIR`**:
  - Add `--library-dir` (`type=Path`, metavar=`DIR`, help=`Discover per-part .glb candidates from a local asset library directory`).
  - When `--library-dir` is provided, use `LocalLibraryProvider(args.library_dir)` from `playlatch.frontends.candidate_providers` to discover `.glb` candidates for each selected physical part (respecting `--parts` if provided) and merge them into `extra` alongside any explicit `--candidate PART=PATH.glb` entries!
- **`rebake-parts` validation**:
  - Validate `args.texture_size >= 64` (calling `rebake.error("--texture-size must be at least 64")`) and `args.max_views >= 1`, matching `export-room`.
- **`playlatch/README.md`**:
  - Concisely document:
    - `pip install -e ".[all]"` & `python -m playlatch doctor [--json]`
    - `freeze --complete-planes`
    - `export-room --exposure-align --inpaint-unbaked`
    - `auto-select` (1-click/box multi-view 3D selection + RGBA cutout)
    - `brief-part`, `upgrade-room --library-dir DIR` / `--diagnose DIR`, and `rebake-parts` (HD UV re-baking onto upgraded low-poly parts)
    - Update the Source layout table to include `frontends/`.

### 5. Verification & Acceptance Criteria
- Add tests in `playlatch/tests/test_cli.py`:
  1. `test_doctor_json_and_human_output` (verifying JSON schema, `core` checks, `optional_video`, `tools`, exit code 0, and mocked missing core dep -> exit code 1).
  2. `test_upgrade_room_library_dir_routing` (verifying `--library-dir` discovers per-part GLBs via `LocalLibraryProvider` and merges them with explicit `--candidate` args).
  3. `test_rebake_parts_validation` (rejects `--texture-size 32` and `--max-views 0`).
  4. `test_pyproject_packaging_completeness` (parses `pyproject.toml` with `tomllib` and verifies `playlatch.frontends`, `examples.blender_addon`, `*.gdshader`, `addons/playlatch`, and `[video]`/`[all]` optional dependencies are properly configured and match real files on disk).
- Run:
  - `"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_room_revise playlatch.tests.test_cli playlatch.tests.test_phase2_frontends playlatch.tests.test_core_scene_agnostic`
  - `git diff --check`
- Write `docs/tasks/WP-6A_handoff.md` with exact verified outputs.

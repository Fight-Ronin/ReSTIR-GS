# WP-6B: Closed-Loop Automated Furniture Assetization & Diagnostic Self-Repair (`assetize-room`)

## Goal
Connect PlayLatch's existing Phase 2 building blocks (`build_part_brief`, `CandidateProvider`, `upgrade_room` / Verifier 2.0 + `--diagnose`, `rebake_glb_parts`, and `revise_room`) into a single, 100% generic, scene-agnostic **closed-loop assetization & multi-round self-repair orchestrator**:
- `playlatch/frontends/assetize.py` + `python -m playlatch assetize-room`
- When an external/AI/Blender generator produces a candidate that fails calibrated RGB-D free-space verification on Round 1, PlayLatch feeds the structured diagnostic JSON (`fs_violation_centroid_local`, `tot_fs_violation_ratio`, `ext_fs_violation_ratio`, `worst_view_stamp`, red/green diagnostic strip path, and rejection reason) back to the provider for Round 2..N self-repair until accepted, then optionally HD UV re-bakes the winner and atomically publishes it into the installed Godot room!

Zero changes to `playlatch/core/*` — 100% generic and scene-agnostic across ARKitScenes, TUM, Polycam, Replica, and `ingest-video` captures!

## Owned Files (ONLY touch these files)
- `playlatch/frontends/candidate_providers.py`
- `playlatch/frontends/assetize.py` (NEW)
- `playlatch/cli.py`
- `playlatch/README.md`
- `playlatch/tests/test_assetize_loop.py` (NEW)
- `docs/tasks/WP-6B_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/*`
- `playlatch/adapters/*`
- `examples/*`
- `pyproject.toml`

## Technical Specification

### 1. Backward-Compatible Diagnostic Feedback Support (`playlatch/frontends/candidate_providers.py`)
- Extend `CandidateProvider.generate` and `collect_candidates` with optional keyword arguments `feedback_json: Path | None = None, round_idx: int = 1` (defaulting cleanly so all existing callers and `test_phase2_frontends.py` remain 100% compatible!):
  - `LocalLibraryProvider.generate`: accepts `feedback_json=None, round_idx=1`; returns discovered library GLBs on `round_idx == 1` (and `[]` on `round_idx > 1` so static library files aren't pointlessly re-evaluated on subsequent self-repair rounds!).
  - `CommandCandidateProvider.generate`: adds `{feedback_json}` (empty string `""` when `None`, else `str(feedback_json)`) and `{round_idx}` (`str(round_idx)`) to `mapping` for `command_template` formatting, AND sets env vars `PLAYLATCH_PART_NAME`, `PLAYLATCH_BRIEF_JSON`, `PLAYLATCH_FEEDBACK_JSON`, `PLAYLATCH_ROUND_IDX`, `PLAYLATCH_CUTOUT_PNG`, `PLAYLATCH_OUTPUT_GLB` when invoking the subprocess so shell/Python/Blender providers can read them either via template placeholders OR environment variables!
  - `HttpImageTo3DProvider.generate`: attaches `round_idx` field and optional `feedback` JSON file part when `feedback_json` is present.
  - `collect_candidates`: accepts optional `feedback_json=None, round_idx=1` and forwards them cleanly (falling back gracefully if a custom user `CandidateProvider` doesn't accept those kwargs via `inspect.signature`!).

### 2. Closed-Loop Assetization Orchestrator (`playlatch/frontends/assetize.py`)
Implement `assetize_room(...)` with clean, inspectable artifacts:
```python
def assetize_room(
    room_dir,
    selection,
    source,
    *,
    v1_glb=None,
    output_glb=None,
    part_names=None,
    providers=(),
    max_rounds=3,
    target_fs_max=0.10,
    heal_floor=True,
    rebake_uv="auto",  # "auto" | "always" | "never"
    rebake_size=1024,
    rebake_max_views=64,
    cutout_dir=None,
    work_dir=None,
    publish=False,
    allow_blocked=False,
    template=None,
    room_prefix=None,
    source_revise=None,
) -> dict:
```
- **Resolving `v1_glb`**:
  - If `v1_glb is None`, read `room_dir / "generated/layout.tscn"` to find `metadata/playlatch_reference` (falling back to `[ext_resource ... id="mesh"]`), resolving inside `room_dir / "generated/"` cleanly.
- **Step 1 — Metric Part Brief (`build_part_brief`)**:
  - Run `room_upgrade.build_part_brief(v1_glb, selection, source, work / "briefs", part_names=part_names)` once to generate each selected physical part's metric 3D brief JSON and multi-view contact sheets.
  - Also look up optional `<part_name>_cutout.png` (or `<part_name>.png`) inside `cutout_dir` if provided.
- **Step 2 — Multi-Round Generate -> Verify/Diagnose -> Self-Repair Loop (`r = 1 .. max_rounds`)**:
  - Maintain `active_parts` (initially all selected physical parts requested).
  - In each round `r`:
    - For each part in `active_parts`, call `collect_candidates(providers, part_name, brief_json, cutout_png=..., output_dir=work / f"round_{r:02d}/candidates/{part_name}", feedback_json=prev_feedback.get(part_name), round_idx=r)`.
    - Accumulate generated candidate paths cleanly per part (keeping best accepted across rounds).
    - Run `room_upgrade.upgrade_room(v1_glb, selection, source, round_v2_glb, part_names=active_parts, heal_floor=heal_floor, extra_candidates=round_candidates or None, diagnose_dir=work / f"round_{r:02d}/diagnose")`.
    - Inspect each part's scored candidates in the report:
      - Distinguish external candidates (`recipe.startswith("external:")`) from built-in parametric recipes.
      - If `providers` were supplied: a part **converges** when an external candidate is `accepted=True` AND `tot_fs_violation_ratio <= target_fs_max`!
      - If `providers` is empty (parametric-only mode): a part **converges** on Round 1 as soon as `part_report["upgraded"]` is True!
      - If a part did NOT converge and `r < max_rounds`: pick its highest-scoring external candidate (or top candidate) and write `work / f"round_{r:02d}/feedback/{part_name}.json"` containing:
        - `schema_version: 1`, `round: r`, `part_name`, `brief_json: str(...)`
        - `accepted`, `status`, `reason`, `recipe`, `score`
        - `depth_agree_ratio`, `silhouette_iou`, `tot_fs_violation_ratio`, `ext_fs_violation_ratio`, `target_fs_max`
        - `diagnostics` (including `fs_violation_centroid_local`, `worst_view_stamp`, `worst_view_fs_ratio`, `overlay_path` when present!)
        - `actionable_hint`: concise human/agent-readable sentence summarizing what failed (e.g. `"Trim geometry protruding into observed free space around local offset [dx, dy, dz] m (ext_fs_violation_ratio=...) while keeping measured surface contact."`).
      - Record full per-round history in `rounds_history`.
- **Step 3 — Final Consolidated `v2.glb` Synthesis**:
  - Run one final `room_upgrade.upgrade_room(...)` with the winning external candidates across all parts (so all upgraded parts + floor healing are merged cleanly into one `final_v2_glb`, or reuse the final round's GLB if single-round/all-parts!).
- **Step 4 — Smart HD UV Re-Baking (`rebake_uv = "auto" | "always" | "never"`)**:
  - Helper `_part_has_texture(glb_path, part_name) -> bool`: inspects `glb_path` to check if the upgraded part's primitives already have a `baseColorTexture` in their material.
  - Determine `parts_to_rebake`:
    - `"never"` -> `[]`
    - `"always"` -> all `upgraded_parts`
    - `"auto"` -> upgraded parts where `not _part_has_texture(final_v2_glb, name)` (so parametric or untextured external winners get crisp calibrated HD photo textures via `rebake_glb_parts(...)`, while external artist PBR textures preserved by `WP-5A` are NOT overwritten!).
  - If `parts_to_rebake` is non-empty, call `rebake_glb_parts(final_v2_glb, rebaked_glb, source, parts_to_rebake, fit_stamps=list(source.registered_stamps()), texture_size=rebake_size, max_views=rebake_max_views)` and promote `rebaked_glb` to `final_v2_glb`!
- **Step 5 — Optional Atomic Godot Publication (`publish=True`)**:
  - Call `room_export.revise_room(room_dir, final_v2_glb, selection, source_revise or source, allow_blocked=allow_blocked, template=template, room_prefix=room_prefix)`!
- Return a comprehensive JSON-serializable report dict:
  - `schema_version: 1`, `v1_glb`, `final_v2_glb`, `v2_sha256`, `rounds_run`, `upgraded_parts`, `converged_parts`, `rebaked_parts`, `healed_floor_faces`, `published` (and `revision` dict when `publish=True`), `rounds`, `elapsed_s`.

### 3. CLI Subcommand (`playlatch/cli.py`) & Docs (`playlatch/README.md`)
- Add `assetize-room` subcommand to `playlatch/cli.py`:
  - Positional: `room_dir`, `selection`, `raw_dir`
  - Optional: `--v1-glb`, `--output-glb`, `--parts NAME...`, `--library-dir DIR` (repeatable), `--command-provider CMD` (repeatable), `--http-provider URL`, `--api-key-env VAR`, `--cutout-dir DIR`, `--work-dir DIR`, `--max-rounds INT` (default 3, validate `>= 1`), `--target-fs-max FLOAT` (default 0.10), `--no-heal-floor`, `--rebake-uv auto|always|never` (default `auto`), `--rebake-size INT` (default 1024, validate `>= 64`), `--publish`, `--allow-blocked`, `--report PATH`, `--format auto|arkit|tum|polycam`.
  - Exit `0` when `upgraded_parts` is non-empty (and `published` is True if `--publish` was passed), else `1`.
- Document `assetize-room` concisely in `playlatch/README.md`.

### 4. Verification & Acceptance Criteria (`playlatch/tests/test_assetize_loop.py`)
1. **Closed-Loop Multi-Round Diagnostic Self-Repair Test (Synthetic)**:
   - Write a real Python script provider invoked via `CommandCandidateProvider`:
     - Round 1 (`PLAYLATCH_FEEDBACK_JSON == ""`): reads `brief.json` and deliberately adds a big free-space-violating lateral overhang!
     - Round 2 (`PLAYLATCH_FEEDBACK_JSON != ""`): reads the feedback JSON, verifies `accepted == False`, `ext_fs_violation_ratio > 0.2`, `fs_violation_centroid_local` is present, and `overlay_path` exists on disk — then generates a repaired clean four-leg table matching `brief.json`!
   - Assert:
     - `rounds_run == 2` (Round 1 rejected, Round 2 accepted and converged early without running Round 3!)
     - `converged_parts == ["Table"]`, `upgraded_parts == ["Table"]`
     - Final `v2.glb` passes `room_transfer.match_room` (`matched_unique`)!
2. **Smart `--rebake-uv auto` vs `always` vs `never` Test**:
   - With a textured external PBR candidate: verify `rebake_uv="auto"` leaves `rebaked_parts == []` and preserves the external PNG texture byte-for-byte, while `rebake_uv="always"` re-bakes it (`rebaked_parts == ["Table"]`).
   - With an untextured candidate: verify `rebake_uv="auto"` automatically runs HD UV re-baking (`rebaked_parts == ["Table"]`) and embeds a PNG texture on the upgraded part!
3. **Real 41069021 Room End-to-End `assetize-room --publish` + Godot 4.7.2 Cold Reopen Test**:
   - Export real 41069021 with `--textured --texture-size 512`, author a `Trigger` (`Area3D` + `CollisionShape3D`) on `DiningTabletop` in `room.tscn`, and run `python -m playlatch assetize-room` with `--command-provider` (Round 1 obstructed -> Round 2 repaired untextured table -> auto HD UV re-baked -> healed floor -> `--publish`)!
   - Verify:
     - `rounds_run == 2`, `converged_parts == ["DiningTabletop"]`, `rebaked_parts == ["DiningTabletop"]`, `published == True`!
     - Godot 4.7.2 `--headless --import` + separate runtime probe opens `room.tscn` with **0 engine errors**, `RoomShell` keeps its 512×512 texture, upgraded `DiningTabletop` has its re-baked surface texture & authored `res://tabletop.tres` override, and `Trigger` (`Area3D`) is live on the upgraded node!
4. Run:
   - `PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_assetize_loop playlatch.tests.test_phase2_frontends playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic`
   - `git diff --check`
5. Write `docs/tasks/WP-6B_handoff.md` with exact measured round-by-round metrics and verification output.

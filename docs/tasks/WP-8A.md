# WP-8A: `playlatch_iol_v1` Contract, Reference Runtime, Exporter Adapter & Articulated GLB Builder

## Objective
Add a **zero-dependency, 100% scene-agnostic** Intrinsic Operational Logic (IOL) contract & reference runtime to PlayLatch core (`playlatch/core/iol_contract.py`) that bridges `Beyond_Articulation`'s offline-compiled enumerated Mealy controllers + operational relations cleanly into standalone PlayLatch glTF 2.0 articulated assets:
1. Define and strictly validate the canonical `playlatch_iol_v1` JSON runtime schema (joints, structured AP predicate trees, deterministic enumerated Mealy transition table, and ordered relations: `freeze`, `steady_velocity`, `drive`, `coupling`).
2. Implement `IOLReferenceRuntime` in pure Python matching `Beyond_Articulation`'s `SemanticTransitionLayer` semantics (`begin -> propose -> resolve -> commit`, retiring-writers-first pass, exact clamping & affine integration) for offline trace simulation and Godot conformance checks.
3. Provide `export_from_beyond_articulation(...)` (duck-typed, zero import of TuLiP/Omega/SymPy/SAPIEN!) to compile an instantiated `Beyond_Articulation` runtime with an enumerated controller into `playlatch_iol_v1` JSON.
4. Provide `build_articulated_glb(...)` to package multi-link articulated meshes + joint hierarchy + `extras["physics_mode"] = "articulated"` + `extras["playlatch_iol"]` into a valid standalone glTF 2.0 GLB, plus built-in exact canonical bundles for `RevoluteLockCabinetIOL` and `ToasterCycleIOL`.
5. Update `playlatch/core/room_export.py` to accept `"articulated"` in `physics_mode` and optionally version-copy `iol_runtime.gd` from the room template (only when present; default exports stay 100% byte-identical).

## Owned Files (ONLY modify/create these)
- `playlatch/core/iol_contract.py` (NEW)
- `playlatch/core/room_export.py`
- `playlatch/tests/test_iol_contract.py` (NEW)
- `docs/tasks/WP-8A_handoff.md`

## Do NOT Touch
- `examples/arkit_room/iol_runtime.gd` (owned by WP-8B)
- `examples/arkit_room/room_collision.gd` (owned by WP-8B)
- `examples/arkit_room/review.gd` (owned by WP-8B)
- `playlatch/tests/test_iol_godot.py` (owned by WP-8B)
- Any other files outside Owned Files.

## Core Invariants
- `playlatch/core/` MUST remain 100% scene-agnostic (`test_core_scene_agnostic.py` MUST pass!).
- ZERO new third-party dependencies (use only Python stdlib + `numpy` + `playlatch.core.glb`). NEVER import `tulip`, `omega`, `sympy`, or `sapien`.
- Existing room exports (static / dynamic / vertex-color / textured / pbr-maps) MUST remain 100% backward-compatible with all existing tests.

## Detailed Requirements

### 1. Canonical `playlatch_iol_v1` Schema (`playlatch/core/iol_contract.py`)
A `playlatch_iol_v1` dict has:
- `"schema_version"`: `1` (int)
- `"name"`: non-empty string
- `"joints"`: non-empty list of joint dicts:
  - `"name"`: unique non-empty string
  - `"node"`: glTF child node name driven by this joint (non-empty string)
  - `"type"`: `"revolute"` or `"prismatic"`
  - `"axis"`: 3 finite floats with nonzero norm (normalized to unit vector on canonicalization)
  - `"pivot"`: optional 3 finite floats (default `[0.0, 0.0, 0.0]`, local pivot in node frame)
  - `"limit"`: `[lo, hi]` with finite `lo <= hi`
  - `"rest"`: finite float clamped/validated in `[lo, hi]` (default `max(lo, min(hi, 0.0))`)
- `"aps"`: dict mapping `ap_name -> expr` (structured expression tree; zero `eval()`!):
  - Supported expression nodes:
    - Comparison: `{"op": "<" | "<=" | ">" | ">=" | "==" | "!=", "joint": "<joint_name>", "field": "q"|"qdot", "value": <float>}` (`"field"` optional, defaults to `"q"`).
    - N-ary boolean: `{"op": "and" | "or", "args": [<expr>, ...]}` (non-empty `args`)
    - Unary negation: `{"op": "not", "arg": <expr>}`
    - Binary boolean: `{"op": "xor" | "iff", "left": <expr>, "right": <expr>}`
    - AP reference: `{"ap": "<ap_name>"}`
    - Constant: `{"const": true | false}`
- `"controller"`: either `None` (stateless no-op controller, empty `sys_aps`) OR dict:
  - `"env_aps"`: ordered list of unique strings, each present in `"aps"`
  - `"sys_aps"`: ordered list of unique strings (disjoint from `"env_aps"`)
  - `"init_state"`: int state ID present in `"transitions"` (as `str(init_state)`)
  - `"transitions"`: dict mapping `str(state_id) -> dict[str(env_bitmask), [next_state_id, sys_bitmask]]`
    - Bit `i` of `env_bitmask` corresponds to `env_aps[i]` (`1 << i`).
    - Bit `j` of `sys_bitmask` corresponds to `sys_aps[j]` (`1 << j`).
    - Validate that every `next_state_id` exists in `"transitions"` and `0 <= env_mask < (1 << len(env_aps))`, `0 <= sys_mask < (1 << len(sys_aps))`.
- `"relations"`: list of ordered relation dicts (each has unique `"name"`, `"type"`, `"when"` boolean expr referencing only `env_aps` ∪ `sys_aps` ∪ `"aps"`):
  - `"freeze"`: `{"name", "type": "freeze", "joint", "when"}`
  - `"steady_velocity"`: `{"name", "type": "steady_velocity", "joint", "when", "velocity": float, "target": optional float}`
  - `"drive"`: `{"name", "type": "drive", "joint", "when", "velocity": {"kind": "affine", "v0": float, "a": float}}`
  - `"coupling"`: `{"name", "type": "coupling", "driver", "target", "when", "scale": float, "offset": float, "clamp": optional bool (default True)}` (`driver != target`)

Implement `validate_iol_bundle(bundle) -> dict` returning a clean, normalized JSON-serializable copy and raising `ValueError` / `TypeError` on any invalid field, unknown joint/AP, bad bitmask, or invalid state ID.

### 2. `IOLReferenceRuntime` (`playlatch/core/iol_contract.py`)
Exact reference implementation matching `Beyond_Articulation`'s `SemanticTransitionLayer` + `RelationProjector`:
- Stores per-joint state `{name: {"q": float, "qdot": float, "qddot": float}}`, initialized to `rest`, `0.0`, `0.0`.
- Stores `monitor_state = init_state` and per-relation descriptors:
  - `steady_velocity`: `{"active": False}`
  - `drive`: `{"active": False, "elapsed": 0.0, "elapsed_compensation": 0.0}`
- Lifecycle methods:
  - `reset()` — resets all joints to `rest`, `monitor_state` to `init_state`, descriptors to initial.
  - `eval_aps(joints_state=None) -> dict[str, bool]` — evaluates all declared APs on given (or current `prev`) state.
  - `begin(dt) -> dict`:
    - Evaluates `env_aps` on current committed `prev` state.
    - Steps controller tentatively (`next_state, sys_aps`) WITHOUT committing `monitor_state` yet.
    - Evaluates each relation's `when` guard on `{**ap_values, **sys_aps}`.
    - Returns preparation summary including `ap_values`, `sys_aps`, `frozen_joints` (joints targeted by active `freeze` relations), `next_state`.
  - `resolve(proposed_q: dict[str, float], dt: float, *, commit=True) -> dict`:
    - Runs `begin(dt)` if not already pending (or uses pending preparation), builds proposed `joints` clamped to `[lo, hi]` (updating `qdot = (q_prop - prev_q) / dt` if `dt > 0` else `0.0` for joints whose proposed `q` changed, keeping `prev_q` for unspecified joints).
    - **Pass 1 (Retiring writers — BEFORE active replacements!)**:
      - For each relation in declaration order where `not active` and `was_active`:
        - `steady_velocity`: sets `desc["active"] = False`, sets `qdot = 0.0, qddot = 0.0` (keeps `q`).
        - `drive`: resets `desc` (`active=False, elapsed=0.0, elapsed_compensation=0.0`), sets `qdot = 0.0, qddot = 0.0` (keeps `q`).
    - **Pass 2 (Active writers in declaration order)**:
      - `freeze`: sets `q = prev_q, qdot = 0.0, qddot = 0.0`.
      - `steady_velocity`:
        - Sets `desc["active"] = True`.
        - If `"target"` present: `speed = abs(velocity)`; if `prev_q == target` or `speed == 0`: `raw_q = prev_q, vel = 0.0`; else `vel = speed if target > prev_q else -speed`, `raw_q = prev_q + vel * dt`, clamp at `target` if it crosses or reaches `target`.
        - Else: `vel = velocity`, `raw_q = prev_q + vel * dt`.
        - Clamp `q` to `[lo, hi]`; `qdot = vel if (q == raw_q and q != target) else 0.0`, `qddot = 0.0`.
      - `drive`:
        - Uses Kahan accumulation (`elapsed`, `elapsed_compensation`), exact affine integral `v_start = v0 + a*elapsed`, `mean_v = v_start + 0.5*a*dt`, `raw_q = prev_q + mean_v * dt`, `v_end = v0 + a*end`.
        - Clamp `q` to `[lo, hi]`; `qdot, qddot = (v_end, a) if q == raw_q else (0.0, 0.0)`.
        - Updates `desc` (`active=True, elapsed=end, elapsed_compensation=compensation`).
      - `coupling`:
        - Reads current working state of `driver` (`q, qdot, qddot`): `raw_q = scale * d.q + offset`, `raw_qdot = scale * d.qdot`, `raw_qddot = scale * d.qddot`.
        - If `clamp`: clamp `q` to `[lo, hi]`; if clamped (`q != raw_q`), zero `qdot, qddot`.
    - If `commit`: commits `self.joints`, `self.monitor_state = next_state`, and updated descriptors.
    - Returns result dict `{q, qdot, ap_values, sys_aps, frozen_joints, monitor_state}`.

### 3. `Beyond_Articulation` Adapter & Canonical Demo Bundles (`playlatch/core/iol_contract.py`)
1. `export_from_beyond_articulation(controller, *, name, joints, aps, relations)`:
   - Duck-typed exporter that extracts a complete `playlatch_iol_v1` dict from any enumerated Mealy controller exposing `states.initial`, `inputs`, `outputs`, and `reaction(state, env_inputs) -> (next_state, outputs)` (BFS over all reachable states and `2**len(env_aps)` input combinations, mapping arbitrary state objects to compact `0..N-1` integer IDs!).
   - Validates and returns the canonical `playlatch_iol_v1` dict.
2. Two exact canonical bundle builders matching `Beyond_Articulation`'s real specs:
   - `revolute_lock_cabinet_bundle()`: exact `RevoluteLockCabinetIOL` (`door_hinge` `[0, 2.0944]`, `lock_lever_joint` `[0, 1.5708]`, 2 APs, 2 sys APs, 2 `Freeze` relations).
   - `toaster_cycle_bundle()`: exact 4-state temporal `ToasterCycleIOL` (`slider_joint_0`, `knob_joint_0`, `button_joint_0..2`, 5 APs, 8 sys APs, `timer_countdown` `SteadyVelocity(0.35 -> 0.0)`, `hold_lever_during_cycle` `Freeze`, `release_lever_after_cycle` `SteadyVelocity(0.18 -> 0.0)`), verified by exact BFS synthesis over the 2 Boolean state variables `(cycle_active, lever_release_active)`!

### 4. Multi-Link Articulated GLB Builder (`build_articulated_glb`)
In `playlatch/core/iol_contract.py`:
- `build_articulated_glb(path, *, root_name, links, iol_bundle, root_transform=None)`:
  - Validates `iol_bundle` via `validate_iol_bundle`.
  - `links` is a list of dicts describing each link mesh:
    - `name`: node name (unique)
    - `vertices`: `(V, 3)` float32 in link-local glTF coordinates
    - `faces`: `(F, 3)` int indices
    - `color`: RGB tuple/list `(r, g, b)` uint8 (or sRGB float) -> creates a clean `StandardMaterial3D`-compatible `pbrMetallicRoughness` material (`baseColorFactor`, `roughnessFactor=0.75`, `metallicFactor=0.0`, `doubleSided=True`)
    - `translation`: optional `[x, y, z]` local offset relative to `parent` (default `[0, 0, 0]`)
    - `parent`: optional parent link name (default root container)
    - `joint`: optional joint name in `iol_bundle["joints"]` (emits `extras["iol_joint"] = joint`)
  - Writes a clean glTF 2.0 GLB whose root node has:
    - `name = root_name`
    - `extras = {"part_id": root_name, "physics_mode": "articulated", "playlatch_iol": validated_bundle}`
    - Children tree preserving parent/child link hierarchy with exact `translation` pivots and per-link `NORMAL` + `POSITION` accessors!

### 5. Surgical `playlatch/core/room_export.py` Update
- In `normalize_part(mark)`: allow `physics_mode` in `("static", "dynamic", "articulated")`.
- In `export(...)`:
  - Alongside `room_sync.gd`, if `(template / "iol_runtime.gd").is_file()`:
    - Copy to `gen / "iol_runtime.gd"`, `iol_name = versioned(gen / "iol_runtime.gd")`, emit `metadata/playlatch_iol_runtime = "{iol_name}"\n` in `layout.tscn`.
- In `revise_room(...)`:
  - Similarly preserve `metadata/playlatch_iol_runtime` if present in existing layout or `template` (never require it on legacy packages!).

### 6. Tests (`playlatch/tests/test_iol_contract.py`)
Write thorough unit tests covering:
- Schema validation & rejection of malformed joints, unknown APs/joints, invalid bitmasks, invalid state IDs.
- `RevoluteLockCabinetIOL` full lock/open/block/close/relock trace.
- `ToasterCycleIOL` full 4-state temporal trace (invalid lever press without timer -> pop-up; timed cycle countdown -> lever locked during cycle -> automatic pop-up at timer zero; mid-cycle stop button abort -> pop-up).
- `Drive` (constant & accelerating affine velocity + deactivation release + limit clamp) and `Coupling` (scale/offset + clamping).
- `export_from_beyond_articulation` BFS extraction on a duck-typed multi-state Mealy controller (verifying round-trip `IOLReferenceRuntime` equivalence).
- `build_articulated_glb` GLB structure check (multi-node hierarchy, `physics_mode == "articulated"`, `playlatch_iol` extras, `iol_joint` tags, valid normals/bounds).

## Verification Commands
```sh
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_iol_contract.py playlatch/tests/test_core_scene_agnostic.py playlatch/tests/test_room_selection.py playlatch/tests/test_texture_bake.py -v
```

## Handoff
Write a concise handoff summary in `docs/tasks/WP-8A_handoff.md` listing exact modified files, verified trace summaries, and test results.

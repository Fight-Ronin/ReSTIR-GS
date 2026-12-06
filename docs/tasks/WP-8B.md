# WP-8B: Godot Pure-GDScript `IOLRuntime`, Articulated `AnimatableBody3D` Physics & Walk-Mode Interaction

## Objective
Implement a **zero-dependency, pure-GDScript** Intrinsic Operational Logic (IOL) runtime (`playlatch_iol_v1`) inside PlayLatch's Godot 4.7.2 room template so articulated furniture and appliances (e.g., `RevoluteLockCabinetIOL`, `ToasterCycleIOL`) run natively at 60Hz with exact `Beyond_Articulation` semantics alongside static shells and Layer 1 `RigidBody3D` dynamic props:
1. **`examples/arkit_room/iol_runtime.gd` (NEW)**:
   - Parses `playlatch_iol_v1` JSON from an articulated root node's `extras["playlatch_iol"]`.
   - Implements the exact `SemanticTransitionLayer` / `RelationProjector` loop at 60Hz:
     - Structured AP expression tree evaluator (`<`, `<=`, `>`, `>=`, `==`, `!=`, `and`, `or`, `not`, `xor`, `iff`, `ap`, `const`).
     - O(1) deterministic enumerated Mealy controller transition lookup (`(state_id, env_bitmask) -> (next_state_id, sys_bitmask)`).
     - Exact 2-pass relation projection: Pass 1 retiring writers (`steady_velocity` / `drive` deactivation zeros `qdot`/`qddot` without holding `q`), Pass 2 active writers in declaration order (`freeze`, `steady_velocity`, `drive`, `coupling`).
   - Drives each joint's target node transform cleanly around its local axis/pivot (`revolute` / `prismatic`) and keeps attached `AnimatableBody3D` colliders + authored `Area3D` children moving in lockstep.
2. **`examples/arkit_room/room_collision.gd`**:
   - Keeps static (`StaticBody3D`) and dynamic (`RigidBody3D` + `RemoteTransform3D`) 100% untouched.
   - Detects articulated root nodes (`extras.get("physics_mode") == "articulated"` and `extras.has("playlatch_iol")`):
     - Attaches an `iol_runtime.gd` controller (idempotent on repeated `_ready()` calls!).
     - Equips movable joint link meshes (`extras.has("iol_joint")`) with `AnimatableBody3D` (`sync_to_physics = true`, convex/box shape, group `"playlatch_iol_joint"`, metadata `"iol_runtime"`, `"iol_joint"`, `"part_id"`, `"playlatch_mesh"`).
     - Equips fixed/base links inside the articulated root with normal `StaticBody3D` colliders.
     - Guards `make_dynamic` so articulated links are never promoted into loose `RigidBody3D`s.
3. **`examples/arkit_room/review.gd`**:
   - Recognizes `"playlatch_iol_joint"` colliders in Walk mode (`P`).
   - Allows actuating aimed IOL joints via **`E`** (toggle/step toward opposite limit) and **Mouse Wheel Up / Down** (continuous smooth adjustment), plus deterministic helper methods `actuate_aimed_iol(target_q)` and `nudge_aimed_iol(delta)`.
   - Displays crisp live HUD feedback on `$HUD/Target`: `<Part> · <joint> [q / hi]` + `[LOCKED by IOL]` when frozen + active `sys_aps` tags + `E actuate · Wheel adjust`.
   - Resets articulated joints on `stop_walk()` via `reset_iol()`.
4. **`playlatch/tests/test_iol_godot.py` (NEW)**:
   - Real Godot 4.7.2 headless 60Hz conformance tests for `RevoluteLockCabinetIOL`, `ToasterCycleIOL` (4-state temporal Mealy + `SteadyVelocity` countdown & pop-up + mid-cycle stop abort), `AnimatableBody3D` + Layer 1 `RigidBody3D` coexistence, `Area3D` trigger persistence on moving links, and Walk-mode `E`/wheel HUD interaction + restore.

## Owned Files (ONLY modify/create these)
- `examples/arkit_room/iol_runtime.gd` (NEW)
- `examples/arkit_room/room_collision.gd`
- `examples/arkit_room/review.gd`
- `playlatch/tests/test_iol_godot.py` (NEW)
- `docs/tasks/WP-8B_handoff.md`

## Do NOT Touch
- `playlatch/core/*.py` (owned by WP-8A)
- `playlatch/adapters/*.py`
- `playlatch/cli.py`
- `playlatch/tests/test_iol_contract.py` (owned by WP-8A)
- Any other files outside Owned Files.

## Core Invariants (MUST NOT BREAK)
- Existing `test_dynamic_physics.py`, `test_arkit_room_play.py`, `test_room_revise.py`, `test_room_style.py`, and `test_editor_plugin.py` MUST remain 100% green!
- Zero Python / external runtime dependencies in Godot — `iol_runtime.gd` must be pure GDScript.
- Calling `room._ready()` repeatedly MUST remain 100% idempotent (never duplicate `IOLRuntime`, `AnimatableBody3D`, `StaticBody3D`, or `RigidBody3D`).

## Shared `playlatch_iol_v1` JSON Contract (MUST match WP-8A exactly!)
On an articulated root glTF node's `extras`:
```json
{
  "part_id": "LockCabinet",
  "physics_mode": "articulated",
  "playlatch_iol": {
    "schema_version": 1,
    "name": "RevoluteLockCabinetIOL",
    "joints": [
      {"name": "door_hinge", "node": "DoorLink", "type": "revolute", "axis": [0, 1, 0], "pivot": [0, 0, 0], "limit": [0.0, 2.0944], "rest": 0.0}
    ],
    "aps": {
      "door_hinge_near_closed": {"op": "<=", "joint": "door_hinge", "value": 0.08}
    },
    "controller": {
      "env_aps": ["door_hinge_near_closed"],
      "sys_aps": ["door_hinge_blocked"],
      "init_state": 0,
      "transitions": {"0": {"0": [0, 0], "1": [0, 1]}}
    },
    "relations": [
      {"name": "freeze_door", "type": "freeze", "joint": "door_hinge", "when": {"ap": "door_hinge_blocked"}}
    ]
  }
}
```
Expression node types in `aps` and `when`:
- Comparison: `{"op": "<" | "<=" | ">" | ">=" | "==" | "!=", "joint": "<name>", "field": "q"|"qdot" (default "q"), "value": float}`
- Boolean N-ary: `{"op": "and" | "or", "args": [...]}`
- Boolean Unary: `{"op": "not", "arg": {...}}`
- Boolean Binary: `{"op": "xor" | "iff", "left": {...}, "right": {...}}`
- AP ref: `{"ap": "<name>"}`
- Constant: `{"const": true | false}`

Bitmask encoding in `controller.transitions`:
- `env_mask = sum((1 << i) for i where env_ap[i] is true)` -> keyed by `str(state_id)` -> `str(env_mask)` -> `[next_state_id, sys_mask]`.
- `sys_ap[j] = ((sys_mask >> j) & 1) != 0`.
- If `controller == null` or `transitions.is_empty()`, treat as no-op controller (`sys_aps = {}`).

Relation projection semantics (matching `Beyond_Articulation` exactly):
- **Pass 1 (Retiring writers — BEFORE active replacements!)**:
  - For each relation where `not active` and `desc.active`:
    - `steady_velocity`: `desc.active = false`; zero `qdot` and `qddot` on `state[joint]` (keep `q`).
    - `drive`: `desc.active = false`, `desc.elapsed = 0.0`, `desc.elapsed_compensation = 0.0`; zero `qdot` and `qddot` on `state[joint]` (keep `q`).
- **Pass 2 (Active writers in declaration order)**:
  - `freeze`: `state[joint] = {q: prev_q, qdot: 0.0, qddot: 0.0}`.
  - `steady_velocity`:
    - `desc.active = true`.
    - If `target` present: `speed = abs(velocity)`; if `prev_q == target` or `speed == 0`: `raw_q = prev_q; vel = 0.0`; else `vel = speed if target > prev_q else -speed; raw_q = prev_q + vel * dt`; if `(prev_q < target and raw_q >= target)` or `(prev_q > target and raw_q <= target)`: `raw_q = target`.
    - Else: `vel = velocity; raw_q = prev_q + vel * dt`.
    - Clamp `q = clampf(raw_q, lo, hi)`. `qdot = vel if (q == raw_q and (not has_target or q != target)) else 0.0`, `qddot = 0.0`.
  - `drive`:
    - `law = rel.velocity` (`v0`, `a`). Kahan-compensated `elapsed` advance by `dt`.
    - `v_start = v0 + a * elapsed`, `v_end = v0 + a * end`, `raw_q = prev_q + (v_start + 0.5 * a * dt) * dt`.
    - Clamp `q = clampf(raw_q, lo, hi)`. `qdot = v_end` and `qddot = a` if `q == raw_q` else `0.0, 0.0`.
    - Store `desc.active = true`, `desc.elapsed = end`, `desc.elapsed_compensation = compensation`.
  - `coupling`:
    - Read working `state[driver]`: `raw_q = scale * d.q + offset`, `raw_qdot = scale * d.qdot`, `raw_qddot = scale * d.qddot`.
    - If `clamp` (default `true`): `q = clampf(raw_q, lo, hi)`; if `q != raw_q`, zero `qdot, qddot`.

## Detailed Requirements

### 1. `examples/arkit_room/iol_runtime.gd`
- Extends `Node`.
- `setup(root_node: Node3D, spec: Dictionary) -> void`:
  - Resolves each joint's target `Node3D` under `root_node` (`root_node.find_child(joint.node, true, false)`).
  - Records each target node's initial exported rest `Transform3D` (`base_transforms[joint_name] = target.transform`).
  - Initializes joint states to `rest`, `monitor_state = init_state`, descriptors, and applies initial joint transforms!
- `_physics_process(delta: float) -> void`:
  - Consumes any pending user proposals (`pending_proposals: Dictionary`) queued via `propose_joint_target(joint_name, q)` or `propose_joint_delta(joint_name, dq)` and calls `step_iol(delta)`!
- Transform application for joint `j` at value `q`:
  - Unit `axis = Vector3(j.axis[0], j.axis[1], j.axis[2]).normalized()`.
  - `pivot = Vector3(j.pivot[0], j.pivot[1], j.pivot[2])` (default `Vector3.ZERO`).
  - For `"revolute"`: `var rot := Transform3D(Basis(axis, q), Vector3.ZERO)` -> `local_delta = Transform3D(Basis.IDENTITY, pivot) * rot * Transform3D(Basis.IDENTITY, -pivot)`.
  - For `"prismatic"`: `local_delta = Transform3D(Basis.IDENTITY, axis * q)`.
  - `target.transform = base_transforms[j.name] * local_delta`.
  - Note: because Godot's `AnimatableBody3D` child (or `StaticBody3D` / `Area3D` child) is attached directly to `target`, moving `target.transform` moves the visual mesh, its `AnimatableBody3D` collider (`sync_to_physics = true` — wait: note in Godot 4 `AnimatableBody3D` with `sync_to_physics = true` computes body velocity when moved as a child or via `RemoteTransform3D`! Test carefully in Godot 4.7.2: if `AnimatableBody3D` is a child of `target: Node3D`, `sync_to_physics = true` works OR if `AnimatableBody3D` is moved directly; make sure raycasts hit the moved collider immediately on the next physics frame and it does not emit any Godot errors!).
- Clean public query/control methods:
  - `step_iol(dt: float, proposals: Dictionary = {}) -> Dictionary`
  - `propose_joint_target(joint_name: String, target_q: float) -> void`
  - `propose_joint_delta(joint_name: String, delta_q: float) -> void`
  - `toggle_joint(joint_name: String) -> float` (targets `hi` if `q < (lo + hi) * 0.5`, else `lo`)
  - `get_joint_q(joint_name: String) -> float`
  - `get_joint_limits(joint_name: String) -> Vector2`
  - `get_sys_aps() -> Dictionary`
  - `is_joint_frozen(joint_name: String) -> bool`
  - `get_active_sys_ap_names() -> PackedStringArray`
  - `reset_iol() -> void`

### 2. `examples/arkit_room/room_collision.gd`
- Locate `iol_runtime.gd` cleanly without hardcoded `res://` paths:
  - Check `metadata/playlatch_iol_runtime` on `self` or parent `$Room` inside `script_dir = (get_script() as Script).resource_path.get_base_dir()`, then fallback `script_dir.path_join("iol_runtime.gd")`, then `script_dir.get_base_dir().path_join("iol_runtime.gd")`.
- In `_ready()`:
  - First scan all `Node3D` descendants for articulated roots (`extras.get("physics_mode") == "articulated"` and `extras.has("playlatch_iol")`):
    - Mark root and its subtree with metadata `playlatch_articulated = true` so the static/dynamic loop skips movable joint meshes cleanly.
    - Attach `IOLRuntime` node (`name = "PlayLatchIOLRuntime"`) if not already attached (idempotent!).
    - For every `MeshInstance3D` inside the articulated root:
      - Check merged `_part_extras(mesh)` for `"iol_joint"`:
        - If present (movable link): create an `AnimatableBody3D` child (group `"playlatch_iol_joint"`, metadata `iol_runtime`, `iol_joint`, `part_id`, `playlatch_mesh`) with convex hull (fallback `BoxShape3D` >= 0.04m) collider, skipping if already present!
        - If absent (fixed base link): create normal `StaticBody3D` (`playlatch_collider`) so the base is solid and walkable.
  - Also guard `make_dynamic(part)` to return `null` if `part.get_meta("playlatch_articulated", false)`!
  - All existing static/dynamic/vertex-color logic for non-articulated nodes stays 100% identical!

### 3. `examples/arkit_room/review.gd`
- Update `aimed_part()` and add `aimed_iol_hit() -> Dictionary` (returns `{part, runtime, joint}` when ray hits a collider in group `"playlatch_iol_joint"`).
- In Walk mode (`P`):
  - If aiming at an IOL joint:
    - **`E`**: toggles the joint toward its opposite limit (`runtime.toggle_joint(joint)` — does NOT move the mesh 1.5m via `moved_part`!).
    - **Mouse Wheel Up / Down**: nudges the joint by `+/- 0.15 * (hi - lo)` (`runtime.propose_joint_delta(joint, step)`).
    - HUD `$HUD/Target.text` shows:
      `"<part_id> · <joint> [%.2f / %.2f]" % [q, hi]`
      + `"  [LOCKED by IOL]"` if `runtime.is_joint_frozen(joint)`
      + active `sys_aps` if any
      + `"   ·   E actuate   ·   Wheel adjust"`
  - Expose deterministic test helpers `actuate_aimed_iol(target_q: float) -> bool` and `nudge_aimed_iol(delta_q: float) -> bool`.
  - In `stop_walk()`: call `reset_iol()` on all `PlayLatchIOLRuntime` nodes in `$Room` so articulated objects return cleanly to rest when leaving Walk!

### 4. Tests (`playlatch/tests/test_iol_godot.py`)
Self-contained real Godot 4.7.2 headless tests (build synthetic multi-link GLBs using `playlatch.core.glb` + `examples/arkit_room` templates so it has zero dependency on `WP-8A` files while running in parallel!):
1. **`test_revolute_lock_cabinet_conformance_and_trigger`**:
   - Multi-link `LockCabinet` (`Base`, `DoorLink` with `door_hinge` + attached `Area3D` trigger, `LockLeverLink` with `lock_lever_joint`) with exact `RevoluteLockCabinetIOL` `playlatch_iol_v1` JSON.
   - Verifies idempotent `_ready()`, locked-door `Freeze` block, unlock -> open -> `Area3D` rotates with door -> lock frozen while door open -> close -> relock, all matching expected `q` within `1e-4`!
2. **`test_toaster_cycle_temporal_mealy_and_rigidbody_coexistence`**:
   - Multi-link `Toaster` (`Body`, `LeverLink`, `KnobLink`, `StopButtonLink`) with exact 4-state `ToasterCycleIOL` JSON + a Layer 1 dynamic `RigidBody3D` `ToastCube` above the floor in the same room!
   - Verifies invalid lever press auto-release (`0.18 rad/s`), full timed cycle (`lever_locked == true`, `knob` counts down at `0.35 rad/s` -> auto pop-up when timer reaches `<= 0.05`), mid-cycle stop button abort, AND `ToastCube` falls and settles on floor concurrently with 0 errors!
3. **`test_walk_mode_iol_interaction_hud_and_restore`**:
   - Opens `review.tscn` in Walk mode, aims at `DoorLink` while locked (asserts HUD contains `LOCKED by IOL` and `E` cannot open it), aims at `LockLeverLink` and presses `E` to unlock, re-aims at `DoorLink` and presses `E` to open, verifies `DoorLink` rotates and raycast hits it at the new pose, then presses `P` (`stop_walk`) and verifies all joints reset to `0.0`!

## Verification Commands
```sh
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_iol_godot.py playlatch/tests/test_dynamic_physics.py playlatch/tests/test_arkit_room_play.py playlatch/tests/test_room_revise.py -v
```

## Handoff
Write a concise handoff summary in `docs/tasks/WP-8B_handoff.md` listing exact modified files, verified Godot 60Hz trajectory metrics, and test results.

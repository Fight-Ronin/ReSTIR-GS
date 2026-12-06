# WP-7B: Dynamic Interactive `RigidBody3D` Physics Props & Walk-Mode Grab / Drop / Toss

## Objective
Turn PlayLatch rooms from static collision shells into **physically interactive spaces** in Godot 4.7.2 while keeping 100% backward compatibility with all existing static colliders, `room_sync.gd` edit transfers, `Area3D` triggers, and authored overrides:
1. **`RemoteTransform3D`-Driven Dynamic Props (`examples/arkit_room/room_collision.gd`)**:
   - Default static parts (`extras.physics_mode != "dynamic"`) keep their exact existing `StaticBody3D` + two-sided `ConcavePolygonShape3D` behavior.
   - Parts marked with `extras["physics_mode"] == "dynamic"` (or promoted at runtime via `make_dynamic(part)`) are driven by a sibling `RigidBody3D` (convex hull collider with thin-plane `BoxShape3D` fallback, custom center of mass at mesh AABB center, volume-proportional mass, continuous CD) linked to `part` via `RemoteTransform3D`.
   - Crucially, `part: MeshInstance3D` **never changes its SceneTree path**, so authored `material_override`, `room_sync.gd`, and attached `Area3D` / `Marker3D` children continue to work seamlessly and move with the falling/tossed prop!
2. **Walk-Mode Grab/Drop (`G`) & Toss/Push (`T`) (`examples/arkit_room/review.gd`)**:
   - Keep `E` (1.5 m move aside / restore) 100% intact for existing tests.
   - Add **`G`** (Grab / Drop): promotes aimed editable non-`RoomShell` part to dynamic `RigidBody3D`, holds its geometric center cleanly in front of the camera while walking, and drops it under gravity on the second `G`.
   - Add **`T`** (Toss / Push): throws the held part (or promotes & shoves the aimed part) forward with a physical impulse so it slides/tumbles across `RoomShell` with real collisions.
   - Leaving Walk mode (`P` / `stop_walk()`) cleanly restores all runtime-promoted dynamic parts back to their saved original transforms and static colliders.

## Owned Files (ONLY modify/create these)
- `examples/arkit_room/room_collision.gd`
- `examples/arkit_room/review.gd`
- `playlatch/tests/test_dynamic_physics.py` (NEW)
- `docs/tasks/WP-7B_handoff.md`

## Do NOT Touch
- `playlatch/core/*.py` (owned by WP-7A)
- `playlatch/adapters/*.py` (owned by WP-7A)
- `playlatch/cli.py` (owned by WP-7A)
- `playlatch/tests/test_texture_bake.py` (owned by WP-7A)
- Any other files outside Owned Files.

## Core Invariants (MUST NOT BREAK)
- Existing `test_arkit_room_play.py`, `test_room_revise.py`, `test_room_style.py`, and `test_editor_plugin.py` MUST continue to pass 100% untouched.
- Specifically:
  - Default static parts MUST have exactly ONE `StaticBody3D` child in group `"playlatch_collider"` with one `CollisionShape3D` holding a `ConcavePolygonShape3D` with `backface_collision = true`.
  - Calling `room._ready()` repeatedly MUST remain 100% idempotent (never creates duplicate `StaticBody3D` or duplicate `RigidBody3D`).
  - `RoomShell` and `visual_only` parts MUST NEVER become dynamic.
  - `PlayLatchVertexColor` material fix in `room_collision.gd` MUST remain scoped strictly to `mat.resource_name == "PlayLatchVertexColor"` (never touch `Captured finish`).
  - Walk HUD `$HUD/Target.text` MUST still contain the aimed `part_id` (and `"ObservedScreen  [visual-only]"` for visual patches) and `$HUD/Status.text` MUST still contain the active style label (`Clean PBR`, etc.).

## Detailed Requirements

### 1. `examples/arkit_room/room_collision.gd`
Keep the script concise, clean, and compatible with both v1 (`RoomGeometry`) and v2 (`Geometry/Revision/...`) trees:
- Add helper `_part_extras(part: MeshInstance3D) -> Dictionary` merging parent and part `"extras"` metadata cleanly (same as existing lines 6-7).
- In `_ready()`:
  - Preserve existing `part_id` metadata, `PlayLatchVertexColor` vertex-color override fix, and `visual_only` handling.
  - If `extras.get("physics_mode", "static") == "dynamic"` and `part_id != "RoomShell"`:
    - Call `make_dynamic(part)` (idempotent: if `part` already has a valid `playlatch_dynamic_body`, skip).
    - Do NOT add a `StaticBody3D` child to natively dynamic parts.
  - Else (default `"static"`):
    - Preserve exact existing `StaticBody3D` + `ConcavePolygonShape3D` creation (skipping if `part` already has a `"playlatch_collider"` child OR an active `"playlatch_dynamic_body"`).
- Add public method `make_dynamic(part: MeshInstance3D) -> RigidBody3D`:
  - Guard: return `null` if `not is_instance_valid(part)` or `not part.mesh` or `part.get_meta("playlatch_visual_only", false)` or `str(part.get_meta("part_id", part.name)) == "RoomShell"`.
  - Idempotency: if `part.has_meta("playlatch_dynamic_body")`:
    - `var existing = part.get_meta("playlatch_dynamic_body")`
    - If `is_instance_valid(existing)`: return `existing`.
  - Disable any existing `StaticBody3D` collider children on `part` (set their `CollisionShape3D.disabled = true`) so the static trimesh does not fight the dynamic rigid body.
  - Compute local mesh AABB: `var aabb: AABB = part.mesh.get_aabb()`.
  - Build collision shape:
    - If `min(aabb.size.x, min(aabb.size.y, aabb.size.z)) >= 0.02`:
      - Try `part.mesh.create_convex_shape(true, true)`.
    - If convex shape is null or mesh is too thin (`< 0.02 m` along any axis):
      - Create a `BoxShape3D` with `size = Vector3(max(aabb.size.x, 0.04), max(aabb.size.y, 0.04), max(aabb.size.z, 0.04))`, and place the `CollisionShape3D` at `position = aabb.get_center()`.
    - Note: when `create_convex_shape` succeeds, its vertices are already in `part`'s local coordinates (keep `collider.position = Vector3.ZERO`).
  - Create `RigidBody3D`:
    - `body.name = part.name + "_DynamicBody"`
    - `body.transform = part.transform`
    - `body.center_of_mass_mode = RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM`
    - `body.center_of_mass = aabb.get_center()`
    - Volume-proportional mass: `var vol := maxf(aabb.size.x * aabb.size.y * aabb.size.z, 0.005)`, `body.mass = clampf(vol * 35.0, 1.0, 40.0)`
    - `body.linear_damp = 0.25`, `body.angular_damp = 0.5`, `body.continuous_cd = true`
    - `body.add_to_group("playlatch_dynamic_body")`
    - `body.set_meta("part_id", str(part.get_meta("part_id", part.name)))`
    - `body.set_meta("playlatch_mesh", part)`
    - Add `CollisionShape3D` child to `body`.
  - Create `RemoteTransform3D`:
    - `remote.update_position = true`, `remote.update_rotation = true`, `remote.update_scale = false`
    - Add `remote` to `body`.
  - Add `body` to `part.get_parent()`, THEN set `remote.remote_path = remote.get_path_to(part)` (after both are in SceneTree!).
  - Store metadata on `part`:
    - `part.set_meta("playlatch_dynamic_body", body)`
    - `part.set_meta("playlatch_local_center", aabb.get_center())`
    - `part.set_meta("playlatch_radius", maxf(aabb.size.length() * 0.5, 0.15))`
  - Return `body`.
- Add public method `restore_static(part: MeshInstance3D, original_transform: Transform3D) -> void`:
  - If `not is_instance_valid(part)`: return.
  - If `part.has_meta("playlatch_dynamic_body")`:
    - `var body = part.get_meta("playlatch_dynamic_body")`
    - `part.remove_meta("playlatch_dynamic_body")`
    - If `is_instance_valid(body)`:
      - Clear `RemoteTransform3D.remote_path = NodePath("")` on any `RemoteTransform3D` child first.
      - Remove `body` from its parent immediately (`body.get_parent().remove_child(body)`) and `body.queue_free()`.
  - Restore `part.transform = original_transform`.
  - Re-enable any `"playlatch_collider"` `StaticBody3D` children on `part` (set their `CollisionShape3D.disabled = false`).

### 2. `examples/arkit_room/review.gd`
- Support finding the collision controller node cleanly on both v1 (`$Room` has `make_dynamic`) and v2 (`$Room/Geometry` has `make_dynamic`):
  - Add helper `_collision_controller(part: MeshInstance3D) -> Node`: walk up from `part` to `$Room` returning the first ancestor with `has_method("make_dynamic")`.
- Update `ray_hit(start: Vector3, end: Vector3, exclude: Array[RID] = []) -> Dictionary`:
  - Pass `exclude` to `query.exclude = exclude` (default empty so all existing callers work identically).
- Update `aimed_part() -> MeshInstance3D`:
  - Exclude `held_body.get_rid()` if currently holding a part.
  - Recognize BOTH:
    - `hit.collider.is_in_group("playlatch_collider")` -> `target = hit.collider.get_parent()`
    - `hit.collider.is_in_group("playlatch_dynamic_body")` -> `target = hit.collider.get_meta("playlatch_mesh", null)`
- Add Walk-mode physics interaction state:
  - `var held_part: MeshInstance3D`
  - `var held_body: RigidBody3D`
  - `var held_distance := 1.35`
  - `var grab_pending := false`
  - `var toss_pending := false`
  - `var promoted_parts := {}`  # `MeshInstance3D -> {"transform": Transform3D, "was_static": bool}`
- Helper `_is_editable_part(part: MeshInstance3D) -> bool`:
  - Returns `true` iff `is_instance_valid(part)`, not `playlatch_visual_only`, not `playlatch_pending`, not `playlatch_blocked`, and `str(part.get_meta("part_id", part.name)) != "RoomShell"`.
- Helper `_ensure_dynamic(part: MeshInstance3D) -> RigidBody3D`:
  - If `part == moved_part`: restore or clear `moved_part` appropriately (actually if `part == moved_part`, record `saved_transform` as the original transform and clear `moved_part = null` so restoring works cleanly!).
  - If `not promoted_parts.has(part)`:
    - `var already_dynamic := part.has_meta("playlatch_dynamic_body") and is_instance_valid(part.get_meta("playlatch_dynamic_body"))`
    - `promoted_parts[part] = {"transform": part.transform, "was_static": not already_dynamic}`
  - Call `ctrl.make_dynamic(part)` and return the `RigidBody3D`.
- Public methods (usable by both `_unhandled_input` and automated tests):
  - `grab_or_drop_aimed() -> bool`:
    - If `held_part != null` and `is_instance_valid(held_body)`:
      - Release: `held_body.freeze = false`, `held_body.sleeping = false`, `held_part = null`, `held_body = null`, return `true`.
    - Else:
      - `var part := aimed_part()`
      - If not `_is_editable_part(part)`: return `false`.
      - `var body := _ensure_dynamic(part)`
      - If `body == null`: return `false`.
      - `held_part = part`, `held_body = body`
      - `var radius: float = part.get_meta("playlatch_radius", 0.3)`
      - `held_distance = clampf(radius + 0.75, 1.1, 2.4)`
      - `held_body.freeze_mode = RigidBody3D.FREEZE_MODE_KINEMATIC`
      - `held_body.freeze = true`
      - `held_body.linear_velocity = Vector3.ZERO`
      - `held_body.angular_velocity = Vector3.ZERO`
      - `_update_held_body()`
      - return `true`.
  - `toss_aimed() -> bool`:
    - `var forward := -camera.global_basis.z.normalized()`
    - If `held_part != null` and `is_instance_valid(held_body)`:
      - `var body := held_body`
      - `held_part = null`, `held_body = null`
      - `body.freeze = false`, `body.sleeping = false`
      - `body.apply_central_impulse((forward + Vector3.UP * 0.2).normalized() * 5.0 * body.mass)`
      - return `true`.
    - Else:
      - `var part := aimed_part()`
      - If not `_is_editable_part(part)`: return `false`.
      - `var body := _ensure_dynamic(part)`
      - If `body == null`: return `false`.
      - `body.freeze = false`, `body.sleeping = false`
      - `body.apply_central_impulse((forward + Vector3.UP * 0.25).normalized() * 5.0 * body.mass)`
      - return `true`.
  - `restore_dynamic_parts() -> void`:
    - Clear `held_part = null`, `held_body = null`.
    - For each `part` in `promoted_parts.keys()`:
      - If `not is_instance_valid(part)`: continue.
      - `var entry: Dictionary = promoted_parts[part]`
      - If `entry["was_static"]`:
        - Call `ctrl.restore_static(part, entry["transform"])`.
      - Else (natively dynamic part):
        - Reset its `RigidBody3D` transform to `entry["transform"]`, zero linear/angular velocity, `freeze = false`.
    - `promoted_parts.clear()`.
- `_update_held_body()` called each `_physics_process` while `held_part != null`:
  - `var local_center: Vector3 = held_part.get_meta("playlatch_local_center", Vector3.ZERO)`
  - `var target_center := camera.global_position - camera.global_basis.z.normalized() * held_distance`
  - `held_body.global_position = target_center - held_body.global_basis * local_center`
- In `_physics_process(delta)`:
  - When `landing_pending`, exclude `held_body` if present.
  - Process `grab_pending` / `toss_pending` cleanly inside `_physics_process` (just like `edit_pending`) so physics queries run on the physics step.
  - Update held body position if holding.
- In `stop_walk()`:
  - Call `restore_dynamic_parts()` alongside `restore_part()`, clear `grab_pending = false`, `toss_pending = false`.
- In `_unhandled_input(event)`:
  - `KEY_G`: if `walking`: `grab_pending = true`
  - `KEY_T`: if `walking`: `toss_pending = true`
- In `update_status()` and `inspect_target()`:
  - Walk status: `"Walk   ·   WASD move   ·   RMB look   ·   E move   ·   G grab   ·   T toss   ·   P return"`
  - Target caption:
    - If `held_part`: `str(held_part.get_meta("part_id", held_part.name)) + "  [held]   ·   G drop   ·   T toss"`
    - Else if `editable`: append `"   ·   E move aside   ·   G grab   ·   T toss"` (preserving `caption` containing `part_id` and preserving `[visual-only]` exactly as before!).

### 3. Tests (`playlatch/tests/test_dynamic_physics.py`)
Write a thorough, self-contained real Godot 4.7.2 headless test suite (skips cleanly only if Godot is absent, uses synthetic GLB + `examples/arkit_room` templates so it works offline without needing any external dataset, AND optionally checks a real 41069021 export if available!):
1. **`test_native_dynamic_prop_gravity_and_trigger_persistence`**:
   - Build a small synthetic Godot project using `examples/arkit_room` templates and a valid GLB containing:
     - `RoomShell`: flat `6m x 6m` floor at `y = 0`.
     - `Crate`: `0.5m x 0.5m x 0.5m` box mesh centered at `(0, 1.5, -2.0)` (note: non-zero local mesh coordinates, identity node transform — tests custom center-of-mass!) with `extras = {"part_id": "Crate", "physics_mode": "dynamic"}`.
   - Attach an `Area3D` trigger child (`Trigger/Shape`) directly under `RoomGeometry/Crate` in `room.tscn`.
   - Run Godot `--headless --import` + headless test script:
     - Call `room._ready()` twice to verify idempotency (exactly 1 `RigidBody3D`, 0 `StaticBody3D` on `Crate`; exactly 1 `StaticBody3D` on `RoomShell`).
     - Verify `Crate` remains at exact path `RoomGeometry/Crate` and `RoomGeometry/Crate/Trigger` exists.
     - Step 120 physics frames (2 seconds at 60Hz):
       - Verify `Crate` falls under gravity (`y` displacement `< -0.8 m`) and comes to rest on `RoomShell` floor (does NOT fall through the floor: final world AABB bottom is near `y = 0`, e.g., `>-0.15 m` and `< 0.25 m`, and velocity is small).
       - Verify `Trigger.global_position` moved identically with `Crate.global_position`!
2. **`test_walk_grab_drop_toss_and_restore`**:
   - Build a synthetic Godot project with `RoomShell` floor at `y = 0` and a **static** `Crate` box mesh resting on the floor (`y in [0.02, 0.52]`, centered at `(0, 0.27, -2.0)`, `extras = {"part_id": "Crate"}` — default static!).
   - Open `review.tscn` in Godot headless at 60Hz:
     - Place camera at `(0, 1.35, 0)` looking at `(0, 0.27, -2.0)`, press `P` to enter Walk mode, verify `aimed_part()` sees `Crate` with 1 `StaticBody3D`.
     - Press `G` (grab): verify `Crate` is promoted to `RigidBody3D`, `held_part == Crate`, `Crate`'s visual center lifts smoothly in front of camera (`y` rises > `0.4 m` above original resting height).
     - Press `G` again (drop): step 90 physics frames -> verify `Crate` falls back down under gravity onto `RoomShell` floor and settles (does not tunnel through floor).
     - Re-aim at `Crate`, press `T` (toss): step 60 physics frames -> verify `Crate` is visibly pushed/tossed away from camera along `-Z` (`delta_z < -0.5 m`) while staying on/above floor (`bottom_y > -0.2 m`).
     - Press `P` (`stop_walk()`): verify `Crate` returns to its exact original transform, its `RigidBody3D` is cleaned up, and its `StaticBody3D` collider is re-enabled and raycast-hittable!
   - Also verify aiming at `RoomShell` and pressing `G` or `T` does NOT make `RoomShell` dynamic!

## Verification Commands
Run with `${TMPDIR%/}/playlatch-repair-venv/bin/python` (or `python3`):
```sh
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_dynamic_physics.py playlatch/tests/test_arkit_room_play.py playlatch/tests/test_room_revise.py -v
```

## Handoff
Write a concise handoff summary in `docs/tasks/WP-7B_handoff.md` listing exact modified files, physics behavior details (gravity settle height, toss displacement, restore check), and test results.

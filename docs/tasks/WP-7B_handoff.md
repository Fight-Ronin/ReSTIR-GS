# WP-7B Handoff: Dynamic `RigidBody3D` Physics Props & Walk-Mode Grab / Drop / Toss

## Summary
Implemented `RemoteTransform3D`-driven dynamic rigid-body physics props in `examples/arkit_room/room_collision.gd` and Walk-mode Grab/Drop (`G`) and Toss/Push (`T`) interactions in `examples/arkit_room/review.gd`, preserving 100% backward compatibility with static `ConcavePolygonShape3D` colliders, `room_sync.gd` v2 edit transfers, `Area3D` gameplay triggers, and `E` move-aside/restore.

## Owned Files Modified / Created
- `examples/arkit_room/room_collision.gd`
  - Guarded `PlayLatchVertexColor` vertex-color material check with `part.mesh is ArrayMesh` so primitive meshes (`PlaneMesh`, etc.) never error.
  - Preserved exact static `StaticBody3D` + two-sided `ConcavePolygonShape3D` behavior for default parts and `_ready()` idempotency.
  - Added `make_dynamic(part)` creating a sibling `RigidBody3D` (`CENTER_OF_MASS_MODE_CUSTOM` at mesh AABB center, volume-proportional clamped mass `1.0–40.0 kg`, `continuous_cd = true`, `friction = 0.35`, convex hull with minimum `0.04 m` `BoxShape3D` fallback for thin meshes) driving `part` via `RemoteTransform3D` without changing `part`'s SceneTree path.
  - Added `restore_static(part, original_transform)` cleanly removing the dynamic body, restoring transform, and re-enabling static colliders.
  - Added `room_sync.gd` revision wrapper compatibility (`_start_revision_body` + `PendingTranslation`) so v2 transferred poses and pending confirmations synchronize cleanly with native dynamic bodies.
- `examples/arkit_room/review.gd`
  - Updated `aimed_part()` to resolve both `playlatch_collider` (`StaticBody3D`) and `playlatch_dynamic_body` (`RigidBody3D`), excluding any currently held body from raycasts.
  - Added Walk-mode `G` (`grab_or_drop_aimed()`) and `T` (`toss_aimed()`) with automatic runtime promotion from static to dynamic, smooth center-aligned camera holding, forward physics impulse, and full `stop_walk()` restoration (`restore_dynamic_parts()`).
  - Kept `E` (1.5 m move aside / restore), `RoomShell` non-dynamic protection, and `[visual-only]` handling intact.
- `playlatch/tests/test_dynamic_physics.py`
  - Real Godot 4.7.2 headless physics suite covering native dynamic gravity + `Area3D` trigger persistence, Walk `G`/`T`/`E`/`P` grab/drop/toss/restore, thin-panel `BoxShape3D` fallback & `visual_only` rejection, v2 `room_sync` revision transfers (`matched` & `matched_split`), and real exported 41069021 `DiningTabletop` interaction.

## Verification Results (Godot 4.7.2 headless, 60 Hz)
```sh
PYTHONDONTWRITEBYTECODE=1 ARKIT_CHECK_VERBOSE=1 "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest \
  playlatch/tests/test_dynamic_physics.py \
  playlatch/tests/test_arkit_room_play.py \
  playlatch/tests/test_room_revise.py \
  playlatch/tests/test_editor_plugin.py -v
```

| Test | Measured Result |
| --- | --- |
| `test_native_dynamic_prop_gravity_and_trigger_persistence` | Passed (`dy = -1.275 m`, settled on floor at `bottom = -0.010 m`, `speed = 0.000145 m/s`, `Area3D` trigger stayed attached & moved with prop) |
| `test_walk_grab_drop_toss_and_restore` | Passed (`lift = +0.519 m`, `drop_bottom = -0.010 m`, `toss_dz = -1.120 m`, `toss_bottom = -0.010 m`, `restored = true`) |
| `test_inherited_dynamic_mode_thin_box_and_visual_only` | Passed (`thickness = 0.04 m` `BoxShape3D` fallback; `visual_only` rejected) |
| `test_revision_transfers_and_native_body_restore` | Passed (`matched` and `matched_split` v2 transfers & native body restore) |
| `test_exported_41069021_tabletop` | Passed (`DiningTabletop` grab/toss/restore on real capture) |
| Regression suite (`test_arkit_room_play`, `test_room_revise`, `test_editor_plugin`) | 19/19 Passed, 0 failures |

# WP-8B handoff

Godot 4.7.2 runs the IOL controller and joint projection in pure GDScript. The cabinet and toaster test fixtures import through glTF and match the normalized WP-8A bundles, including all 128 toaster transitions. The Godot tests run independently of WP-8A.

## Modified files

| File | Change |
| --- | --- |
| `examples/arkit_room/iol_runtime.gd` | Added expression evaluation, Mealy lookup, two-pass projection, joint proposals, transforms and reset. |
| `examples/arkit_room/room_collision.gd` | Added runtime discovery, idempotent link colliders and the articulated promotion guard. Joint bodies translate at the link center and rotate their collision shapes before the physics sweep. |
| `examples/arkit_room/review.gd` | Added Walk-mode joint picking, E and wheel controls, live lock and AP feedback, and reset on exit. |
| `playlatch/tests/test_iol_godot.py` | Added four headless conformance tests covering both appliances, Walk interaction and relation projection. |
| `docs/tasks/WP-8B_handoff.md` | Recorded the measured trajectories and verification results. |

## Measured at 60 Hz

| Probe | Result |
| --- | --- |
| Cabinet | The locked door held at 0 rad. Unlocking at 1.4000 rad allowed the door to open to 1.7000 rad. Its authored trigger traveled 1.20205 m and was ray-detectable at the new pose on the next physics frame. The lock held while open and re-engaged after closing. |
| Toaster | An untimed press released from 0.4200 to 0.2400 rad in 60 ticks. In a timed cycle the lever held at 0.4200 rad while the knob fell from 0.7500 to 0.4000 rad in 60 countdown ticks. It reached 0.0500 rad on tick 120 and requested release on tick 121. A stop-button press in a second cycle halted the knob at 0.68583 rad and released the lever to rest. |
| Rigid body | During the toaster trace, ToastCube fell 1.35437 m. Its final bottom was 0.00437 m below the floor surface and its speed was 0.000027 m/s. |
| Walk | E opened the unlocked door to 2.0944 rad. Next-frame rays hit near the hinge, at the center and near the tip. Wheel-down moved it to 1.78024 rad. P restored both joints to 0 rad. |
| Affine drive | Starting at 0.1900 rad with initial velocity 1 rad/s and acceleration 0.5 rad/s², the drive reached 35.1900 rad after 600 steps. Further motion clamped at 40 rad with zero velocity and acceleration. |

## Verification

```sh
export PYTHONDONTWRITEBYTECODE=1
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_iol_godot.py playlatch/tests/test_dynamic_physics.py playlatch/tests/test_arkit_room_play.py playlatch/tests/test_room_revise.py -v
${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_room_style.py playlatch/tests/test_editor_plugin.py -v
```

The required command passed all 23 tests. The appliance probes reported no script, import or physics errors. The harness allows the sandboxed macOS certificate-store startup message.

The additional suites reported eight tests and zero failures. All five editor-plugin tests and the headless style-switch test passed. The freeze-color test skipped for missing optional dependencies. The mobile and Forward+ render subtests skipped because a graphics device was unavailable.

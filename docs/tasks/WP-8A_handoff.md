# WP-8A handoff

The required verification suite passed all 53 tests in 26.005 seconds, including 15 new IOL tests. There were no skips. Both Godot 4.7.2 headless texture and PBR regression checks reported zero errors.

## Modified files

| File | Change |
| --- | --- |
| `playlatch/core/iol_contract.py` | Added bundle validation, the reference runtime, BFS controller export, both appliance bundles and standalone articulated GLB generation. |
| `playlatch/core/room_export.py` | Accepted articulated selections and added optional content-versioned runtime metadata to exports and revisions. |
| `playlatch/tests/test_iol_contract.py` | Added schema, transition, trace, GLB and room revision tests. |
| `docs/tasks/WP-8A_handoff.md` | Recorded verification and trace results. |

## Verified behavior

- **Cabinet at 60 Hz.** The locked door rejected an opening proposal. Turning the lock to 1.2 rad enabled the door on the next step. The door clamped at 2.0944 rad and held the lock fixed until it returned to the 0.08 rad closed threshold. Relocking blocked the door again. [Upstream cabinet specification](https://github.com/Fight-Ronin/Beyond_Articulation/blob/167e8f07211b82c3ee7a617e3e71dff90c81c9ce/llm_gr1_pipeline_integration/backend/simulator_demos/sapien_pythonic/specs/revolute_lock_cabinet.py)
- **Toaster at 60 Hz.** An untimed press triggered release. A timed press held the lever at 0.399 rad while the knob counted down from 0.4 rad to the 0.05 rad threshold in 60 ticks. The lever returned to zero in 133 release ticks. Each of the three stop buttons also interrupted a running cycle and triggered a full release. All 128 transition entries were checked against the safety equations. BFS retains the Mealy entry state and reaches idle, releasing and running memory states. [Upstream toaster specification](https://github.com/Fight-Ronin/Beyond_Articulation/blob/167e8f07211b82c3ee7a617e3e71dff90c81c9ce/llm_gr1_pipeline_integration/backend/simulator_demos/sapien_pythonic/specs/toaster_cycle.py)
- **Projection and export.** Constant and accelerating drives matched the affine integral. Kahan accumulation reached exactly 10 seconds after 600 ticks. Tests covered preview isolation, retirement before replacement, active writer order, derivative propagation and clamp behavior. A duck-typed controller round-tripped through JSON with the same reactions and state progression.
- **Assets and rooms.** GLB readback verified hierarchy, local pivots, indices, unit normals, position bounds, materials and joint tags. Revisions preserved the installed script or selected the version supplied by the template. The optional script added exactly one metadata line to the export fixture's layout.

## Verification command

```sh
PYTHONDONTWRITEBYTECODE=1 ${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_iol_contract.py playlatch/tests/test_core_scene_agnostic.py playlatch/tests/test_room_selection.py playlatch/tests/test_texture_bake.py -v
```

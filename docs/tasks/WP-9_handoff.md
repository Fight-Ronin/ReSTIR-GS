# WP-9 handoff

The experimental IOL contract, Godot runtime and URDF importer now live under `experimental/iol/`. The standalone command is `python -m experimental.iol.urdf_export`. Usage and bundle semantics are in [the experimental README](../../experimental/iol/README.md).

## Moves and restores

| Operation | Source | Destination |
| --- | --- | --- |
| Move | `playlatch/core/iol_contract.py` | `experimental/iol/iol_contract.py` |
| Move | `examples/arkit_room/iol_runtime.gd` | `experimental/iol/godot/iol_runtime.gd` |
| Move | `playlatch/tests/test_iol_contract.py` | `experimental/iol/tests/test_iol_contract.py` |
| Move | `playlatch/tests/test_iol_godot.py` | `experimental/iol/tests/test_iol_godot.py` |
| Copy IOL version | `examples/arkit_room/room_collision.gd` | `experimental/iol/godot/room_collision_iol.gd` |
| Copy IOL version | `examples/arkit_room/review.gd` | `experimental/iol/godot/review_iol.gd` |

Restored `playlatch/core/room_export.py`, `examples/arkit_room/room_collision.gd` and `examples/arkit_room/review.gd`. All three compare byte-for-byte equal to `bfd370b`. The relocated contract suite drops the optional production-runtime-copy test. The Godot suite loads the experimental scripts into temporary projects.

## Real asset conversions

Both conversions used Z-up source coordinates, the matching preset and `--ground`. The byte counts use the original robot name. Each mesh corresponds to a URDF visual.

| URDF under `outputs/playlatch/urdf-assets/` | Scale | Movable joints | Nodes | Meshes / primitives | Vertices | Triangles | Materials | Embedded PNGs | GLB bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `toaster_1005/toaster.urdf` | 0.16 | 5 | 15 | 8 / 8 | 48,971 | 84,106 | 8 | 8 | 2,646,696 |
| `baseline/revolute_lock_cabinet.urdf` | 1 | 2 | 18 | 11 / 11 | 426 | 248 | 5 | 0 | 24,356 |

Godot 4.7.2 loaded both real assets and both synthetic fixtures with zero reported engine errors. A raycast hit the cabinet’s fixed pull handle and resolved to `door_hinge`. The door stayed closed while locked and swung outward after unlocking. Every imported toaster surface had a populated albedo texture. At scales 0.16 and 0.2, a 0.08-unit button press moved by 0.0128 and 0.016 world units respectively. The timer counted down from 0.75 to 0.40 in 60 active ticks, triggered release at the native 0.05 threshold and returned the lever to zero.

## Verification

| WP-9 command | Result |
| --- | --- |
| Experimental IOL discovery | 22 passed, including all four relocated Godot tests. Zero failures, errors or skips. |
| PlayLatch core, dynamic physics, ARKit room play, room revision and CLI | 44 passed. Zero failures, errors or skips. |

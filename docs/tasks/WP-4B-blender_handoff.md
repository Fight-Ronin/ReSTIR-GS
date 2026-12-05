# WP-4B Blender companion handoff

The [single-file add-on](../../examples/blender_addon/playlatch_bridge.py) and [artist guide](../../examples/blender_addon/README.md) are ready. The [verification suite](../../playlatch/tests/test_blender_addon.py) passed all eight tests, including the real Blender round trip and Godot cold reopen.

## Verified environment

| Component | Version or input |
| --- | --- |
| Blender | 5.3.0, Darwin release build `02f0899d78e3`, built 2026-11-10. Executable at `/Applications/Blender.app/Contents/MacOS/Blender`. |
| Godot | `4.7.2.stable.official.ed1daf0bf`, from `outputs/tools/Godot.app/Contents/MacOS/Godot`. |
| Capture | ARKitScenes `41069021`, fresh repaired export from `outputs/playlatch/route-trial/41069021/{first,raw}` with `playlatch/reference/arkit_41069021_selection.json`. |

Blender 4.x remains unverified at runtime. The add-on declares Blender 4.0 as its minimum and checks glTF operator options through RNA. This host provided Blender 5.3.0, and the official download host could not be resolved to obtain a 4.x build. The suite accepts a `BLENDER` executable override for that verification.

## Round trip and publication

- Blender registered and unregistered the panel and scene settings in both headless sessions. Import loaded three meshes with three intact IDs. The test tagged the tabletop, renamed it to `EditedTable`, and verified its original `DiningTabletop` ID in the exported GLB. The screen kept its boolean `visual_only` flag.
- The active-scene export produced a 2,888,824-byte `v2.glb`. PlayLatch loaded the binary and uniquely matched the 51-face tabletop. The test also checked that local panel settings were absent from the exported scene extras. A cancelled-export test confirmed that an interrupted write preserves the previous GLB and cleans up the staging directory.
- The publish operator called the repair interpreter on a temporary copy of the room. The new versioned GLB was byte-identical to the exported revision. The installed layout referenced both the new mesh and transfer manifest. The manifest reported `matched_unique` for `EditedTable` with one recipient and no block.
- Godot started with an empty import cache, imported the published GLB, and loaded `room.tscn` in a second process. The revised mesh used the authored `res://tabletop.tres` override with the edited roughness preserved on disk. Both processes exited successfully with zero errors. The disposable macOS editor profile and runtime used the system PEM certificate bundle.

## Verification commands and output

Run from the repository root. Bytecode writes were disabled to keep generated files out of the checkout.

```sh
export PYTHONDONTWRITEBYTECODE=1
"${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_blender_addon
```

```text
........
----------------------------------------------------------------------
Ran 8 tests in 10.349s

OK
Published room-065c182aa5f6c7d8769e.glb; transfer-a979bff9f55172835395.json; matched_unique, 51 faces
Godot 4.7.2.stable.official.ed1daf0bf; cold import and reopen: 0 errors; EditedTable uses res://tabletop.tres
Imported room-819efa863aea1926a3ec.glb: 3 meshes, 3 part_id tags; v2.glb 2,888,824 bytes; EditedTable matched_unique, 51 faces
```

`git diff --check` exited 0 with no output. A separate whitespace check covered all four new files because untracked files are excluded from the ordinary Git diff.

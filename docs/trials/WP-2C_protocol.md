# WP-2C external developer trial

Can developers preserve a material, a moved part and a working gameplay trigger when a room mesh changes topology? Three external Blender/Godot developers each perform both workflows on two unfamiliar captures. The moderator records twelve runs on the [scorecard](WP-2C_scorecard.csv). Reserve the prebuilt revisions for rehearsal and diagnosis.

## Moderator setup

Use the same workstation, capture data, software versions and task instructions for both methods. Record tool versions and participant familiarity in the notes. From the PlayLatch checkout, create the environment and build the master kit outside the repository.

```sh
python3.13 -m venv /tmp/wp2c-venv
. /tmp/wp2c-venv/bin/activate
python -m pip install -r playlatch/requirements-repair.txt
python -m pip check
python -c 'import cv2, trimesh, pycolmap, skimage, fast_simplification; from importlib.metadata import version; print(version("scikit-image"), version("fast-simplification"))'
blender --version
godot --version
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
kit=$(mktemp -d)
python -m playlatch.checks.prepare_wp2c_trial --output "$kit" --verify
```

Use Blender 5.3.0 and Godot 4.7.2. If they are app bundles, run their executables directly for the version checks and set `BLENDER` and `GODOT` to their respective executable paths. The Python check should print `0.26.0 0.2.0`. The distributed kit includes the CLI modules, Godot templates and dependency lists under `runtime/`. On the participant machine, open a terminal in the received kit and run the following before entering the assigned working scene. A moderator using the same machine can reuse the activated environment.

```sh
python3.13 -m venv /tmp/wp2c-participant
. /tmp/wp2c-participant/bin/activate
python -m pip install -r runtime/playlatch/requirements-repair.txt
export PYTHONPATH="$PWD/runtime${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
python -m playlatch pick-room --help
```

The generator reads each capture's `outputs/playlatch/route-trial/<id>/first` and `raw` (or `outputs/playlatch/arkitscenes-<id>`). It copies the frozen mesh, predictions, lock, available risk scores and five raw inputs into the kit. To prepare captures outside the checkout, put the original archives and trajectory under `$data/route-trial/<id>/raw`. For each ID set `raw` to that directory and `first` to its sibling `first` directory. Run `python -m playlatch freeze "$raw" "$first"` and `python -m playlatch score "$raw" "$first"`, then pass `--data "$data"` to the kit generator. A structure-only kit contains the instructions and JSON examples. Begin measured runs once both projects open and the moderator has observed the split and merge checks.

The two reference v1 projects (`room_native/` and `room_playlatch/`) have identical selected geometry and a standalone Godot launcher. The native timed input is the unsegmented `native_input.glb`. Before each run, copy the scene directory into a fresh participant workspace. Keep the master read-only. Use a fresh Godot user-data namespace per run (set a distinct application name in the working project before first launch, or use an isolated OS profile). Preserve it for the reopen check. This prevents a previous participant's **C** confirmation from carrying over. Give both methods the same capture frames, target names and reference views. Keep precomputed meshes, polygons and edit JSON with the moderator during timed work.

## Run order

| Participant | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- |
| P1 | A native | B PlayLatch | A PlayLatch | B native |
| P2 | B native | A PlayLatch | B PlayLatch | A native |
| P3 | B PlayLatch | A native | B native | A PlayLatch |

Each scene/method cell has three observations. Alternate scenes and give a break between runs. An odd participant count leaves a 2:1 imbalance in first-method exposure. Retain the order column when reporting learning effects. Give everyone the same untimed tool orientation on unrelated geometry.

## Participant task

**Scene A · 42445991.** Deliver separate, movable `DiningTable` and `WickerBasket` objects. The reference views are at 75331.727 and 75307.337 respectively. In Godot, move the table +0.50 m on world X, make only its surface cyan and attach a working pickup/trigger. The basket must remain independently movable and keep its finish. In Blender rename the table, select roughly half its faces across its width and use Separate → Selection. Keep both pieces in their original positions. Export a new binary glTF with custom properties. Check whether both pieces, the trigger and the unaffected room survive the change.

**Scene B · 41069021.** Separate `DiningTabletop` (view 401.471) and fill the observed screen gap with a visual-only plane (`ObservedScreen`, views 340.563–342.162). Apply the same movement, finish and trigger to the tabletop. Save two independent Blender revisions from v1. For the normal revision split the tabletop as in A. For the adversarial revision join the tabletop and `RoomShell` with the tabletop active so the joined mesh keeps the tabletop identity. Leave the screen patch separate. Test the merge **first on v1**, then test the normal split on a fresh copy of the same authored v1.

1. **Native Blender + Godot.** Import `native_input.glb` into Blender. Select and separate the target faces by hand. In B fit a plane over the gap and leave it without a collider. Create a fresh Godot project and export a working `native_v1.glb` into it. In Godot create an inherited scene from this GLB or instance it with editable children in a new scene. Use this as the native room for the authoring and replay steps. Keep a saved v1 project copy. Reimport each revised GLB at the same working asset path in a disposable project copy. Inspect the first result, then repair node paths, materials, collisions and signals by hand as needed. Record any warning and whether v1 stayed active automatically.
2. **PlayLatch.** In the working scene directory set `id=42445991` for A or `id=41069021` for B. Launch the picker with a fresh filename. For each part, draw the outline or choose a wand under **Click tool** and click inside the surface. Use the planar wand for a tabletop. Preview the selected faces and add exclusions for foreground occluders. For B, box the same observed screen plane in multiple fit frames and mark it visual-only. Preview the fitted geometry, save, and choose **Done & close**. Use the following commands for the measured export. The prebuilt `room_playlatch/` is available to the moderator as a reference.

   ```sh
   python -m playlatch pick-room first raw participant_selection.json --capture-id "$id"
   room=room
   python -m playlatch export-room first raw "$room" --selection participant_selection.json --repair
   ```

3. **Author in Godot for both methods.** Open the working project. For PlayLatch, run `python -m playlatch open-room "$room" --editor` and edit `room.tscn`. The command imports the exported GLB before starting the editor. Enable Editable Children where needed. Apply the offset and a saved material override. Add an `Area3D` with a `CollisionShape3D` under the selected table part, offset toward one side. Connect an overlap signal to a visible counter or log. Set collision layers/masks to match a test body or area. Cross the shape once, observe one event, then save and reopen v1. Record the shape location and which side should receive it after splitting. Hand the moderator the authored v1 checkpoint before reimport.
4. **Revise.** Import the working v1 GLB into Blender and make the revisions specified above. Record the intended recipient nodes before Godot reimport. Keep exports outside the installed project until the test starts. On PlayLatch run the following from the scene directory for each working copy. Set `room` to its authored project and `v2` to the participant's revision file.

   ```sh
   python -m playlatch revise-room "$room" "$v2" participant_selection.json raw
   ```

   The default merge result should return exit 1 with `published: false` and a `rejected_overscope` report. Run `python -m playlatch open-room "$room"` to preview the active project and test the original v1 trigger, position and finish. For the split, expect exit 0 and `matched_split`. Use the same `open-room` command to import the revised GLB and start the preview. Before pressing **C**, inspect the finish on both pieces, uncommitted displacement and disabled trigger. Press **C** once and test the displacement, collider, and one trigger event on the intended piece. Close the game completely and reopen the same project with the identical GLB. Repeat the checks and record whether a second confirmation was requested. Omit edit overrides to exercise the authored material and transform. The moderator can use `--edits edits.json` for an untimed diagnostic replay.

## Moderator scoring and decision

Start timing at the first task action. Stop at saved, reopened and functionally verified results, or when the participant abandons the run. Pause all clocks for breaks. Record seconds in mutually exclusive buckets.

| Field | Observation |
| --- | --- |
| `machine_wait_s` | Unattended import, fitting, export, matching, startup and reload. If the developer works during a wait, count the overlapping interval once as active work. |
| `pick_or_prepare_s` | Hands-on part selection, plane fitting, preparing and importing v1. |
| `authoring_edit_s` | Hands-on v1 scene/material/trigger authoring plus the prescribed Blender topology edits. |
| `reimport_rebind_s` | Hands-on reimport, inspection, manual repair, confirmation, and functional verification through reopen. Include failed attempts. |
| `human_active_total_s` | Sum of the three active buckets. Keep machine wait separate. |
| `silent_misbindings` | At first reimport, before repairs, count each intended edit (finish, displacement, gameplay attachment) applied to a wrong recipient without warning, once per edit per revision. Record recipient and evidence. A missing/disabled trigger is a survival failure; record it separately. |
| `blocked_safely` | For B, enter 1 only if the merge was stopped automatically and v1 still plays correctly without manual rollback. Enter 0 otherwise. Use NA for A. |
| `gameplay_attachment_survived` | Enter 1 if the original attached trigger on the correct piece fires exactly once after split confirmation/reopen without rebuilding or rebinding it. Enter 0 otherwise. Record first-import state and any eventual manual repair. |
| `exported_v2_voluntarily` | After the timed task, offer the same optional change and another v2 export. Let the developer decline. Record 1 only for a participant who chooses and completes that optional export, 0 for a decline, NA if unobserved. Record the artifact or reason and the answer to “Would you export v2 this way again?” separately in notes. |
| `notes` | Record split pending state, whether C was needed once, persistence after reopen, material/offset on each half, trigger event count, shell/basket/screen checks, warnings, help and incomplete work. Use NA with reason for an unobservable measure. |

For each participant/scene pair, compare the two `reimport_rebind_s` values. Report all six pairs and the pooled active repair reduction `1 − sum(PlayLatch reimport_rebind_s) / sum(native reimport_rebind_s)`. Also report total human active time, machine wait and voluntary exports by method. The gate requires completed paired observations, a positive native denominator, **at least 30% less active repair/rework**, **zero silent critical misbindings on PlayLatch**, safe v1 retention on B, and working attachments and confirmed splits after reopen. Record actual voluntary export decisions and reasons without assigning an assumed retention target. If any pair is incomplete, report the missing result and leave the gate open. Automated fixture results belong in the moderator preflight only.

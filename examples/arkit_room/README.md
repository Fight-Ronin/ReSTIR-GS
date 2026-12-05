# Play the ARKitScenes dining room in Godot 4.7.2

## Export and try the room

From the repository root, use the PlayLatch Python environment and the prepared capture. Choose an empty output directory on the first export.

```sh
trial=outputs/playlatch/route-trial/41069021
python -m playlatch export-room "$trial/first" "$trial/raw" /tmp/arkit-dining --repair
```

Open the exported `project.godot` in Godot 4.7.2, wait for the GLB import and press F6 with `review.tscn` open, or F5 to run the project. The exported folder can also be copied to another machine and opened directly.

| Mode | Controls |
| --- | --- |
| Recorded route | Space plays or pauses. Left and Right step one recorded frame. R restarts playback. |
| Free camera | F leaves the route. WASD moves, Q/E lowers or raises the camera, and holding the right mouse button turns it. F returns to the selected frame. |
| Walk | P starts at the current view. WASD walks, gravity settles the capsule onto nearby geometry, and holding the right mouse button turns the view. P returns to the selected frame. |

Press **1–4** in any mode to change the look of the current view. The HUD shows the active style.

| Key | Style | Effect |
| --- | --- | --- |
| 1 | Clean PBR (default) | Original environment and light, with the post-process quad hidden |
| 2 | Cel / Toon | Four brightness bands with ink lines at silhouettes and creases |
| 3 | Painterly / Kuwahara | Edge-preserving smoothing and a warm canvas tint |
| 4 | Retro PS1 / Lo-Fi | Chunky pixels, ordered dithering, reduced color depth and distance fog |

Scripts can call `review.set_style(0)` through `review.set_style(3)`. The preview changes its own light, environment and camera-mounted screen pass. It reads screen color and depth, so authored finishes, split confirmations, colliders and gameplay triggers all carry through a style switch. The exported GLB needs no edits or reimport.

In Walk, aim the crosshair at the dining tabletop and press **E**. It moves 1.5 metres along your horizontal viewing direction, taking its collider with it. Walk into the cleared space. Press **E** again from anywhere to restore the part. Leaving Walk also restores it. The HUD names the targeted part and marks the screen patch `[visual-only]`. The room shell and visual patches are fixed. The scan has gaps outside the observed area. If you fall through one, press P to return to the route.

## Install in an existing game

1. Close the standalone preview and copy the entire exported folder to a staging directory. In that copy, remove the standalone launcher `project.godot` and any editor-created `.godot/` cache. Godot skips nested projects when scanning a host game's assets.
2. Move the staged folder to any location inside your independent Godot 4.7.2 project, such as `res://levels/dining/`. Open the host project and wait for import. Drag `levels/dining/room.tscn` into your level. It uses your game's own camera, controls and lighting. You can also run the installed `review.tscn` with F6 for the supplied player.
3. Both `room.tscn` and `generated/layout.tscn` build static triangle colliders on scene startup. Bodies use the default physics layer 1 and belong to the group `playlatch_collider`. Host interaction rays can read `get_meta("part_id")` on the body they hit.

## Make an edit that survives re-export

Open the installed `room.tscn` in the editor. Expand the inherited geometry and select `RoomGeometry/DiningTabletop` (enable **Editable Children** on the geometry instance if needed). Move the tabletop with the transform gizmo and save the scene. To change its finish, open the adjacent `tabletop.tres`, edit its albedo colour or roughness, and save the material. Run the preview again to check the edited position and its collision.

Re-export to the **installed room folder** from the repository. For example:

```sh
python -m playlatch export-room "$trial/first" "$trial/raw" /path/to/game/levels/dining --repair
```

Godot imports the new assets. Reopen the scene or restart the running game. The exporter updates `generated/layout.tscn` to reference content-hashed meshes, route data and the collision script. It preserves the authored wrapper, material and preview files. Keep permanent edits in those authored resources and keep selected part names stable across revisions. Existing exports retain their original preview scripts. To try the new Walk UI with an older package, make a fresh export and bring over any custom preview changes.

## Carry an edit onto changed topology

Export the initial room with the current templates to get the confirmation HUD. Keep the selection and raw capture used for the original export. After renaming, splitting or merging geometry in your modeller, export a new GLB and publish it to the installed room.

```sh
marks=playlatch/reference/arkit_41069021_selection.json
python -m playlatch revise-room /tmp/arkit-dining /path/to/revised.glb "$marks" "$trial/raw"
```

This reads the external finish and translation from the authored wrapper at startup. To specify changes per selected part, pass `--edits edits.json`. The command prints the path to the evidence report. Let Godot import the new mesh and reopen the preview.

| Report decision | What happens in the room |
| --- | --- |
| `matched_unique` | The matched mesh takes the finish and translation immediately. |
| `matched_split` | Each piece previews the finish at its imported position. Press **C** in the preview or in Walk to move all pending pieces and their colliders. |
| `rejected_overscope` or `unresolved` | The installed room keeps playing its previous layout. With `--allow-blocked`, the HUD shows the blocked part and the revised mesh receives none of its edits. |

Add gameplay nodes such as an `Area3D` with a `CollisionShape3D`, or a `Marker3D`, directly under the editable part in `room.tscn`. On a unique match, `revise-room` carries those same nodes, their local transforms and their signal connections onto the revised part. On a split, an offset attachment follows the piece with the nearest bounding-box center. An attachment at the origin follows the first recipient. The HUD lists pending attachments, and their processing and collisions stay disabled until **C** confirms the move. In a blocked audit, the room holds the disabled subtrees under `Room/BlockedAttachments` and reports the part, count and reason in the HUD and `diagnostics()`.

Confirmations live in `user://playlatch_repairs/<room_id>.json` in the running Godot project's user data directory. Reopening or republishing the same GLB reuses a decision for the same part and recipient indices. A different GLB hash prompts again. Host games can call `pending_confirmations()`, `confirm_part(name)` and `diagnostics()` on the revised room instance. For packaged game builds, include `generated/transfer-*.json` in Godot's non-resource export filter.

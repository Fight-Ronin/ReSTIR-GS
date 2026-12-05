# PlayLatch Room Bridge for Blender

Edit an exported PlayLatch room in Blender and publish the revision back to its Godot project. The add-on uses Blender’s built-in glTF importer and exporter. Publishing uses a separate Python environment that can run `python -m playlatch revise-room --help`.

## Install and open a room

1. In Blender 4.x or 5.3, open **Edit → Preferences → Add-ons**. Open the menu at the top right, choose **Install from Disk**, and select [playlatch_bridge.py](playlatch_bridge.py). Earlier 4.x versions label this action **Install**. Enable **PlayLatch Room Bridge**.
2. Start with an empty scene. The bridge imports into the current scene and exports its contents, so remove the startup cube and any unrelated objects you do not want in the GLB.
3. In the 3D Viewport, press **N** and open **PlayLatch**. Set **Room Dir** to the installed Godot room containing `room.tscn` and `generated/layout.tscn`. Click **Import Installed Room GLB**. The status shows the mesh and tag counts. For a previously published room, the importer uses the original PlayLatch reference recorded in its layout. To continue a prior Blender edit, reopen the saved `.blend`.

Import reads the room’s `README.md` to fill **Selection JSON**, **Raw Capture**, and **Format** when available. It also looks for **Python** in the active virtual environment, the temporary PlayLatch repair environment, and then on your path. Click **Auto-Fill from Room** to repeat detection without importing another mesh. Both actions preserve paths you entered and any explicit format.

## Edit and export

Select a mesh to inspect its `part_id` and `visual_only` in the panel. You can subdivide or decimate geometry, rename an object, split a mesh, or relocate a part. Keep the original `part_id` when renaming a part. After splitting, inspect the tags on both pieces. The transfer manifest records how PlayLatch matched the revised geometry.

Use **Tag part_id from Name** when the selected objects’ names are their intended IDs. The button tags each selected mesh. You can edit an individual ID in the inspector and toggle **visual_only** for visual geometry that should be excluded from transfer. Use **Adjust Last Operation** (F9) immediately after tagging to supply an explicit ID or visual-only flag.

Set **v2 GLB** to the working output file, then click **Export v2 GLB**. A blank path writes `v2.glb` beside the room directory, or into Blender’s temporary directory if **Room Dir** is also blank. The exporter writes a Y-up binary glTF with node extras and applies modifiers when supported. The status shows the completed path and byte size.

## Publish to Godot

1. Set **Selection JSON** to the selection used to export the room and **Raw Capture** to its calibrated RGB-D capture. For a supported archive, paste the full `.tgz` or `.zip` path into the field.
2. Set **Python** to the interpreter in the environment with PlayLatch and its capture dependencies. Leave **Format** at **Auto** or select **ARKit**, **TUM**, or **Polycam**.
3. Click **Export & Publish to Godot**. On success, the status names the versioned GLB. Reopen the Godot project and load `room.tscn` to see the revision with transferred overrides.
4. If the status says **Blocked**, inspect the named parts and the reported `generated/transfer-*.json` under **Room Dir**. Correct the edit and publish again, or explicitly enable **Allow Blocked** to publish with the blocked edits disabled.

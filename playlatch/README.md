# PlayLatch room pipeline

PlayLatch reconstructs a room from registered RGB-D observations, exports the selected geometry to a Godot project, and matches authored part edits to a revised GLB.

## Run a room

Run these commands from the repository root with the project Python environment active. The `raw` directory must contain `lowres_wide.traj` and the original `lowres_wide.zip`, `lowres_wide_intrinsics.zip`, `lowres_depth.zip`, and `confidence.zip` archives. For a new freeze, install the reconstruction dependencies as well. [Environment setup](tests/README.md)

```sh
raw=outputs/playlatch/route-trial/41069021/raw
work=$(mktemp -d)
marks="$work/selection.json"
python -m playlatch freeze "$raw" "$work/frozen"
python -m playlatch score "$raw" "$work/frozen"
python -m playlatch pick-room "$work/frozen" "$raw" "$marks" --capture-id 41069021
python -m playlatch export-room "$work/frozen" "$raw" "$work/room" \
    --selection "$marks" --repair --overlay "$work/fit.jpg"
```

`pick-room` opens the local editor and prints its URL. Browse fit frames, inspect depth gaps in pink, and use the high-risk frame labels to find views near risky review intervals. Add a part, click its outline, and draw any exclusions. Parts claim triangles in list order. For a planar patch, drag a box over the same surface in each contributing frame. **Preview** shows the fitted geometry over the source pixels. **Save selection.json** validates the marks and displays the export command. Press Ctrl-C in the terminal to end the session. Reopening the same selection file restores it for editing.

The capture ID defaults to the raw directory name. Pass `--capture-id` when the directory has a generic name such as `raw`. Use `--no-browser` to open the printed URL yourself. The default listener uses `127.0.0.1` and an automatically assigned port, configurable with `--host` and `--port`.

`freeze` records fit-only geometry, held-out route predictions and input hashes in a fresh directory. `score` verifies the hashes and writes `score.json`, `truth.npz` and the visual comparison `route-check.jpg`. Open the exported `room/project.godot` in Godot to walk the room. Re-exporting to the same room updates its generated geometry and preserves authored scenes and materials. [Room controls and embedding](../examples/arkit_room/README.md)

To transfer an edit, supply the original and revised GLB paths and a JSON object keyed by selected part name. The resulting manifest records the recipient node indices, matching evidence, and any required confirmation.

```sh
python -m playlatch transfer-room "$v2_glb" "$marks" "$raw" \
    --v1-glb "$v1_glb" --edits "$edits_json" --output "$work/manifest.json"
```

## Publish a room revision

```sh
python -m playlatch revise-room "$work/room" "$v2_glb" "$marks" "$raw" --edits "$edits_json"
```

The edit file maps source selection names to changes. This example colors the tabletop cyan and moves it half a metre along the positive X axis.

```json
{"DiningTabletop": {"material_rgba": [0, 1, 1, 1], "translation_world_m": [0.5, 0, 0]}}
```

`material_path` accepts a Godot resource path or a path relative to the installed room. An RGBA edit adjusts a per-part copy of the finish. Omit `--edits` to replay the authored material override and translation for each selected part. Supplied fields take precedence over the corresponding authored values.

The JSON result names the content-hashed transfer report and gives the publication decision. A blocked part leaves the active layout intact and returns exit status 1. Use `--allow-blocked` to inspect the revision in Godot with blocked edits suppressed. Press **C** in the preview to confirm pending split displacements. Reopening the same GLB restores the decision. A changed GLB requires a fresh confirmation. [Godot workflow](../examples/arkit_room/README.md)

## Verification

`python -m playlatch smoke` runs the full test suite. To render and compare the default 41069021 room before and after a material edit, run the following with Godot and FFmpeg on your path.

```sh
python -m playlatch check-room "$work/frozen" "$raw" "$work/review" --godot godot --ffmpeg ffmpeg
```

## Source layout

| Path | Responsibility |
| --- | --- |
| `cli.py` | Arguments and dispatch for the public commands |
| `core/` | Metric observations, reconstruction, visibility, GLB I/O, room export and edit matching |
| `adapters/arkitscenes.py` | Raw archive reader, calibration, freeze verification and ARKitScenes room conventions |
| `reference/` | Fit selections for captures 41069021 and 42445991 |
| `../examples/arkit_room/` | Godot room templates used by the exporter |
| `checks/` | Smoke runner, room review and Blender/Godot transfer benchmark |
| `tests/` | CLI, core, adapter and Godot package tests |

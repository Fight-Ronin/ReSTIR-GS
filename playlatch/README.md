# PlayLatch scene pipeline

PlayLatch reconstructs a 3D scene from registered RGB-D observations or pure-RGB phone video, exports selected geometry to a Godot 4 project, and matches authored part edits across topology revisions.

> **CLI naming note:** Canonical subcommands use concise verbs (`pick`, `export`, `open`, `transfer`, `revise`, `upgrade`, `assetize`, `audit`, `plan`, `build`, `check`). All legacy `*-room` command names and `--room-height-m` remain supported as aliases.

From the repository root, install the core, repair and video dependencies in your active Python environment and check which tools are available.

```sh
pip install -e ".[all]"
python -m playlatch doctor
```

Use `python -m playlatch doctor --json` for machine-readable paths, versions and status. By default the exit code reflects the five core Python dependencies. Add `--strict` to also require the repair and video dependencies, the Depth Anything V2 Small ONNX model, Godot and Blender. Node is informational. To check a model outside the default cache, set `PLAYLATCH_MONO_MODEL` to its path and pass that path to `ingest-video --mono-model` when ingesting.

## Run a scene

Run these commands from the repository root with the project Python environment active. For ARKitScenes, the `raw` directory must contain `lowres_wide.traj` and the original `lowres_wide.zip`, `lowres_wide_intrinsics.zip`, `lowres_depth.zip`, and `confidence.zip` archives. For a new freeze, install the reconstruction dependencies as well. [Environment setup](tests/README.md)

```sh
raw=outputs/playlatch/route-trial/41069021/raw
work=$(mktemp -d)
marks="$work/selection.json"
python -m playlatch freeze "$raw" "$work/frozen"
python -m playlatch score "$raw" "$work/frozen"
python -m playlatch pick "$work/frozen" "$raw" "$marks" --capture-id 41069021
python -m playlatch export "$work/frozen" "$raw" "$work/scene" \
    --selection "$marks" --repair --textured --pbr-maps --overlay "$work/fit.jpg"
python -m playlatch open "$work/scene"
```

`pick` (alias `pick-room`) opens the local editor and prints its URL. Browse fit frames, inspect depth gaps in pink, and use the high-risk frame labels to find views near risky review intervals. Add a part, click its outline, and draw any exclusions. Parts claim triangles in list order. For a planar patch, drag a box over the same surface in each contributing frame. **Preview** shows the fitted geometry over the source pixels. **Save selection.json** validates the marks and displays the export command. Press Ctrl-C in the terminal to end the session. Reopening the same selection file restores it for editing.

For ARKitScenes, the capture ID defaults to the raw directory name. Pass `--capture-id` when the directory has a generic name such as `raw`. Use `--no-browser` to open the printed URL yourself. The default listener uses `127.0.0.1` and an automatically assigned port, configurable with `--host` and `--port`.

For a one-click selection, use `auto-select` with a fit-frame timestamp and a pixel on the part. It combines observations from multiple views into a 3D selection. Supply `--output-dir` for an RGBA cutout and preview. A box prompt uses `--box X0 Y0 X1 Y1` in place of `--point X Y`.

```sh
python -m playlatch auto-select "$work/frozen" "$raw" "$marks" --append \
    --name Chair --stamp "$fit_stamp" --point "$x" "$y" --output-dir "$work/cutouts"
```

`freeze` records fit-only geometry, held-out route predictions and input hashes in a fresh directory. `score` verifies the hashes and writes `score.json`, `truth.npz` and the visual comparison `route-check.jpg`. Re-exporting to the same room updates its generated geometry and preserves authored scenes and materials. [Room controls and embedding](../examples/arkit_room/README.md)

To fill small depth gaps and apply six Taubin smoothing iterations, run `python -m playlatch freeze "$raw" "$work/frozen-completed" --complete-holes --smooth 6`. Both options also work independently with ARKitScenes, TUM or Polycam. Either option activates missing-face color recovery. The optional `completion` entry in `freeze.json` counts synthesized triangles before simplification and recovered or fallback colors on the final mesh.

Add `--complete-planes` to `freeze` to extend dominant planes into unobserved gaps while preserving measured free space.

To bake calibrated multi-view RGB observations into an embedded PNG texture atlas instead of per-triangle vertex colors, add `--textured` (and optionally `--texture-size 2048`) to `export` across ARKitScenes, TUM or Polycam. Textured exports preserve `scene_transfer`, authored material overrides, collision shapes and all four preview styles.

Use `export` with `--textured --pbr-maps --exposure-align --inpaint-unbaked` to balance exposure across views, fill unobserved texels within each UV chart, and embed fast CPU-baked PBR surface maps (voxel-cone geometric Ambient Occlusion, dielectric Roughness, chart-masked tangent-space Normals, and glTF `TANGENT` attributes). Passing `--pbr-maps` automatically enables `--textured`.

To spawn a selected part as a dynamic `RigidBody3D` prop on scene load (driven via `RemoteTransform3D` so its SceneTree path, authored `material_override`, and attached `Area3D` triggers stay intact), set `"physics_mode": "dynamic"` on that part entry in `selection.json`. In Walk mode (**P**), aim at any solid non-shell part and press **E** to slide it aside, **G** to grab/drop it as a dynamic rigid body, or **T** to toss/push it across the scene; leaving Walk restores promoted parts and their original static colliders.

In a freshly exported scene preview, press **1** for Clean PBR, **2** for Cel / Toon, **3** for Painterly / Kuwahara or **4** for Retro PS1 / Lo-Fi. Switching styles works during route playback, free camera and Walk, including on parts with authored material overrides.

`python -m playlatch open SCENE_DIR [--godot PATH] [--editor] [--import-only]` runs Godot's `--headless --import` before opening the preview. This builds the import cache for new `.glb` files and avoids the “No loader found” error on first launch after export or revision. Use `--editor` to author the scene in Godot or `--import-only` to prepare the cache and exit. The command checks `--godot`, the `GODOT` environment variable, the checkout's `outputs/tools/Godot.app/Contents/MacOS/Godot`, then `godot` on `PATH`.

To transfer an edit, supply the original and revised GLB paths and a JSON object keyed by selected part name. The resulting manifest records the recipient node indices, matching evidence, and any required confirmation.

```sh
python -m playlatch transfer "$v2_glb" "$marks" "$raw" \
    --v1-glb "$v1_glb" --edits "$edits_json" --output "$work/manifest.json"
```

## TUM RGB-D input

`freeze`, `score`, `pick`, `export`, `transfer`, `revise`, `upgrade`, `brief-part`, `assetize`, `audit`, `render-qa` and `build` accept `--format auto|arkit|tum|polycam` and default to automatic detection. For TUM, pass the extracted sequence directory, its `.tgz` or `.tar.gz` archive, or a directory containing one TUM archive. The three indices `rgb.txt`, `depth.txt` and `groundtruth.txt` belong together at the sequence root. An archive can place them inside one enclosing directory. The default TUM capture ID is the sequence directory name, or the archive basename for a flat archive. Archive reads use temporary disk space for the unpacked sequence.

```sh
raw=outputs/playlatch/freiburg1-room/source/room.tgz
work=$(mktemp -d)
python -m playlatch freeze "$raw" "$work/frozen" --format tum
python -m playlatch score "$raw" "$work/frozen" --format tum
python -m playlatch pick "$work/frozen" "$raw" "$work/selection.json"
python -m playlatch export "$work/frozen" "$raw" "$work/scene" --selection "$work/selection.json"
```

Each RGB exposure uses the nearest depth image and ground-truth pose within 20 ms. Depth PNGs store unsigned 16-bit values at 5,000 units per metre, with zero for missing measurements. Sequence and archive names identify Freiburg 1, 2 and 3 calibration. Other names use the ROS pinhole default scaled to the image size. [TUM RGB camera calibration](https://cvg.cit.tum.de/_media/teaching/ss2023/mvg2023/material/chapter04_camera_calibration.pdf#page=13)

To override calibration, place `intrinsics.json` beside the indices. It accepts a 3×3 `k` or `fx`, `fy`, `cx`, `cy` in pixels, optional image `width` and `height`, OpenCV `dist` coefficients, `depth_scale` in metres per unit, and a rigid 4×4 `capture_to_gltf` matrix. RGB and depth share a square-pixel output grid. Rectification uses bilinear sampling for RGB and nearest-neighbor sampling for depth. By default capture coordinates `(x, y, z)` become glTF `(x, z, -y)`. Exporting without a selection produces a room shell.

## Polycam Raw and `transforms.json` input

Pass the capture directory or a ZIP containing one capture at the archive root or inside one enclosing folder. For a Polycam Raw export, frames are paired by filename stem. For example, one exposure can contain these files.

```text
keyframes/images/0001.jpg
keyframes/depth/0001.png
keyframes/confidence/0001.png
keyframes/cameras/0001.json
```

RGB can be JPEG or PNG. A matching image in `corrected_images/` takes precedence, with its `corrected_cameras/` calibration when present. The camera JSON supplies `fx`, `fy`, `cx`, `cy`, `width`, `height`, `timestamp` and the three camera-to-world rows `t_00` through `t_23`. Depth PNGs store unsigned 16-bit millimetres, with zero for missing depth. If a frame has a confidence PNG, reconstruction and picking use only level 2. Transfer and revision use all positive measured depths.

A generic capture has a root `transforms.json` and registered images at the paths it specifies. The following one-frame excerpt shows the fields. Freeze needs at least five registered frames, and scoring needs three measured review frames in one one-second bin.

```json
{
  "fl_x": 600, "fl_y": 610, "cx": 320, "cy": 240, "w": 640, "h": 480,
  "depth_scale": 0.001, "coordinate_convention": "opengl",
  "frames": [{
    "file_path": "images/0001.png", "depth_file_path": "depth/0001.png",
    "timestamp": 0.0,
    "transform_matrix": [[1,0,0,0], [0,1,0,0], [0,0,1,0], [0,0,0,1]]
  }]
}
```

Frames can override the top-level calibration, pose convention and depth scale. `depth_scale` gives metres per stored unit and defaults to `0.001`. Poses are metric camera-to-world matrices. The default `opengl` camera looks along −Z with +Y up. Set `opencv` for a camera looking along +Z with +Y down. Timestamps are in seconds. Missing times are interpolated between known frames and use 30 frames per second outside that range.

Polycam Raw preserves the ARKit Y-up world in glTF. For `transforms.json`, the adapter maps the Nerfstudio Z-up world to glTF as `(x, z, -y)`. Supply metric, Z-up poses for a custom COLMAP export. [Nerfstudio coordinate conventions](https://docs.nerf.studio/quickstart/data_conventions.html#coordinate-conventions)

All frames use the first registered camera's image dimensions, scaled proportionally to a maximum long edge of 640 pixels. Intrinsics follow the resize. Non-square pixels are rectified about the principal point. Depth and confidence use nearest-neighbor sampling throughout. Draw selections on the picker preview to use this calibrated pixel grid.

```sh
raw=/path/to/iphone-capture.zip
work=$(mktemp -d)
python -m playlatch freeze "$raw" "$work/frozen" --format polycam
python -m playlatch score "$raw" "$work/frozen"
python -m playlatch pick "$work/frozen" "$raw" "$work/selection.json"
python -m playlatch export "$work/frozen" "$raw" "$work/scene" --selection "$work/selection.json"

# The same workflow accepts a directory containing transforms.json and depth PNGs.
python -m playlatch freeze /path/to/transforms-capture "$work/transforms-frozen" --format auto
```

## Phone video or photo folder input (`ingest-video`)

Without a LiDAR sensor (for example, using a standard Samsung, Pixel or DSLR video or photo folder), convert an RGB video (`.mp4`/`.mov`/`.mkv`) or directory of photos into a calibrated `transforms.json` + 16-bit depth capture using OpenCV and CPU `pycolmap` (no `ffmpeg` or GPU required):

```sh
python -m playlatch ingest-video /path/to/scene.mp4 "$work/capture" --max-frames 48 --scene-height-m 2.6 --level-from-depth
python -m playlatch freeze "$work/capture" "$work/frozen" --complete-holes --smooth 4
python -m playlatch pick "$work/frozen" "$work/capture" "$work/selection.json"
python -m playlatch export "$work/frozen" "$work/capture" "$work/scene" \
    --selection "$work/selection.json" --textured --pbr-maps --texture-size 2048
python -m playlatch open "$work/scene"
```

`ingest-video` selects the sharpest frame per time bucket to drop motion blur, recovers distortion-free pinhole poses via `pycolmap`, levels camera-up to `+Z` (with optional `--level-from-depth` gravity refinement from dense surface normals), and scales to `--scene-height-m` (or an explicit `--scale-meters`). With `onnxruntime` and the cached Depth Anything V2 Small ONNX model (`--depth-backend auto|mono-sfm`, or `--mono-model PATH`), it aligns dense per-frame relative inverse depth to the SfM sparse 3D points with multi-view contradiction filtering; otherwise it falls back cleanly to CPU stereo (`--depth-backend stereo`) or accepts precomputed 16-bit millimetre maps via `--depth-dir`.

## Upgrade scanned parts to low-poly

`upgrade` (alias `upgrade-room`) replaces rough selected `v1` scan parts with verified low-poly `v2` meshes, normalizes each upgraded part's pivot to its base center, and scores every candidate across calibrated multi-view RGB-D depth, silhouette IoU, free-space consistency, and `scene_transfer` acceptance. Pass `--candidate PART=PATH.glb` (repeatable) to evaluate externally generated meshes (e.g., from Blender `bpy` scripts or 3D generators) through the same verifier.

```sh
python -m playlatch upgrade "$v1_glb" "$marks" "$raw" "$v2_glb" \
    --heal-floor --overlay "$work/upgrade.png" --report "$work/upgrade.json"
python -m playlatch revise "$work/scene" "$v2_glb" "$marks" "$raw"
```

### Upgrade & Publish in Godot

In the Godot **PlayLatch** bottom panel, choose the selection JSON, raw capture directory and Python executable that has PlayLatch installed. Click **Upgrade & Publish** to fit parametric geometry to the selected physical parts. Enter a **Part** name to limit the upgrade. **Heal floor** starts enabled and adds a two-triangle floor patch under each floor-standing winner.

For an asset-library or AI-generated model, choose an upright, embedded **Candidate GLB**. With **Part** empty, the panel tries the asset against every physical part in the selection. The upgrader keeps an already aligned placement eligible and tries four horizontal orientations with uniform scale. Calibrated depth, observed free space and the transfer decision determine which recipe wins. The importer preserves face-averaged vertex colors and uses the primitive material's base color when vertex colors are absent.

The panel uses the installed v1 reference for each upgrade, stages the scored GLB in a temporary directory and publishes the winning recipes through `revise-room`. The notice lists the recipes and healed face count. If every pose of the supplied asset fails review, the panel displays the rejection and keeps the active revision.

To inspect all hypotheses and their total and extension free-space violation ratios before publication, run the CLI directly. Replace the part name with one from your selection.

```sh
part=DiningTabletop
python -m playlatch brief-part "$v1_glb" "$marks" "$raw" "$work/briefs" --parts "$part"
python -m playlatch upgrade-room "$v1_glb" "$marks" "$raw" "$work/v2.glb" \
    --parts "$part" --candidate "$part=$candidate_glb" --heal-floor \
    --diagnose "$work/diag" --report "$work/upgrade.json"
```

`brief-part` exports a structured 3D metric brief (`<part>_brief.json`, including surface-normal decomposition, facing frame, floor height and parametric baseline scores) and a multi-view contact sheet (`<part>_views.png`) for agentic or external modeling. Passing `--diagnose DIR` to `upgrade-room` writes per-candidate red/green/cyan verification strips and 3D free-space violation centroids even when a candidate is rejected. The CLI also evaluates parametric recipes when an external candidate is supplied. Check each part's `selected_recipe` and each candidate's `accepted` field in the report. For an automatically aligned asset, `metadata.alignment` records uniform scale, yaw about capture-world up, capture-world translation in metres, and whether the fit used a supporting floor.

Use `upgrade-room --library-dir DIR` to evaluate library meshes alongside explicit `--candidate` entries. For each selected physical part, discovery takes up to eight GLBs from `DIR/<part>/`. If that folder has no GLBs, it looks for top-level filenames containing the part name, then falls back to all top-level GLBs. Use `--parts` to limit discovery and upgrading.

After upgrading, `rebake-parts` projects calibrated HD photos onto new UV atlases for the named low-poly parts. Write the result to a new GLB and use that path when publishing the revision.

```sh
python -m playlatch rebake-parts "$v2_glb" "$raw" "$work/v2-textured.glb" \
    --parts "$part" --texture-size 2048 --max-views 64
```

### Repair generated assets with RGB-D feedback

`assetize` (alias `assetize-room`) reads the installed scene's v1 mesh, writes a metric brief for each physical part, and verifies each round of candidates against the capture. The following command lets a local generator repair rejected parts and publishes the consolidated GLB through the scene's revision gate.

```sh
python -m playlatch assetize "$work/scene" "$marks" "$raw" --parts "$part" \
    --command-provider 'python generate_part.py' --work-dir "$work/assetize" \
    --output-glb "$work/v2.glb" --report "$work/assetize.json" --publish
```

The generator reads `PLAYLATCH_BRIEF_JSON` and writes to `PLAYLATCH_OUTPUT_GLB`. It also receives `PLAYLATCH_PART_NAME`, `PLAYLATCH_ROUND_IDX` (starting at 1), `PLAYLATCH_FEEDBACK_JSON` and `PLAYLATCH_CUTOUT_PNG`. Optional paths are empty when absent. Each value also has a lowercase command placeholder, such as `{feedback_json}`. Repeat `--command-provider` or `--library-dir` to combine generators or libraries. Libraries contribute in round one. For an HTTP generator, pass `--http-provider URL --cutout-dir DIR` and optionally `--api-key-env VAR`. The multipart request includes the image, brief, part name, round index and any feedback JSON.

By default, an external candidate converges when the verifier accepts it and its total free-space violation ratio is at most 0.10. Only unconverged parts continue, for up to three rounds. Adjust these limits with `--target-fs-max` and `--max-rounds`. Inspect `round_*/feedback/` for the reason, local violation centroid and diagnostic overlay path. The report lists each round's candidates and the final selected recipes. Without providers, the verifier evaluates built-in parametric recipes. Floor healing is enabled by default.

`--rebake-uv auto` preserves upgraded parts with an artist base-color texture and bakes capture photos onto untextured upgrades at 1024 px. Use `always` to rebake every upgrade, `never` to skip baking, or `--rebake-size` to change the resolution. Omit `--publish` to inspect the final GLB before installation.

## Publish a scene revision

```sh
python -m playlatch revise "$work/scene" "$v2_glb" "$marks" "$raw" --edits "$edits_json"
python -m playlatch open "$work/scene"
```

The edit file maps source selection names to changes. This example colors the tabletop cyan and moves it half a metre along the positive X axis.

```json
{"DiningTabletop": {"material_rgba": [0, 1, 1, 1], "translation_world_m": [0.5, 0, 0]}}
```

`material_path` accepts a Godot resource path or a path relative to the installed room. An RGBA edit adjusts a per-part copy of the finish. Omit `--edits` to replay the authored material override and translation for each selected part. Supplied fields take precedence over the corresponding authored values.

The JSON result names the content-hashed transfer report and gives the publication decision. A blocked part leaves the active layout intact and returns exit status 1. Use `--allow-blocked` to inspect the revision in Godot with blocked edits suppressed. Press **C** in the preview to confirm pending split displacements. Reopening the same GLB restores the decision. A changed GLB requires a fresh confirmation. [Godot workflow](../examples/arkit_room/README.md)

For native Blender editing, install [PlayLatch Room Bridge](../examples/blender_addon/playlatch_bridge.py) via **Edit → Preferences → Add-ons → Install from Disk** to import the installed `room-*.glb`, inspect or tag `part_id` properties, export `v2.glb` with glTF extras intact, and publish revisions directly back to Godot. [Blender add-on guide](../examples/blender_addon/README.md)

## Verification

`python -m playlatch smoke` runs the full test suite. To render and compare the default 41069021 room before and after a material edit, run the following with Godot and FFmpeg on your path.

```sh
python -m playlatch check-room "$work/frozen" "$raw" "$work/review" --godot godot --ffmpeg ffmpeg
```

## Source layout

| Path | Responsibility |
| --- | --- |
| `cli.py` | Arguments and dispatch for the public commands |
| `core/` | Metric observations, reconstruction, visibility, GLB I/O, `scene_export`, `scene_package`, `scene_upgrade` and `scene_transfer` |
| `frontends/` | Multi-view part selection, RGBA cutouts, `scene_audit` / `scene_plan` / `build_scene`, `render_qa`, and external/cloud mesh candidate providers |
| `adapters/arkitscenes.py` | Raw archive reader, calibration, freeze verification and ARKitScenes room conventions |
| `adapters/tum_rgbd.py` | TUM directory and archive reader, timestamp registration, rectification and room commands |
| `adapters/polycam.py` | Polycam Raw and Nerfstudio `transforms.json` reader, calibration and room commands |
| `adapters/video_ingest.py` | Phone video / photo folder keyframe selection, CPU `pycolmap` SfM, and stereo depth ingestion |
| `reference/` | Fit selections for captures 41069021 and 42445991 |
| `../examples/arkit_room/` | Godot room templates used by the exporter |
| `../examples/blender_addon/` | Single-file Blender 4.x / 5.3 companion add-on for editing and publishing rooms |
| `checks/` | Smoke runner, room review and Blender/Godot transfer benchmark |
| `tests/` | CLI, core, adapter and Godot package tests |

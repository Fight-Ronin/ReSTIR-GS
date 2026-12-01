# PlayLatch radio A

This synthetic Blender 5.3.0 fixture runs in Godot 4.7.2. Open `godot/project.godot` and press F6 with `radio.tscn` open, or press F5. Drag the left knob horizontally to set gain. Drag the right knob to switch between two looping melodies. Watch the cream pointer move against the stationary red stripe.

From the repository root, use the installed Godot executable in place of `godot`.

```sh
godot --headless --path playlatch/godot --import
godot --headless --path playlatch/godot --script res://check_radio.gd
godot --path playlatch/godot
```

Edit `authoring/radio_a.blend` and export glTF Binary to `godot/assets/radio_a.glb`. Include materials and skinning. The tuning knob and dial share one mesh with separate rigid bone weights. The texture contains the dial artwork. The level scene owns placement, input, collisions and audio.

## Reference evidence

The source images and edit locations in `reference/edits.json` identify the two controls and printed mark. Keep the held-out images and `heldout_truth.json` for evaluation only. Camera matrices in `cameras.json` are camera-to-radio with Y up and camera forward along negative Z. Use the corresponding camera intrinsics at 960 × 540. To render fresh images for comparison, run the following command from the repository root. It writes to `outputs/playlatch/views/`.

```sh
godot --path playlatch/godot --script ../checks/capture_views.gd
```

## Capture leads

The development radio is synthetic. A Philips photogrammetry model is a possible real radio. Its calibrated photographs, component visibility and compatible splat still need verification. [Philips radio scan](https://sketchfab.com/3d-models/radio-philips-retro-3d-scan-267f2d35e20b42098ec9baaa5e18caeb)

Two independent pilot assets and a first-time player are pending. NAVI offers posed photos and aligned scans for screening possible transfer tasks. [NAVI dataset](https://navidataset.github.io/)

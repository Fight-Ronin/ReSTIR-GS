# PlayLatch cross-modal benchmark

Started 2026-12-05T21:40:02.926550+00:00. Total wall time 188.79 s.

## Capture, reconstruction and baking

| Capture | Status | Source px | Registered | Fit | Ingest s | Depth coverage | Sparse/dense error m | Freeze s | Frozen faces |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ARKit · baseline | ok | 256 × 192 | 1878 | 395 | 0.7076 | 0.9410 | — | 14.1775 | 24000 |
| ARKit · full | ok | 256 × 192 | 1878 | 395 | 0.9799 | 0.9410 | — | 25.7282 | 23999 |
| TUM RGB-D | ok | 640 × 480 | 1362 | 31 | 2.5546 | 0.7821 | — | 9.7708 | 24000 |
| Replica RGB-D | ok | 1200 × 680 | 120 | 80 | 0.8884 | 1.0000 | — | 11.2312 | 24000 |
| RGB video · stereo | ok | 1200 × 680 | 24 | 18 | 6.5091 | 0.2458 | 0.0225 | 2.3302 | 23999 |
| RGB video · mono-SfM | ok | 1200 × 680 | 24 | 18 | 7.2100 | 0.9937 | 0.0559 | 2.7861 | 23999 |

| Capture | Export s | Bake s | Valid texels | Photo texels | Photo % | GLB bytes | Cold import | Engine errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ARKit · baseline | 6.1346 | — | — | — | — | 2593780 | yes | 0 |
| ARKit · full | 12.7442 | 4.9084 | 277622 | 172502 | 62.1356 | 2769228 | yes | 0 |
| TUM RGB-D | 13.9857 | 5.5750 | 304040 | 82024 | 26.9780 | 2608380 | yes | 0 |
| Replica RGB-D | 22.0795 | 19.3949 | 317010 | 237793 | 75.0112 | 2782284 | yes | 0 |
| RGB video · stereo | 3.2738 | 1.7264 | 113794 | 70407 | 61.8723 | 2659352 | yes | 0 |
| RGB video · mono-SfM | 3.2932 | 1.7294 | 196935 | 109923 | 55.8169 | 2702612 | yes | 0 |

ARKitScenes 41069021 runs twice. The baseline uses the default freeze and vertex colors. The full run enables hole and plane completion, four smoothing iterations, planar repair, exposure alignment and atlas inpainting. TUM freiburg1-room uses a three-second trajectory window. TUM and Replica room0 use the same completion and baking settings with planar repair disabled.

Both video backends receive the same 10 fps MPEG-4 clip encoded from the first 32 filename-sorted Replica RGB images. Only RGB enters SfM. Each ingest selects up to 24 frames at a 640 px maximum edge and estimates scale from a 2.75 m room height. Both use completion and four smoothing iterations. Their bakes use the default exposure and fallback policies.

Textured exports use a 1024 px square atlas. Photo coverage divides baked texels by valid UV texels and excludes fallback and inpainted color. Bake time is part of export time. Frozen faces are counted before export-time planar repair.

For registered RGB-D inputs, ingest time measures a separate adapter pass that opens the source, enumerates registered frames and decodes the fit views. Freeze and export each open the source again. Depth coverage is the median positive-depth fraction on those fit views. For video, ingest time covers SfM and depth generation, and coverage uses every registered depth map. Sparse/dense error measures agreement with SfM tracks in the estimated metric scale. The videos share Replica imagery and do not measure performance on an independent handheld recording. Dashes denote unavailable or inapplicable measurements.

## Cross-topology edit transfer

| Perturbation | Exact-ID passes | Source-backed passes |
| --- | --- | --- |
| S · same mesh | 3/3 | 3/3 |
| L · decimation | 3/3 | 3/3 |
| R · rename | 0/3 | 3/3 |
| D · split | 0/3 | 3/3 |
| M · shell merge | 0/3 | 3/3 |

Median replay took 0.3584 s per perturbation, including matching, manifest I/O and the Godot process for both methods. Blender export is excluded.

| Target | Split target faces | Exact-ID split painted | Source decision | Painted / moved before confirmation | Moved after confirmation | Merged shell painted, exact ID / source |
| --- | --- | --- | --- | --- | --- | --- |
| 41069021 · DiningTabletop | 51 | 26 | matched_split | 51 / 0 | 51 | 23949 / 0 |
| 42445991 · DiningTable | 155 | 78 | matched_split | 155 / 0 | 155 | 23714 / 0 |
| 42445991 · WickerBasket | 130 | 65 | matched_split | 130 / 0 | 130 | 23714 / 0 |

A pass requires complete target edits with zero shell spill. Split movement requires explicit confirmation, and a merge requires blocking the edit. Counts compare Godot material and transform observations against Blender face membership.

## Closed-loop assetization

| Round | Verifier | Score | Depth agreement | Silhouette IoU | Total FS | Extension FS | Floor faces healed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | rejected_overscope | -0.0203 | 0.4040 | 0.5713 | 0.5739 | 0.8806 | 2 |
| 2 | matched_unique | 1.8916 | 0.9623 | 0.8928 | 0.0290 | 0.7052 | 2 |

The command provider read round 1 feedback and checked its 1024 × 192 px red/green diagnostic strip before removing the obstructing overhang. The local free-space violation centroid was [0.3773, 0.0904, -0.1683] m. The provider fits the observed tabletop footprint and supplies a narrow support. Rebaking, publication and the cold reopen happen after the final round.

| Final healed floor faces | Auto-rebaked parts | Published | Cold reopen | Errors |
| --- | --- | --- | --- | --- |
| 2 | DiningTabletop | yes | yes | 0 |

Separate live Godot process observation: `ASSETIZE_OK shell=512x512 table=1024x1024 override=res://tabletop.tres trigger=live`.

## Environment and reproduction

| Component | Measured value |
| --- | --- |
| Git HEAD | d55cd17a653b38f779d48d58783cbcc94ef0ef83 |
| OS | macOS-27.2.1-arm64-arm-64bit-Mach-O |
| Hardware | arm64 · 12 logical CPUs |
| Python | 3.13.13 |
| godot | 4.7.2.stable.official.ed1daf0bf |
| blender | Blender 5.3.0 |
| pycolmap | 4.2.1 |
| onnxruntime | 1.32.0 |

Run from the checkout root using the measured interpreter and its dependencies.

```sh
env PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/private/tmp/playlatch-region-deps /var/folders/c0/7fzfcbss717_t1dklsqhk9x00000gn/T/playlatch-repair-venv/bin/python -m playlatch.checks.benchmark_suite --output-dir /private/tmp/playlatch-wp6c-full --report-md /Users/henry/Documents/ReSTIR-GS/docs/baselines/playlatch_cross_modal_benchmark.md --texture-size 1024 --modalities arkit tum replica video_stereo video_mono
```

The output directory contains `benchmark.json` and the per-run frozen captures, GLBs, transfer truth, verifier feedback and engine logs. Successful textured exports also produce `atlases_summary.png` from the embedded base-color images. Times are single-run wall measurements with fresh projects and the host's existing OS file cache.

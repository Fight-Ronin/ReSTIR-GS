# WP-6C handoff

All three pillars completed in **188.79 s**. Godot 4.7.2 cold-imported all six room exports with zero engine errors. Five exports contain 1024 × 1024 photo atlases.

| Stage | Wall time (s) | Measured outcome |
| --- | ---: | --- |
| Encode shared RGB video | 0.23 | 32 decoded frames at 1200 × 680 |
| ARKit baseline | 22.64 | 24,000 frozen faces, 2,593,780-byte vertex-color GLB |
| ARKit full | 41.06 | 395 fit frames, 62.14% photo coverage |
| TUM RGB-D | 28.47 | 31 fit frames, 26.98% photo coverage |
| Replica RGB-D | 36.34 | 80 fit frames, 75.01% photo coverage |
| RGB video, stereo | 14.16 | 24 registered frames, 24.58% median depth coverage, 0.0225 m median sparse/dense disagreement |
| RGB video, mono-SfM | 15.02 | 24 registered frames, 99.37% median depth coverage, 0.0559 m median sparse/dense disagreement |
| Transfer | 8.51 | Source-backed 15/15, exact-ID 6/15, median replay 0.3584 s |
| Assetization | 21.82 | Two rounds, one rebaked part, published room verified in a separate Godot process |

Source-backed replay recovered all three renames. On the splits, exact-ID replay painted only 26/51, 78/155 and 65/130 target faces. Source-backed replay painted every target face and held all movement until confirmation. The three merges spilled 23,949, 23,714 and 23,714 shell faces under exact-ID replay and zero under source-backed replay.

The verifier rejected the overhang in round 1 and accepted the repaired tabletop in round 2. Total free-space violation fell from 0.5739 to 0.0290 and silhouette IoU rose from 0.5713 to 0.8928. The final assembly healed two floor faces. The runtime probe found a 512 px shell texture, a 1024 px tabletop texture, the authored `tabletop.tres` override and a live monitoring `Area3D` with an enabled collision shape.

## Reproduction

The formal run used PlayLatch commit `d55cd17a653b38f779d48d58783cbcc94ef0ef83` with the WP-6C runner. Other work was modifying the adapters and exporter during the initial run. To keep the measurements on one revision, the benchmark used a separate local checkout with copies of the real captures and the bundled Godot executable.

From the reference checkout, the exact benchmark invocation was

```sh
cd /tmp/playlatch-wp6c-reference
PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m playlatch.checks.benchmark_suite --output-dir /tmp/playlatch-wp6c-full --report-md /Users/henry/Documents/ReSTIR-GS/docs/baselines/playlatch_cross_modal_benchmark.md
```

The runner uses the capture adapters for reconstruction and export, the original transfer benchmark's Blender perturbations and Godot replay script, and the WP-6B reference command provider and runtime probe. Every project starts in a fresh run directory. Assetization reuses the default ARKit freeze from the same invocation and exports its own 512 px textured room before running the provider.

The [formal baseline](../baselines/playlatch_cross_modal_benchmark.md) gives the metric definitions, environment and per-modality results. The temporary output directory contains `benchmark.json`, `atlases_summary.png` and the per-run evidence, including the shared MP4, GLBs, split and merge ground truth, diagnostic strips, feedback JSON and engine logs.

## Verification

Full discovery in the reference checkout ran 198 tests in 380.496 s and exited 0. It reported four skips. The two picker browser tests subsequently passed with the installed Node.js runtime on PATH. The two Godot rendered-style subchecks for `mobile` and `forward_plus` remained skipped because the display/device probe exited with signal 6.

```sh
cd /tmp/playlatch-wp6c-reference
PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/private/tmp/playlatch-region-deps PYTHON="${TMPDIR%/}/playlatch-repair-venv/bin/python" bash playlatch/checks/smoke_baseline.sh
PATH="/Applications/ChatGPT.app/Contents/Resources/cua_node/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest -v playlatch.tests.test_wp2c_trial.PickerBrowserTests
```

The final WP-6C module ran five tests in the working checkout. All passed, including the additional face-membership regression. `git diff --check` passed. The four new files also passed a whitespace check against an empty file.

```sh
cd /Users/henry/Documents/ReSTIR-GS
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest -v playlatch.tests.test_benchmark_suite
git diff --check
```

The saved JSON reproduced the formal Markdown byte for byte. Verification also checked the six GLB byte counts, five photo-coverage calculations, contact-sheet PNG integrity, 15 transfer records and the SHA-256 of the installed assetized GLB. The five labeled tiles in the contact sheet were visually inspected.

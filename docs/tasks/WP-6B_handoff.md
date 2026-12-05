# WP-6B handoff

The command provider repaired the synthetic four-leg table and the tabletop from capture 41069021 in two rounds each. Both final GLBs passed source-backed transfer as `matched_unique`. The real-room test published into a freshly exported temporary Godot project.

## Round measurements

Each row gives the highest-scoring external candidate in that round. Depth agreement, silhouette IoU, total free-space violations and extension free-space violations are ratios. The last two columns come from the per-view diagnostic strip.

| Capture / part | Round | Verifier status | Score | Depth agreement | Silhouette IoU | Total FS | Extension FS | Worst stamp (s) | Worst-view FS |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| Synthetic / Table | 1 | rejected_overscope | −0.4298 | 0.1480 | 0.2504 | 0.7613 | 0.7660 | 1.000 | 0.8591 |
| Synthetic / Table | 2 | matched_unique | 1.9800 | 1.0000 | 1.0000 | 0.0000 | 0.0000 | 0.000 | 0.0000 |
| 41069021 / DiningTabletop | 1 | rejected_overscope | −0.0203 | 0.4040 | 0.5713 | 0.5739 | 0.8806 | 412.667 | 0.7959 |
| 41069021 / DiningTabletop | 2 | matched_unique | 1.8916 | 0.9623 | 0.8928 | 0.0290 | 0.7052 | 375.665 | 0.1341 |

- **Synthetic.** The rejected overhang's local violation centroid was `[0.0234, 0.0467, -0.2041]` m. Before generating the repair, the provider read the rejection, checked the extension ratio and centroid, and verified the overlay file existed. The repaired table had no violation centroid. The recipes were `external:Table_generated@yaw270-height` and `external:Table_generated@yaw0-footprint`.
- **41069021.** The local centroids were `[0.3773, 0.0904, -0.1683]` m and `[0.0026, -0.0393, -0.3117]` m. Both rounds scored `external:DiningTabletop_generated` in the measured room frame. The repaired mesh used the observed tabletop footprint and a narrow support. Its total violation ratio met the 0.10 target. The core verifier permits a high extension ratio when the violating extension covers at most 6% of all observed candidate pixels.

## Published room and UV checks

The real test exported with `--textured --texture-size 512`, added a trigger and collision shape to the authored tabletop, and invoked `python -m playlatch assetize-room` with a command provider and `--publish`. The report listed `DiningTabletop` as converged and rebaked, recorded two healed floor faces and returned `published=true`. The test checked the installed GLB against the reported SHA-256.

Godot performed a cold headless import. A separate process instantiated `room.tscn` and verified the 512 × 512 shell texture, the 1024 × 1024 tabletop mesh texture, the authored material override, and a monitoring `Area3D` with an enabled spherical collision shape on the revised node. Both processes exited 0 with zero engine errors.

```text
Godot 4.7.2.stable.official.ed1daf0bf
ASSETIZE_OK shell=512x512 table=1024x1024 override=res://tabletop.tres trigger=live
```

The synthetic material tests compared the artist's base-color PNG byte-for-byte under `auto`. Using `always` on that asset and `auto` on an untextured asset produced decodable 128 × 128 PNGs at the requested test resolution. Using `never` on an untextured asset left the part untextured.

## Reading the report

`rounds` records active parts, generated paths, every scored pose, diagnostics, and feedback paths. Parts stop requesting external candidates when an accepted pose meets the total free-space target. Final synthesis evaluates the retained external GLBs alongside the built-in recipes using the core verifier's ranking. `final_parts[].selected_recipe` identifies the geometry actually written. The three-part regression covers early convergence, a later repair, and recovery of an earlier accepted asset after its provider overwrites its file.

## Verification

```sh
export PYTHONDONTWRITEBYTECODE=1
PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_assetize_loop playlatch.tests.test_phase2_frontends playlatch.tests.test_cli playlatch.tests.test_core_scene_agnostic
git diff --check
```

All four modules ran with zero skips. The unittest command exited 0.

```text
----------------------------------------------------------------------
Ran 37 tests in 33.717s

OK
```

`git diff --check` exited 0 with empty output.

# PlayLatch

**Turn real-world RGB-D captures or pure phone RGB videos into playable, physically interactive, non-destructively editable Godot 4 scenes.**

[![PlayLatch CI](https://github.com/Fight-Ronin/ReSTIR-GS/actions/workflows/ci.yml/badge.svg)](https://github.com/Fight-Ronin/ReSTIR-GS/actions/workflows/ci.yml)
[![Live 3D Web Demo](https://img.shields.io/badge/Live_3D_Demo-WebGL2_PBR-38bdf8?logo=webgl)](https://fight-ronin.github.io/ReSTIR-GS/)

> **Try it in your browser (zero install):** Open the [Live WebGL2 PBR Demo](https://fight-ronin.github.io/ReSTIR-GS/) (or run `python3 -m http.server -d docs/demo 8765` locally) to explore Replica `room0` (2048² HD PBR) & ARKit `41069021`, inspect baked **Voxel AO / Roughness / Normal** maps live, switch **1–4 real-time art styles**, and **toss / re-finish** editable furniture parts.

Traditional 3D scan-to-engine workflows break the moment you clean up geometry: re-exporting a room after decimation, part renaming, splitting, or AI assetization silently wipes out authored materials, scripts, `Area3D` gameplay triggers, and physics setups. **PlayLatch** couples a **100% scene-agnostic metric core** with calibrated multi-view texture & PBR baking, `RemoteTransform3D`-driven `RigidBody3D` physics props, and **source-backed cross-topology edit transfer** so your authored Godot scene survives every geometry revision cleanly.

---

## Visual Showcase (Real Godot 4.7.2 Metal 4.0 Forward+ Renders)

### Live Walkthrough & Real-Time `1–4` Style Switching (Closed Envelope + 2048² HD PBR)
Real-time Metal 4.0 playback on a 29k-triangle PlayLatch room (`--complete-holes --envelope-planes --textured --pbr-maps --exposure-align --inpaint-unbaked`):

![PlayLatch Live Walkthrough and 4 Styles Teaser](docs/showcase/playlatch_teaser.webp)

### Live Multi-Style Rendering on a 29k-Tri Playable Room (2048² HD Atlas + Baked PBR)
Press **`1`–`4`** live during route playback, free camera, or first-person Walk without altering authored materials, colliders, or gameplay triggers:

![PlayLatch 4 Live Styles on Replica room0](docs/showcase/replica_4styles_grid.jpg)

### Raw Vertex-Color Scan vs. Texture Bake 2.0 + Baked PBR Maps (`--pbr-maps`)
Calibrated multi-view exposure-aligned photography + voxel-cone geometric Ambient Occlusion, micro-detail dielectric Roughness, and chart-masked tangent-space Normal maps (`1.20 s` CPU bake at 2048²):

![Raw Vertex Color vs Texture Bake 2.0 and Baked PBR Maps](docs/showcase/replica_vertex_vs_pbr.jpg)

### Walk-Mode Dynamic `RigidBody3D` Physics Props (`G` Grab/Drop · `T` Toss)
Every solid non-shell part can be marked `"physics_mode": "dynamic"` in `selection.json` or promoted on-the-fly in Walk mode. Sibling `RigidBody3D` bodies drive `MeshInstance3D` via `RemoteTransform3D` so SceneTree paths, authored `material_override` finishes, and attached `Area3D` triggers stay intact and move with the prop:

![PlayLatch Dynamic RigidBody3D Grab and Toss in ARKit 41069021](docs/showcase/arkit_dynamic_physics.jpg)

---

## Key Capabilities

- **Multi-Modal Metric Ingest** — Supports **ARKitScenes**, **TUM RGB-D**, **Polycam Raw / Nerfstudio `transforms.json`**, and **pure-RGB phone video / photo folders** (`ingest-video` via OpenCV + CPU `pycolmap` SfM + cached CPU Depth Anything V2 Small ONNX aligned to sparse SfM tracks — zero `ffmpeg` or GPU required).
- **Texture Bake 2.0 + Baked PBR Maps (`--pbr-maps`)** — Two-tier visibility-gated multi-view baking with exposure alignment (`--exposure-align`), harmonic chart inpainting (`--inpaint-unbaked`), optional `xatlas` UV packing (`--uv-packer`), 50° crease-aware smooth normals, plus fast CPU-baked **ORM (Voxel-Cone AO / Roughness / Metallic)** + **Tangent-Space Normal** maps and glTF `TANGENT` attributes.
- **Interactive Godot 4 Scene & Physics** — Walkable collision shells, `RemoteTransform3D`-driven dynamic `RigidBody3D` props (`G` grab/drop, `T` toss/push, `E` move aside, `P` walk, `1–4` live styles, `C` confirm split), plus a **Godot EditorPlugin** and **Blender 4.x / 5.3 companion add-on** for round-trip authoring.
- **Closed-Loop Assetization & RGB-D Verifier 2.0 (`assetize` / `build`)** — Audits and plans scenes (`audit`, `plan`), upgrades rough scanned parts using parametric recipes, local asset libraries, custom scripts, or cloud Image-to-3D providers (`fal`, `tripo`, `meshy`), verifies every candidate against calibrated RGB-D depth, silhouette IoU, and observed free space with diagnostic feedback loops and HD UV re-baking (`rebake-parts`), and renders pixel-aligned before/after QA sheets (`render-qa`).
- **Source-Backed Cross-Topology Edit Transfer (`transfer` / `revise`)** — Replays authored material overrides, transforms, and gameplay nodes across decimation, renaming, splitting (with explicit confirmation), and blocks unsafe shell merges with zero spill.

---

## Quickstart

```sh
# 1. Install PlayLatch (core + reconstruction + pure-RGB video extras)
pip install -e ".[all]"

# 2. Check Python dependencies, cached depth model, Godot, and Blender
python -m playlatch doctor
```

### From a Pure-RGB Phone Video (No LiDAR or GPU Required)
```sh
work=$(mktemp -d)
python -m playlatch ingest-video /path/to/scene.mp4 "$work/capture" --max-frames 48 --scene-height-m 2.6 --level-from-depth
python -m playlatch freeze "$work/capture" "$work/frozen" --complete-holes --complete-planes --smooth 4
python -m playlatch export "$work/frozen" "$work/capture" "$work/scene" \
    --textured --pbr-maps --exposure-align --inpaint-unbaked --texture-size 2048
python -m playlatch open "$work/scene"
```

### From an RGB-D Capture (ARKitScenes / TUM / Polycam / `transforms.json`)
```sh
python -m playlatch freeze "$raw" "$work/frozen" --complete-holes --complete-planes --smooth 4
python -m playlatch pick "$work/frozen" "$raw" "$work/selection.json"
python -m playlatch export "$work/frozen" "$raw" "$work/scene" \
    --selection "$work/selection.json" --repair --textured --pbr-maps --exposure-align --inpaint-unbaked
python -m playlatch open "$work/scene"
```

> Legacy `*-room` subcommands (e.g. `export-room`, `pick-room`, `open-room`, `assetize-room`) and `--room-height-m` remain supported as backward-compatible aliases.

See the complete CLI guide in [playlatch/README.md](playlatch/README.md) and Godot controls / embedding instructions in [examples/arkit_room/README.md](examples/arkit_room/README.md).

---

## Verified Cross-Modal Benchmarks

Measured end-to-end on real captures with cold Godot 4.7.2 imports and Blender 5.3.0 topology edits (full reproducible report in [docs/baselines/playlatch_cross_modal_benchmark.md](docs/baselines/playlatch_cross_modal_benchmark.md)):

| Benchmark | Measured Result |
| --- | --- |
| **Cross-Topology Edit Transfer** (Same / Decimate / Rename / Split / Merge) | **15/15** Source-Backed passes (0 shell spill) vs. **6/15** Exact-ID |
| **Pure-RGB Video Ingest** (`stereo` vs. `mono-SfM` Depth Anything V2 CPU) | Depth coverage **24.6% → 99.4%** (`5.59 cm` sparse/dense agreement) |
| **Replica `room0` 2048² HD PBR Bake** (24k faces, 80 views) | **97.54%** photo coverage (`117.6 px/m`), **1.20 s** AO/Roughness/Normal bake |
| **Closed-Loop Assetization** (2-round RGB-D verifier self-repair) | Free-space violation **57.39% → 2.90%**, depth agreement **0.40 → 0.96**, cold Godot reopen **0 errors** |
| **Godot 4.7.2 Cold Import Gate** (all 6 cross-modal rooms) | **6/6** cold imports, **0** engine/script/physics errors |

---

## Repository Layout

| Path | Contents |
| --- | --- |
| [playlatch/core](playlatch/core/) | 100% scene-agnostic reconstruction, UV/PBR baking, `scene_export`, `scene_upgrade` verifier & `scene_transfer` matching |
| [playlatch/adapters](playlatch/adapters/) | ARKitScenes, TUM RGB-D, Polycam / `transforms.json`, and pure-RGB video ingest |
| [playlatch/frontends](playlatch/frontends/) | Multi-view auto-selection, `scene_audit` / `scene_plan` / `build_scene`, candidate providers (local/HTTP/Fal/Tripo/Meshy), closed-loop `assetize`, and `render-qa` |
| [examples/arkit_room](examples/arkit_room/) | Godot 4 scene template, dynamic `RigidBody3D` collision, Walk review, 4-style shaders & EditorPlugin |
| [examples/blender_addon](examples/blender_addon/) | Single-file Blender 4.x / 5.3 round-trip bridge add-on |
| [playlatch/checks](playlatch/checks/) | Smoke runner, cross-modal benchmark suite, and Blender/Godot transfer verifier |
| [playlatch/tests](playlatch/tests/README.md) | Unit, adapter, PBR, dynamic physics, revision, and GPU style regression tests |
| [docs](docs/README.md) | Architecture plans, cross-modal benchmark report, and showcase gallery |

Local captures and frozen outputs live under `outputs/playlatch/`; local engine builds live under `outputs/tools/` (both gitignored).

---

## ReSTIR-GS Archive

The annotated tag `archive/restir-gs` points to the published ReSTIR-GS renderer at `e43b80d`. [Browse the archived source](https://github.com/Fight-Ronin/ReSTIR-GS/tree/e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb), or open it beside this checkout:

```sh
git worktree add --detach ../ReSTIR-GS-legacy e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb
```

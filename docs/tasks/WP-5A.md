# WP-5A: Generic Full-Fidelity PBR External Candidate Preservation & Adaptive Floor Healing

## Goal
Make `upgrade-room` 100% generic and full-fidelity for ANY external artist, asset-library, Blender, or AI-generated glTF 2.0 `.glb` candidate on ANY room capture:
1. Preserve an external winning candidate GLB's **original PBR materials, embedded textures (`images`/`textures`/`samplers`), `TEXCOORD_0` (and `TEXCOORD_1`), smooth `NORMAL`s, `TANGENT`s, `COLOR_0`, and multi-primitive material assignments** when merging it into `v2.glb` — instead of flattening it into per-triangle vertex colors.
2. Replace the hardcoded `(165, 148, 126)` floor-healing color in `_heal_floor_under_part` / `upgrade_room` with **scene-agnostic local floor color sampling** from the calibrated RGB observations around the floor patch perimeter.

Zero scene-specific or dataset-specific code! Everything must remain 100% scene-agnostic and pass `test_core_scene_agnostic.py`.

## Owned Files (ONLY touch these files)
- `playlatch/core/room_upgrade.py`
- `playlatch/tests/test_room_upgrade.py`
- `docs/tasks/WP-5A_handoff.md` (NEW)

## Do NOT Touch
- `playlatch/core/room_export.py`, `playlatch/core/room_transfer.py`, `playlatch/core/texture_bake.py`, `playlatch/core/glb.py`
- `playlatch/adapters/*`, `playlatch/cli.py`
- `examples/*`

## Technical Specification

### 1. Generic glTF 2.0 External Candidate Subgraph Merger (`playlatch/core/room_upgrade.py`)
- When `align_external_candidate` produces candidates from an external GLB (`metadata["source_glb"]`), store the exact 4×4 transform `M_gltf` (mapping the external GLB's scene-world glTF coordinates to the winning aligned glTF coordinates before pivot subtraction) cleanly — e.g., identity `np.eye(4)` for `mode="original"` and the exact composition `capture_to_gltf @ T_capture_sim3 @ inv(capture_to_gltf)` for `mode="auto_sim3"`.
- When `winner_cand` comes from an external GLB (`(winner_cand.metadata or {}).get("source_glb")`) and the file exists:
  - Load the source candidate GLB `(cand_doc, cand_binary) = load_glb(source_glb)`.
  - Traverse its active scene's physical mesh nodes with their full glTF node hierarchy world transforms `W_node` (matching the exact same nodes loaded by `load_candidate_glb` / `mesh_nodes`).
  - Compute the unified bottom-center pivot `pivot_gltf` from the aligned triangles (identical to `_triangles_to_gltf_buffers`), so the merged node keeps the clean game-asset base-center `translation = pivot_gltf.tolist()`!
  - For each primitive (`mode >= 4`) of each mesh node:
    - Compute total transform `T = M_gltf @ W_node` (with `pivot_gltf` subtracted from translation) and normal transform `N = inv(T[:3, :3]).T`.
    - Transform `POSITION` (`float32`, `VEC3`) by `T`, updating accessor `min` / `max`.
    - Preserve & transform `NORMAL` (`float32`, `VEC3`, normalized after multiplying by `N`) if present; if absent, compute flat face normals cleanly.
    - Preserve `TANGENT` (`float32`, `VEC4`: transform `.xyz` by `T[:3, :3]` normalized, multiply handedness `.w` by `-1` if `det(T[:3, :3]) < 0`) if present.
    - Preserve `TEXCOORD_0` and `TEXCOORD_1` (converted to contiguous `float32` `VEC2`, handling normalized integer texcoords and `byteStride` cleanly if present).
    - Preserve `COLOR_0` if present (handling `u1`/`u2`/`f4`, `VEC3`/`VEC4`, `normalized`, `byteStride`, and `sparse` cleanly — note: convert to `float32` `VEC3`/`VEC4` or preserve exact normalized values so existing `test_canonical_table_alignment_color_and_transfer` passes unchanged!).
    - Preserve `indices` (reversing triangle winding if `det(T[:3, :3]) < 0`, converting triangle strip/fan `mode 5/6` to `mode 4` triangles cleanly so winding flip is exact).
    - **Deep-copy & remap glTF resources** into `out_doc` / `out_binary`:
      - Embedded `images` (`bufferView` PNG/JPEG/WebP bytes copied 4-byte aligned into `out_binary` with new `bufferView`; or data-URI preserved),
      - `samplers` (deduplicated or appended with remapped index),
      - `textures` (with remapped `source` and `sampler` indices),
      - `materials` (full deep copy preserving `pbrMetallicRoughness` including `baseColorFactor`, `baseColorTexture`, `metallicFactor`, `roughnessFactor`, `metallicRoughnessTexture`, plus `normalTexture`, `occlusionTexture`, `emissiveTexture`, `emissiveFactor`, `alphaMode`, `alphaCutoff`, `doubleSided`, remapping every `textureInfo["index"]` cleanly!).
      - If a candidate primitive has NO `material` and has `COLOR_0`, attach `_vertex_color_material(out_doc, orig_mat)` so vertex colors still render in Godot.
      - Never corrupt or overwrite `RoomShell`'s existing textures/materials/images in `out_doc`!
  - Verify that the merged `v2.glb` still passes `room_transfer.match_room` (`matched_unique`), has exact transformed bounds matching `winner_cand.triangles`, and imports cleanly in Godot 4.7.2!

### 2. Scene-Agnostic Local Floor Color Sampling for `--heal-floor`
- Replace the hardcoded `(165, 148, 126)` color in `upgrade_room` (line ~1191) with a helper `_sample_floor_color(patch_tris, shell_node, obs_views, fallback=(165, 148, 126))`:
  - Sample points on a thin ring slightly outside the floor patch footprint at `z_floor` (and/or project visible `RoomShell` floor triangles near the patch) into `obs_views`, taking the median calibrated RGB of pixels whose measured depth agrees within `0.10 m` (or falling back to `(165, 148, 126)` only if zero calibrated floor samples exist).
  - Works identically on dark wood, white tile, gray carpet, rugs, or any room!

### 3. Verification & Acceptance Criteria (`playlatch/tests/test_room_upgrade.py`)
1. **Textured Multi-Material PBR External Candidate Merge Test**:
   - Build a canonical upright external GLB (at origin, rotated 90°, normalized scale) with TWO primitives:
     - Primitive 0: tabletop with smooth `NORMAL`s, `TEXCOORD_0`, an embedded PNG `baseColorTexture` (distinct checkerboard/wood-like RGB pattern), `normalTexture` (embedded PNG), `roughnessFactor = 0.35`, `metallicFactor = 0.1`.
     - Primitive 1: legs with a distinct solid PBR material (`baseColorFactor = [0.1, 0.1, 0.12, 1.0]`, `metallicFactor = 0.8`, `roughnessFactor = 0.25`).
   - Run `upgrade_room` against a **textured** `v1_glb` (so `RoomShell` ALSO has its own embedded PNG `baseColorTexture` at index 0!).
   - Verify in `v2.glb`:
     - `RoomShell`'s original `baseColorTexture` image bytes & material remain 100% untouched!
     - The upgraded part node preserves BOTH primitives, BOTH distinct materials (`roughnessFactor=0.35/metallicFactor=0.1` and `metallicFactor=0.8`), remapped `baseColorTexture` & `normalTexture` PNG bytes decoded identically to the input candidate GLB, `TEXCOORD_0`, transformed smooth `NORMAL`s, base-center `translation` pivot, exact aligned world bounding box, AND `room_transfer.match_room` returns `matched_unique`!
2. **Adaptive Floor-Heal Color Test**:
   - In a synthetic room with a bright green/blue calibrated floor (far from `(165, 148, 126)`), verify `--heal-floor` samples the actual calibrated floor color rather than hardcoded tan!
3. **Real 41069021 Textured Room + Textured External Candidate + Godot 4.7.2 Headless Import & Runtime Test**:
   - Export real 41069021 with `--textured --texture-size 512`, upgrade `DiningTabletop` with a canonical textured PBR table GLB + `--heal-floor`, run `revise-room`, and verify Godot 4.7.2 `--headless --import` + runtime loads BOTH `RoomShell`'s baked texture AND the upgraded part's preserved external PBR texture with ZERO engine errors!
4. Run:
   - `PYTHONPATH=/private/tmp/playlatch-region-deps "${TMPDIR%/}/playlatch-repair-venv/bin/python" -m unittest playlatch.tests.test_core_scene_agnostic playlatch.tests.test_room_upgrade playlatch.tests.test_editor_plugin playlatch.tests.test_texture_bake`
   - `git diff --check`
5. Write `docs/tasks/WP-5A_handoff.md` with exact verified outputs and metrics.

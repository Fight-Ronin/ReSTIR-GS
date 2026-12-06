# WP-9: Quarantine IOL Track into `experimental/iol/` & Build Generic URDF + IOL Importer

## Objective
1. **Cleanly isolate ALL experimental Beyond_Articulation IOL work under `experimental/iol/`** so PlayLatch's stable production trunk (`playlatch/core/`, `playlatch/cli.py`, `examples/arkit_room/`, `playlatch/tests/`) stays lean and untouched by experimental articulated-logic code:
   - Move `playlatch/core/iol_contract.py` → `experimental/iol/iol_contract.py`.
   - Move `examples/arkit_room/iol_runtime.gd` → `experimental/iol/godot/iol_runtime.gd`.
   - Copy current IOL-capable `examples/arkit_room/{room_collision.gd, review.gd}` → `experimental/iol/godot/{room_collision_iol.gd, review_iol.gd}`, then **restore** `examples/arkit_room/room_collision.gd`, `examples/arkit_room/review.gd`, and `playlatch/core/room_export.py` back to commit `bfd370b` (clean static + Layer 1 dynamic `RigidBody3D` only!).
   - Move `playlatch/tests/{test_iol_contract.py, test_iol_godot.py}` → `experimental/iol/tests/{test_iol_contract.py, test_iol_godot.py}` and update their imports/template paths to point to `experimental/iol/`.
2. **Implement `experimental/iol/urdf_export.py`** (with standalone CLI `python -m experimental.iol.urdf_export`) to convert real high-detail textured URDF assets (e.g., `toaster_1005/toaster.urdf`, `revolute_lock_cabinet.urdf`, PartNet-Mobility `safe_101583`) + `playlatch_iol_v1` JSON into standalone articulated GLBs with full visual textures, exact Z-up → Y-up conjugated joint kinematics, root-level uniform scaling (preserving native URDF IOL thresholds!), `--ground`, and fixed-child `iol_joint` inheritance.
3. **Add `experimental/iol/README.md`** documenting the experimental architecture, `playlatch_iol_v1` contract, URDF importer CLI, and how to run `experimental/iol/tests`.

## Owned Files (ONLY modify/create/move/restore these)
- Restore to `bfd370b` (removing WP-8A/8B edits from production trunk):
  - `playlatch/core/room_export.py`
  - `examples/arkit_room/room_collision.gd`
  - `examples/arkit_room/review.gd`
- Remove from production trunk (moved into `experimental/iol/`):
  - `playlatch/core/iol_contract.py`
  - `examples/arkit_room/iol_runtime.gd`
  - `playlatch/tests/test_iol_contract.py`
  - `playlatch/tests/test_iol_godot.py`
- Create / maintain under `experimental/iol/`:
  - `experimental/__init__.py`
  - `experimental/iol/__init__.py`
  - `experimental/iol/README.md`
  - `experimental/iol/iol_contract.py`
  - `experimental/iol/urdf_export.py`
  - `experimental/iol/godot/iol_runtime.gd`
  - `experimental/iol/godot/room_collision_iol.gd`
  - `experimental/iol/godot/review_iol.gd`
  - `experimental/iol/tests/__init__.py`
  - `experimental/iol/tests/test_iol_contract.py`
  - `experimental/iol/tests/test_iol_godot.py`
  - `experimental/iol/tests/test_urdf_export.py`
- Handoff:
  - `docs/tasks/WP-9_handoff.md`

## Do NOT Touch
- `playlatch/cli.py`
- `playlatch/adapters/*.py`
- `playlatch/frontends/*.py`
- `pyproject.toml`
- Any other files outside Owned Files.

## Detailed Requirements

### 1. Trunk Cleanup & Relocation
- Restore `playlatch/core/room_export.py`, `examples/arkit_room/room_collision.gd`, and `examples/arkit_room/review.gd` to their exact `bfd370b` contents (`git checkout bfd370b -- ...`).
- Update `experimental/iol/tests/test_iol_contract.py`:
  - Import from `experimental.iol.iol_contract`.
  - Remove the `test_optional_runtime_on_export_and_revision` test that relied on `room_export.py` copying `iol_runtime.gd` (since `room_export.py` is cleanly restored to `bfd370b`). Keep all schema, Mealy, projection, Kahan, BFS export, and GLB builder tests!
- Update `experimental/iol/tests/test_iol_godot.py`:
  - Copy `experimental/iol/godot/{iol_runtime.gd, room_collision_iol.gd, review_iol.gd}` into its temporary Godot test projects (alongside `examples/arkit_room/{project.godot.in, review.tscn, room_style.gd, room_postprocess.gdshader}`).
  - All 4 real Godot 4.7.2 tests (`test_projection_order_affine_coupling_and_stateless_controllers`, `test_revolute_lock_cabinet_conformance_and_trigger`, `test_toaster_cycle_temporal_mealy_and_rigidbody_coexistence`, `test_walk_mode_iol_interaction_hud_and_restore`) MUST keep passing 100%!

### 2. Generic URDF + IOL Importer (`experimental/iol/urdf_export.py`)
Implement `import_urdf_to_glb(urdf_path, output_glb, *, iol_bundle=None, iol_preset=None, scale=1.0, root_name=None, ground=False, up_axis="z") -> dict`:
- Parse standard URDF XML (`<robot>`, top-level `<material>`, `<link>`, `<visual>`, `<mesh filename scale>`, `<box size>`, `<cylinder radius length>`, `<sphere radius>`, `<origin xyz rpy>`, `<joint type="fixed|revolute|continuous|prismatic">`, `<parent>`, `<child>`, `<axis xyz>`, `<limit lower upper>`).
- **Exact Z-up → Y-up Conjugation**:
  - For `up_axis == "z"`, $R_M = \begin{bmatrix} 1 & 0 & 0 \\ 0 & 0 & 1 \\ 0 & -1 & 0 \end{bmatrix}$ ($\det = +1$, maps $(x, y, z) \mapsto (x, z, -y)$).
  - Joint `<origin xyz rpy>` and visual `<origin xyz rpy>` transform $T_u = (R_u, t_u)$ becomes $T_g = (R_M R_u R_M^T, R_M t_u)$!
  - Joint `<axis xyz>` $\mathbf{a}_u$ becomes $\mathbf{a}_g = R_M \mathbf{a}_u$ (unit normalized; note URDF `[0, 0, -1]` maps to glTF `[0, -1, 0]` — verify actual door swing direction!).
  - Mesh vertices and normals are rotated by $R_M$ (winding preserved since $\det(R_M) = +1$).
  - For `up_axis == "y"`, $R_M = I_3$.
- **Full Visual Fidelity (Textured `.obj`/`.mtl` + Primitives)**:
  - For `<mesh filename="...">`: load via `trimesh.load(mesh_path, force="scene")`.
  - Support multiple `<visual>` elements per `<link>` and multi-material `.obj` sub-meshes!
  - Extract `POSITION`, `NORMAL`, `TEXCOORD_0` (flip V: `v_gltf = 1.0 - v_obj` so textures map upright!), and embed PIL texture images as PNG `baseColorTexture` in the GLB (deduplicating identical images cleanly!). When no texture is present, use `trimesh` material `main_color`/diffuse or URDF `<material><color rgba>` as `baseColorFactor` (converted sRGB→linear where appropriate or matching URDF RGBA cleanly, `roughnessFactor=0.72, metallicFactor=0.0, doubleSided=True`).
  - For `<box>`, `<cylinder>`, `<sphere>`: generate clean meshes via `trimesh.creation.*` with outward normals and URDF `<material>` color.
- **Hierarchy & Fixed Sub-link `iol_joint` Inheritance**:
  - Skip empty dummy links like `<link name="world"/>` while folding their fixed `<origin>` into the child link.
  - Preserve full parent→child link node hierarchy in glTF (`translation` + `rotation` `[x, y, z, w]`).
  - Tag every movable joint's child link node AND all fixed descendant link/mesh nodes under it with `extras["iol_joint"] = joint_name` (so aiming at a door's fixed handle actuates `door_hinge`!).
- **Uniform Root Scaling & Grounding**:
  - Put `scale = [s, s, s]` (when `scale != 1.0`) and grounding `translation = [0, -min_y * s, 0]` (when `ground=True`) on the articulated root node so **ALL child joint coordinates, limits, IOL AP thresholds, and velocities remain in native URDF units with zero retuning**!
- **IOL Bundle Binding**:
  - `--iol-preset cabinet` → `revolute_lock_cabinet_bundle()`
  - `--iol-preset toaster` → `toaster_cycle_bundle()`
  - `--iol-json PATH` → load JSON bundle
  - Neither supplied → auto-generate a valid stateless (`controller: None`) kinematic `playlatch_iol_v1` bundle covering all movable URDF joints!
  - When a bundle is supplied, match each joint by name to the parsed URDF joints, updating `"node"` to the exact glTF link node name, `"axis"` to the URDF glTF-frame axis, and `"type"`. Validate via `validate_iol_bundle` and attach to articulated root `extras = {"part_id": name, "physics_mode": "articulated", "playlatch_iol": bundle}`.
- **Standalone CLI (`python -m experimental.iol.urdf_export`)**:
  ```sh
  python -m experimental.iol.urdf_export URDF_PATH OUTPUT_GLB \
      [--iol-json PATH] [--iol-preset cabinet|toaster] \
      [--scale FLOAT] [--name STR] [--ground] [--up-axis z|y]
  ```

### 3. Tests (`experimental/iol/tests/test_urdf_export.py`)
1. **`test_primitive_urdf_cabinet_and_fixed_handle_inheritance`**:
   - Tests multi-link primitive URDF (`base_link`, `door` on `-Z`, fixed `pull_handle` child of `door`, `lock_lever` on `-Z`) with `iol_preset="cabinet"` + `ground=True`.
   - Verifies exact axis conversion (`R_M @ [0,0,-1] == [0,-1,0]`), door swings outward toward viewer (`+Y` in URDF → `-Z` in glTF) on positive `q`, `pull_handle` inherits `iol_joint="door_hinge"`, `min_y ≈ 0`.
2. **`test_textured_obj_urdf_with_scale_and_stateless_kinematics`**:
   - Temporary URDF with `.obj` + `.mtl` + `.png` texture + movable link, converted with `scale=0.25` and no preset.
   - Verifies embedded PNG texture, flipped glTF `TEXCOORD_0`, root `scale == [0.25, 0.25, 0.25]`, valid stateless `playlatch_iol_v1`.
3. **`test_godot_headless_urdf_cabinet_and_scaled_toaster`** (skips cleanly if Godot absent):
   - Converts synthetic cabinet (`iol_preset="cabinet"`) AND scaled (`scale=0.2`) textured toaster (`iol_preset="toaster"`), plus **if local `outputs/playlatch/urdf-assets/toaster_1005/toaster.urdf` and `baseline/revolute_lock_cabinet.urdf` exist, tests those REAL Beyond_Articulation URDFs too!**
   - Loads in real Godot 4.7.2 headless with `experimental/iol/godot/{room_collision_iol.gd, iol_runtime.gd}`:
     - Verifies 0 Godot errors, textures populated on `StandardMaterial3D`, raycast on cabinet's fixed `pull_handle` resolves to `iol_joint == "door_hinge"`, lock/unlock/open works cleanly, and scaled (`scale=0.16` / `0.2`) toaster runs its full timed countdown + auto pop-up using exact unscaled URDF IOL thresholds!

## Verification Commands
```sh
# 1. Verify experimental/iol full suite (all contract + Godot IOL + URDF tests)
PYTHONDONTWRITEBYTECODE=1 ${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest discover -s experimental/iol/tests -p "test_*.py" -v

# 2. Verify PlayLatch core trunk stays 100% green and untouched
PYTHONPATH=/private/tmp/playlatch-region-deps PYTHONDONTWRITEBYTECODE=1 ${TMPDIR%/}/playlatch-repair-venv/bin/python -m unittest playlatch/tests/test_core_scene_agnostic.py playlatch/tests/test_dynamic_physics.py playlatch/tests/test_arkit_room_play.py playlatch/tests/test_room_revise.py playlatch/tests/test_cli.py -v
```

## Handoff
Write a concise handoff summary in `docs/tasks/WP-9_handoff.md` listing exact file moves/restores, real `toaster_1005` + `revolute_lock_cabinet` conversion metrics, and both verification suite results.

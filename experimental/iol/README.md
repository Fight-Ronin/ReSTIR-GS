# Experimental articulated assets

This package turns a URDF visual tree and a portable interaction controller into a standalone glTF 2.0 binary. Run it from the repository root using the PlayLatch Python environment with NumPy, SciPy, trimesh and Pillow.

## Convert an asset

```sh
python -m experimental.iol.urdf_export \
  outputs/playlatch/urdf-assets/toaster_1005/toaster.urdf /tmp/toaster.glb \
  --iol-preset toaster --scale 0.16 --name Toaster --ground

python -m experimental.iol.urdf_export \
  outputs/playlatch/urdf-assets/baseline/revolute_lock_cabinet.urdf /tmp/cabinet.glb \
  --iol-preset cabinet --ground
```

Supply `--iol-json PATH` to bind your own controller. Omitting both controller options generates a stateless bundle from all movable joints. The command prints JSON counts for the output geometry, embedded images and file size. The Python entry point takes the same inputs, accepts a decoded JSON dictionary as `iol_bundle`, and returns the counts.

```python
from experimental.iol.urdf_export import import_urdf_to_glb

counts = import_urdf_to_glb("safe_101583/mobility.urdf", "/tmp/safe.glb",
                            root_name="Safe", ground=True)
```

The importer reads each visual, including mesh-local scale, material groups and scene-instance transforms. OBJ diffuse maps become embedded PNGs with glTF texture coordinates. Relative mesh paths resolve against the URDF directory. A `package://` path can refer to an enclosing package directory of the same name. Boxes, cylinders and spheres use URDF material colors.

The default `--up-axis z` maps `(x, y, z)` to `(x, z, -y)`. The exporter applies the same change of basis to geometry, joint axes, translations and rotations. Use `--up-axis y` for sources already authored Y-up. Movable link nodes sit at their joint origins. Each visual and fixed descendant inherits its nearest movable ancestor’s joint tag. Empty dummy frames fold into their children. The articulated root carries the uniform scale and optional vertical translation that places the lowest vertex of the exported zero pose on the ground.

## The playlatch_iol_v1 contract

The articulated root’s glTF `extras` contains `part_id`, `physics_mode: "articulated"` and `playlatch_iol`. The last field holds a JSON object with six required keys.

| Key | Meaning |
| --- | --- |
| `schema_version`, `name` | Integer version `1` and a human-readable bundle name. |
| `joints` | Each record names a joint and its target `node`, `type` (revolute or prismatic), local unit `axis` and finite `limit` pair. Optional `pivot` and `rest` specify the local rotation center and starting coordinate. |
| `aps` | Named atomic propositions over joint position `q`, velocity `qdot`, Boolean constants or other propositions. |
| `controller` | Either `null` or a Mealy table with ordered `env_aps`, ordered `sys_aps`, `init_state` and `transitions`. State and input-mask keys are decimal strings. Each entry contains `[next_state, output_mask]`. List order assigns bits starting at zero. |
| `relations` | Ordered, guarded joint operations. Supported types are `freeze`, `steady_velocity`, affine velocity `drive` and driver-to-target `coupling`. |

The importer binds a supplied bundle by URDF joint name, replacing its target node, axis and joint type. Additional movable URDF joints receive stateless kinematic records. Limits and controller parameters supplied by the bundle retain their native units. Generated records use the URDF limits. A continuous joint defaults to a single revolute interval of `[-π, π]` because v1 requires finite limits. A custom bundle can specify a wider interval.

`iol_contract.py` validates and normalizes the bundle, exports reachable Mealy states from Beyond_Articulation controllers, and provides a Python reference simulator and a link-mesh GLB builder. Each simulation step samples propositions on committed state, reacts to the input mask, then projects proposed joint positions through active relations in declaration order. Root placement and scale affect scene geometry while joint coordinates, thresholds and velocities stay in native URDF units.

## Load in Godot

Import the GLB into a Godot 4.7.2 project. Copy `godot/room_collision_iol.gd` and `godot/iol_runtime.gd` alongside one another. Instance the GLB under a Node3D running the collision script. It finds the articulated root, creates a runtime, and attaches joint-aware colliders to tagged meshes. A raycast hit on a fixed pull handle exposes its driving hinge through the collider’s `iol_joint` metadata. Use `iol_runtime.propose_joint_target(joint_name, q)` to request a change on the next physics tick.

For the ARKit review scene, copy `godot/review_iol.gd` to the test project as `review.gd`, alongside the stable scene and style resources. The experimental tests show the full project layout.

## Run the tests

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s experimental/iol/tests -p "test_*.py" -v
```

The suite checks the contract, Python/Godot behavior, decoded GLB geometry, material and UV data, and imported runtime interactions. It selects the bundled Godot binary or one on PATH. Set `GODOT` to select a particular 4.7.2 executable. Engine tests skip when Godot is absent. The importer tests always provide synthetic URDFs and also exercise each real fixture installed under `outputs/playlatch/urdf-assets/`. Generated assets and Godot import caches live in temporary directories.

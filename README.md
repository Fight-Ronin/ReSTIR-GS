# PlayLatch

PlayLatch explores how to preserve artist edits and gameplay interactions when a scanned game asset is restyled or simplified. The approved radio A is the playable baseline for testing a change to its tuning assembly.

Open `playlatch/godot/project.godot` in Godot 4.7.2 and press F5. Drag the left knob to change the volume and the right knob to switch stations. The Blender source, automated checks and reference views are described in the [radio guide](playlatch/README.md). The [prototype plan](docs/product_direction_plan.md) defines the asset changes and acceptance checks for version B.

## ReSTIR-GS archive

The local annotated tag `archive/restir-gs` points to the published renderer at `e43b80d`. That revision contains the original renderer, viewers, environment files, asset tools and Windows launch scripts. Its README describes how to run them. [Browse the archived source](https://github.com/Fight-Ronin/ReSTIR-GS/tree/e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb)

To open the renderer beside this checkout with its original directory layout, run the following command from the repository root.

```sh
git worktree add --detach ../ReSTIR-GS-legacy e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb
```

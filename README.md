# PlayLatch

PlayLatch turns registered RGB-D captures into editable Godot rooms. You can walk a recorded room, move a selected part with its collider, and carry a material or position edit onto revised geometry. A split asks for confirmation before either piece moves. A merge that includes the surrounding room blocks publication.

Start with the [room export and revision commands](playlatch/README.md) or the [Godot walkthrough](examples/arkit_room/README.md).

## Repository layout

| Path | Contents |
| --- | --- |
| [playlatch/core](playlatch/core/) | Scene-independent reconstruction, room export and edit matching |
| [playlatch/adapters](playlatch/adapters/) | Capture readers and dataset conventions |
| [examples/arkit_room](examples/arkit_room/) | Godot room, collision, preview and confirmation templates |
| [playlatch/reference](playlatch/reference/) | Fit selections for the example captures |
| [playlatch/tests](playlatch/tests/README.md) | Environment setup and test suite |
| [playlatch/checks](playlatch/checks/) | Godot package checks and Blender transfer benchmark |
| [docs](docs/README.md) | Product direction, execution plan and measurements |

Local captures and frozen results live under `outputs/playlatch/`. Local engine builds live under `outputs/tools/`. Git ignores both directories.

## ReSTIR-GS archive

The local annotated tag `archive/restir-gs` points to the published renderer at `e43b80d`. That revision contains the original renderer, viewers, environment files, asset tools and Windows launch scripts. Its README describes how to run them. [Browse the archived source](https://github.com/Fight-Ronin/ReSTIR-GS/tree/e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb)

To open the renderer beside this checkout with its original directory layout, run the following command from the repository root.

```sh
git worktree add --detach ../ReSTIR-GS-legacy e43b80d9d13d1b513b3ee099a4c743ffc3b7eacb
```

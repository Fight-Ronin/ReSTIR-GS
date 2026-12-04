"""Run in Blender 5.3 background mode from the repository root. No asset writes."""
import io
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import bpy


class ExportBuffer(io.BytesIO):
    # Blender closes its output stream after writing the GLB.
    def close(self):
        pass


def probe(label, room, source, godot):
    from io_scene_gltf2.io.exp import export

    start = time.perf_counter()
    with ExportBuffer() as stream, patch.object(export, "open", return_value=stream, create=True):
        result = bpy.ops.export_scene.gltf(filepath="/dev/null.glb", export_extras=True, export_apply=True)
        if result != {"FINISHED"}:
            raise RuntimeError(result)
        data = stream.getvalue()
    scene_path = "res://" + source.relative_to(room).as_posix()
    args = [godot, "--headless", "--log-file", "/dev/null/stage0.log", "--path", room,
            "--script", Path(__file__).with_suffix(".gd").resolve(),
            "--", scene_path, str(len(data))]
    run = subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True, timeout=30)
    line = next(s for s in run.stdout.decode().splitlines() if s.startswith("RESULT "))
    print(f"{label}: {line[7:]}  {time.perf_counter() - start:.3f} s", flush=True)


def main():
    source, godot = (Path(arg).resolve(strict=True) for arg in sys.argv[sys.argv.index("--") + 1:])
    room = source.parent.parent
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=True)
    table = bpy.data.objects["DiningTabletop"]
    table["part_id"] = "tabletop"
    probe("stable", room, source, godot)
    reduction = table.modifiers.new("Half the triangles", "DECIMATE")
    reduction.ratio = 0.5
    evaluated = table.evaluated_get(bpy.context.evaluated_depsgraph_get())
    print(f"decimate: {len(table.data.polygons)} -> {len(evaluated.data.polygons)}", flush=True)
    probe("lowpoly", room, source, godot)
    table.modifiers.remove(reduction)
    table.name = "TableRenamed"
    probe("rename", room, source, godot)
    table.name = "DiningTabletop"

    # Split actual faces around the median centroid into two real mesh objects.
    # Blender copies the object's custom properties onto the separated object.
    bpy.context.view_layer.objects.active = table
    bpy.ops.object.select_all(action="DESELECT")
    table.select_set(True)
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    faces = sorted(table.data.polygons, key=lambda p: p.center.x)
    for face in faces[:len(faces) // 2]:
        face.select = True
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    pieces = sorted((obj.name, len(obj.data.polygons)) for obj in bpy.context.scene.objects
                    if obj.type == "MESH" and obj.get("part_id") == "tabletop")
    print(f"split pieces: {pieces}", flush=True)
    if len(pieces) != 2 or sum(count for _, count in pieces) != len(faces):
        raise RuntimeError("Split did not preserve the two tabletop regions")
    probe("split", room, source, godot)

    # Adversarial merge: retain the tabletop object's ID while absorbing the shell.
    bpy.ops.object.select_all(action="DESELECT")
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH":
            obj.select_set(True)
    bpy.context.view_layer.objects.active = table
    bpy.ops.object.join()
    probe("merge", room, source, godot)


if __name__ == "__main__":
    main()

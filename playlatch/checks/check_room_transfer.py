"""Run the two-room Blender/Godot edit replay benchmark in a temporary project."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
BLENDER = Path("/Applications/Blender.app/Contents/MacOS/Blender")
GODOT = ROOT / "outputs/tools/Godot.app/Contents/MacOS/Godot"
CASES = "SLRDM"
ROOMS = [
    ("41069021", "room-2383ca21c65b0111aa1b.glb", ["DiningTabletop"]),
    ("42445991", "room-4da623b8d2748c798d49.glb", ["DiningTable", "WickerBasket"]),
]


def export_cases(source, name, out):
    """Runs in Blender's Python. Truth comes from face membership before export."""
    import bpy

    for case in CASES:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(source), merge_vertices=True)
        target = bpy.data.objects[name]
        shell = bpy.data.objects["RoomShell"]
        if "part_id" not in target:  # Seed the legacy asset, which predates extras.
            target["part_id"] = name
        original_faces = len(target.data.polygons)
        shell_faces = len(shell.data.polygons)
        bpy.ops.object.select_all(action="DESELECT")
        target.select_set(True)
        bpy.context.view_layer.objects.active = target
        targets = [target]
        if case == "L":
            modifier = target.modifiers.new("Half the triangles", "DECIMATE")
            modifier.ratio = 0.5
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        elif case == "R":
            target.name = name + "_renamed"
            del target["part_id"]
        elif case == "D":
            bpy.context.tool_settings.mesh_select_mode = (False, False, True)
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.select_all(action="DESELECT")
            bpy.ops.object.mode_set(mode="OBJECT")
            faces = sorted(target.data.polygons, key=lambda f: f.center.x)
            for face in faces[:original_faces // 2]:
                face.select = True
            bpy.ops.object.mode_set(mode="EDIT")
            bpy.ops.mesh.separate(type="SELECTED")
            bpy.ops.object.mode_set(mode="OBJECT")
            targets = [obj for obj in bpy.context.scene.objects if obj.get("part_id") == name]
            if sorted(len(obj.data.polygons) for obj in targets) != [
                    original_faces // 2, original_faces - original_faces // 2]:
                raise RuntimeError("Split failed to preserve two halves")
        elif case == "M":
            shell.select_set(True)
            bpy.ops.object.join()
            if len(target.data.polygons) != original_faces + shell_faces or target["part_id"] != name:
                raise RuntimeError("Adversarial merge failed")

        truth = {}
        for obj in bpy.context.scene.objects:
            if obj.type != "MESH":
                continue
            total = len(obj.data.polygons)
            shell_count = shell_faces if obj.name == "RoomShell" or (case == "M" and obj == target) else 0
            truth[obj.name] = dict(total=total, shell=shell_count,
                                   target=total - shell_count if obj in targets else 0)
        if case == "L" and not 0 < truth[name]["target"] < original_faces:
            raise RuntimeError("Decimation did not reduce triangle count")
        if bpy.ops.export_scene.gltf(filepath=str(out / f"{case}.glb"), export_extras=True,
                                     export_apply=True) != {"FINISHED"}:
            raise RuntimeError("GLB export failed")
        (out / f"{case}.truth.json").write_text(json.dumps(truth))


def command(args, directory):
    run = subprocess.run(args, cwd=directory, capture_output=True, text=True, timeout=180,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "CFFIXED_USER_HOME": str(directory)})
    if run.returncode:
        raise RuntimeError(f"{args[0]} exited {run.returncode}\n{run.stdout}\n{run.stderr}")
    return run.stdout + run.stderr


def score(observed, truth):
    if set(observed) != set(truth):
        raise ValueError(f"Imported mesh inventory differs from Blender: {list(observed)} vs {list(truth)}")
    stats = dict(painted=0, moved=[], moved_faces=0, shell_painted=0, shell_moved=0)
    for name, actual in observed.items():
        expected = truth[name]
        total = expected["total"]
        if actual["faces"] != total or actual["painted"] not in (0, total):
            raise ValueError(f"Triangle or surface count disagreement: {name} {actual} {expected}")
        stats["painted"] += actual["painted"]
        if actual["painted"]:
            stats["shell_painted"] += expected["shell"]
        if actual["moved"]:
            stats["moved"].append(name)
            stats["moved_faces"] += total
            stats["shell_moved"] += expected["shell"]
    return stats


def inherited_project(folder, source, target):
    """Use the real inherited room scene, seeding a v1 material edit if needed."""
    from playlatch.core.glb import load_glb

    room = source.parent.parent
    generated = folder / "generated"
    generated.mkdir()
    for path in source.parent.iterdir():
        if path.suffix in (".tscn", ".gd", ".tres"):
            shutil.copyfile(path, generated / path.name)
    shutil.copyfile(room / "project.godot", folder / "project.godot")
    scene = (room / "room.tscn").read_text()
    material = folder / "tabletop.tres"
    if (room / material.name).exists():
        shutil.copyfile(room / material.name, material)
    else:
        doc, _ = load_glb(source)
        children = doc["nodes"][0]["children"]
        index = next(i for i, n in enumerate(children) if doc["nodes"][n]["name"] == target)
        material.write_text('[gd_resource type="StandardMaterial3D" format=3]\n\n[resource]\n')
        scene = scene.replace('[node name="Room"', '[ext_resource type="Material" '
                              'path="tabletop.tres" id="finish"]\n\n[node name="Room"', 1)
        scene += (f'\n[node name="{target}" parent="RoomGeometry" index="{index}"]\n'
                  'material_override = ExtResource("finish")\n')
    (folder / "room.tscn").write_text(scene)


def run_benchmark(tmp):
    from playlatch.adapters.arkitscenes import digest, match_room_glb

    (tmp / "project.godot").write_text('config_version=5\n[application]\nconfig/name="WP-2A"\n')
    print(command([BLENDER, "--version"], tmp).splitlines()[0],
          "Godot", command([GODOT, "--version"], tmp).strip())
    passed = 0
    for capture, asset, names in ROOMS:
        base = ROOT / "outputs/playlatch"
        route = base / "route-trial" / capture
        source = route / "room/generated" / asset
        selection = ROOT / f"playlatch/reference/arkit_{capture}_selection.json"
        raw = route / "raw"
        if not (raw / "lowres_wide.traj").is_file():
            raw = base / f"arkitscenes-{capture}"
        print(f"INPUT {capture} {source.relative_to(ROOT)} sha256={digest(source)} raw={raw.relative_to(ROOT)}")
        for name in names:
            out = tmp / name
            out.mkdir()
            inherited_project(out, source, name)
            command([BLENDER, "--background", "--factory-startup", "--offline-mode",
                     "--python-exit-code", "1", "--python", Path(__file__).resolve(),
                     "--", source, name, out], tmp)
            edits = {name: dict(translation_world_m=[0.5, 0, 0], material_rgba=[0, 1, 1, 1])}
            for case in CASES:
                start = perf_counter()
                glb = out / f"{case}.glb"
                manifest = match_room_glb(glb, selection, raw, edits, v1_glb=source)
                manifest_path = out / f"{case}.manifest.json"
                manifest_path.write_text(json.dumps(manifest, allow_nan=False))
                truth = json.loads((out / f"{case}.truth.json").read_text())
                log = command([GODOT, "--headless", "--log-file", tmp / "godot.log", "--path", out,
                               "--script", Path(__file__).with_name("apply_room_transfer.gd").resolve(),
                               "--", glb, manifest_path, "res://generated/" + asset,
                               *(["--confirm-split"] if case == "D" else [])], tmp)
                records = [json.loads(s[7:]) for s in log.splitlines() if s.startswith("RESULT ")]
                if len(records) != 1:
                    raise RuntimeError(f"Expected one Godot result\n{log}")
                part = manifest["parts"][0]
                decision = part["source_backed"]
                expected_status = {"D": "matched_split", "M": "rejected_overscope"}.get(case, "matched_unique")
                ok = decision["status"] == expected_status and decision["blocked"] == (case == "M")
                ok &= decision["translation_requires_confirmation"] == (case == "D")
                print(f"{capture} {name} {case} target_faces={sum(t['target'] for t in truth.values())}"
                      f" replay_s={perf_counter() - start:.3f} exact_matches={len(part['baseline_exact_id']['matches'])} source={decision['status']}")
                for metric in decision["metrics"]:
                    if metric["inside_px"] > 0:
                        print(f"  evidence node={metric['node']} inside={metric['inside_px']}"
                              f" visible={metric['visible_px']} mask={decision['mask_px']}"
                              f" precision={metric['precision']:.3f} recall={metric['recall']:.3f}"
                              f" outside_reference={metric['outside_reference']}")
                for method, actual in records[0].items():
                    stats = score(actual, truth)
                    for node, measured in actual.items():
                        expected = truth[node]["target"] > 0
                        if method == "source_backed" and case == "M":
                            expected = False
                        if method == "baseline_exact_id" and case in "RD":
                            expected = False
                        paint_expected = expected or (method == "baseline_exact_id" and case == "D" and node == name)
                        ok &= measured["painted"] == (truth[node]["total"] if paint_expected else 0)
                        ok &= measured["moved"] == (expected and method != "source_pending_confirmation")
                    print(f"  {method} {json.dumps(stats, sort_keys=True)}")
                methods = {"baseline_exact_id", "source_backed"}
                if case == "D":
                    methods.add("source_pending_confirmation")
                if set(records[0]) != methods or not ok:
                    raise AssertionError(f"{capture}/{name}/{case}: {json.dumps(decision)}")
                passed += 1
    print(f"PASS {passed}/15 perturbations, both methods verified in Godot.")


if __name__ == "__main__":
    if "--" in sys.argv:  # Blender passes its script arguments after the separator.
        source, name, out = sys.argv[sys.argv.index("--") + 1:]
        export_cases(Path(source), name, Path(out))
    else:
        with TemporaryDirectory(prefix="playlatch-room-transfer-") as tmp:
            run_benchmark(Path(tmp))

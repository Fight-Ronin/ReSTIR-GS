"""Edit and publish PlayLatch rooms with Blender's built-in glTF tools."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import textwrap

try:
    import bpy
except ModuleNotFoundError as error:
    if error.name != "bpy":
        raise
    bpy = None


bl_info = {
    "name": "PlayLatch Room Bridge",
    "author": "PlayLatch",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > PlayLatch",
    "description": "Edit room meshes and publish matched revisions to Godot",
    "category": "Import-Export",
}


def detect_python_bin() -> str:
    candidates = []
    if venv := os.environ.get("VIRTUAL_ENV"):
        candidates.append(Path(venv) / "bin/python")
    if tmpdir := os.environ.get("TMPDIR"):
        candidates.append(Path(tmpdir) / "playlatch-repair-venv/bin/python")
    candidates.append(Path("/tmp/playlatch-repair-venv/bin/python"))
    for path in candidates:
        if path.is_file():
            return str(path)
    return shutil.which("python3") or "python3"


def detect_room_defaults(room_dir: Path) -> dict:
    """Recover available inputs from the exporter's shell-quoted reproduction command."""
    defaults = {"python_bin": detect_python_bin(), "capture_format": "auto"}
    room = Path(room_dir).absolute()
    try:
        lines = (room / "README.md").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return defaults

    in_shell = False
    for line in lines:
        line = line.strip()
        if line.startswith("```"):
            in_shell = line == "```sh"
            continue
        if not in_shell or not line.startswith("python"):
            continue
        try:
            args = shlex.split(line)
        except ValueError:
            continue
        if args[:4] != ["python", "-m", "playlatch", "export-room"] or len(args) < 7:
            continue
        paths = {"raw_dir": args[5]}
        for index in range(7, len(args) - 1):
            if args[index] == "--selection":
                paths["selection_path"] = args[index + 1]
            elif args[index] == "--format" and args[index + 1] in ("auto", "arkit", "tum", "polycam"):
                defaults["capture_format"] = args[index + 1]
        for key, value in paths.items():
            if not value:
                continue
            for base in (Path.cwd(), room, *room.parents):
                path = base / value
                if path.is_file() or (key == "raw_dir" and path.is_dir()):
                    defaults[key] = str(path)
                    break
        break
    return defaults


def _autofill_paths(settings, room):
    count = 0
    editable_defaults = {"python_bin": "python3", "capture_format": "auto"}
    for key, value in detect_room_defaults(room).items():
        current = getattr(settings, key)
        if current != value and (not current.strip() or current == editable_defaults.get(key)):
            setattr(settings, key, value)
            count += 1
    return count


def find_installed_room_glb(room_dir: Path) -> Path:
    """Read the installed reference from a generated PlayLatch layout."""
    generated = Path(room_dir) / "generated"
    layout = (generated / "layout.tscn").read_text(encoding="utf-8")
    reference = re.search(r'^\s*metadata/playlatch_reference\s*=\s*"([^"]+)"', layout, re.M)
    if reference:
        name = reference[1]
    else:
        for resource in re.findall(r'^\s*\[ext_resource\s+([^\]\n]+)\]', layout, re.M):
            attrs = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', resource))
            if attrs.get("id") == "mesh":
                name = attrs.get("path", "")
                break
        else:
            raise ValueError("No PlayLatch reference or mesh resource in generated/layout.tscn")
    # Layouts normally use paths relative to generated/. Godot also accepts res:// paths.
    if name.startswith("res://"):
        asset = Path(room_dir) / name.removeprefix("res://")
    else:
        asset = generated / name
    if asset.resolve().parent != generated.resolve() or not asset.match("room-*.glb"):
        raise ValueError(f"Expected a generated/room-*.glb reference, got {name!r}")
    if not asset.is_file():
        raise FileNotFoundError(f"Missing installed room GLB: {asset}")
    return asset


def build_revise_command(python_bin, room_dir, v2_glb, selection_path, raw_dir, *,
                         capture_format="auto", allow_blocked=False) -> list[str]:
    argv = [str(python_bin), "-m", "playlatch", "revise-room", str(room_dir), str(v2_glb),
            str(selection_path), str(raw_dir), "--format", capture_format]
    if allow_blocked:
        argv.append("--allow-blocked")
    return argv


def _publish_summary(result):
    try:
        data = json.loads(result.stdout)
        if isinstance(data, dict):
            blocked = ", ".join(data.get("blocked", []))
            if result.returncode == 0 and data.get("published") is True:
                summary = f"Published {Path(data['glb']).name}"
                if blocked:
                    summary += f" (blocked: {blocked})"
                return summary
            if data.get("published") is False and blocked:
                raise RuntimeError(f"Blocked: {blocked} (manifest: {data['manifest']})")
    except (ValueError, KeyError, TypeError):
        pass
    detail = result.stderr.strip() or result.stdout.strip() or "No CLI output"
    raise RuntimeError(f"Publish failed (exit {result.returncode}): {detail.splitlines()[-1]}")


def _path(value, label):
    if not value.strip():
        raise ValueError(f"Set {label} in the PlayLatch panel")
    return Path(bpy.path.abspath(value)).expanduser().absolute()


def _output_path(settings):
    if settings.v2_glb_path:
        output = _path(settings.v2_glb_path, "v2 GLB")
    elif settings.room_dir:
        output = _path(settings.room_dir, "Room Dir").parent / "v2.glb"
    else:
        output = Path(bpy.app.tempdir or tempfile.gettempdir()) / "v2.glb"
    if output.suffix.lower() != ".glb":
        raise ValueError("Choose an output file ending in .glb")
    if settings.room_dir:
        generated = _path(settings.room_dir, "Room Dir") / "generated"
        if output.resolve().is_relative_to(generated.resolve()):
            raise ValueError("Choose a v2 GLB outside the installed generated directory")
    return output


def _finish(operator, settings, message, success=True):
    settings.last_status = str(message)
    operator.report({"INFO" if success else "WARNING"}, settings.last_status)
    return {"FINISHED"} if success else {"CANCELLED"}


@contextmanager
def _omit_panel_settings(settings):
    # glTF exports PropertyGroups as scene extras, including local paths and CLI settings.
    saved = {key: getattr(settings, key) for key in PlayLatchSettings.__annotations__
             if settings.is_property_set(key)}
    try:
        for key in saved:
            settings.property_unset(key)
        yield
    finally:
        for key, value in saved.items():
            setattr(settings, key, value)


def _export_glb(output, export):
    props = export.get_rna_type().properties
    options = dict(export_format="GLB", export_extras=True, export_yup=True)
    for required in ("filepath", *options):
        if required not in props:
            raise RuntimeError(f"glTF exporter lacks required option {required}")
    if "export_apply" in props:
        options["export_apply"] = True
    if "use_active_scene" in props:
        options["use_active_scene"] = True
    output.parent.mkdir(parents=True, exist_ok=True)
    # Commit only a completed GLB, on the same filesystem as its destination.
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".playlatch-") as tmp:
        staged = Path(tmp) / output.name
        if "FINISHED" not in export(filepath=str(staged), **options):
            raise RuntimeError("glTF export cancelled")
        size = staged.stat().st_size
        if not size:
            raise ValueError("glTF exporter produced an empty file")
        staged.replace(output)
    return size


if bpy is not None:
    from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty

    class PlayLatchSettings(bpy.types.PropertyGroup):
        room_dir: StringProperty(name="Room Dir", subtype="DIR_PATH")
        selection_path: StringProperty(name="Selection JSON", subtype="FILE_PATH")
        raw_dir: StringProperty(name="Raw Capture", subtype="DIR_PATH",
                                description="Capture directory or supported .tgz/.zip archive")
        v2_glb_path: StringProperty(name="v2 GLB", subtype="FILE_PATH",
                                    description="Defaults to v2.glb beside the room directory, or in Blender temp")
        python_bin: StringProperty(name="Python", subtype="FILE_PATH", default="python3")
        capture_format: EnumProperty(name="Format", items=[
            ("auto", "Auto", "Detect the capture format"), ("arkit", "ARKit", "ARKitScenes"),
            ("tum", "TUM", "TUM RGB-D"), ("polycam", "Polycam", "Polycam RGB-D"),
        ], default="auto")
        allow_blocked: BoolProperty(name="Allow Blocked", default=False,
                                    description="Publish with blocked edits disabled")
        last_status: StringProperty(name="Status", default="")

    class PLAYLATCH_OT_autofill_paths(bpy.types.Operator):
        bl_idname = "playlatch.autofill_paths"
        bl_label = "Auto-Fill from Room"
        bl_options = {"REGISTER", "UNDO"}

        def execute(self, context):
            settings = context.scene.playlatch
            try:
                count = _autofill_paths(settings, _path(settings.room_dir, "Room Dir"))
                return _finish(self, settings, f"Populated {count} fields")
            except (OSError, ValueError) as error:
                return _finish(self, settings, error, False)

    class PLAYLATCH_OT_import_room_glb(bpy.types.Operator):
        bl_idname = "playlatch.import_room_glb"
        bl_label = "Import Installed Room GLB"
        bl_options = {"REGISTER", "UNDO"}

        def execute(self, context):
            settings = context.scene.playlatch
            try:
                room = _path(settings.room_dir, "Room Dir")
                asset = find_installed_room_glb(room)
                before = set(context.scene.objects)
                importer = bpy.ops.import_scene.gltf
                options = {"filepath": str(asset)}
                if "import_scene_extras" in importer.get_rna_type().properties:
                    options["import_scene_extras"] = False
                if "FINISHED" not in importer(**options):
                    raise RuntimeError("glTF import cancelled")
                meshes = [obj for obj in context.scene.objects if obj not in before and obj.type == "MESH"]
                tagged = sum("part_id" in obj for obj in meshes)
                _autofill_paths(settings, room)
                return _finish(self, settings, f"Imported {asset.name}: {len(meshes)} meshes, {tagged} part_id tags")
            except (OSError, ValueError, RuntimeError) as error:
                return _finish(self, settings, error, False)

    class PLAYLATCH_OT_tag_part_id(bpy.types.Operator):
        bl_idname = "playlatch.tag_part_id"
        bl_label = "Tag Active Object part_id"
        bl_options = {"REGISTER", "UNDO"}
        part_id: StringProperty(name="part_id", description="Leave empty to use each object's name")
        visual_only: BoolProperty(name="Visual Only", description="Mark the tagged meshes as visual-only geometry")

        def execute(self, context):
            settings = context.scene.playlatch
            meshes = [obj for obj in context.selected_objects if obj.type == "MESH"]
            if not meshes and context.active_object and context.active_object.type == "MESH":
                meshes = [context.active_object]
            if not meshes:
                return _finish(self, settings, "Select a mesh to tag", False)
            for obj in meshes:
                obj["part_id"] = self.part_id or obj.name
                if self.properties.is_property_set("visual_only") or "visual_only" not in obj:
                    obj["visual_only"] = self.visual_only
            return _finish(self, settings, f"Tagged {len(meshes)} mesh object(s)")

    class PLAYLATCH_OT_export_v2_glb(bpy.types.Operator):
        bl_idname = "playlatch.export_v2_glb"
        bl_label = "Export v2 GLB"

        def execute(self, context):
            settings = context.scene.playlatch
            try:
                output = _output_path(settings)
                with _omit_panel_settings(settings):
                    size = _export_glb(output, bpy.ops.export_scene.gltf)
                return _finish(self, settings, f"Exported {output} ({size:,} bytes)")
            except (OSError, ValueError, RuntimeError) as error:
                return _finish(self, settings, error, False)

    class PLAYLATCH_OT_publish_revision(bpy.types.Operator):
        bl_idname = "playlatch.publish_revision"
        bl_label = "Export & Publish to Godot"

        def execute(self, context):
            settings = context.scene.playlatch
            try:
                room = _path(settings.room_dir, "Room Dir")
                selection = _path(settings.selection_path, "Selection JSON")
                raw = _path(settings.raw_dir, "Raw Capture")
                python = settings.python_bin.strip()
                if not python:
                    raise ValueError("Set Python in the PlayLatch panel")
                if Path(python).name != python:
                    python = str(_path(python, "Python"))
                if "FINISHED" not in bpy.ops.playlatch.export_v2_glb():
                    return {"CANCELLED"}
                argv = build_revise_command(python, room, _output_path(settings), selection, raw,
                                            capture_format=settings.capture_format,
                                            allow_blocked=settings.allow_blocked)
                result = subprocess.run(argv, capture_output=True, text=True)
                return _finish(self, settings, _publish_summary(result))
            except (OSError, ValueError, RuntimeError) as error:
                return _finish(self, settings, error, False)

    class VIEW3D_PT_playlatch(bpy.types.Panel):
        bl_label = "PlayLatch"
        bl_idname = "VIEW3D_PT_playlatch"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "PlayLatch"

        def draw(self, context):
            layout = self.layout
            settings = context.scene.playlatch
            obj = context.active_object
            box = layout.box()
            if obj and obj.type == "MESH":
                box.label(text=obj.name, icon="MESH_DATA")
                for key in ("part_id", "visual_only"):
                    if key in obj:
                        box.prop(obj, f'["{key}"]', text=key)
                    else:
                        box.label(text=f"{key}: unset")
            else:
                box.label(text="Select a mesh to inspect its tags")
            tag = box.operator("playlatch.tag_part_id", text="Tag part_id from Name")
            tag.part_id = ""
            for key in ("room_dir", "selection_path", "raw_dir", "v2_glb_path",
                        "python_bin", "capture_format", "allow_blocked"):
                layout.prop(settings, key)
            row = layout.row(align=True)
            row.operator("playlatch.import_room_glb")
            row.operator("playlatch.autofill_paths")
            layout.operator("playlatch.export_v2_glb")
            layout.operator("playlatch.publish_revision")
            if settings.last_status:
                box = layout.box()
                width = max(20, int(context.region.width / (8 * context.preferences.system.ui_scale)))
                for line in textwrap.wrap(settings.last_status, width=width):
                    box.label(text=line)

    _classes = (PlayLatchSettings, PLAYLATCH_OT_autofill_paths, PLAYLATCH_OT_import_room_glb, PLAYLATCH_OT_tag_part_id,
                PLAYLATCH_OT_export_v2_glb, PLAYLATCH_OT_publish_revision, VIEW3D_PT_playlatch)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.playlatch = PointerProperty(type=PlayLatchSettings)


def unregister():
    del bpy.types.Scene.playlatch
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__" and bpy is not None:
    register()

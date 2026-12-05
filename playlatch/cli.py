"""Freeze and score a capture route, export a room, or verify a Godot project."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from playlatch.adapters import get_adapter


LOCAL_GODOT = Path(__file__).resolve().parents[1] / "outputs/tools/Godot.app/Contents/MacOS/Godot"


def smoke(args):
    env = os.environ.copy()
    if args.python is not None:
        env["PYTHON"] = args.python
    if args.godot is not None:
        env["GODOT"] = args.godot
    script = Path(__file__).resolve().parent / "checks" / "smoke_baseline.sh"
    return subprocess.run(["bash", str(script)], env=env).returncode


def freeze(args):
    extra = dict(complete_planes=True) if args.complete_planes else {}
    args.adapter.freeze(args.raw_dir, args.frozen_dir, complete_holes=args.complete_holes,
                        smooth_iters=args.smooth, **extra)


def ingest_video_cmd(args):
    from playlatch.adapters.video_ingest import ingest_video

    result = ingest_video(args.input_path, args.output_dir, max_frames=args.max_frames,
                          max_edge=args.max_edge, matcher=args.matcher, scale_meters=args.scale_meters,
                          room_height_m=args.room_height_m, depth_dir=args.depth_dir, keep_sfm=args.keep_sfm)
    print(json.dumps(result, indent=2, allow_nan=False))


def score(args):
    args.adapter.score(args.raw_dir, args.frozen_dir, args.ffmpeg)


def export_room(args):
    texture_options = {}
    if args.textured or args.texture_size != 2048:
        texture_options.update(textured=args.textured, texture_size=args.texture_size)
    if args.exposure_align:
        texture_options["exposure_align"] = True
    if args.inpaint_unbaked:
        texture_options["inpaint_unbaked"] = True
    result = args.adapter.export(args.frozen_dir, args.raw_dir, args.project_dir, repair=args.repair,
                                 selection=args.selection, overlay=args.overlay, **texture_options)
    print(json.dumps(result, indent=2))


def godot_executable(override):
    configured = os.environ.get("GODOT")
    candidates = [override] if override is not None else [configured, LOCAL_GODOT]
    for candidate in candidates:
        if candidate:
            path = Path(os.path.expanduser(candidate)).absolute()
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
    if override is not None:
        raise ValueError(f"--godot must point to an executable file: {override}")
    binary = shutil.which("godot")
    if binary:
        return binary
    raise ValueError("Godot executable not found. Pass --godot PATH, set GODOT, or add godot to PATH.")


def open_room(args):
    for filename in ("project.godot", "room.tscn"):
        if not (args.room_dir / filename).is_file():
            print(f"open-room: {args.room_dir} is missing {filename}", file=sys.stderr)
            return 1
    try:
        binary = godot_executable(args.godot)
        project = ["--path", str(args.room_dir)]
        result = subprocess.run([binary, "--headless", "--import", *project])
        if result.returncode or args.import_only:
            return result.returncode
        mode = ["--editor"] if args.editor else []
        return subprocess.run([binary, *mode, *project]).returncode
    except (ValueError, OSError) as exc:
        print(f"open-room: {exc}", file=sys.stderr)
        return 1


def pick_room(args):
    args.adapter.pick(args.frozen_dir, args.raw_dir, args.output_selection, capture_id=args.capture_id,
                      host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


def add_transfer_arguments(parser):
    parser.add_argument("v2_glb", type=Path)
    parser.add_argument("selection", type=Path)
    parser.add_argument("raw_dir", type=Path)
    parser.add_argument("--v1-glb", type=Path)
    parser.add_argument("--edits", type=Path, help="JSON object keyed by source part name")
    parser.add_argument("--output", type=Path, help="default: stdout")


def transfer_room(args):
    edits = json.loads(args.edits.read_text()) if args.edits else None
    manifest = args.adapter.match_room_glb(args.v2_glb, args.selection, args.raw_dir, edits, v1_glb=args.v1_glb)
    data = json.dumps(manifest, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(data + "\n")
    else:
        print(data)


def revise_room(args):
    edits = json.loads(args.edits.read_text()) if args.edits else None
    result = args.adapter.revise_room(args.room_dir, args.v2_glb, args.selection, args.raw_dir, edits,
                                     allow_blocked=args.allow_blocked)
    print(json.dumps(result, indent=2))
    return 0 if result["published"] else 1


def upgrade_room_cmd(args):
    extra = {}
    for spec in args.candidate or ():
        if "=" not in spec:
            raise SystemExit(f"upgrade-room: expected --candidate PART=PATH.glb, got {spec!r}")
        part_name, path_str = spec.split("=", 1)
        extra.setdefault(part_name, []).append(Path(path_str))
    kwargs = dict(
        part_names=args.parts, heal_floor=args.heal_floor,
        extra_candidates=extra or None, overlay=args.overlay,
    )
    if args.diagnose is not None:
        kwargs["diagnose_dir"] = args.diagnose
    result = args.adapter.upgrade_room(args.v1_glb, args.selection, args.raw_dir, args.output_glb, **kwargs)
    data = json.dumps(result, indent=2, allow_nan=False)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(data + "\n")
    print(data)
    return 0 if result["upgraded_parts"] else 1


def brief_part_cmd(args):
    result = args.adapter.brief_part(
        args.v1_glb, args.selection, args.raw_dir, args.output_dir, part_names=args.parts,
    )
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def check_room(args):
    from playlatch.checks.check_route_room import verify

    verify(args.frozen_dir, args.raw_dir, args.output_dir, args.godot, args.ffmpeg)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m playlatch", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    baseline = commands.add_parser("smoke", help="Run the test suite, including the Godot room package check")
    baseline.add_argument("--python", metavar="PATH", help="Override PYTHON for the test suite")
    baseline.add_argument("--godot", metavar="PATH", help="Override GODOT for the room package check")
    baseline.set_defaults(run=smoke)

    ingest = commands.add_parser("ingest-video", help="Calibrate a phone video or photo folder into an RGB-D capture")
    ingest.add_argument("input_path", type=Path)
    ingest.add_argument("output_dir", type=Path)
    ingest.add_argument("--max-frames", type=int, default=48)
    ingest.add_argument("--max-edge", type=int, default=960, help="Maximum extracted image edge in pixels")
    ingest.add_argument("--matcher", choices=("auto", "sequential", "exhaustive"), default="auto",
                        help="Sequences of up to 30 frames always use exhaustive matching")
    ingest.add_argument("--scale-meters", type=float, help="Metres per SfM unit, overriding the height estimate")
    ingest.add_argument("--room-height-m", type=float, default=2.6, help="Estimated vertical scene span in metres")
    ingest.add_argument("--depth-dir", type=Path, help="Aligned single-channel uint16 PNGs in millimetres")
    ingest.add_argument("--keep-sfm", action="store_true", help="Retain the COLMAP database, models and images")
    ingest.set_defaults(run=ingest_video_cmd)

    capture = commands.add_parser("freeze", help="Freeze a route and its predictions")
    capture.add_argument("raw_dir", type=Path)
    capture.add_argument("frozen_dir", type=Path)
    capture.add_argument("--complete-holes", action="store_true", help="Fill small gaps in the fused surface")
    capture.add_argument("--complete-planes", action="store_true",
                         help="Extend dominant planes across unobserved shadow voids (strictly preserving free space)")
    capture.add_argument("--smooth", type=int, default=0, metavar="INT", help="Taubin smoothing iterations (default 0)")
    capture.set_defaults(run=freeze)

    assess = commands.add_parser("score", help="Score frozen predictions against the capture")
    assess.add_argument("raw_dir", type=Path)
    assess.add_argument("frozen_dir", type=Path)
    assess.add_argument("--ffmpeg", metavar="PATH", help="Report the static preview in place of the retired style video")
    assess.set_defaults(run=score)

    picker = commands.add_parser("pick-room", help="Draw and preview fit-frame selections in a local browser")
    picker.add_argument("frozen_dir", type=Path)
    picker.add_argument("raw_dir", type=Path)
    picker.add_argument("output_selection", type=Path)
    picker.add_argument("--capture-id", help="Selection capture ID (default: raw directory name)")
    picker.add_argument("--host", default="127.0.0.1")
    picker.add_argument("--port", type=int, default=0, help="Listening port (default: auto-select)")
    picker.add_argument("--no-browser", action="store_true", help="Print the URL without opening the browser")
    picker.set_defaults(run=pick_room)

    room = commands.add_parser("export-room", help="Export a frozen room as a Godot project")
    room.add_argument("frozen_dir", type=Path)
    room.add_argument("raw_dir", type=Path)
    room.add_argument("project_dir", type=Path)
    room.add_argument("--repair", action="store_true", help="Include the selected planar patches")
    room.add_argument("--textured", action="store_true", help="Bake calibrated RGB views into an embedded texture")
    room.add_argument("--texture-size", type=int, default=2048, metavar="PIXELS", help="Square atlas size (default: 2048)")
    room.add_argument("--exposure-align", action="store_true",
                      help="Align per-view exposure gains and blend in linear light during texture baking")
    room.add_argument("--inpaint-unbaked", action="store_true",
                      help="Harmonically diffuse baked colors across unobserved texels inside valid UV charts")
    room.add_argument("--selection", type=Path, metavar="PATH", help="Use this selection file")
    room.add_argument("--overlay", type=Path, metavar="PATH",
                      help="Save a JPEG or PNG comparing each fit selection with the visible exported faces")
    room.set_defaults(run=export_room)

    launch = commands.add_parser("open-room", help="Import room assets, then open the Godot preview or editor")
    launch.add_argument("room_dir", type=Path, metavar="ROOM_DIR")
    launch.add_argument("--godot", metavar="PATH", help="Path to the Godot executable")
    launch.add_argument("--editor", action="store_true", help="Open the editor after import")
    launch.add_argument("--import-only", action="store_true", help="Exit after importing the room assets")
    launch.set_defaults(run=open_room)

    check = commands.add_parser("check-room", help="Verify a room through edit, reopen and re-export")
    check.add_argument("frozen_dir", type=Path)
    check.add_argument("raw_dir", type=Path)
    check.add_argument("output_dir", type=Path)
    check.add_argument("--godot", default="godot", metavar="PATH", help="Godot executable (default: godot)")
    check.add_argument("--ffmpeg", default="ffmpeg", metavar="PATH", help="FFmpeg executable (default: ffmpeg)")
    check.set_defaults(run=check_room)

    transfer = commands.add_parser("transfer-room", help="Match room edits against a revised GLB")
    add_transfer_arguments(transfer)
    transfer.set_defaults(run=transfer_room)

    revise = commands.add_parser("revise-room", help="Publish matched edits into an installed room")
    revise.add_argument("room_dir", type=Path)
    revise.add_argument("v2_glb", type=Path)
    revise.add_argument("selection", type=Path)
    revise.add_argument("raw_dir", type=Path)
    revise.add_argument("--edits", type=Path, help="JSON object keyed by source part name")
    revise.add_argument("--allow-blocked", action="store_true", help="Publish with blocked edits disabled")
    revise.set_defaults(run=revise_room)

    upgrade = commands.add_parser("upgrade-room", help="Upgrade rough scanned parts into verified clean low-poly v2 GLB")
    upgrade.add_argument("v1_glb", type=Path)
    upgrade.add_argument("selection", type=Path)
    upgrade.add_argument("raw_dir", type=Path)
    upgrade.add_argument("output_glb", type=Path)
    upgrade.add_argument("--parts", nargs="+", metavar="NAME", help="Only upgrade these selected parts")
    upgrade.add_argument("--candidate", action="append", metavar="PART=PATH",
                         help="External GLB candidate for a part (repeatable)")
    upgrade.add_argument("--heal-floor", action="store_true",
                         help="Add walkable floor patches beneath floor-standing upgraded parts")
    upgrade.add_argument("--overlay", type=Path, metavar="PATH",
                         help="Save a multi-view depth/free-space verification overlay PNG")
    upgrade.add_argument("--diagnose", type=Path, metavar="DIR",
                         help="Save per-candidate red/green diagnostic strips and 3D violation centroids (even when rejected)")
    upgrade.add_argument("--report", type=Path, metavar="PATH", help="Write candidate scores and verification JSON")
    upgrade.set_defaults(run=upgrade_room_cmd)

    brief = commands.add_parser("brief-part", help="Export 3D metric briefs and multi-view contact sheets for agentic modeling")
    brief.add_argument("v1_glb", type=Path)
    brief.add_argument("selection", type=Path)
    brief.add_argument("raw_dir", type=Path)
    brief.add_argument("output_dir", type=Path)
    brief.add_argument("--parts", nargs="+", metavar="NAME", help="Only brief these selected parts")
    brief.set_defaults(run=brief_part_cmd)

    for command in (capture, assess, picker, room, transfer, revise, upgrade, brief):
        command.add_argument("--format", choices=("auto", "arkit", "tum", "polycam"), default="auto",
                             help="Raw capture format (default: detect from input)")

    args = parser.parse_args(argv)
    if args.command == "export-room" and args.texture_size < 64:
        room.error("--texture-size must be at least 64")
    if args.command == "freeze" and args.smooth < 0:
        capture.error("--smooth must be nonnegative")
    if hasattr(args, "format"):
        try:
            args.adapter = get_adapter(args.format, args.raw_dir)
        except ValueError as exc:
            parser.error(str(exc))
    return args.run(args)

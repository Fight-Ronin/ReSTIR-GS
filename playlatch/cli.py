"""Freeze and score a capture route, export a room, or verify a Godot project."""
import argparse
from importlib import metadata, util
import json
import math
import os
from pathlib import Path
import shutil
import stat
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
    if getattr(args, "envelope_planes", False):
        extra = dict(complete_planes="envelope")
    elif args.complete_planes:
        extra = dict(complete_planes=True)
    else:
        extra = {}
    if getattr(args, "voxel", 0.04) != 0.04:
        extra["voxel"] = args.voxel
    if getattr(args, "target_faces", 24000) != 24000:
        extra["target_faces"] = args.target_faces
    args.adapter.freeze(args.raw_dir, args.frozen_dir, complete_holes=args.complete_holes,
                        smooth_iters=args.smooth, **extra)


def ingest_video_cmd(args):
    from playlatch.adapters.video_ingest import ingest_video

    extra = dict(level_from_depth=True) if args.level_from_depth else {}
    result = ingest_video(args.input_path, args.output_dir, max_frames=args.max_frames,
                          max_edge=args.max_edge, matcher=args.matcher, scale_meters=args.scale_meters,
                          room_height_m=args.room_height_m, depth_dir=args.depth_dir, keep_sfm=args.keep_sfm,
                          depth_backend=args.depth_backend, mono_model=args.mono_model, **extra)
    print(json.dumps(result, indent=2, allow_nan=False))


def score(args):
    args.adapter.score(args.raw_dir, args.frozen_dir, args.ffmpeg)


def export_room(args):
    texture_options = {}
    if args.textured or args.texture_size != 2048:
        texture_options.update(textured=args.textured, texture_size=args.texture_size)
    if args.pbr_maps:
        texture_options.update(pbr_maps=True, textured=True)
    if args.exposure_align:
        texture_options["exposure_align"] = True
    if args.inpaint_unbaked:
        texture_options["inpaint_unbaked"] = True
    if args.uv_packer != "ortho":
        texture_options["uv_packer"] = args.uv_packer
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


def _package_check(module, *distributions):
    present = util.find_spec(module) is not None
    if present:
        for name in distributions or (module,):
            try:
                return {"ok": True, "version": metadata.version(name)}
            except metadata.PackageNotFoundError:
                continue
    return {"ok": present, "version": None}


def _model_check():
    path = Path(os.environ.get("PLAYLATCH_MONO_MODEL") or
                Path.home() / ".cache/playlatch/depth_anything_v2_vits.onnx").expanduser()
    try:
        info = path.stat()
    except OSError:
        info = None
    exists = info is not None and stat.S_ISREG(info.st_mode)
    return {"ok": exists, "exists": exists, "path": str(path), "size_bytes": info.st_size if exists else 0}


def _tool_checks():
    try:
        godot = godot_executable(None)
    except ValueError:
        godot = None
    version = None
    if godot:
        try:
            result = subprocess.run([godot, "--version"], capture_output=True, text=True, timeout=5, check=True)
            version = result.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            pass
    blender = None
    for candidate in (os.getenv("BLENDER"), "/Applications/Blender.app/Contents/MacOS/Blender", "blender"):
        if candidate:
            blender = shutil.which(os.path.expanduser(candidate))
            if blender:
                break
    node = shutil.which("node")
    return {
        "godot": {"ok": bool(godot), "path": godot, "version": version},
        "blender": {"ok": bool(blender), "path": blender},
        "node": {"ok": bool(node), "path": node},
    }


def doctor(args):
    core = {
        "numpy": _package_check("numpy"),
        "cv2": _package_check("cv2", "opencv-python-headless", "opencv-python",
                              "opencv-contrib-python-headless", "opencv-contrib-python"),
        "PIL": _package_check("PIL", "Pillow"),
        "scipy": _package_check("scipy"),
        "trimesh": _package_check("trimesh"),
    }
    repair = {"skimage": _package_check("skimage", "scikit-image"),
              "fast_simplification": _package_check("fast_simplification", "fast-simplification")}
    video = {"pycolmap": _package_check("pycolmap"), "onnxruntime": _package_check("onnxruntime"),
             "mono_model": _model_check()}
    tools = _tool_checks()
    checks = {**core, **repair, **video, **tools}
    required = set(core)
    if args.strict:
        required.update(repair, video, ("godot", "blender"))
    ok = all(checks[name]["ok"] for name in required)
    python = {"executable": sys.executable, "version": sys.version.split()[0]}
    if args.json:
        print(json.dumps(dict(python=python, core=core, optional_repair=repair, optional_video=video,
                              tools=tools, ok=ok), indent=2))
    else:
        hints = {**dict.fromkeys(core, "pip install playlatch"),
                 **dict.fromkeys(repair, 'pip install "playlatch[repair]"'),
                 **dict.fromkeys(video, 'pip install "playlatch[video]"'),
                 "mono_model": "Set PLAYLATCH_MONO_MODEL to a Depth Anything V2 Small ONNX file.",
                 "godot": "Install Godot and set GODOT to its executable.",
                 "blender": "Install Blender and set BLENDER to its executable.",
                 "node": "Install Node.js to provide node on PATH."}
        print(f"{'[OK]':10} {'python':20} {python['version']} {sys.executable}")
        for name, check in checks.items():
            if check["ok"]:
                marker = "[OK]"
                detail = " ".join(filter(None, (check.get("version"), check.get("path"))))
                if "size_bytes" in check:
                    detail += f" ({check['size_bytes']} bytes)"
            else:
                marker = "[MISSING]" if name in required else "[OPTIONAL]"
                detail = hints[name]
            print(f"{marker:10} {name:20} {detail}".rstrip())
    return 0 if ok else 1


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


def _load_dotenv(path: Path | None = None):
    """Load local KEY=VALUE pairs from .env without overriding existing process environment variables."""
    env_path = Path(".env") if path is None else Path(path)
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key:
                os.environ.setdefault(key, val)
    except OSError:
        pass


def upgrade_room_cmd(args):
    extra = {}
    for spec in args.candidate or ():
        if "=" not in spec:
            raise SystemExit(f"upgrade-room: expected --candidate PART=PATH.glb, got {spec!r}")
        part_name, path_str = spec.split("=", 1)
        extra.setdefault(part_name, []).append(Path(path_str))
    if args.library_dir is not None:
        from playlatch.frontends.candidate_providers import LocalLibraryProvider

        library = LocalLibraryProvider(args.library_dir)
        selection = json.loads(args.selection.read_text())
        if hasattr(args.adapter, "normalize_legacy_selection"):
            selection = args.adapter.normalize_legacy_selection(selection)
        for part in selection.get("parts", []):
            name = part["name"]
            if part.get("visual_only") or (args.parts is not None and name not in args.parts):
                continue
            # Local discovery only uses the part name and library directory.
            found = library.generate(name, args.selection, output_dir=args.output_glb.parent)
            if found:
                extra[name] = list(dict.fromkeys([*extra.get(name, []), *found]))
    kwargs = dict(
        part_names=args.parts, heal_floor=args.heal_floor,
        extra_candidates=extra or None, overlay=args.overlay,
    )
    if args.heal_shadows:
        kwargs["heal_shadows"] = True
    if args.max_part_texture is not None:
        kwargs["max_part_texture"] = args.max_part_texture
    if args.match_scene_lighting:
        kwargs["match_scene_lighting"] = True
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


def _open_capture_source(adapter, raw_dir, *, filter_confidence=True):
    from contextlib import ExitStack

    stack = ExitStack()
    if hasattr(adapter, "PolycamSource"):
        source = stack.enter_context(adapter.PolycamSource(raw_dir, filter_confidence=filter_confidence))
    elif hasattr(adapter, "TUMSource"):
        source = stack.enter_context(adapter.TUMSource(raw_dir))
    elif hasattr(adapter, "CaptureReader") and hasattr(adapter, "ARKitScenesSource"):
        reader = stack.enter_context(adapter.CaptureReader(raw_dir))
        source = adapter.ARKitScenesSource(reader, filter_confidence=filter_confidence)
    else:
        stack.close()
        raise ValueError(f"Adapter {adapter.__name__} does not expose a supported CaptureSource")
    return stack, source


def assetize_room_cmd(args):
    from playlatch.frontends.assetize import assetize_room
    from playlatch.frontends.candidate_providers import (
        CommandCandidateProvider, HttpImageTo3DProvider, LocalLibraryProvider, build_cloud_provider,
    )

    providers = [LocalLibraryProvider(path) for path in args.library_dir]
    providers.extend(CommandCandidateProvider(cmd) for cmd in args.command_provider)
    if args.http_provider:
        key = os.environ.get(args.api_key_env) if args.api_key_env else None
        providers.append(HttpImageTo3DProvider(args.http_provider, api_key=key))
    if args.cloud_provider:
        providers.append(build_cloud_provider(
            args.cloud_provider, api_key_env=args.api_key_env, model=args.cloud_model,
            target_polycount=args.target_polycount,
        ))
    selection = json.loads(args.selection.read_text())
    if hasattr(args.adapter, "normalize_legacy_selection"):
        selection = args.adapter.normalize_legacy_selection(selection)
    stack, source = _open_capture_source(args.adapter, args.raw_dir, filter_confidence=False)
    extra_kwargs = {}
    if args.heal_shadows:
        extra_kwargs["heal_shadows"] = True
    if args.max_part_texture is not None:
        extra_kwargs["max_part_texture"] = args.max_part_texture
    if args.match_scene_lighting:
        extra_kwargs["match_scene_lighting"] = True
    with stack:
        result = assetize_room(
            args.room_dir, selection, source, v1_glb=args.v1_glb, output_glb=args.output_glb,
            part_names=args.parts, providers=providers, max_rounds=args.max_rounds,
            target_fs_max=args.target_fs_max, heal_floor=not args.no_heal_floor, rebake_uv=args.rebake_uv,
            rebake_size=args.rebake_size, rebake_ao=args.rebake_ao, cutout_dir=args.cutout_dir, work_dir=args.work_dir,
            publish=args.publish, allow_blocked=args.allow_blocked,
            template=args.adapter.TEMPLATE, room_prefix=args.adapter.ROOM_PREFIX, **extra_kwargs,
        )
    data = json.dumps(result, indent=2, allow_nan=False)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(data + "\n")
    print(data)
    return 0 if result["upgraded_parts"] and (not args.publish or result["published"]) else 1


def auto_select_cmd(args):
    from playlatch.frontends.segment import auto_select_part

    existing = None
    if args.append and args.output_selection.is_file():
        existing = json.loads(args.output_selection.read_text())
        if hasattr(args.adapter, "normalize_legacy_selection"):
            existing = args.adapter.normalize_legacy_selection(existing)
    neg_pts = [tuple(pair) for pair in (args.neg_point or ())]
    stack, source = _open_capture_source(args.adapter, args.raw_dir)
    with stack:
        res = auto_select_part(
            args.frozen_dir, source, args.name, args.stamp,
            point_xy=tuple(args.point) if args.point else None,
            neg_points_xy=neg_pts,
            box_xyxy=tuple(args.box) if args.box else None,
            backend=args.backend,
            model_id=args.model_id,
            max_views=args.max_views,
            output_dir=args.output_dir,
            capture_id=args.capture_id,
            existing_selection=existing,
        )
    args.output_selection.parent.mkdir(parents=True, exist_ok=True)
    args.output_selection.write_text(json.dumps(res.selection, indent=2) + "\n")
    out = dict(
        selection=str(args.output_selection),
        cutout_path=str(res.cutout_path) if res.cutout_path else None,
        preview_path=str(res.preview_path) if res.preview_path else None,
        stats=res.stats,
    )
    print(json.dumps(out, indent=2, allow_nan=False))
    return 0


def rebake_ao_cmd(args):
    from playlatch.core.texture_bake import rebake_glb_contact_ao

    result = rebake_glb_contact_ao(args.input_glb, args.output_glb, target_parts=None if args.all_parts else args.parts,
                                   voxel_m=args.voxel_m, ao_strength=args.strength, max_ao_size=args.max_size)
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def rebake_parts_cmd(args):
    from playlatch.core.texture_bake import rebake_glb_parts

    stack, source = _open_capture_source(args.adapter, args.raw_dir)
    with stack:
        stamps = list(source.registered_stamps())
        result = rebake_glb_parts(
            args.input_glb, args.output_glb, source, args.parts,
            fit_stamps=stamps, texture_size=args.texture_size, max_views=args.max_views,
            exposure_align=not args.no_exposure_align,
            inpaint_unbaked=not args.no_inpaint,
        )
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def audit_room_cmd(args):
    from playlatch.frontends.scene_audit import audit_scene

    stack, source = _open_capture_source(args.adapter, args.raw_dir)
    with stack:
        res = audit_scene(
            args.frozen_dir, source, output_dir=args.output_dir,
            max_proposals=args.max_proposals, sample_views=args.sample_views,
            capture_id=args.capture_id,
        )
    print(json.dumps(res.report, indent=2, allow_nan=False))
    return 0


def plan_room_cmd(args):
    from playlatch.frontends.scene_plan import plan_scene

    key = os.environ.get(args.api_key_env) if args.api_key_env else None
    plan = plan_scene(
        args.audit_json,
        planner=args.planner,
        budget_cloud_calls=args.budget_cloud_calls,
        overview_png=args.overview_png,
        output_path=args.output_plan,
        api_key=key,
        vlm_model=args.vlm_model,
        api_base=args.api_base,
    )
    print(json.dumps(plan, indent=2, allow_nan=False))
    return 0


def render_qa_cmd(args):
    from playlatch.frontends.render_qa import render_qa

    stack, source = _open_capture_source(args.adapter, args.raw_dir)
    with stack:
        res = render_qa(
            args.v1_glb, args.v2_glb, source, args.output_png,
            selection=args.selection, room_tscn=args.room_tscn,
            max_views=args.max_views, part_names=args.parts,
        )
    print(json.dumps(res, indent=2, allow_nan=False))
    return 0


def build_room_cmd(args):
    from playlatch.frontends.build_scene import VIDEO_EXTS, build_scene

    if args.input_path.is_file() and args.input_path.suffix.lower() in VIDEO_EXTS:
        adapter = get_adapter("polycam", args.input_path)
    else:
        adapter = get_adapter(args.format, args.input_path)
    res = build_scene(
        args.input_path, args.output_dir,
        adapter=adapter,
        open_source_fn=_open_capture_source,
        planner=args.planner,
        budget_cloud_calls=args.budget_cloud_calls,
        max_parts=args.max_parts,
        cloud_provider=args.cloud_provider,
        cloud_model=args.cloud_model,
        target_polycount=args.target_polycount,
        max_part_texture=args.max_part_texture,
        match_scene_lighting=not args.no_match_scene_lighting,
        uv_packer=args.uv_packer,
        texture_size=args.texture_size,
        seg_backend=args.seg_backend,
        vlm_model=args.vlm_model,
        vlm_api_base=args.vlm_api_base,
        skip_assetize=args.skip_assetize,
        level_from_depth=not args.no_level_from_depth,
    )
    print(json.dumps(res, indent=2, allow_nan=False))
    return 0


def check_room(args):
    from playlatch.checks.check_route_room import verify

    verify(args.frozen_dir, args.raw_dir, args.output_dir, args.godot, args.ffmpeg)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m playlatch", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    diagnostics = commands.add_parser("doctor", help="Check Python dependencies, the cached depth model and tools")
    diagnostics.add_argument("--json", action="store_true", help="Print machine-readable diagnostics")
    diagnostics.add_argument("--strict", action="store_true", help="Also require repair, video, Godot and Blender")
    diagnostics.set_defaults(run=doctor)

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
    ingest.add_argument("--scene-height-m", "--room-height-m", dest="room_height_m", type=float, default=2.6,
                        help="Estimated vertical scene span in metres")
    ingest.add_argument("--depth-dir", type=Path, help="Aligned single-channel uint16 PNGs in millimetres")
    ingest.add_argument("--depth-backend", choices=("auto", "mono-sfm", "stereo"), default="auto",
                        help="Use local monocular depth when available, or select a backend explicitly")
    ingest.add_argument("--mono-model", type=Path, help="Path to a Depth Anything V2 Small ONNX model")
    ingest.add_argument("--level-from-depth", action="store_true",
                        help="Refine world vertical (+Z) from dense depth surface normals to remove downward handheld camera pitch")
    ingest.add_argument("--keep-sfm", action="store_true", help="Retain the COLMAP database, models and images")
    ingest.set_defaults(run=ingest_video_cmd)

    capture = commands.add_parser("freeze", help="Freeze a route and its predictions")
    capture.add_argument("raw_dir", type=Path)
    capture.add_argument("frozen_dir", type=Path)
    capture.add_argument("--complete-holes", action="store_true", help="Fill small gaps in the fused surface")
    capture.add_argument("--complete-planes", action="store_true",
                         help="Extend dominant planes across unobserved shadow voids (strictly preserving free space)")
    capture.add_argument("--envelope-planes", action="store_true",
                         help="Complete unobserved voids on outer room envelope planes (floor/ceiling/walls) only, preserving dense furniture")
    capture.add_argument("--smooth", type=int, default=0, metavar="INT", help="Taubin smoothing iterations (default 0)")
    capture.add_argument("--voxel", type=float, default=0.04, metavar="METERS",
                         help="TSDF voxel size in metres (default 0.04; use 0.025 for HD detail)")
    capture.add_argument("--target-faces", type=int, default=24000, metavar="INT",
                         help="Simplified triangle budget for measured geometry (default 24000; use 60000 for HD)")
    capture.set_defaults(run=freeze)

    assess = commands.add_parser("score", help="Score frozen predictions against the capture")
    assess.add_argument("raw_dir", type=Path)
    assess.add_argument("frozen_dir", type=Path)
    assess.add_argument("--ffmpeg", metavar="PATH", help="Report the static preview in place of the retired style video")
    assess.set_defaults(run=score)

    picker = commands.add_parser("pick", aliases=("pick-room",),
                                 help="Draw and preview fit-frame selections in a local browser")
    picker.add_argument("frozen_dir", type=Path)
    picker.add_argument("raw_dir", type=Path)
    picker.add_argument("output_selection", type=Path)
    picker.add_argument("--capture-id", help="Selection capture ID (default: raw directory name)")
    picker.add_argument("--host", default="127.0.0.1")
    picker.add_argument("--port", type=int, default=0, help="Listening port (default: auto-select)")
    picker.add_argument("--no-browser", action="store_true", help="Print the URL without opening the browser")
    picker.set_defaults(run=pick_room)

    room = commands.add_parser("export", aliases=("export-room",),
                               help="Export a frozen scene as a Godot project")
    room.add_argument("frozen_dir", type=Path)
    room.add_argument("raw_dir", type=Path)
    room.add_argument("project_dir", type=Path)
    room.add_argument("--repair", action="store_true", help="Include the selected planar patches")
    room.add_argument("--textured", action="store_true", help="Bake calibrated RGB views into an embedded texture")
    room.add_argument("--pbr-maps", action="store_true",
                      help="Bake geometric AO, micro-detail roughness, and tangent-space normal maps (enables --textured)")
    room.add_argument("--texture-size", type=int, default=2048, metavar="PIXELS", help="Square atlas size (default: 2048)")
    room.add_argument("--exposure-align", action="store_true",
                      help="Align per-view exposure gains and blend in linear light during texture baking")
    room.add_argument("--inpaint-unbaked", action="store_true",
                      help="Harmonically diffuse baked colors across unobserved texels inside valid UV charts")
    room.add_argument("--uv-packer", choices=("ortho", "xatlas", "auto"), default="ortho",
                      help="UV atlas packer: ortho (default), xatlas (high fill efficiency), or auto")
    room.add_argument("--selection", type=Path, metavar="PATH", help="Use this selection file")
    room.add_argument("--overlay", type=Path, metavar="PATH",
                      help="Save a JPEG or PNG comparing each fit selection with the visible exported faces")
    room.set_defaults(run=export_room)

    launch = commands.add_parser("open", aliases=("open-room",),
                                 help="Import scene assets, then open the Godot preview or editor")
    launch.add_argument("room_dir", type=Path, metavar="SCENE_DIR")
    launch.add_argument("--godot", metavar="PATH", help="Path to the Godot executable")
    launch.add_argument("--editor", action="store_true", help="Open the editor after import")
    launch.add_argument("--import-only", action="store_true", help="Exit after importing the room assets")
    launch.set_defaults(run=open_room)

    check = commands.add_parser("check", aliases=("check-room",),
                                help="Verify a scene through edit, reopen and re-export")
    check.add_argument("frozen_dir", type=Path)
    check.add_argument("raw_dir", type=Path)
    check.add_argument("output_dir", type=Path)
    check.add_argument("--godot", default="godot", metavar="PATH", help="Godot executable (default: godot)")
    check.add_argument("--ffmpeg", default="ffmpeg", metavar="PATH", help="FFmpeg executable (default: ffmpeg)")
    check.set_defaults(run=check_room)

    transfer = commands.add_parser("transfer", aliases=("transfer-room",),
                                   help="Match scene edits against a revised GLB")
    add_transfer_arguments(transfer)
    transfer.set_defaults(run=transfer_room)

    revise = commands.add_parser("revise", aliases=("revise-room",),
                                 help="Publish matched edits into an installed scene")
    revise.add_argument("room_dir", type=Path)
    revise.add_argument("v2_glb", type=Path)
    revise.add_argument("selection", type=Path)
    revise.add_argument("raw_dir", type=Path)
    revise.add_argument("--edits", type=Path, help="JSON object keyed by source part name")
    revise.add_argument("--allow-blocked", action="store_true", help="Publish with blocked edits disabled")
    revise.set_defaults(run=revise_room)

    upgrade = commands.add_parser("upgrade", aliases=("upgrade-room",),
                                  help="Upgrade rough scanned parts into verified clean low-poly v2 GLB")
    upgrade.add_argument("v1_glb", type=Path)
    upgrade.add_argument("selection", type=Path)
    upgrade.add_argument("raw_dir", type=Path)
    upgrade.add_argument("output_glb", type=Path)
    upgrade.add_argument("--parts", nargs="+", metavar="NAME", help="Only upgrade these selected parts")
    upgrade.add_argument("--library-dir", type=Path, metavar="DIR",
                         help="Discover per-part .glb candidates from a local asset library directory")
    upgrade.add_argument("--candidate", action="append", metavar="PART=PATH",
                         help="External GLB candidate for a part (repeatable)")
    upgrade.add_argument("--heal-floor", action="store_true",
                         help="Add walkable floor patches beneath floor-standing upgraded parts")
    upgrade.add_argument("--heal-shadows", action="store_true",
                         help="Lift baked dark contact shadows under upgraded floor-standing footprints in RoomShell's atlas")
    upgrade.add_argument("--max-part-texture", type=int, metavar="PIXELS",
                         help="Downscale oversized external PBR part textures to at most this square dimension (e.g. 1024)")
    upgrade.add_argument("--match-scene-lighting", action="store_true",
                         help="Harmonize external PBR baseColor exposure/white-balance to match calibrated room captures")
    upgrade.add_argument("--overlay", type=Path, metavar="PATH",
                         help="Save a multi-view depth/free-space verification overlay PNG")
    upgrade.add_argument("--diagnose", type=Path, metavar="DIR",
                         help="Save per-candidate red/green diagnostic strips and 3D violation centroids (even when rejected)")
    upgrade.add_argument("--report", type=Path, metavar="PATH", help="Write candidate scores and verification JSON")
    upgrade.set_defaults(run=upgrade_room_cmd)

    assetize = commands.add_parser("assetize", aliases=("assetize-room",),
                                   help="Generate, verify and repair scene assets, then optionally publish")
    assetize.add_argument("room_dir", type=Path)
    assetize.add_argument("selection", type=Path)
    assetize.add_argument("raw_dir", type=Path)
    assetize.add_argument("--v1-glb", type=Path, help="Override the installed reference GLB")
    assetize.add_argument("--output-glb", type=Path, help="Final GLB (default: v2.glb in the work directory)")
    assetize.add_argument("--parts", nargs="+", metavar="NAME")
    assetize.add_argument("--library-dir", action="append", type=Path, default=[], metavar="DIR")
    assetize.add_argument("--command-provider", action="append", default=[], metavar="CMD")
    assetize.add_argument("--http-provider", metavar="URL")
    assetize.add_argument("--cloud-provider", choices=("fal", "tripo", "meshy"),
                          help="Native async cloud Image-to-3D backend (reads FAL_KEY / TRIPO_API_KEY / MESHY_API_KEY)")
    assetize.add_argument("--cloud-model", metavar="MODEL",
                          help="Optional model override for --cloud-provider (e.g. fal-ai/hunyuan3d/v2, v3.1-20260211, meshy-6-lite)")
    assetize.add_argument("--target-polycount", type=int, metavar="FACES",
                          help="Target polygon count for cloud Image-to-3D remeshing (default: 6000 for Meshy)")
    assetize.add_argument("--api-key-env", metavar="VAR", help="Override environment variable holding the API key")
    assetize.add_argument("--cutout-dir", type=Path)
    assetize.add_argument("--work-dir", type=Path, help="Directory for metric briefs, round GLBs and diagnostics")
    assetize.add_argument("--max-rounds", type=int, default=3)
    assetize.add_argument("--target-fs-max", type=float, default=0.10)
    assetize.add_argument("--no-heal-floor", action="store_true")
    assetize.add_argument("--heal-shadows", action="store_true",
                          help="Lift baked dark contact shadows under upgraded floor-standing footprints in RoomShell's atlas")
    assetize.add_argument("--max-part-texture", type=int, default=None, metavar="PIXELS",
                          help="Downscale oversized external PBR part textures to at most this dimension (e.g. 1024)")
    assetize.add_argument("--match-scene-lighting", action="store_true",
                          help="Harmonize external PBR baseColor exposure/white-balance to match calibrated room captures")
    assetize.add_argument("--rebake-uv", choices=("auto", "always", "never"), default="auto")
    assetize.add_argument("--rebake-size", type=int, default=1024)
    assetize.add_argument("--rebake-ao", action="store_true", help="Re-bake RoomShell contact shadows after upgrades")
    assetize.add_argument("--publish", action="store_true", help="Publish through the installed room's revision gate")
    assetize.add_argument("--allow-blocked", action="store_true", help="Publish with blocked edits disabled")
    assetize.add_argument("--report", type=Path)
    assetize.set_defaults(run=assetize_room_cmd)

    brief = commands.add_parser("brief-part", help="Export 3D metric briefs and multi-view contact sheets for agentic modeling")
    brief.add_argument("v1_glb", type=Path)
    brief.add_argument("selection", type=Path)
    brief.add_argument("raw_dir", type=Path)
    brief.add_argument("output_dir", type=Path)
    brief.add_argument("--parts", nargs="+", metavar="NAME", help="Only brief these selected parts")
    brief.set_defaults(run=brief_part_cmd)

    auto_sel = commands.add_parser("auto-select", help="Auto-segment a part from 1 click or box with multi-view 3D voting")
    auto_sel.add_argument("frozen_dir", type=Path)
    auto_sel.add_argument("raw_dir", type=Path)
    auto_sel.add_argument("output_selection", type=Path)
    auto_sel.add_argument("--name", required=True, help="Part name in selection.json")
    auto_sel.add_argument("--stamp", type=float, required=True, help="Seed frame timestamp (snapped to nearest fit_stamp)")
    auto_sel.add_argument("--point", nargs=2, type=float, metavar=("X", "Y"), help="Positive 2D click pixel on seed frame")
    auto_sel.add_argument("--neg-point", nargs=2, type=float, action="append", metavar=("X", "Y"),
                          help="Optional negative 2D click pixel (repeatable)")
    auto_sel.add_argument("--box", nargs=4, type=float, metavar=("X0", "Y0", "X1", "Y1"),
                          help="Optional 2D bounding box prompt")
    auto_sel.add_argument("--backend", choices=("auto", "sam2", "depth_region"), default="auto")
    auto_sel.add_argument("--model-id", default="facebook/sam2.1-hiera-small", help="SAM2 model ID when using SAM2 backend")
    auto_sel.add_argument("--max-views", type=int, default=8, help="Max observing views for 3D triangle voting")
    auto_sel.add_argument("--output-dir", type=Path, help="Save RGBA Image-to-3D cutout and 3-panel preview PNG here")
    auto_sel.add_argument("--capture-id", help="Override capture ID in selection.json")
    auto_sel.add_argument("--append", action="store_true", help="Merge into existing output_selection if present")
    auto_sel.set_defaults(run=auto_select_cmd)

    rebake = commands.add_parser("rebake-parts", help="Project calibrated HD capture photos onto upgraded low-poly parts in a GLB")
    rebake.add_argument("input_glb", type=Path)
    rebake.add_argument("raw_dir", type=Path)
    rebake.add_argument("output_glb", type=Path)
    rebake.add_argument("--parts", nargs="+", required=True, metavar="NAME", help="Part node names to HD re-bake")
    rebake.add_argument("--texture-size", type=int, default=1024, metavar="PIXELS")
    rebake.add_argument("--max-views", type=int, default=64)
    rebake.add_argument("--no-exposure-align", action="store_true", help="Disable per-view exposure alignment")
    rebake.add_argument("--no-inpaint", action="store_true", help="Disable harmonic inpainting of unobserved backfaces")
    rebake.set_defaults(run=rebake_parts_cmd)

    ao = commands.add_parser("rebake-ao", help="Re-bake contact occlusion from the current GLB geometry")
    ao.add_argument("input_glb", type=Path)
    ao.add_argument("output_glb", type=Path)
    ao.add_argument("--parts", nargs="+", default=["RoomShell"], metavar="NAME")
    ao.add_argument("--all-parts", action="store_true", help="Bake every physical mesh with texture coordinates")
    ao.add_argument("--voxel-m", type=float, default=0.04)
    ao.add_argument("--strength", type=float, default=0.85, help="Material strength for newly added occlusion maps")
    ao.add_argument("--max-size", type=int, default=1024, help="Maximum edge length for newly added occlusion maps")
    ao.set_defaults(run=rebake_ao_cmd)

    audit = commands.add_parser("audit", aliases=("audit-room",),
                                help="Discover 3D object proposals, defect metrics, and numbered overview")
    audit.add_argument("frozen_dir", type=Path)
    audit.add_argument("raw_dir", type=Path)
    audit.add_argument("output_dir", type=Path)
    audit.add_argument("--max-proposals", type=int, default=12)
    audit.add_argument("--sample-views", type=int, default=16)
    audit.add_argument("--capture-id")
    audit.set_defaults(run=audit_room_cmd)

    plan = commands.add_parser("plan", aliases=("plan-room",),
                               help="Rank audit proposals by worth and route into detailization tiers")
    plan.add_argument("audit_json", type=Path)
    plan.add_argument("output_plan", type=Path)
    plan.add_argument("--planner", choices=("heuristic", "vlm"), default="heuristic")
    plan.add_argument("--budget-cloud-calls", type=int, default=3)
    plan.add_argument("--overview-png", type=Path)
    plan.add_argument("--vlm-model", default="gpt-4o-mini")
    plan.add_argument("--api-base", help="Optional OpenAI-compatible API base URL (or set OPENAI_BASE_URL)")
    plan.add_argument("--api-key-env", help="Override environment variable holding the OpenAI API key")
    plan.set_defaults(run=plan_room_cmd)

    rqa = commands.add_parser("render-qa", help="Render pixel-aligned 3-column Real | v1 Scan | v2 Upgraded QA contact sheet")
    rqa.add_argument("v1_glb", type=Path)
    rqa.add_argument("v2_glb", type=Path)
    rqa.add_argument("raw_dir", type=Path)
    rqa.add_argument("output_png", type=Path)
    rqa.add_argument("--selection", type=Path)
    rqa.add_argument("--scene-tscn", "--room-tscn", dest="room_tscn", type=Path)
    rqa.add_argument("--max-views", type=int, default=3)
    rqa.add_argument("--parts", nargs="+", metavar="NAME")
    rqa.set_defaults(run=render_qa_cmd)

    build = commands.add_parser("build", aliases=("build-room",),
                                help="One-command resumable capture/video -> editable upgraded Godot scene")
    build.add_argument("input_path", type=Path, help="Raw RGB-D capture directory or handheld video (.mov/.mp4)")
    build.add_argument("output_dir", type=Path)
    build.add_argument("--planner", choices=("heuristic", "vlm"), default="heuristic")
    build.add_argument("--budget-cloud-calls", type=int, default=3)
    build.add_argument("--max-parts", type=int, default=3)
    build.add_argument("--cloud-provider", choices=("fal", "tripo", "meshy"))
    build.add_argument("--cloud-model", metavar="MODEL")
    build.add_argument("--target-polycount", type=int, default=6000)
    build.add_argument("--max-part-texture", type=int, default=1024)
    build.add_argument("--no-match-scene-lighting", action="store_true")
    build.add_argument("--uv-packer", choices=("auto", "ortho", "xatlas"), default="xatlas")
    build.add_argument("--texture-size", type=int, default=2048)
    build.add_argument("--seg-backend", choices=("auto", "sam2", "depth_region"), default="auto")
    build.add_argument("--vlm-model", default="gpt-4o-mini")
    build.add_argument("--vlm-api-base", help="Optional OpenAI-compatible API base URL")
    build.add_argument("--skip-assetize", action="store_true")
    build.add_argument("--no-level-from-depth", action="store_true")
    build.add_argument("--format", choices=("auto", "arkit", "tum", "polycam"), default="auto")
    build.set_defaults(run=build_room_cmd)

    for command in (capture, assess, picker, room, transfer, revise, upgrade, assetize, brief, auto_sel, rebake, audit, rqa):
        command.add_argument("--format", choices=("auto", "arkit", "tum", "polycam"), default="auto",
                             help="Raw capture format (default: detect from input)")

    args = parser.parse_args(argv)
    _load_dotenv()
    if args.command in ("export", "export-room") and args.texture_size < 64:
        room.error("--texture-size must be at least 64")
    if args.command in ("assetize", "assetize-room"):
        if args.max_rounds < 1:
            assetize.error("--max-rounds must be at least 1")
        if args.rebake_size < 64:
            assetize.error("--rebake-size must be at least 64")
        if not 0 <= args.target_fs_max <= 1:
            assetize.error("--target-fs-max must be between 0 and 1")
    if args.command == "rebake-parts":
        if args.texture_size < 64:
            rebake.error("--texture-size must be at least 64")
        if args.max_views < 1:
            rebake.error("--max-views must be at least 1")
    if args.command == "rebake-ao":
        if not math.isfinite(args.voxel_m) or args.voxel_m <= 0:
            ao.error("--voxel-m must be positive and finite")
        if not 0 <= args.strength <= 1:
            ao.error("--strength must be between 0 and 1")
        if args.max_size < 64:
            ao.error("--max-size must be at least 64")
    if args.command == "freeze" and args.smooth < 0:
        capture.error("--smooth must be nonnegative")
    if hasattr(args, "format") and hasattr(args, "raw_dir"):
        try:
            args.adapter = get_adapter(args.format, args.raw_dir)
        except ValueError as exc:
            parser.error(str(exc))
    return args.run(args)

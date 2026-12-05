"""Measure the cross-modal PlayLatch benchmark from local captures in fresh projects."""
import argparse
from datetime import datetime, timezone
from hashlib import file_digest
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import shlex
from statistics import median
import subprocess
import sys
from tempfile import mkdtemp
from time import perf_counter

from playlatch import cli
from playlatch.adapters import get_adapter
from playlatch.checks import check_room_transfer as replay

ROOT = Path(__file__).resolve().parents[2]
MODALITIES = ("arkit", "tum", "replica", "video_stereo", "video_mono")
LABELS = dict(arkit_baseline="ARKit · baseline", arkit="ARKit · full", tum="TUM RGB-D",
              replica="Replica RGB-D", video_stereo="RGB video · stereo", video_mono="RGB video · mono-SfM")
MARKS = ROOT / "playlatch/reference/arkit_41069021_selection.json"
ARKIT_FILES = ("lowres_wide.traj", "lowres_wide.zip", "lowres_wide_intrinsics.zip", "lowres_depth.zip", "confidence.zip")
ROUND_METRICS = ("status", "score", "depth_agree_ratio", "silhouette_iou", "tot_fs_violation_ratio",
                 "ext_fs_violation_ratio")


class MissingInput(Exception):
    """A required local benchmark input is absent."""


def require(*paths):
    for path in paths:
        if not path.exists():
            raise MissingInput(f"Missing local input: {path}")


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def timed(func, *args, **kwargs):
    start = perf_counter()
    result = func(*args, **kwargs)
    return result, perf_counter() - start


def measure(label, func, *args):
    print(f"Running {label}", flush=True)
    row = {}
    start = perf_counter()
    try:
        func(row, *args)
        row["status"] = "ok"
    except MissingInput as error:
        row.update(status="skipped", reason=str(error))
    except Exception as error:
        row.update(status="failed", reason=f"{type(error).__name__}: {error}")
    row["wall_s"] = perf_counter() - start
    print(f"{label}: {row['status']} ({row['wall_s']:.2f}s) {row.get('reason', '')}", flush=True)
    return row


def command(args, *, env=None, log=None, check=True):
    run = subprocess.run(args, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, timeout=600)
    if log:
        log.write_text(run.stdout)
    if check and run.returncode:
        raise RuntimeError(f"{shlex.join(map(str, args))} exited {run.returncode}\n{run.stdout[-2000:]}")
    return run


def environment():
    doctor = json.loads(command([sys.executable, "-m", "playlatch", "doctor", "--json"], check=False).stdout)
    blender = doctor["tools"]["blender"]
    if blender["ok"]:
        lines = command([blender["path"], "--version"], check=False).stdout.splitlines()
        blender["version"] = next((s.strip() for s in lines if s.strip().startswith("Blender ")), None)
    hardware = platform.machine()
    if sys.platform == "darwin":
        brand = command(["sysctl", "-n", "machdep.cpu.brand_string"], check=False)
        if brand.returncode == 0:
            hardware = brand.stdout.strip() or hardware
    revision = None
    if (ROOT / ".git").exists():
        revision = command(["git", "rev-parse", "HEAD"]).stdout.strip()
    return dict(doctor=doctor, os=platform.platform(), hardware=hardware, logical_cpus=os.cpu_count(),
                git_head=revision)


def engine_env(home):
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), XDG_DATA_HOME=str(home / "data"),
               XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"))
    if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
        editor = home / "Library/Application Support/Godot"
        editor.mkdir(parents=True, exist_ok=True)
        (editor / "editor_settings-4.7.tres").write_text(
            '[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
            'network/tls/editor_tls_certificates = "/etc/ssl/cert.pem"\n')
    return env


def configure_engine_project(room):
    if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
        (room / "override.cfg").write_text('[network]\ntls/certificate_bundle_override="/etc/ssl/cert.pem"\n')


def cold_import(row, room, work, doctor):
    if (room / ".godot").exists():
        raise RuntimeError(f"Expected a cold project at {room}")
    env = engine_env(work / "home")
    configure_engine_project(room)
    godot = doctor["tools"]["godot"]
    run, row["godot_import_s"] = timed(command, [sys.executable, "-m", "playlatch", "open-room", room,
                                                 "--import-only"], env=env, log=work / "import.log", check=False)
    row["godot_import_errors"] = [s.strip() for s in run.stdout.splitlines() if "ERROR:" in s]
    row["godot_import_ok"] = (run.returncode == 0 and not row["godot_import_errors"]
                              and any((room / ".godot/imported").glob("*.scn")))
    if not row["godot_import_ok"]:
        raise RuntimeError(f"Cold import failed: {run.stdout[-1200:]}")
    if not (godot["version"] or "").startswith("4.7.2."):
        raise RuntimeError(f"Expected Godot 4.7.2, found {godot['version']}")
    return env


def encode_video(row, images, clip):
    require(images)
    import cv2
    frames = sorted(p for p in images.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})[:32]
    if len(frames) < 32:
        raise MissingInput(f"Need 32 RGB frames in {images}, found {len(frames)}")
    writer = None
    try:
        for path in frames:
            image = cv2.imread(str(path))
            if image is None:
                raise ValueError(f"Cannot decode {path}")
            size = image.shape[1::-1]
            if writer is None:
                row["source_resolution"] = list(size)
                writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"mp4v"), 10., size)
                if not writer.isOpened():
                    raise RuntimeError("Cannot open MPEG-4 video writer")
            if list(size) != row["source_resolution"]:
                raise ValueError(f"RGB dimensions changed at {path}")
            writer.write(image)
    finally:
        if writer is not None:
            writer.release()
    decoded = cv2.VideoCapture(str(clip))
    try:
        count = 0
        while decoded.grab():
            count += 1
    finally:
        decoded.release()
    if count != len(frames):
        raise RuntimeError(f"Encoded MP4 decodes to {count} of {len(frames)} frames")
    with clip.open("rb") as stream:
        row.update(path=str(clip), sha256=file_digest(stream, "sha256").hexdigest(),
                   frames=[p.name for p in frames], fps=10, decoded_frames=count)


def profile_depth(adapter, raw, frozen):
    import numpy as np

    stack, source = cli._open_capture_source(adapter, raw)
    with stack, np.load(frozen / "prediction.npz") as prediction:
        stamps = source.registered_stamps()
        coverages = []
        for stamp in prediction["fit_stamps"]:
            view = source.observation(stamp)
            coverages.append(float(np.mean(view.depth_m > 0)))
        native = source.frames[stamps[0]].size if hasattr(adapter, "PolycamSource") else view.size
        return dict(frames_registered=len(stamps), source_resolution=list(map(int, native)),
                    median_depth_coverage=median(coverages), sparse_dense_median_error_m=None)


def capture(row, name, data, work, texture_size, clip_info, doctor):
    raw = data / "route-trial/41069021/raw"
    is_video = name.startswith("video_")
    is_arkit = name.startswith("arkit")
    options = {}
    work.mkdir()
    if is_arkit:
        require(*(raw / f for f in ARKIT_FILES), MARKS)
        adapter = get_adapter("arkit")
    elif name == "tum":
        raw = data / "freiburg1-room/source/room.tgz"
        require(raw)
        adapter = get_adapter("tum")
        options["max_seconds"] = 3.0
    else:
        if is_video:
            if clip_info["status"] == "skipped":
                raise MissingInput(clip_info["reason"])
            if clip_info["status"] != "ok":
                raise RuntimeError(clip_info["reason"])
            from playlatch.adapters.video_ingest import ingest_video

            raw = work / "ingested"
            backend = "stereo" if name == "video_stereo" else "mono-sfm"
            model = doctor["optional_video"]["mono_model"]["path"] if backend == "mono-sfm" else None
            ingest, row["ingest_s"] = timed(ingest_video, Path(clip_info["path"]), raw, depth_backend=backend,
                                             max_frames=24, max_edge=640, room_height_m=2.75, mono_model=model)
            row.update(ingest=ingest, source_resolution=clip_info["source_resolution"])
            row.update({k: ingest[k] for k in ("frames_registered", "median_depth_coverage",
                                               "sparse_dense_median_error_m")})
            if ingest["depth_backend"] != backend:
                raise RuntimeError(f"Unexpected ingest backend {ingest['depth_backend']}")
        else:
            raw = data / "replica-room0"
            require(raw / "transforms.json", raw / "images", raw / "depth")
            for frame in read(raw / "transforms.json")["frames"]:
                require(raw / frame["file_path"], raw / frame["depth_file_path"])
        adapter = get_adapter("polycam")
    frozen, room = work / "frozen", work / "room"
    textured = name != "arkit_baseline"
    if textured:
        options.update(complete_holes=True, complete_planes=True, smooth_iters=4)
    lock, row["freeze_s"] = timed(adapter.freeze, raw, frozen, **options)
    row.update(fit_frames=lock["fit_frames"], faces=lock["faces"], freeze_options=options,
               raw_hashes=lock["raw"])
    if not is_video:
        profile, row["ingest_s"] = timed(profile_depth, adapter, raw, frozen)
        row.update(profile)
    flags = dict(repair=name == "arkit", textured=textured)
    if is_arkit:
        flags["selection"] = MARKS
    if textured:
        flags.update(texture_size=texture_size, exposure_align=not is_video, inpaint_unbaked=not is_video)
    export, row["export_s"] = timed(adapter.export, frozen, raw, room, **flags)
    model = room / "generated" / export["glb"]
    row.update(glb=str(model), glb_bytes=model.stat().st_size, exported_faces=sum(export["faces"].values()),
               export_options={k: str(v) if isinstance(v, Path) else v for k, v in flags.items()})
    bake = export.get("texture_bake") or {}
    row.update({k: bake.get(k) for k in ("bake_s", "valid_texels", "baked_texels")})
    row["photo_coverage_pct"] = 100 * bake["baked_texels"] / bake["valid_texels"] if textured else None
    cold_import(row, room, work, doctor)


def atlas_sheet(path, rows, size):
    textured = [(name, row) for name, row in rows.items() if row.get("valid_texels")]
    if not textured:
        return None

    from PIL import Image, ImageDraw
    from playlatch.core.glb import load_glb

    tiles = []
    for name, row in textured:
        doc, binary = load_glb(Path(row["glb"]))
        material = next(m for m in doc["materials"] if "baseColorTexture" in m.get("pbrMetallicRoughness", {}))
        texture = doc["textures"][material["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
        view = doc["bufferViews"][doc["images"][texture["source"]]["bufferView"]]
        start = view.get("byteOffset", 0)
        with Image.open(BytesIO(binary[start:start + view["byteLength"]])) as image:
            if image.size != (size, size):
                raise ValueError(f"{name}: expected {size}px atlas, found {image.size}")
            tiles.append((LABELS[name], image.convert("RGB").resize((256, 256), Image.Resampling.LANCZOS)))
    sheet = Image.new("RGB", (len(tiles) * 272, 298), "#f5f5f2")
    draw = ImageDraw.Draw(sheet)
    for i, (label, image) in enumerate(tiles):
        x = i * 272 + 8
        draw.text((x, 10), label, fill="#171816")
        sheet.paste(image, (x, 33))
    sheet.save(path)
    return str(path)


def replay_pass(case, observed, truth, decision, pending):
    # A face count alone could credit the wrong mesh. Check every observed node against Blender.
    if case == "M":
        return decision["blocked"] and all(v["painted"] == 0 and not v["moved"] for v in observed.values())
    for node, measured in observed.items():
        target = truth[node]["target"]
        if measured["painted"] != target or measured["moved"] != (target > 0):
            return False
    if case == "D":
        return bool(pending and decision.get("translation_requires_confirmation")
                    and all(v["painted"] == truth[node]["target"] and not v["moved"] for node, v in pending.items()))
    return True


def transfer(row, data, work, doctor):
    inputs = []
    for capture_id, asset, names in replay.ROOMS:
        route = data / "route-trial" / capture_id
        raw = route / "raw"
        if not (raw / "lowres_wide.traj").exists():
            raw = data / f"arkitscenes-{capture_id}"
        source = route / "room/generated" / asset
        selection = ROOT / f"playlatch/reference/arkit_{capture_id}_selection.json"
        require(source, selection, *(raw / f for f in ARKIT_FILES))
        inputs.append((capture_id, source, names, selection, raw))
    work.mkdir()
    from playlatch.adapters.arkitscenes import match_room_glb

    env = engine_env(work / "home")
    blender, godot = (doctor["tools"][key]["path"] for key in ("blender", "godot"))
    if not blender or not godot:
        raise RuntimeError("Transfer replay requires Blender and Godot")
    script = Path(replay.__file__)
    records = row["cases"] = []
    methods = ("baseline_exact_id", "source_backed")
    for capture_id, source, names, selection, raw in inputs:
        for name in names:
            out = work / name
            out.mkdir()
            replay.inherited_project(out, source, name)
            configure_engine_project(out)
            command([blender, "--background", "--factory-startup", "--offline-mode", "--python-exit-code", "1",
                     "--python", script, "--", source, name, out], env=env, log=out / "blender.log")
            edits = {name: dict(translation_world_m=[.5, 0, 0], material_rgba=[0, 1, 1, 1])}
            for case in replay.CASES:
                start = perf_counter()
                model, manifest = out / f"{case}.glb", out / f"{case}.manifest.json"
                result = match_room_glb(model, selection, raw, edits, v1_glb=source)
                write(manifest, result)
                truth = read(out / f"{case}.truth.json")
                args = [godot, "--headless", "--log-file", out / "godot.log", "--path", out,
                        "--script", script.with_name("apply_room_transfer.gd"), "--", model, manifest,
                        "res://generated/" + source.name]
                if case == "D":
                    args.append("--confirm-split")
                log_path = out / f"{case}.log"
                log = command(args, env=env, log=log_path).stdout
                if "ERROR:" in log:
                    raise RuntimeError(f"Godot replay error in {log_path}")
                observed, = [json.loads(s[7:]) for s in log.splitlines() if s.startswith("RESULT ")]
                elapsed = perf_counter() - start
                stats = {method: replay.score(nodes, truth) for method, nodes in observed.items()}
                part, = result["parts"]
                decision = part["source_backed"]
                target = sum(t["target"] for t in truth.values())
                passes = {m: replay_pass(case, observed[m], truth, part[m],
                                         observed.get("source_pending_confirmation") if m == "source_backed" else None)
                          for m in methods}
                expected_status = {"M": "rejected_overscope", "D": "matched_split"}.get(case, "matched_unique")
                passes["source_backed"] &= (decision["status"] == expected_status and decision["blocked"] == (case == "M")
                                            and decision["translation_requires_confirmation"] == (case == "D"))
                records.append(dict(room=capture_id, target=name, case=case, target_faces=target, replay_s=elapsed,
                                    exact_matches=len(part["baseline_exact_id"]["matches"]), decision=decision["status"],
                                    confirmation_required=decision["translation_requires_confirmation"],
                                    passed=passes, stats=stats))
    row["median_replay_s"] = median(r["replay_s"] for r in records)
    row["pass_counts"] = {c: {m: sum(r["passed"][m] for r in records if r["case"] == c) for m in methods}
                          for c in replay.CASES}
    if not all(r["passed"]["source_backed"] for r in records):
        raise RuntimeError("Source-backed replay failed one or more perturbations")


def assetize(row, data, work, baseline, doctor):
    raw = data / "route-trial/41069021/raw"
    require(*(raw / f for f in ARKIT_FILES), MARKS)
    from PIL import Image
    from playlatch.tests.test_assetize_loop import GODOT_PROBE, command as provider_command

    work.mkdir()
    adapter = get_adapter("arkit")
    if not (baseline / "freeze.json").exists():
        baseline = work / "frozen"
        adapter.freeze(raw, baseline)
    room = work / "room"
    export = adapter.export(baseline, raw, room, selection=MARKS, textured=True, texture_size=512)
    model = room / "generated" / export["glb"]
    target, = [p["name"] for p in read(MARKS)["parts"] if p.get("editable_material")]
    # Seed an authored, enabled trigger before the revision gate rewrites the geometry.
    scene = room / "room.tscn"
    authored = scene.read_text().replace('[node name="Room"', '[sub_resource type="SphereShape3D" id="sphere"]\n\n'
                                         '[node name="Room"', 1)
    scene.write_text(authored + f'\n[node name="Trigger" type="Area3D" parent="RoomGeometry/{target}"]\n'
                     f'\n[node name="Shape" type="CollisionShape3D" parent="RoomGeometry/{target}/Trigger"]\n'
                     'shape = SubResource("sphere")\n')
    report = work / "assetize.json"
    command([sys.executable, "-m", "playlatch", "assetize-room", room, MARKS, raw, "--format", "arkit",
             "--parts", target, "--max-rounds", "2", "--command-provider", shlex.join(provider_command(model)),
             "--work-dir", work / "loop", "--rebake-uv", "auto", "--rebake-size", "1024",
             "--publish", "--report", report], log=work / "assetize.log")
    result = read(report)
    row.update({k: result[k] for k in ("rounds_run", "rebaked_parts", "healed_floor_faces", "published", "elapsed_s")})
    row.update(rounds=[], report=str(report), godot_cold_reopen_ok=False)
    for step in result["rounds"]:
        part, = step["parts"]
        external = [c for c in part["candidates"] if c["recipe"].startswith("external:")]
        best = max(external, key=lambda c: c["score"])
        row["rounds"].append(dict(round=step["round"], **{k: best[k] for k in ROUND_METRICS},
                                  accepted=best["accepted"], diagnostics=best["diagnostics"],
                                  healed_floor_faces=step["healed_floor_faces"]))
    first, second = row["rounds"]
    feedback = read(Path(result["rounds"][0]["feedback"][target]))
    diag = feedback["diagnostics"]
    with Image.open(diag["overlay_path"]) as strip:
        strip.load()
        row["diagnostic_strip_px"] = list(strip.size)
    if (first["accepted"] or feedback["accepted"] or len(diag["fs_violation_centroid_local"]) != 3
            or not second["accepted"] or result["converged_parts"] != [target]
            or result["healed_floor_faces"] <= 0
            or not result["published"] or result["rebaked_parts"] != [target]
            or not result["final_parts"][0]["selected_recipe"].startswith("external:")):
        raise RuntimeError("Diagnostic repair, external selection, rebake or publication gate failed")
    env = cold_import(row, room, work, doctor)
    probe = work / "verify.gd"
    probe.write_text(GODOT_PROBE)
    log = command([doctor["tools"]["godot"]["path"], "--headless", "--path", room, "--log-file", work / "engine.log",
                   "--script", probe, "--quit-after", "240"], env=env, log=work / "reopen.log").stdout
    row["reopen_errors"] = [line.strip() for line in log.splitlines() if "ERROR:" in line]
    row["probe"] = next((line for line in log.splitlines() if line.startswith("ASSETIZE_OK ")), None)
    row["godot_cold_reopen_ok"] = bool(row["probe"]) and not row["reopen_errors"]
    if not row["godot_cold_reopen_ok"]:
        raise RuntimeError(f"Published room runtime verification failed: {log[-1200:]}")


def run_benchmark(output_dir, report_md=None, texture_size=1024, skip_transfer=False,
                  modalities=MODALITIES, data_root=ROOT / "outputs/playlatch"):
    output = Path(output_dir).resolve()
    report = Path(report_md).resolve() if report_md else output / "benchmark.md"
    if texture_size < 64 or not modalities or set(modalities) - set(MODALITIES):
        raise ValueError("Expected known modalities and an atlas size of at least 64 px")
    start = perf_counter()
    output.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(dir=output, prefix="run-"))
    data = Path(data_root).resolve()
    argv = [sys.executable, "-m", "playlatch.checks.benchmark_suite", "--output-dir", str(output),
            "--report-md", str(report), "--texture-size", str(texture_size), "--modalities", *modalities]
    if skip_transfer:
        argv.append("--skip-transfer")
    if data != ROOT / "outputs/playlatch":
        argv.extend(["--data-root", str(data)])
    env_keys = ("PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "PYTHONPATH", "GODOT", "BLENDER", "PLAYLATCH_MONO_MODEL")
    argv = ["env", *(f"{k}={os.environ[k]}" for k in env_keys if k in os.environ), *argv]
    results = dict(schema_version=1, started_utc=datetime.now(timezone.utc).isoformat(),
                   environment=environment(), command=shlex.join(argv), texture_size=texture_size,
                   data_root=str(data), work_dir=str(work), captures={})
    doctor = results["environment"]["doctor"]
    clip = {}
    if any(n.startswith("video_") for n in modalities):
        clip = results["video_input"] = measure("encode RGB video", encode_video, data / "replica-room0/images",
                                               work / "rgb.mp4")
    for name in dict.fromkeys(modalities):
        for variant in (("arkit_baseline", "arkit") if name == "arkit" else (name,)):
            results["captures"][variant] = measure(LABELS[variant], capture, variant, data, work / variant,
                                                   texture_size, clip, doctor)
    sheet = atlas_sheet(work / "atlases_summary.png", results["captures"], texture_size)
    sheet_path = output / "atlases_summary.png"
    if sheet:
        Path(sheet).replace(sheet_path)
    else:
        sheet_path.unlink(missing_ok=True)
    results["atlas_sheet"] = str(sheet_path) if sheet else None
    results["transfer"] = (dict(status="skipped", reason="--skip-transfer requested") if skip_transfer else
                           measure("edit transfer", transfer, data, work / "transfer", doctor))
    results["assetize"] = measure("assetization", assetize, data, work / "assetize", work / "arkit_baseline/frozen",
                                  doctor)
    results["wall_s"] = perf_counter() - start
    write(output / "benchmark.json", results)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(render_markdown(results))
    return results


def cell(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4f}"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).replace("|", r"\|").replace("\n", " ")


def table(headers, rows):
    return "\n".join("| " + " | ".join(map(cell, row)) + " |"
                     for row in (headers, ["---"] * len(headers), *rows))


def render_markdown(results):
    env = results["environment"]
    doctor = env["doctor"]
    captures = results["captures"]
    asset = results["assetize"]
    transfer_row = results["transfer"]
    sections = ["# PlayLatch cross-modal benchmark",
                f"Started {results['started_utc']}. Total wall time {results['wall_s']:.2f} s.",
                "## Capture, reconstruction and baking",
                table(["Capture", "Status", "Source px", "Registered", "Fit", "Ingest s", "Depth coverage",
                       "Sparse/dense error m", "Freeze s", "Frozen faces"],
                      [(LABELS[n], r["status"], " × ".join(map(str, r["source_resolution"]))
                        if r.get("source_resolution") else None, *(r.get(k) for k in
                        ("frames_registered", "fit_frames", "ingest_s", "median_depth_coverage",
                         "sparse_dense_median_error_m", "freeze_s", "faces"))) for n, r in captures.items()]),
                table(["Capture", "Export s", "Bake s", "Valid texels", "Photo texels", "Photo %", "GLB bytes",
                       "Cold import", "Engine errors"],
                      [(LABELS[n], *(r.get(k) for k in ("export_s", "bake_s", "valid_texels", "baked_texels",
                        "photo_coverage_pct", "glb_bytes", "godot_import_ok")),
                        len(r["godot_import_errors"]) if "godot_import_errors" in r else None)
                       for n, r in captures.items()])]
    for n, r in captures.items():
        if "reason" in r:
            sections.append(f"**{LABELS[n]} ({r['status']})** {cell(r['reason'])}")
    sections += [
        "ARKitScenes 41069021 runs twice. The baseline uses the default freeze and vertex colors. "
        "The full run enables hole and plane completion, four smoothing iterations, planar repair, "
        "exposure alignment and atlas inpainting. TUM freiburg1-room uses a three-second trajectory window. "
        "TUM and Replica room0 use the same completion and baking settings with planar repair disabled.",
        "Both video backends receive the same 10 fps MPEG-4 clip encoded from the first 32 filename-sorted "
        "Replica RGB images. Only RGB enters SfM. Each ingest selects up to 24 frames at a 640 px maximum edge "
        "and estimates scale from a 2.75 m room height. Both use completion and four smoothing iterations. "
        "Their bakes use the default exposure and fallback policies.",
        f"Textured exports use a {results['texture_size']} px square atlas. Photo coverage divides baked texels "
        "by valid UV texels and excludes fallback and inpainted color. Bake time is part of export time. "
        "Frozen faces are counted before export-time planar repair.",
        "For registered RGB-D inputs, ingest time measures a separate adapter pass that opens the source, "
        "enumerates registered frames and decodes the fit views. Freeze and export each open the source again. "
        "Depth coverage is the median positive-depth fraction on those fit views. For video, ingest time "
        "covers SfM and depth generation, and coverage uses every registered depth map. Sparse/dense error "
        "measures agreement with SfM tracks in the estimated metric scale. The videos share Replica imagery "
        "and do not measure performance on an independent handheld recording. Dashes denote unavailable or "
        "inapplicable measurements.",
        "## Cross-topology edit transfer"]
    if transfer_row["status"] == "ok":
        cases = transfer_row["cases"]
        sections += [table(["Perturbation", "Exact-ID passes", "Source-backed passes"],
                           [(label, *(f"{transfer_row['pass_counts'][c][m]}/{sum(r['case'] == c for r in cases)}"
                                      for m in ("baseline_exact_id", "source_backed")))
                            for c, label in zip(replay.CASES, ("S · same mesh", "L · decimation", "R · rename",
                                                               "D · split", "M · shell merge"), strict=True)]),
                     f"Median replay took {transfer_row['median_replay_s']:.4f} s per perturbation, including "
                     "matching, manifest I/O and the Godot process for both methods. Blender export is excluded.",
                     table(["Target", "Split target faces", "Exact-ID split painted", "Source decision",
                            "Painted / moved before confirmation", "Moved after confirmation",
                            "Merged shell painted, exact ID / source"],
                           [(f"{r['room']} · {r['target']}", r["target_faces"], r["stats"]["baseline_exact_id"]["painted"],
                             r["decision"], f"{r['stats']['source_pending_confirmation']['painted']} / "
                             f"{r['stats']['source_pending_confirmation']['moved_faces']}",
                             r["stats"]["source_backed"]["moved_faces"],
                             f"{m['stats']['baseline_exact_id']['shell_painted']} / {m['stats']['source_backed']['shell_painted']}")
                            for r, m in zip((v for v in cases if v["case"] == "D"),
                                            (v for v in cases if v["case"] == "M"), strict=True)]),
                     "A pass requires complete target edits with zero shell spill. Split movement requires explicit "
                     "confirmation, and a merge requires blocking the edit. Counts compare Godot material and "
                     "transform observations against Blender face membership."]
    else:
        sections.append(f"**{transfer_row['status']}** {cell(transfer_row['reason'])}")
    sections.append("## Closed-loop assetization")
    if asset.get("rounds"):
        sections.append(table(["Round", "Verifier", "Score", "Depth agreement", "Silhouette IoU", "Total FS",
                               "Extension FS", "Floor faces healed"],
                              [(r["round"], *(r[k] for k in ROUND_METRICS), r["healed_floor_faces"])
                               for r in asset["rounds"]]))
    if asset["status"] == "ok":
        diag = asset["rounds"][0]["diagnostics"]
        sections.extend([f"The command provider read round 1 feedback and checked its {asset['diagnostic_strip_px'][0]} × "
                         f"{asset['diagnostic_strip_px'][1]} px red/green diagnostic strip before "
                         f"removing the obstructing overhang. The local free-space violation centroid was "
                         f"{[round(x, 4) for x in diag['fs_violation_centroid_local']]} m. The provider fits "
                         "the observed tabletop footprint and supplies a narrow support. Rebaking, publication and "
                         "the cold reopen happen after the final round.",
                         table(["Final healed floor faces", "Auto-rebaked parts", "Published", "Cold reopen", "Errors"],
                               [(asset["healed_floor_faces"], ", ".join(asset["rebaked_parts"]), asset["published"],
                                 asset["godot_cold_reopen_ok"], len(asset["reopen_errors"]))]),
                         f"Separate live Godot process observation: `{asset['probe']}`."])
    else:
        sections.append(f"**{asset['status']}** {cell(asset['reason'])}")
    sections.extend(["## Environment and reproduction",
                     table(["Component", "Measured value"],
                           [("Git HEAD", env.get("git_head")), ("OS", env["os"]), ("Hardware", f"{env['hardware']} · {env['logical_cpus']} logical CPUs"),
                            ("Python", doctor["python"]["version"]),
                            *((k, doctor["tools"][k].get("version")) for k in ("godot", "blender")),
                            *((k, doctor["optional_video"][k].get("version")) for k in ("pycolmap", "onnxruntime"))]),
                     "Run from the checkout root using the measured interpreter and its dependencies.",
                     "```sh\n" + results["command"] + "\n```",
                     "The output directory contains `benchmark.json` and the per-run frozen captures, GLBs, "
                     "transfer truth, verifier feedback and engine logs. Successful textured exports also produce "
                     "`atlases_summary.png` from the embedded base-color images. Times are single-run wall "
                     "measurements with fresh projects and the host's existing OS file cache."])
    return "\n\n".join(sections) + "\n"


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir", type=Path, required=True)
    p.add_argument("--report-md", type=Path)
    p.add_argument("--texture-size", type=int, default=1024)
    p.add_argument("--skip-transfer", action="store_true")
    p.add_argument("--modalities", nargs="+", choices=MODALITIES, default=MODALITIES)
    p.add_argument("--data-root", type=Path, default=ROOT / "outputs/playlatch")
    return p


def main(argv=None):
    results = run_benchmark(**vars(parser().parse_args(argv)))
    stages = [*results["captures"].values(), results["transfer"], results["assetize"]]
    return int(any(row["status"] == "failed" for row in stages))


if __name__ == "__main__":
    sys.exit(main())

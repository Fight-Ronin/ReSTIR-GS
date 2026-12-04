"""Reopen an authored finish after re-export and compare the measured screen revision on the frozen route."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PIL import Image, ImageDraw

from playlatch.adapters.arkitscenes import ARKIT_TO_GLTF, TEMPLATE, CaptureReader, digest, export, observation
from playlatch.core.glb import array, load_glb
from playlatch.core.reconstruct import write_json
from playlatch.core.visibility import depth_buffer


def godot_run(binary, project, work, mode):
    args = [binary, "--path", str(project), "--audio-driver", "Dummy", "--log-file", str(work / f"{mode}.log")]
    if mode == "import":
        args += ["--headless", "--import"]
    else:
        args += ["--script", str(Path(__file__).with_name("capture_route_room.gd").resolve()),
                 "--", mode, str(work / mode)]
    started = perf_counter()
    run = subprocess.run(args, capture_output=True, text=True, timeout=180)
    log = run.stdout + run.stderr
    if run.returncode or "ERROR:" in log or "it has vanished" in log:
        raise RuntimeError(log)
    if mode == "import":
        return
    result = next(json.loads(s.removeprefix("ROUTE_ROOM ")) for s in log.splitlines() if s.startswith("ROUTE_ROOM "))
    result["process_s"] = round(perf_counter()-started, 3)
    print(result, flush=True)
    return result


def room_triangles(path):
    doc, binary = load_glb(path)
    result = {}
    for node in doc["nodes"]:
        if "mesh" not in node:
            continue
        prim, = doc["meshes"][node["mesh"]]["primitives"]
        attrs = {name: array(doc, binary, index).reshape(-1, 3, 3) for name, index in prim["attributes"].items()}
        result[node["name"]] = attrs
    return result


def row(images, labels, width=320):
    tiles = [im.convert("RGB").resize((width, width*3//4), Image.Resampling.LANCZOS) for im in images]
    panel = Image.new("RGB", (width*len(tiles), tiles[0].height+26), "#1b2026")
    draw = ImageDraw.Draw(panel)
    for i, (im, label) in enumerate(zip(tiles, labels, strict=True)):
        panel.paste(im, (width*i, 26))
        draw.text((width*i+8, 6), label, fill="white")
    return panel


def stack_image(rows, path):
    board = Image.new("RGB", (rows[0].width, sum(r.height for r in rows)))
    y = 0
    for r in rows:
        board.paste(r, (0, y))
        y += r.height
    board.save(path, quality=94)


def pixel_check(work):
    frames = {mode: np.asarray(Image.open(work / mode / "tabletop.png").convert("RGB"))
              for mode in ("baseline", "save", "reopen", "revised", "candidate")}
    changed = np.any(frames["baseline"] != frames["save"], axis=2)
    if not changed.any() or changed.all():
        raise ValueError("The material edit did not create a local visible change")
    if not np.array_equal(frames["save"], frames["reopen"]):
        raise ValueError("Saved finish changed after a cold reopen")
    if not np.array_equal(frames["save"], frames["revised"]) or not np.array_equal(frames["baseline"], frames["candidate"]):
        raise ValueError("The fit tabletop view changed after publishing the screen patch")
    return dict(changed_pixels=int(changed.sum()), viewport_pixels=changed.size,
                saved_reopened_identical=True, saved_reexported_identical=True)


def assess(frozen, raw_dir, work, output, new_faces, ffmpeg):
    with np.load(frozen / "prediction.npz") as data:
        route = dict(data)
    with np.load(frozen / "mesh.npz") as data:
        near = max(np.linalg.norm(np.ptp(data["vertices"], axis=0))*1e-4, 1e-7)
    pos = new_faces["POSITION"].reshape(-1, 3) @ ARKIT_TO_GLTF[:3, :3]
    faces = np.arange(len(pos)).reshape(-1, 3)
    rows, board = [], []
    marks = json.loads((TEMPLATE / "selection.json").read_text())
    with CaptureReader(raw_dir) as raw:
        table = marks["tabletop"]
        fit = Image.fromarray(observation(raw, table["fit_stamp"])[0])
        sketch = fit.copy()
        draw = ImageDraw.Draw(sketch)
        for key in ("outline", "exclude"):
            loop = list(map(tuple, table[key]))
            draw.line(loop + [loop[0]], fill="#16a876", width=2)
        stack_image([row([sketch, Image.open(work/"baseline/tabletop.png"), Image.open(work/"revised/tabletop.png")],
                         ["Marked fit photo", "Original finish in Godot", "Saved finish after geometry re-export"])],
                    output/"tabletop-edit.jpg")
        compare_images = work/"movie"
        compare_images.mkdir()
        for i, (time, stamp, pose, k, size) in enumerate(zip(route["time"], route["stamp"], route["world_to_cam"],
                                                               route["k"], route["size"], strict=True)):
            rgb, depth = observation(raw, stamp)
            z = depth[::4, ::4] * 0.001
            valid = z > 0
            rot = pose[:3, :3]
            patch, _ = depth_buffer(pos, faces, rot, -rot.T @ pose[:3, 3], k, tuple(size), near)
            old = route["z_m"][i]
            new = np.minimum(old, patch[::4, ::4])
            a, b = abs(old-z) <= 0.1, abs(new-z) <= 0.1
            rows.append(dict(second=int(route["bins"][i]), valid=int(valid.sum()),
                             old_correct=int((a & valid).sum()), revised_correct=int((b & valid).sum()),
                             recovered=int((~a & b & valid).sum()), regressed=int((a & ~b & valid).sum()),
                             changed_depth=int(((new < old) & valid).sum())))
            with Image.open(work/"baseline"/f"frame-{i:03}.png") as base, Image.open(work/"candidate"/f"frame-{i:03}.png") as rev:
                panel = row([Image.fromarray(rgb), base, rev], [f"Source  {time:.2f} s", "Frozen 24k / Godot", "Observed screen patch / Godot"])
            panel.save(compare_images/f"frame-{i:03}.png")
            if i in (0, 16, 80):
                board.append(panel)
    board.append(row([Image.open(work/"baseline"/f"{name}.png") for name in ("left", "frame-008", "right")],
                     ["35 cm left / frozen room", "Recorded pose / frozen room", "35 cm right / frozen room"]))
    stack_image(board, output/"walkthrough.jpg")
    # Encode the original timestamps with a millisecond time base. Repeat the last image for its hold.
    dt = np.diff(route["time"])
    lines = ["ffconcat version 1.0"]
    for i, seconds in enumerate(np.r_[dt, np.median(dt)]):
        lines += [f"file 'frame-{i:03}.png'", "option framerate 1000", f"duration {seconds:.6f}"]
    lines += [f"file 'frame-{len(rows)-1:03}.png'", "option framerate 1000"]
    (compare_images/"frames.txt").write_text("\n".join(lines)+"\n")
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(compare_images/"frames.txt"),
                    "-fps_mode", "vfr", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-movflags", "+faststart",
                    str(output/"route.mp4")], check=True)
    def totals(frames):
        counts = {k: sum(f[k] for f in frames) for k in rows[0] if k != "second"}
        return dict(**counts, baseline_bad_fraction=1-counts["old_correct"]/counts["valid"],
                    revised_bad_fraction=1-counts["revised_correct"]/counts["valid"])
    segments = {int(s): totals([f for f in rows if f["second"] == s]) for s in np.unique(route["bins"])}
    return dict(start_s=route["time"][0], end_s=route["time"][-1], grid_stride_px=4, tolerance_m=0.1,
                all_frames=totals(rows), seconds=segments)


def verify(frozen, raw, output, godot, ffmpeg):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="playlatch-route-room-") as tmp:
        work = Path(tmp)
        project = work/"room"
        baseline = export(frozen, raw, project)
        godot_run(godot, project, work, "import")
        checks = [godot_run(godot, project, work, "baseline")]
        finish_path = project/"tabletop.tres"
        original_finish = finish_path.read_bytes()
        for mode in ("save", "reopen"):
            checks.append(godot_run(godot, project, work, mode))
        authored = {p: digest(project/p) for p in ("tabletop.tres", "room.tscn", "review.gd", "review.tscn", "project.godot")}
        revised = export(frozen, raw, project, repair=True)
        if any(digest(project/p) != saved for p, saved in authored.items()):
            raise ValueError("Re-export changed an authored resource")
        base, rev = [room_triangles(project/"generated"/x["glb"]) for x in (baseline, revised)]
        for name, attrs in base.items():
            if any(not np.array_equal(array_, rev[name][k]) for k, array_ in attrs.items()):
                raise ValueError(f"Re-export changed the frozen attributes in {name}")
        with np.load(frozen/"mesh.npz") as mesh:
            # Compare a multiset of oriented triangles independently of material assignment/order.
            expected = (mesh["vertices"][mesh["faces"]] @ ARKIT_TO_GLTF[:3, :3].T).astype("<f4")
            actual = np.concatenate([group["POSITION"] for group in base.values()])
            if sorted(t.tobytes() for t in actual) != sorted(t.tobytes() for t in expected):
                raise ValueError("GLB geometry differs from the frozen reconstruction")
        godot_run(godot, project, work, "import")
        checks.append(godot_run(godot, project, work, "revised"))
        # Compare geometry with the original finish in both renders, after testing the authored edit.
        finish_path.write_bytes(original_finish)
        checks.append(godot_run(godot, project, work, "candidate"))
        edited = pixel_check(work)
        score = assess(frozen, raw, work, output, rev["ObservedScreen"], ffmpeg)
        report = dict(baseline=baseline, candidate=revised, material=edited, engine=checks,
                      fit_selection="One tabletop outline and one exclusion in a fit photo; five clipped TV boxes.",
                      human_cleanup_s=None, depth=score)
        write_json(output/"checks.json", report)
        print(json.dumps(dict(material=edited, route=score["all_frames"]), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "raw", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--godot", default="godot")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    verify(args.frozen, args.raw, args.output, args.godot, args.ffmpeg)

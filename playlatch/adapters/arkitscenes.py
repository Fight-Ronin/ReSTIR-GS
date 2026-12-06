"""Read ARKitScenes captures and connect their room templates to the metric core."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import sys
from zipfile import ZipFile

import cv2
import numpy as np

from playlatch.core import scene_export, scene_transfer, scene_upgrade
from playlatch.core.capture import ViewObservation


ARKIT_TO_GLTF = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
ROOM_PREFIX = "arkit"
ROOM_LABEL = "ARKitScenes room"
MATERIAL_NOTE = "Edit the tabletop albedo colour or roughness in `tabletop.tres`."
TEMPLATE = Path(__file__).resolve().parents[2] / "examples/arkit_room"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def nearest(times, value):
    i = times.searchsorted(value)
    return min((max(0, i-1), min(i, len(times)-1)), key=lambda j: abs(times[j]-value))


class CaptureReader:
    def __init__(self, folder):
        sensors = ("lowres_wide", "lowres_wide_intrinsics", "lowres_depth", "confidence")
        with ExitStack() as archives:
            self.files = {s: archives.enter_context(ZipFile(folder / f"{s}.zip")) for s in sensors}
            self.entries = {
                s: {float(Path(n).stem.rsplit("_", 1)[1]): n for n in z.namelist() if not n.endswith("/")}
                for s, z in self.files.items()
            }
            self.clock = np.array(sorted(self.entries["lowres_wide"]))
            self.registered = np.array(sorted(set.intersection(*(set(x) for x in self.entries.values()))))
            self.trajectory = np.loadtxt(folder/"lowres_wide.traj")
            self._archives = archives.pop_all()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._archives.close()

    def data(self, sensor, t):
        return self.files[sensor].read(self.entries[sensor][t])

    def image(self, sensor, t):
        return cv2.imdecode(np.frombuffer(self.data(sensor, t), np.uint8), cv2.IMREAD_UNCHANGED)

    def calibration(self, stamp, rotation_translation):
        w, h, fx, fy, cx, cy = map(float, self.data("lowres_wide_intrinsics", stamp).split())
        k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1.]])
        pose = np.eye(4)
        pose[:3, :3] = cv2.Rodrigues(np.asarray(rotation_translation[:3]))[0]
        pose[:3, 3] = rotation_translation[3:]
        return k, pose, (int(w), int(h))


def observation(raw, stamp):
    z = raw.image("lowres_depth", stamp)
    confidence = raw.image("confidence", stamp)
    z[(z < 200) | (z > 5000) | (confidence != 2)] = 0
    rgb = cv2.cvtColor(raw.image("lowres_wide", stamp), cv2.COLOR_BGR2RGB)
    return rgb, z


class ARKitScenesSource:
    capture_to_gltf = ARKIT_TO_GLTF

    def __init__(self, reader: CaptureReader, *, filter_confidence=True):
        self.reader = reader
        self.filter_confidence = filter_confidence
        self._posed_stamps = None

    def registered_stamps(self):
        if self._posed_stamps is None:
            traj = self.reader.trajectory[:, 0]
            reg = self.reader.registered
            idx = np.searchsorted(traj, reg)
            left = np.clip(idx - 1, 0, len(traj) - 1)
            right = np.clip(idx, 0, len(traj) - 1)
            err = np.minimum(np.abs(traj[left] - reg), np.abs(traj[right] - reg))
            self._posed_stamps = reg[err <= 0.002]
        return self._posed_stamps

    def observation(self, stamp):
        raw = self.reader
        row = raw.trajectory[nearest(raw.trajectory[:, 0], stamp)]
        if abs(row[0] - stamp) > 0.002:
            raise ValueError(f"No registered camera at {stamp}")
        k, pose, size = raw.calibration(stamp, row[1:])
        if self.filter_confidence:
            rgb, depth = observation(raw, stamp)
        else:
            # Reimport evidence historically includes every measured sensor return.
            rgb = cv2.cvtColor(raw.image("lowres_wide", stamp), cv2.COLOR_BGR2RGB)
            depth = raw.image("lowres_depth", stamp)
        origin = raw.clock[0] if hasattr(raw, "clock") else raw.trajectory[0, 0]
        return ViewObservation(stamp, size, k, pose, rgb, depth * 0.001, float(stamp - origin))


def verify_lock(frozen, raw_dir):
    lock = json.loads((frozen / "freeze.json").read_text())
    for root, entries in ((frozen, lock["artifacts"]), (raw_dir, lock["raw"])):
        for name, expected in entries.items():
            if digest(root / name) != expected:
                raise ValueError(f"Frozen input changed: {name}")
    return lock


def normalize_legacy_selection(config):
    """Translate the original example's named marks before generic validation."""
    if not isinstance(config, dict) or not ("tabletop" in config or "screen" in config):
        return config
    if "parts" in config or "patches" in config:
        raise ValueError("Cannot mix legacy and declarative selections")
    result = dict(config)
    if "tabletop" in result:
        result["parts"] = [dict(result.pop("tabletop"), name="DiningTabletop",
                                normal_filter=dict(axis=[0, 0, 1], min_abs_dot=0.8))]
    if "screen" in result:
        result["patches"] = [dict(result.pop("screen"), name="ObservedScreen", max_rgb=55)]
    return result


def sample_trajectory(raw):
    """Partition calibrated poses without decoding any held-out pixels."""
    origin = raw.clock[0]
    first, last = raw.trajectory[[0, -1], 0]-origin
    start, end = first+(last-first)*np.array([0.35, 0.50])
    fit, route = [], []
    for t, *rt in raw.trajectory:
        stamp = raw.registered[nearest(raw.registered, t)]
        seconds = stamp-origin
        if abs(stamp-t) > 0.002:
            continue
        if start <= seconds < end:
            rows, spacing = route, 0.18
        elif start-1 <= seconds < end+1:
            continue
        else:
            rows, spacing = fit, 0.38
        if rows and seconds-rows[-1][0] < spacing:
            continue
        k, pose, size = raw.calibration(stamp, rt)
        rows.append((seconds, stamp, k, pose, size))
    names = ("time", "stamp", "k", "world_to_cam", "size")
    return [float(start), float(end)], [dict(zip(names, map(np.stack, zip(*r)))) for r in (fit, route)]


def freeze(folder, output, *, complete_holes=False, complete_planes=False, smooth_iters=0):
    from playlatch.core.reconstruct import freeze_route

    if (output / "freeze.json").exists():
        raise FileExistsError("Use a fresh output directory to preserve the recorded prediction")

    with CaptureReader(folder) as reader:
        interval, (fit, route) = sample_trajectory(reader)
        source = ARKitScenesSource(reader)
        views = [source.observation(t) for t in fit["stamp"]]
    raw_hashes = {p.name: digest(p) for p in sorted(folder.iterdir()) if p.suffix in (".zip", ".traj")}
    extra = dict(complete_planes=complete_planes) if complete_planes else {}
    return freeze_route(views, route, interval, output, raw_hashes,
                        complete_holes=complete_holes, smooth_iters=smooth_iters, **extra)


def score(folder, output, ffmpeg):
    from playlatch.core.reconstruct import score_route

    lock = verify_lock(output, folder)
    with np.load(output / "prediction.npz") as data:
        prediction = dict(data)
    with CaptureReader(folder) as reader:
        source = ARKitScenesSource(reader)
        result = score_route(source, output, prediction, lock)
    if ffmpeg:
        print("--ffmpeg: style video export has been retired. See route-check.jpg for the scored preview.",
              file=sys.stderr)
    return result


def _seed_material(staged, output, parts):
    for index, part in enumerate(parts):
        if part.name == "DiningTabletop" and part.editable_material:
            shutil.copyfile(TEMPLATE / "tabletop.tres", staged / "tabletop.tres")
            wrapper = (TEMPLATE / "room.tscn").read_text().replace('index="1"', f'index="{index}"')
            (staged / "room.tscn").write_text(wrapper)
            if not (output / "generated/layout.tscn").is_file() or (output / "tabletop.tres").is_file():
                return MATERIAL_NOTE


def _room_inputs(frozen):
    with np.load(frozen / "mesh.npz") as data:
        mesh = dict(data)
    with np.load(frozen / "prediction.npz") as data:
        route = {key: data[key] for key in ("world_to_cam", "size", "time", "k", "fit_stamps")}
    return mesh, route


def pick(frozen, raw_dir, output_selection, *, capture_id=None, host="127.0.0.1", port=0,
         open_browser=True, serve=True):
    """Run the editor, or return its bound server to a caller that manages its lifetime."""
    import webbrowser
    from playlatch.core.selection_picker import PickerServer, SelectionSession

    frozen, raw_dir, output_selection = map(Path, (frozen, raw_dir, output_selection))
    lock = verify_lock(frozen, raw_dir)
    mesh, route = _room_inputs(frozen)
    score_path = frozen / "score.json"
    score = json.loads(score_path.read_text()) if score_path.is_file() else None
    initial = None
    if output_selection.is_file():
        initial = normalize_legacy_selection(json.loads(output_selection.read_text()))
    with ExitStack() as inputs:
        raw = inputs.enter_context(CaptureReader(raw_dir))
        default_id = raw_dir.name or raw_dir.resolve().name
        session = SelectionSession(mesh, route, ARKitScenesSource(raw), capture_id or default_id,
                                   output_selection, score=score, freeze=lock, initial_selection=initial)
        command = shlex.join(["python", "-m", "playlatch", "export-room", str(frozen), str(raw_dir),
                              str(output_selection.parent / "room"), "--selection", str(output_selection), "--repair"])
        server = PickerServer((host, port), session, command)
        server.resources.enter_context(inputs.pop_all())
    if not serve:
        return server
    with server:
        address, bound_port = server.server_address
        url = f"http://{address}:{bound_port}/"
        print(url, flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def export(frozen, raw_dir, output, *, repair=False, selection=None, overlay=None, textured=False, texture_size=2048,
           pbr_maps=False, exposure_align=False, inpaint_unbaked=False, uv_packer="ortho"):
    command = ["python", "-m", "playlatch", "export-room", str(frozen), str(raw_dir), str(output)]
    if selection is not None:
        command.extend(["--selection", str(selection)])
    if repair:
        command.append("--repair")
    if overlay is not None:
        command.extend(["--overlay", str(overlay)])
    if textured:
        command.append("--textured")
    if pbr_maps:
        command.append("--pbr-maps")
    if textured or texture_size != 2048:
        command.extend(["--texture-size", str(texture_size)])
    if exposure_align:
        command.append("--exposure-align")
    if inpaint_unbaked:
        command.append("--inpaint-unbaked")
    if uv_packer != "ortho":
        command.extend(["--uv-packer", uv_packer])
    path = TEMPLATE / "selection.json" if selection is None else Path(selection)
    marks = normalize_legacy_selection(json.loads(path.read_text()))
    lock = verify_lock(frozen, raw_dir)
    mesh, route = _room_inputs(frozen)
    with CaptureReader(raw_dir) as raw:
        result = scene_export.export(
            mesh, route, ARKitScenesSource(raw), marks, output, template=TEMPLATE, repair=repair,
            overlay=overlay, room_prefix=ROOM_PREFIX, command=command, seed_material=_seed_material,
            textured=textured, texture_size=texture_size, pbr_maps=pbr_maps,
            exposure_align=exposure_align, inpaint_unbaked=inpaint_unbaked, uv_packer=uv_packer,
            room_label=ROOM_LABEL, view_aliases={"tabletop_view": "DiningTabletop"},
        )
    return dict(result, mesh_sha256=lock["artifacts"]["mesh.npz"])


def selection_parts(selection):
    if "parts" in selection:
        return selection["parts"]
    return [dict(selection["tabletop"], name="DiningTabletop")] if "tabletop" in selection else []


def match_room_glb(v2_glb, selection_path, raw_dir, edits=None, *, v1_glb=None):
    selection = json.loads(Path(selection_path).read_text())
    selection["parts"] = selection_parts(selection)
    with CaptureReader(Path(raw_dir)) as reader:
        source = ARKitScenesSource(reader, filter_confidence=False)
        return scene_transfer.match_room(v2_glb, selection, source, edits, v1_glb=v1_glb)


def revise_room(room_dir, v2_glb, selection_path, raw_dir, edits=None, *, allow_blocked=False,
                repair_store_path=None):
    marks = normalize_legacy_selection(json.loads(Path(selection_path).read_text()))
    with CaptureReader(Path(raw_dir)) as reader:
        return scene_export.revise_room(
            room_dir, v2_glb, marks, ARKitScenesSource(reader, filter_confidence=False), edits,
            allow_blocked=allow_blocked, repair_store_path=repair_store_path,
            template=TEMPLATE, room_prefix=ROOM_PREFIX,
        )


def upgrade_room(v1_glb, selection_path, raw_dir, output_glb, *, part_names=None, heal_floor=False,
                 heal_shadows=False, max_part_texture=None, match_scene_lighting=False,
                 extra_candidates=None, overlay=None, diagnose_dir=None):
    marks = normalize_legacy_selection(json.loads(Path(selection_path).read_text()))
    with CaptureReader(Path(raw_dir)) as reader:
        return scene_upgrade.upgrade_room(
            v1_glb, marks, ARKitScenesSource(reader, filter_confidence=False), output_glb,
            part_names=part_names, heal_floor=heal_floor, heal_shadows=heal_shadows,
            max_part_texture=max_part_texture, match_scene_lighting=match_scene_lighting,
            extra_candidates=extra_candidates, overlay=overlay, diagnose_dir=diagnose_dir,
        )


def brief_part(v1_glb, selection_path, raw_dir, output_dir, *, part_names=None):
    marks = normalize_legacy_selection(json.loads(Path(selection_path).read_text()))
    with CaptureReader(Path(raw_dir)) as reader:
        return scene_upgrade.build_part_brief(
            v1_glb, marks, ARKitScenesSource(reader, filter_confidence=False), output_dir,
            part_names=part_names,
        )

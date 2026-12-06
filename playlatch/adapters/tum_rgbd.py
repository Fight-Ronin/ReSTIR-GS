"""Read TUM RGB-D sequences and connect their registered observations to the room pipeline."""
from contextlib import ExitStack
import json
from pathlib import Path
import re
import shlex
import shutil
import sys
import tarfile
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

from playlatch.core import reconstruct, scene_export, scene_transfer, scene_upgrade
from playlatch.core.capture import ViewObservation
from playlatch.core.glb import digest
from . import TUM_INDICES, _archive_root, _archives, _tum_archive


TEMPLATE = Path(__file__).resolve().parents[2] / "examples/arkit_room"
ROOM_PREFIX = "tum"
TUM_TO_GLTF = [[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]]
# TUM RGB-D benchmark RGB calibration at 640 x 480.
FREIBURG = {
    "1": ((517.3, 516.5, 318.6, 255.3), [0.2624, -0.9531, -0.0054, 0.0026, 1.1633]),
    "2": ((520.9, 521.0, 325.1, 249.7), [0.2312, -0.7849, -0.0033, -0.0001, 0.9172]),
    "3": ((535.4, 539.2, 320.1, 247.6), []),
}


def _unpack(path, tmp):
    # PNGs are often stored out of time order. Make one sequential pass so the
    # picker and scorer can read arbitrary frames concurrently without gzip seeks.
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            name = Path(member.name)
            if not member.isfile() or name.suffix.lower() not in (".png", ".txt", ".json"):
                continue
            if name.is_absolute() or ".." in name.parts:
                raise ValueError(f"Invalid TUM archive member {member.name!r}")
            target = tmp / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        root = _archive_root(archive.getmembers())
    if root is None:
        raise ValueError(f"Expected one TUM sequence with rgb.txt, depth.txt and groundtruth.txt in {path}")
    return tmp / root


def _read_index(path, fields):
    rows = {}
    for n, line in enumerate(path.read_text().splitlines(), 1):
        values = line.partition("#")[0].split()
        if not values:
            continue
        if len(values) != fields + 1:
            raise ValueError(f"{path.name}:{n}: expected a timestamp and {fields} fields")
        stamp = float(values[0])
        if not np.isfinite(stamp) or stamp in rows:
            raise ValueError(f"{path.name}:{n}: invalid or duplicate timestamp {stamp}")
        rows[stamp] = values[1] if fields == 1 else np.array(values[1:], dtype=float)
    if not rows:
        raise ValueError(f"No observations in {path.name}")
    return rows


def _nearest(times, target):
    right = times.searchsorted(target)
    return min(times[max(0, right - 1):right + 1], key=lambda t: abs(t - target))


class TUMSource:
    """A registered RGB-D sequence. Use as a context manager to release archive storage."""

    def __init__(self, path, *, max_delta=0.02):
        path = Path(path).resolve()
        with ExitStack() as resources:
            self.root = path
            self.capture_id = path.name
            self.archive = None
            if not (path / "rgb.txt").is_file():
                candidates = _archives(path)
                self.archive = candidates[0] if len(candidates) == 1 else _tum_archive(candidates)
                if self.archive is None:
                    raise ValueError(f"Expected a TUM RGB-D directory or archive at {path}")
                tmp = Path(resources.enter_context(TemporaryDirectory(prefix="playlatch-tum-"))).resolve()
                self.root = _unpack(self.archive, tmp)
                self.capture_id = self.root.name if self.root != tmp else (
                    self.archive.name.removesuffix(".tar.gz").removesuffix(".tgz"))

            rgb = _read_index(self.root / "rgb.txt", 1)
            depth = _read_index(self.root / "depth.txt", 1)
            poses = _read_index(self.root / "groundtruth.txt", 7)
            depth_times, pose_times = np.sort(list(depth)), np.sort(list(poses))
            self.frames = {}
            self.origin = min(rgb)
            for stamp in sorted(rgb):
                depth_stamp = _nearest(depth_times, stamp)
                pose_stamp = _nearest(pose_times, stamp)
                if max(abs(depth_stamp - stamp), abs(pose_stamp - stamp)) <= max_delta:
                    self.frames[stamp] = (rgb[stamp], depth[depth_stamp], poses[pose_stamp])
            if not self.frames:
                raise ValueError(f"No registered RGB, depth and pose timestamps within {max_delta} s")
            self._files = TUM_INDICES.union(rgb.values(), depth.values())
            config_path = self.root / "intrinsics.json"
            config = {}
            if config_path.is_file():
                self._files.add(config_path.name)
                config = json.loads(config_path.read_text())
            # Only the PNG header is needed for route calibration.
            with Image.open(self._path(rgb[next(iter(self.frames))])) as image:
                self.size = image.size
            self._calibrate(config, f"{self.capture_id} {self.archive or path}")
            self._resources = resources.pop_all()

    def _path(self, name):
        path = (self.root / name).resolve()
        if Path(name).is_absolute() or not path.is_relative_to(self.root):
            raise ValueError(f"Expected a relative TUM image path within the capture: {name}")
        return path

    def _calibrate(self, config, hint):
        w, h = self.size
        if (config.get("width", w), config.get("height", h)) != self.size:
            raise ValueError("TUM calibration dimensions disagree with the PNG dimensions")
        match = re.search(r"(?:freiburg|fr)[_-]?([123])", hint.lower())
        intrinsics, dist = FREIBURG[match[1]] if match else ((525., 525., 319.5, 239.5), [])
        fx, fy, cx, cy = np.array(intrinsics) * [w / 640, h / 480, w / 640, h / 480]
        if "k" in config:
            k = np.asarray(config["k"], dtype=float).reshape(3, 3)
            dist = []
        else:
            fields = ("fx", "fy", "cx", "cy")
            if any(key in config for key in fields):
                if not all(key in config for key in fields):
                    raise ValueError("Supply all of fx, fy, cx, cy or a 3x3 k in intrinsics.json")
                fx, fy, cx, cy = (float(config[key]) for key in fields)
                dist = []
            k = np.array([[fx, 0., cx], [0., fy, cy], [0., 0., 1.]])
        self.depth_scale = float(config.get("depth_scale", 1 / 5000))
        self.capture_to_gltf = np.array(config.get("capture_to_gltf", TUM_TO_GLTF), dtype=float)
        if (not np.isfinite(k).all() or min(k[0, 0], k[1, 1]) <= 0
                or not np.isfinite(self.depth_scale) or self.depth_scale <= 0):
            raise ValueError("Expected positive finite focal lengths and depth_scale")
        transform = self.capture_to_gltf
        if (transform.shape != (4, 4) or not np.isfinite(transform).all()
                or not np.allclose(transform[3], [0, 0, 0, 1])
                or not np.allclose(transform[:3, :3].T @ transform[:3, :3], np.eye(3))
                or not np.isclose(np.linalg.det(transform[:3, :3]), 1)):
            raise ValueError("Expected a rigid 4x4 capture_to_gltf transform")

        # Godot's route camera has square pixels. Use the same rectification
        # map for both images and publish the actual output calibration.
        dist = np.asarray(config.get("dist", dist), dtype=float)
        self.k = k.copy()
        self.k[1, 1] = k[0, 0]
        self.maps = None
        if dist.any() or not np.array_equal(k, self.k):
            self.maps = cv2.initUndistortRectifyMap(k, dist, None, self.k, self.size, cv2.CV_32FC1)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._resources.close()

    def registered_stamps(self):
        return tuple(self.frames)

    def world_to_cam(self, stamp):
        pose = self.frames[stamp][2]
        inverse = np.eye(4)
        inverse[:3, :3] = Rotation.from_quat(pose[3:]).as_matrix().T
        inverse[:3, 3] = -inverse[:3, :3] @ pose[:3]
        return inverse

    def observation(self, stamp):
        color_name, depth_name, _ = self.frames[stamp]
        color = cv2.imread(str(self._path(color_name)), cv2.IMREAD_COLOR)
        depth = cv2.imread(str(self._path(depth_name)), cv2.IMREAD_UNCHANGED)
        if (color is None or depth is None or depth.dtype != np.uint16
                or depth.shape != self.size[::-1] or color.shape[:2] != depth.shape):
            raise ValueError(f"Expected registered RGB and 16-bit depth PNGs at {stamp}")
        if self.maps is not None:
            color = cv2.remap(color, *self.maps, cv2.INTER_LINEAR)
            depth = cv2.remap(depth, *self.maps, cv2.INTER_NEAREST)
        return ViewObservation(stamp, self.size, self.k, self.world_to_cam(stamp),
                               cv2.cvtColor(color, cv2.COLOR_BGR2RGB), depth.astype("f4") * self.depth_scale,
                               stamp - self.origin)

    def raw_hashes(self):
        if self.archive:
            return {self.archive.name: digest(self.archive)}
        return {name: digest(self._path(name)) for name in sorted(self._files)}


def sample_trajectory(source, *, max_seconds=None):
    """Reserve a contiguous review window and sample the rest for depth fusion."""
    stamps = np.asarray(source.registered_stamps())
    times = stamps - source.origin
    if max_seconds is not None:
        stamps = stamps[times <= times[0] + max_seconds]
        times = stamps - source.origin
    if len(stamps) < 5:
        raise ValueError("TUM freeze requires at least two fit and three review exposures")
    duration = times[-1] - times[0]
    start = np.clip(np.searchsorted(times, times[0] + .35 * duration), 1, len(times) - 4)
    stop = np.clip(np.searchsorted(times, times[0] + .50 * duration), start + 3, len(times) - 1)
    review = np.arange(start, stop)
    guard = min(1., .1 * duration, times[start] - times[0], times[-1] - times[stop - 1])
    outside = (times <= times[start] - guard) | (times >= times[stop - 1] + guard)
    outside[[0, -1]] = True
    fit = np.flatnonzero(outside)

    def spaced(indices, spacing):
        selected = [indices[0]]
        for idx in indices[1:]:
            if times[idx] - times[selected[-1]] >= spacing:
                selected.append(idx)
        return np.asarray(selected)

    review_sample = spaced(review, .18)
    if len(review_sample) < 3:
        review_sample = review
    fit_sample = spaced(fit, max(.06, duration / 80))
    if len(fit_sample) < 2:
        fit_sample = fit[[0, -1]]
    route_stamps = stamps[review_sample]
    route = dict(time=times[review_sample], stamp=route_stamps,
                 k=np.stack([source.k] * len(route_stamps)), size=np.tile(source.size, (len(route_stamps), 1)),
                 world_to_cam=np.stack([source.world_to_cam(t) for t in route_stamps]))
    return [times[start], times[stop]], stamps[fit_sample], route


def freeze(folder, output, *, max_seconds=None, complete_holes=False, complete_planes=False, smooth_iters=0):
    output = Path(output)
    if (output / "freeze.json").exists():
        raise FileExistsError("Use a fresh output directory to preserve the recorded prediction")
    with TUMSource(folder) as source:
        interval, fit, route = sample_trajectory(source, max_seconds=max_seconds)
        views = [source.observation(t) for t in fit]
        extra = dict(complete_planes=complete_planes) if complete_planes else {}
        return reconstruct.freeze_route(views, route, interval, output, source.raw_hashes(),
                                        complete_holes=complete_holes, smooth_iters=smooth_iters, **extra)


def _verify_lock(frozen, source):
    lock = json.loads((frozen / "freeze.json").read_text())
    if source.raw_hashes() != lock["raw"]:
        raise ValueError("Frozen TUM inputs changed")
    for name in ("mesh.npz", "prediction.npz"):
        if digest(frozen / name) != lock["artifacts"][name]:
            raise ValueError(f"Frozen input changed: {name}")
    return lock


def score(folder, output, ffmpeg=None):
    output = Path(output)
    with TUMSource(folder) as source:
        lock = _verify_lock(output, source)
        with np.load(output / "prediction.npz") as prediction:
            result = reconstruct.score_route(source, output, dict(prediction), lock)
    if ffmpeg:
        print("--ffmpeg: see route-check.jpg for the scored preview.", file=sys.stderr)
    return result


def _room_inputs(frozen):
    with np.load(frozen / "mesh.npz") as data:
        mesh = dict(data)
    with np.load(frozen / "prediction.npz") as data:
        route = {key: data[key] for key in ("world_to_cam", "size", "time", "k", "fit_stamps")}
    return mesh, route


def _export_command(frozen, raw_dir, output, selection, repair, overlay=None, *, textured=False, texture_size=2048,
                    pbr_maps=False, exposure_align=False, inpaint_unbaked=False, uv_packer="ortho"):
    command = ["python", "-m", "playlatch", "export-room", str(frozen), str(raw_dir), str(output), "--format", "tum"]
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
    return command


def pick(frozen, raw_dir, output_selection, *, capture_id=None, host="127.0.0.1", port=0,
         open_browser=True, serve=True):
    import webbrowser
    from playlatch.core.selection_picker import PickerServer, SelectionSession

    frozen, output_selection = Path(frozen), Path(output_selection)
    with ExitStack() as inputs:
        source = inputs.enter_context(TUMSource(raw_dir))
        lock = _verify_lock(frozen, source)
        mesh, route = _room_inputs(frozen)
        score_path = frozen / "score.json"
        scores = json.loads(score_path.read_text()) if score_path.is_file() else None
        initial = json.loads(output_selection.read_text()) if output_selection.is_file() else None
        session = SelectionSession(mesh, route, source, capture_id or source.capture_id, output_selection,
                                   initial_selection=initial, score=scores, freeze=lock)
        command = _export_command(frozen, raw_dir, output_selection.parent / "room", output_selection, True)
        server = PickerServer((host, port), session, shlex.join(command))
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
    frozen = Path(frozen)
    with TUMSource(raw_dir) as source:
        lock = _verify_lock(frozen, source)
        mesh, route = _room_inputs(frozen)
        marks = json.loads(Path(selection).read_text()) if selection else dict(capture=source.capture_id)
        command = _export_command(frozen, raw_dir, output, selection, repair, overlay,
                                  textured=textured, texture_size=texture_size, pbr_maps=pbr_maps,
                                  exposure_align=exposure_align, inpaint_unbaked=inpaint_unbaked,
                                  uv_packer=uv_packer)
        result = scene_export.export(mesh, route, source, marks, output, template=TEMPLATE, room_prefix=ROOM_PREFIX,
                                    textured=textured, texture_size=texture_size, pbr_maps=pbr_maps,
                                    exposure_align=exposure_align, inpaint_unbaked=inpaint_unbaked,
                                    uv_packer=uv_packer,
                                    room_label="TUM RGB-D room", repair=repair, overlay=overlay, command=command)
    return dict(result, mesh_sha256=lock["artifacts"]["mesh.npz"])


def match_room_glb(v2_glb, selection_path, raw_dir, edits=None, *, v1_glb=None):
    with TUMSource(raw_dir) as source:
        return scene_transfer.match_room(v2_glb, selection_path, source, edits, v1_glb=v1_glb)


def revise_room(room_dir, v2_glb, selection_path, raw_dir, edits=None, *, allow_blocked=False,
                repair_store_path=None):
    with TUMSource(raw_dir) as source:
        return scene_export.revise_room(room_dir, v2_glb, selection_path, source, edits,
                                       template=TEMPLATE, room_prefix=ROOM_PREFIX, allow_blocked=allow_blocked,
                                       repair_store_path=repair_store_path)


def upgrade_room(v1_glb, selection_path, raw_dir, output_glb, *, part_names=None, heal_floor=False,
                 heal_shadows=False, max_part_texture=None, match_scene_lighting=False,
                 extra_candidates=None, overlay=None, diagnose_dir=None):
    with TUMSource(raw_dir) as source:
        return scene_upgrade.upgrade_room(v1_glb, selection_path, source, output_glb,
                                         part_names=part_names, heal_floor=heal_floor,
                                         heal_shadows=heal_shadows,
                                         max_part_texture=max_part_texture,
                                         match_scene_lighting=match_scene_lighting,
                                         extra_candidates=extra_candidates, overlay=overlay,
                                         diagnose_dir=diagnose_dir)


def brief_part(v1_glb, selection_path, raw_dir, output_dir, *, part_names=None):
    with TUMSource(raw_dir) as source:
        return scene_upgrade.build_part_brief(v1_glb, selection_path, source, output_dir, part_names=part_names)

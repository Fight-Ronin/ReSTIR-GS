"""Registered Polycam Raw and transforms.json RGB-D captures."""
from contextlib import ExitStack
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import shlex
import sys
import zipfile

import cv2
import numpy as np

from playlatch.core import reconstruct, scene_export, scene_transfer, scene_upgrade
from playlatch.core.capture import ViewObservation
from playlatch.core.glb import digest
from . import _polycam_zip_root


ROOM_PREFIX = "polycam"
TEMPLATE = Path(__file__).resolve().parents[2] / "examples/arkit_room"
GL_TO_CV = np.diag([1., -1., -1., 1.])
MAX_IMAGE_EDGE = 640  # Freeze retains all fit observations in memory for fusion.
MAX_TEXTURE_EDGE = 1920


def _bounded_size(size, max_edge):
    scale = min(1., max_edge / max(size))
    return tuple(max(1, round(edge * scale)) for edge in size)


@dataclass
class _Frame:
    rgb: str
    depth: str
    confidence: str | None
    size: tuple[int, int]
    k: np.ndarray
    world_to_cam: np.ndarray
    depth_scale: float


def _frame(rgb, depth, confidence, intrinsics, pose, convention, depth_scale):
    fx, fy, cx, cy, w, h = map(float, intrinsics)
    if (not np.isfinite([fx, fy, cx, cy, w, h, depth_scale]).all()
            or min(fx, fy, w, h, depth_scale) <= 0 or not w.is_integer() or not h.is_integer()):
        raise ValueError(f"Invalid pinhole calibration or depth scale for {rgb}")
    pose = np.asarray(pose, dtype=float)
    if (pose.shape != (4, 4) or not np.isfinite(pose).all() or not np.allclose(pose[3], [0, 0, 0, 1])
            or not np.allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-4)
            or not np.isclose(np.linalg.det(pose[:3, :3]), 1., atol=1e-4)):
        raise ValueError(f"Expected a rigid 4x4 camera-to-world matrix for {rgb}")
    if convention not in ("opengl", "opencv"):
        raise ValueError(f"Unknown coordinate_convention {convention!r} for {rgb}")
    world_to_cam = np.linalg.inv(pose)
    if convention == "opengl":
        world_to_cam = GL_TO_CV @ world_to_cam
    k = np.array([[fx, 0., cx], [0., fy, cy], [0., 0., 1.]])
    return _Frame(rgb, depth, confidence, (int(w), int(h)), k, world_to_cam, depth_scale)


def _timestamps(frames):
    """Interpolate missing timestamps in frame order, assuming 30 Hz outside timed frames."""
    indices = np.arange(len(frames))
    known = [i for i, frame in enumerate(frames) if "timestamp" in frame]
    if not known:
        return indices / 30
    seconds = [float(frames[i]["timestamp"]) for i in known]
    if len(known) == len(frames):
        return seconds
    if np.any(np.diff(seconds) <= 0):
        raise ValueError("Partial timestamps must increase in frame order")
    first, last = known[0], known[-1]
    times = np.interp(indices, known, seconds)
    times[:first] = seconds[0] + (indices[:first] - first) / 30
    times[last + 1:] = seconds[-1] + (indices[last + 1:] - last) / 30
    return times


class PolycamSource:
    """Read a directory or a ZIP in place. A context manager owns the ZIP handle."""

    def __init__(self, path, *, filter_confidence=True):
        path = Path(path).resolve()
        self.filter_confidence = filter_confidence
        self.capture_to_gltf = np.eye(4)
        self.capture_id = path.name
        self.root = path
        self.archive_path = None
        self._files = set()
        self.frames = {}
        with ExitStack() as resources:
            if path.is_file() and path.suffix.lower() == ".zip":
                archive = resources.enter_context(zipfile.ZipFile(path))
                prefix = _polycam_zip_root(archive)
                if prefix is None:
                    raise ValueError(f"No Polycam capture in {path}")
                self.root = zipfile.Path(archive)
                if prefix.parts:
                    self.root = self.root / str(prefix)
                self.capture_id = prefix.name or path.stem
                self.archive_path = path
            if (self.root / "keyframes/cameras").is_dir():
                self._read_raw()
            elif (self.root / "transforms.json").is_file():
                self._read_transforms()
            if not self.frames:
                raise ValueError(f"No registered RGB, depth and camera frames in {path}")
            self._stamps = tuple(sorted(self.frames))
            self.origin = self._stamps[0]
            self.size = _bounded_size(self.frames[self.origin].size, MAX_IMAGE_EDGE)
            self._resources = resources.pop_all()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._resources.close()

    def _path(self, name):
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"Expected an image path within the capture: {name}")
        path = self.root / str(relative)
        if isinstance(path, Path) and not path.resolve().is_relative_to(self.root):
            raise ValueError(f"Path outside capture: {name}")
        return path

    def _json(self, name):
        self._files.add(name)
        return json.loads(self._path(name).read_text(encoding="utf-8"))

    def _register(self, stamp, frame):
        stamp = float(stamp)
        if not np.isfinite(stamp) or stamp in self.frames:
            raise ValueError(f"Invalid or duplicate frame timestamp {stamp} at {frame.rgb}")
        for name in (frame.rgb, frame.depth, frame.confidence):
            if name is not None:
                if not self._path(name).is_file():
                    raise ValueError(f"Missing registered image at {name}")
                self._files.add(name)
        self.frames[stamp] = frame

    def _read_raw(self):
        images = {}
        for folder in ("keyframes/images", "keyframes/corrected_images"):
            directory = self.root / folder
            if directory.is_dir():
                for p in sorted(directory.iterdir(), key=lambda p: p.name):
                    if p.suffix.lower() in (".jpg", ".jpeg", ".png"):
                        images[p.stem] = f"{folder}/{p.name}"
        for camera in (self.root / "keyframes/cameras").iterdir():
            if camera.suffix.lower() != ".json":
                continue
            key = camera.stem
            depth = f"keyframes/depth/{key}.png"
            if key not in images or not (self.root / depth).is_file():
                continue
            rgb = images[key]
            camera_name = f"keyframes/cameras/{camera.name}"
            corrected = f"keyframes/corrected_cameras/{camera.name}"
            if rgb.startswith("keyframes/corrected_images/") and (self.root / corrected).is_file():
                camera_name = corrected
            meta = self._json(camera_name)
            pose = np.eye(4)
            pose[:3] = [[meta[f"t_{i}{j}"] for j in range(4)] for i in range(3)]
            intrinsics = [meta[k] for k in ("fx", "fy", "cx", "cy", "width", "height")]
            conf = f"keyframes/confidence/{key}.png"
            if not (self.root / conf).is_file():
                conf = None
            self._register(meta["timestamp"], _frame(rgb, depth, conf, intrinsics, pose, "opengl", .001))

    def _read_transforms(self):
        meta = self._json("transforms.json")
        # Nerfstudio uses a Z-up world. Camera-local conventions are independent.
        self.capture_to_gltf = np.array([[1., 0., 0., 0.], [0., 0., 1., 0.],
                                         [0., -1., 0., 0.], [0., 0., 0., 1.]])
        frames = meta["frames"]
        for stamp, frame in zip(_timestamps(frames), frames, strict=True):
            camera = meta | frame
            intrinsics = [camera[k] for k in ("fl_x", "fl_y", "cx", "cy", "w", "h")]
            self._register(stamp, _frame(
                frame["file_path"], frame["depth_file_path"], None, intrinsics, frame["transform_matrix"],
                camera.get("coordinate_convention", "opengl"), float(camera.get("depth_scale", .001))))

    def registered_stamps(self):
        return self._stamps

    def _intrinsics(self, frame, size=None):
        # Resize about pixel centers, then rectify about the scaled principal point.
        sx, sy = np.asarray(self.size if size is None else size) / frame.size
        k = frame.k.copy()
        k[0, 0] *= sx
        k[1, 1] *= sy
        k[:2, 2] = (k[:2, 2] + .5) * [sx, sy] - .5
        square = k.copy()
        square[1, 1] = k[0, 0]
        return k, square

    def _image(self, name, flags):
        data = np.frombuffer(self._path(name).read_bytes(), dtype=np.uint8)
        image = cv2.imdecode(data, flags) if data.size else None
        if image is None:
            raise ValueError(f"Unreadable capture image: {name}")
        return image

    def observation(self, stamp):
        return self._observation(stamp, texture=False)

    def texture_observation(self, stamp):
        return self._observation(stamp, texture=True)

    def _observation(self, stamp, *, texture):
        frame = self.frames[stamp]
        color = self._image(frame.rgb, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        native = color.shape[1::-1]
        size = _bounded_size(native, MAX_TEXTURE_EDGE) if texture and max(native) > MAX_IMAGE_EDGE else self.size
        depth = self._image(frame.depth, cv2.IMREAD_UNCHANGED)
        if depth.dtype != np.uint16 or depth.ndim != 2:
            raise ValueError(f"Expected a single-channel uint16 depth PNG: {frame.depth}")
        color = cv2.resize(color, size, interpolation=cv2.INTER_LINEAR)
        depth = cv2.resize(depth, size, interpolation=cv2.INTER_NEAREST_EXACT)
        if self.filter_confidence and frame.confidence:
            conf = self._image(frame.confidence, cv2.IMREAD_UNCHANGED)
            if conf.ndim != 2:
                raise ValueError(f"Expected a single-channel confidence image: {frame.confidence}")
            depth[cv2.resize(conf, size, interpolation=cv2.INTER_NEAREST_EXACT) != 2] = 0
        k, square = self._intrinsics(frame, size)
        if k[1, 1] != square[1, 1]:
            # The same pinhole rays must address both color and metric depth.
            warp = (square @ np.linalg.inv(k))[:2]
            color = cv2.warpAffine(color, warp, size, flags=cv2.INTER_LINEAR)
            depth = cv2.warpAffine(depth, warp, size, flags=cv2.INTER_NEAREST)
        return ViewObservation(stamp, size, square, frame.world_to_cam,
                               cv2.cvtColor(color, cv2.COLOR_BGR2RGB), depth.astype("f4") * frame.depth_scale,
                               stamp - self.origin)

    def raw_hashes(self):
        if self.archive_path:
            return {self.archive_path.name: digest(self.archive_path)}
        return {name: digest(self._path(name)) for name in sorted(self._files)}


def sample_trajectory(source):
    """Reserve a contiguous review interval and keep fit frames on both sides."""
    stamps = np.asarray(source.registered_stamps())
    if len(stamps) < 5:
        raise ValueError("Polycam freeze requires at least two fit and three review frames")
    times = stamps - stamps[0]
    start = np.clip(times.searchsorted(.35 * times[-1]), 1, len(times) - 4)
    stop = np.clip(times.searchsorted(.50 * times[-1]), start + 3, len(times) - 1)
    guard = min(1., .1 * times[-1], times[start], times[-1] - times[stop - 1])
    before = np.flatnonzero(times[:start] <= times[start] - guard)
    after = stop + np.flatnonzero(times[stop:] >= times[stop - 1] + guard)
    fit = np.unique(np.r_[0, before, after, len(times) - 1])
    fit = fit[np.linspace(0, len(fit) - 1, min(80, len(fit)), dtype=int)]
    # Keep several measurements per second even for long captures. Sparse
    # keyframes retain their original times rather than fabricating evidence.
    review = [start]
    for i in range(start + 1, stop):
        if times[i] - times[review[-1]] >= .18:
            review.append(i)
    if len(review) < 3:
        review = list(range(start, stop))
    frames = [source.frames[t] for t in stamps[review]]
    route = dict(stamp=stamps[review], time=times[review], size=np.tile(source.size, (len(review), 1)),
                 k=np.stack([source._intrinsics(f)[1] for f in frames]),
                 world_to_cam=np.stack([f.world_to_cam for f in frames]))
    return [times[start], times[stop]], stamps[fit], route


def freeze(folder, output, *, complete_holes=False, complete_planes=False, smooth_iters=0):
    output = Path(output)
    if (output / "freeze.json").exists():
        raise FileExistsError("Use a fresh output directory to preserve the recorded prediction")
    with PolycamSource(folder) as source:
        interval, fit, route = sample_trajectory(source)
        views = [source.observation(t) for t in fit]
        extra = dict(complete_planes=complete_planes) if complete_planes else {}
        return reconstruct.freeze_route(views, route, interval, output, source.raw_hashes(),
                                        complete_holes=complete_holes, smooth_iters=smooth_iters, **extra)


def _verify_lock(frozen, source):
    lock = json.loads((frozen / "freeze.json").read_text())
    if source.raw_hashes() != lock["raw"]:
        raise ValueError("Frozen Polycam inputs changed")
    for name in ("mesh.npz", "prediction.npz"):
        if digest(frozen / name) != lock["artifacts"][name]:
            raise ValueError(f"Frozen input changed: {name}")
    return lock


def score(folder, output, ffmpeg=None):
    output = Path(output)
    with PolycamSource(folder) as source:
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
    command = ["python", "-m", "playlatch", "export-room", str(frozen), str(raw_dir), str(output), "--format", ROOM_PREFIX]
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
        source = inputs.enter_context(PolycamSource(raw_dir))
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
    with PolycamSource(raw_dir) as source:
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
                                    room_label="Polycam RGB-D room", repair=repair, overlay=overlay, command=command)
    return dict(result, mesh_sha256=lock["artifacts"]["mesh.npz"])


def match_room_glb(v2_glb, selection_path, raw_dir, edits=None, *, v1_glb=None):
    with PolycamSource(raw_dir, filter_confidence=False) as source:
        return scene_transfer.match_room(v2_glb, selection_path, source, edits, v1_glb=v1_glb)


def revise_room(room_dir, v2_glb, selection_path, raw_dir, edits=None, *, allow_blocked=False,
                repair_store_path=None):
    with PolycamSource(raw_dir, filter_confidence=False) as source:
        return scene_export.revise_room(room_dir, v2_glb, selection_path, source, edits,
                                       template=TEMPLATE, room_prefix=ROOM_PREFIX, allow_blocked=allow_blocked,
                                       repair_store_path=repair_store_path)


def upgrade_room(v1_glb, selection_path, raw_dir, output_glb, *, part_names=None, heal_floor=False,
                 heal_shadows=False, max_part_texture=None, match_scene_lighting=False,
                 extra_candidates=None, overlay=None, diagnose_dir=None):
    with PolycamSource(raw_dir, filter_confidence=False) as source:
        return scene_upgrade.upgrade_room(v1_glb, selection_path, source, output_glb,
                                         part_names=part_names, heal_floor=heal_floor,
                                         heal_shadows=heal_shadows,
                                         max_part_texture=max_part_texture,
                                         match_scene_lighting=match_scene_lighting,
                                         extra_candidates=extra_candidates, overlay=overlay,
                                         diagnose_dir=diagnose_dir)


def brief_part(v1_glb, selection_path, raw_dir, output_dir, *, part_names=None):
    with PolycamSource(raw_dir, filter_confidence=False) as source:
        return scene_upgrade.build_part_brief(v1_glb, selection_path, source, output_dir, part_names=part_names)

"""Fit-frame selection editor and local HTTP interface for a registered capture."""
import base64
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np
from PIL import Image

from . import scene_export
from .capture import CaptureSource, ViewObservation


def _png(image):
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def _encoded(image):
    return base64.b64encode(_png(image)).decode("ascii")


def _clean(marks):
    return json.loads(json.dumps(marks, default=lambda array: array.tolist(), allow_nan=False))


def _object_component(points, valid, k, x, y, depth_tol_m):
    def linked(a, b, focal):
        local_z = np.minimum(a[..., 2], b[..., 2])
        # At close range even a small metric gap can span several pixels'
        # worth of surface. Limit each step to 2.5 local pixel spacings.
        limit = np.minimum(np.maximum(depth_tol_m, 0.03 * local_z), 2.5 * local_z / focal)
        delta = a - b
        return np.einsum("...i,...i->...", delta, delta) <= limit**2

    h, w = valid.shape
    # Pixels occupy even coordinates. Only accepted horizontal/vertical bonds
    # can join them, including when all four corners of a cell are valid.
    grid = np.zeros((2*h-1, 2*w-1), np.uint8)
    grid[::2, ::2] = valid
    grid[::2, 1::2] = valid[:, :-1] & valid[:, 1:] & linked(points[:, :-1], points[:, 1:], k[0, 0])
    grid[1::2, ::2] = valid[:-1] & valid[1:] & linked(points[:-1], points[1:], k[1, 1])
    _, labels = cv2.connectedComponents(grid, connectivity=4)
    pixels = labels[::2, ::2]
    return pixels == pixels[y, x]


def _plane_component(points, valid, x, y, depth_tol_m, normal_deg):
    seed = points[y, x]
    window = np.s_[max(y-3, 0):y+4, max(x-3, 0):x+4]
    near = points[window]
    samples = near[valid[window] & (abs(near[..., 2] - seed[2]) <= max(depth_tol_m, 0.03 * seed[2]))]
    if len(samples) < 3:
        raise ValueError("Too few nearby depth samples to estimate a plane")
    origin = samples.mean(axis=0)
    _, spread, axes = np.linalg.svd(samples - origin, full_matrices=False)
    if spread[1] <= 1e-6 * spread[0]:
        raise ValueError("Nearby depth samples must span a surface to estimate a plane")
    normal = axes[-1]
    slab = valid & (abs((points - origin) @ normal) <= depth_tol_m)

    # Estimate tangents over a 5x5 neighborhood. Subtracting each center
    # cancels the contribution from missing neighbors and image boundaries.
    weights = slab.astype(np.float32)
    supported = points * weights[..., None]

    def tangent(dx, dy):
        options = dict(ksize=5, borderType=cv2.BORDER_CONSTANT)
        gradient = cv2.Sobel(supported, -1, dx, dy, **options)
        weight_gradient = cv2.Sobel(weights, -1, dx, dy, **options)
        return gradient - points * weight_gradient[..., None]

    normals = np.cross(tangent(1, 0), tangent(0, 1))
    lengths = np.linalg.norm(normals, axis=2)
    aligned = abs(normals @ normal) >= lengths * np.cos(np.deg2rad(normal_deg))
    candidates = slab & (lengths > 0) & aligned
    if not candidates[y, x]:
        raise ValueError("Clicked depth has no consistent local plane")
    _, labels = cv2.connectedComponents(candidates.astype(np.uint8), connectivity=4)
    return labels == labels[y, x]


def wand_outline(view: ViewObservation, x: int, y: int, *, mode="object", depth_tol_m=0.05,
                 normal_deg=28.0) -> dict:
    """Trace the outer boundary of a seed-connected metric surface in this view."""
    if mode not in ("object", "plane"):
        raise ValueError("Expected wand mode 'object' or 'plane'")
    w, h = view.size
    for coord, size in ((x, w), (y, h)):
        if isinstance(coord, bool) or not isinstance(coord, (int, np.integer)) or not 0 <= coord < size:
            raise ValueError("Expected integer pixel coordinates inside the fit frame")
    x, y = int(x), int(y)
    depth = view.depth_m
    valid = np.isfinite(depth) & (depth > 0)
    if not valid[y, x]:
        raise ValueError("Clicked pixel has no valid depth")
    if not np.isfinite(depth_tol_m) or depth_tol_m <= 0 or not 0 <= normal_deg <= 90:
        raise ValueError("Expected positive depth tolerance and a normal angle between 0 and 90 degrees")

    v, u = np.indices((h, w), dtype=np.float32)
    z = np.where(valid, depth, 0).astype(np.float32)
    points = np.stack(((u - view.k[0, 2]) * z / view.k[0, 0],
                       (v - view.k[1, 2]) * z / view.k[1, 1], z), axis=-1).astype(np.float32)
    if mode == "object":
        mask = _object_component(points, valid, view.k, x, y, depth_tol_m)
    else:
        mask = _plane_component(points, valid, x, y, depth_tol_m, normal_deg)
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contour = max(contours, key=cv2.contourArea)
    outline = cv2.approxPolyDP(contour, 0.006 * cv2.arcLength(contour, True), True)
    if cv2.contourArea(outline) == 0 or cv2.pointPolygonTest(outline, (x, y), False) < 0:
        outline = contour
    outline = scene_export.polygon(outline.reshape(-1, 2))
    return dict(outline=outline.tolist(), pixels=int(mask.sum()), mode=mode)


def _patch_preview(source, allowed, mark):
    vertices, faces, colors = scene_export.fit_patch(source, allowed, mark)
    samples = 0
    for index, stamp in enumerate(mark["fit_stamps"]):
        pose, k, rgb, z = scene_export.fit_frame(source, stamp, allowed)
        region = np.zeros(z.shape, "u1")
        if "boxes_xyxy" in mark:
            x0, y0, x1, y1 = mark["boxes_xyxy"][index]
            region[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = 1
            # Box upper edges are exclusive in the plane fitter.
            h, w = z.shape
            outline = np.int32([[max(-1, min(w, x)), max(-1, min(h, y))]
                                for x, y in ((x0, y0), (x1-1, y0), (x1-1, y1-1), (x0, y1-1))])
        else:
            outline = mark["polygons"][index]
            cv2.fillPoly(region, [outline], 1)
        valid = (region > 0) & (z > 0)
        if "min_rgb" in mark:
            valid &= rgb.min(axis=2) >= mark["min_rgb"]
        if "max_rgb" in mark:
            valid &= rgb.max(axis=2) < mark["max_rgb"]
        samples += np.count_nonzero(valid)
        if index == 0:
            image = rgb.copy()
            cam = vertices @ pose[:3, :3].T + pose[:3, 3]
            visible = faces[(cam[faces, 2] > 0).all(axis=1)]
            points = cam[:, :2] / np.maximum(cam[:, 2:], 1e-6) * k.diagonal()[:2] + k[:2, 2]
            cv2.polylines(image, list(np.rint(points[visible]).astype(np.int32)), True, (36, 220, 92), 1)
            cv2.polylines(image, [outline], True, (255, 198, 40), 1)

    # room_overlay reads only positions and faces when depth-testing patches.
    patch = scene_export.MeshPart(mark["name"], vertices, faces, None, colors, visual_only=mark["visual_only"])
    result = dict(name=patch.name, fit_stamps=mark["fit_stamps"], faces=len(faces),
                  vertices=len(np.unique(faces)), valid_depth_samples=int(samples),
                  png_base64=_encoded(Image.fromarray(image)))
    return patch, result


class SelectionSession:
    def __init__(self, mesh, route, source: CaptureSource, capture_id, output_path, *,
                 score=None, freeze=None, initial_selection=None):
        self.mesh = mesh
        self.source = source
        self.capture_id = capture_id
        self.output_path = Path(output_path)
        self.stamps = tuple(map(float, route["fit_stamps"]))
        self.allowed = set(self.stamps)
        if not self.stamps or not self.allowed.issubset(source.registered_stamps()):
            raise ValueError("Expected registered fit exposures for this capture")
        self.segments = (score or {}).get("segments") or (freeze or {}).get("segments", [])
        self.route = route
        self._frames = None
        self._save_lock = Lock()
        if initial_selection is None and self.output_path.exists():
            initial_selection = json.loads(self.output_path.read_text())
        if initial_selection is None:
            initial_selection = dict(capture=capture_id)
        self.selection = _clean(self._normalize(initial_selection))

    def _normalize(self, config):
        try:
            marks = scene_export.normalize_selection(config)
        except (TypeError, OverflowError) as exc:
            raise ValueError(f"Invalid selection value: {exc}") from exc
        if marks["capture"] != self.capture_id:
            raise ValueError(f"Selection capture must match {self.capture_id!r}")
        for group in ("parts", "patches"):
            for mark in marks[group]:
                wrong_field = "fit_stamps" if group == "parts" else "fit_stamp"
                if wrong_field in mark:
                    raise ValueError(f"{mark['name']}: unexpected fit timestamp field")
                stamps = [mark["fit_stamp"]] if group == "parts" else mark["fit_stamps"]
                for stamp in stamps:
                    if stamp not in self.allowed:
                        raise ValueError(f"{mark['name']}: non-fit exposure {stamp}")
        return marks

    def frames_summary(self):
        if self._frames is not None:
            return self._frames
        frames = []
        eyes = []
        directions = []
        for index, stamp in enumerate(self.stamps):
            view = self.source.observation(stamp)
            frames.append(dict(index=index, stamp=stamp, time_s=float(view.time_s), size=list(map(int, view.size)),
                               depth_valid_fraction=float(np.mean(view.depth_m > 0)), risk=None))
            rot = view.world_to_cam[:3, :3]
            eyes.append(-rot.T @ view.world_to_cam[:3, 3])
            directions.append(rot[2])

        # Link each review interval to the fit view closest to its middle camera.
        # Distance in metres plus angular difference in radians ranks candidate views.
        segments = [s for s in self.segments if all(k in s for k in ("from_s", "to_s", "risk"))]
        if segments:
            risks = [s.get("actual_risk", s["risk"]) for s in segments]
            threshold = np.quantile(risks, 0.75)
            poses = self.route["world_to_cam"]
            times = np.asarray(self.route.get("time", []))
            for segment, risk in zip(segments, risks):
                middle = (segment["from_s"] + segment["to_s"]) / 2
                if len(times):
                    pose = poses[np.argmin(abs(times - middle))]
                    eye = -pose[:3, :3].T @ pose[:3, 3]
                    angle = np.arccos(np.clip(np.asarray(directions) @ pose[2, :3], -1, 1))
                    idx = np.argmin(np.linalg.norm(np.asarray(eyes) - eye, axis=1) + angle)
                else:
                    idx = min(range(len(frames)), key=lambda i: abs(frames[i]["time_s"] - middle))
                prior = frames[idx]["risk"]
                if prior is None or risk > prior["value"]:
                    frames[idx]["risk"] = dict(from_s=segment["from_s"], to_s=segment["to_s"], value=risk,
                                               high=bool(risk > 0 and risk >= threshold),
                                               metric="actual_risk" if "actual_risk" in segment else "risk")
        self._frames = frames
        return frames

    def frame_png(self, stamp, *, depth_hint=False):
        _, _, rgb, depth = scene_export.fit_frame(self.source, stamp, self.allowed)
        if depth_hint:
            rgb = rgb.copy()
            rgb[~(depth > 0)] = (236, 76, 152)
        return _png(Image.fromarray(rgb))

    def wand_outline(self, stamp, x, y, *, mode="object", name=None):
        if (isinstance(stamp, bool) or not isinstance(stamp, (float, int, np.floating, np.integer))
                or stamp not in self.allowed):
            raise ValueError("Expected a registered fit stamp")
        if mode == "multiview":
            from playlatch.frontends.segment import auto_select_from_arrays

            view = self.source.observation(stamp)
            w, h = view.size
            for coord, size in ((x, w), (y, h)):
                if isinstance(coord, bool) or not isinstance(coord, (int, np.integer)) or not 0 <= coord < size:
                    raise ValueError("Expected integer pixel coordinates inside the fit frame")
            part_name = (name.strip() if isinstance(name, str) else "") or "Part"
            safe_name = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in part_name)
            cutout_dir = self.output_path.parent / "cutouts"
            with self._save_lock:
                res = auto_select_from_arrays(
                    self.mesh["vertices"], self.mesh["faces"], self.stamps, self.source,
                    safe_name, float(stamp), point_xy=(int(x), int(y)),
                    backend="auto", output_dir=cutout_dir, capture_id=self.capture_id,
                )
            return dict(
                outline=res.part["outline"],
                pixels=res.stats["voted_seed_px"],
                mode="multiview",
                backend=res.stats["backend"],
                views_voted=res.stats["views_voted"],
                voted_faces=res.stats["voted_faces"],
                cutout_path=str(res.cutout_path) if res.cutout_path else None,
            )
        return wand_outline(self.source.observation(stamp), x, y, mode=mode)

    def preview_selection(self, config):
        marks = self._normalize(config)
        for mark in marks["parts"]:
            _, _, _, depth = scene_export.fit_frame(self.source, mark["fit_stamp"], self.allowed)
            mask = scene_export.selection_mask(depth.shape, mark)
            if not np.any(mask & (depth > 0)):
                raise ValueError(f"{mark['name']}: no valid depth in the outlined area after exclusions")
        # split_parts calls selected_faces on the full mesh before removing earlier assignments.
        parts, _ = scene_export.split_parts(self.mesh, self.source, self.allowed, marks["parts"])
        result = dict(parts=[], patches=[])
        for mark in marks["patches"]:
            patch, info = _patch_preview(self.source, self.allowed, mark)
            parts.append(patch)
            result["patches"].append(info)

        by_name = {part.name: part for part in parts}

        def summarize(rgb, mark, mask, visible, face_count):
            inside = np.count_nonzero(mask & visible)
            bounds = scene_export.part_bounds(by_name[mark["name"]], self.source.capture_to_gltf)
            image = scene_export.overlay_row(rgb, mark, mask, visible, face_count)
            return dict(name=mark["name"], fit_stamp=mark["fit_stamp"], faces=face_count,
                        bounds=dict(min=bounds["min"], max=bounds["max"], span=bounds["size_m"]),
                        coverage=inside / np.count_nonzero(mask),
                        containment=inside / np.count_nonzero(visible) if visible.any() else None,
                        png_base64=_encoded(image))

        result["parts"] = scene_export.room_overlay(parts, marks["parts"], self.source, self.allowed, draw_row=summarize)
        return result

    def save_selection(self, config):
        preview = self.preview_selection(config)
        selection = _clean(self._normalize(config))
        path = self.output_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._save_lock:
            temp = NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
            try:
                with temp:
                    json.dump(selection, temp, indent=2, ensure_ascii=False, allow_nan=False)
                    temp.write("\n")
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)
            self.selection = selection
        return dict(saved=str(path), preview=preview)


class PickerServer(ThreadingHTTPServer):
    daemon_threads = False  # Finish requests before the adapter closes its capture reader.

    def __init__(self, address, session, export_command="", *, bind_and_activate=True):
        self.session = session
        self.export_command = export_command
        self.resources = ExitStack()
        super().__init__(address, PickerHandler, bind_and_activate=bind_and_activate)

    def server_close(self):
        try:
            super().server_close()
        finally:
            self.resources.close()


class PickerHandler(BaseHTTPRequestHandler):
    timeout = 30

    def _send(self, status, content_type, data):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, data):
        self._send(status, "application/json", json.dumps(data, allow_nan=False).encode())

    def do_GET(self):
        url = urlsplit(self.path)
        session = self.server.session
        try:
            if url.path == "/":
                self._send(200, "text/html; charset=utf-8", HTML.encode())
            elif url.path == "/api/state":
                self._json(200, dict(capture_id=session.capture_id, selection=session.selection,
                                     saved=session.output_path.is_file(), frames=session.frames_summary(),
                                     export_command=self.server.export_command))
            elif url.path == "/api/frame":
                query = parse_qs(url.query)
                if len(query.get("stamp", [])) != 1:
                    raise ValueError("Expected one numeric fit stamp")
                stamp = query["stamp"][0]
                self._send(200, "image/png", session.frame_png(float(stamp), depth_hint=query.get("depth") == ["1"]))
            else:
                self._json(404, {"error": "Unknown endpoint"})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})

    def do_POST(self):
        if self.path not in ("/api/preview", "/api/save", "/api/wand", "/api/shutdown"):
            return self._json(404, {"error": "Unknown endpoint"})
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            return self._json(403, {"error": "Expected a same-origin request"})
        if self.headers.get_content_type() != "application/json":
            return self._json(400, {"error": "Expected application/json"})
        try:
            if self.path == "/api/shutdown":
                self._json(200, {"closed": True})
                self.wfile.flush()
                Thread(target=self.server.shutdown, daemon=True).start()
                return
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError("Expected a selection JSON body of at most 8 MiB")
            config = json.loads(self.rfile.read(length))
            session = self.server.session
            if self.path == "/api/wand":
                if not isinstance(config, dict) or not {"stamp", "x", "y"} <= config.keys():
                    raise ValueError("Expected a wand request with stamp, x and y")
                result = session.wand_outline(
                    config["stamp"], config["x"], config["y"],
                    mode=config.get("mode", "object"), name=config.get("name"),
                )
            elif self.path == "/api/save":
                result = session.save_selection(config)
            else:
                result = session.preview_selection(config)
            self._json(200, result)
        except (ValueError, OverflowError, RecursionError) as exc:
            self._json(400, {"error": str(exc)})
        except OSError as exc:
            self._json(500, {"error": str(exc)})


HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PlayLatch · Room selection</title>
<style>
:root{color-scheme:dark;font:16px/1.45 "Inter",system-ui,sans-serif;background:#101619;color:#eaf0ee}
*{box-sizing:border-box}body{max-width:1260px;margin:auto;padding:1rem 2rem 3rem}
header,.line,footer{display:flex;align-items:center;gap:.6rem;flex-wrap:wrap}
header{justify-content:space-between;border-bottom:1px solid #394649;margin-bottom:1.3rem}
h1{font-size:1.6rem;letter-spacing:-.035em}h2{font-size:1.05rem;margin:.4rem 0 .7rem}
main{display:grid;grid-template-columns:minmax(0,2fr) minmax(17rem,1fr);gap:1.5rem}
section,aside{min-width:0}aside{background:#1b2528;padding:1rem;border-radius:.5rem}
button,select,input{font:inherit;color:inherit;background:#233034;border:1px solid #526265;border-radius:4px;
padding:.4rem .6rem;max-width:100%}button{cursor:pointer}button:hover,button:focus-visible{border-color:#abc9bb}
button:disabled{opacity:.45;cursor:default}label{display:inline-flex;align-items:center;gap:.4rem}
select,input[type=text]{min-width:0}#items{width:100%;margin:.6rem 0}#items option{padding:.2rem .5rem}
#drawing{width:100%;height:auto;background:#080d0e;touch-action:none;cursor:crosshair;display:block}
#canvasbox{border:1px solid #394649;background:#080d0e;margin:.7rem 0}
#thumbnails{display:flex;gap:.4rem;margin:.65rem 0;max-width:38rem}
#thumbnails button{width:20%;padding:.2rem;font-size:.75rem}
#thumbnails img{display:block;width:100%;height:auto}
#thumbnails button[aria-current=true]{border:2px solid #ffc628}
#frameInfo,#help,figcaption{font-size:.9rem;color:#c4d2d0}#risk{color:#ffd781}
.fields{display:grid;gap:.65rem;margin:.9rem 0}.line{margin:.4rem 0}#name{flex:1}
#patchFields input[type=number]{width:5rem}footer{margin-top:1.4rem}
#save{background:#c4e8d4;color:#102c20;border-color:#c4e8d4;font-weight:650}
#message{white-space:pre-wrap;overflow-wrap:anywhere}#message.error{color:#ffa9ad}
figure{margin:1rem 0;padding-top:1rem;border-top:1px solid #394649}figure img{display:block;max-width:100%;margin:.45rem 0}
[hidden]{display:none!important}@media(max-width:780px){body{padding:1rem}main{grid-template-columns:1fr}}
</style></head>
<body><header><h1>Room selection</h1><span id="capture"></span></header>
<main id="workspace" inert><section aria-label="Fit frame">
<div class="line"><button id="prev" aria-label="Previous frame">‹</button>
<label>Fit frame <select id="frames"></select></label><button id="next" aria-label="Next frame">›</button>
<label><input id="depth" type="checkbox">Show missing depth</label></div>
<div id="canvasbox"><canvas id="drawing" width="320" height="240"></canvas></div>
<nav id="thumbnails" aria-label="Fit frame thumbnails"></nav>
<div id="frameInfo"></div><div id="risk"></div></section>
<aside><h2>Selection</h2><div class="line"><button id="newPart">+ Part</button><button id="newPatch">+ Patch</button></div>
<select id="items" size="5" aria-label="Ordered parts and patches"></select>
<div class="line"><button id="up">Move up</button><button id="down">Move down</button><button id="remove">Delete</button></div>
<div id="editor" hidden><label class="line">Name <input type="text" id="name"></label>
<div class="fields" id="partFields"><label>Draw <select id="ring"></select></label>
<label>Click tool <select id="clickTool"><option value="draw">Draw vertices</option>
<option value="multiview">Auto · Multi-view 3D (SAM2/Depth)</option>
<option value="object">Wand · connected 3D object</option>
<option value="plane">Wand · planar surface</option></select></label>
<div class="line"><button id="undo">Undo point</button><button id="clearRing">Clear polygon</button></div>
<label>World normal <select id="normal"><option value="">Any</option><option value="0">X axis</option>
<option value="1">Y axis</option><option value="2">Z axis</option><option value="custom" hidden>Custom axis</option></select></label>
<label>Min |dot| <input type="number" id="cutoff" min="0" max="1" step=".05"></label>
<label><input type="checkbox" id="editable">Editable material</label></div>
<div class="fields" id="patchFields"><label>Marked frame <select id="regions"></select></label>
<button id="removeRegion">Remove this frame’s region</button>
<div class="line"><label>Min RGB <input type="number" id="min_rgb" min="0" max="255"></label>
<label>Max RGB <input type="number" id="max_rgb" min="0" max="255"></label></div>
<label><input type="checkbox" id="visual">Visual only</label></div></div>
<p id="help"></p></aside></main>
<footer id="actions" inert><button id="preview">Preview</button><button id="save">Save selection.json</button>
<button id="finish">Done &amp; close</button></footer>
<pre id="message" role="status">Loading fit frames…</pre><section id="results" aria-label="Preview results"></section>
<script>
"use strict";
const el = id => document.getElementById(id);
const canvas = el("drawing"), ctx = canvas.getContext("2d");
let state, config, group = "parts", index = -1, frameIndex = 0, ring = "outline";
let photo = null, drag = null, loadId = 0, revision = 0, busy = false;
let savedRevision = -1, confirmExit = false;
const mark = () => config?.[group][index];
const frame = () => state.frames[frameIndex];
function note(text="", error=false) {
  el("message").textContent=text;
  el("message").classList.toggle("error", error);
}
function changed() {
  revision++;
  confirmExit=false;
  el("results").replaceChildren();
  note();
}
async function api(path, data) {
  const options = data === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json"},body:JSON.stringify(data)};
  const response = await fetch(path,options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error);
  return result;
}
function drawRing(points,color,close=true) {
  if (!points?.length) return;
  ctx.strokeStyle=color; ctx.fillStyle=color; ctx.beginPath();
  for (const [i,[x,y]] of points.entries()) i ? ctx.lineTo(x,y) : ctx.moveTo(x,y);
  if (close) ctx.closePath();
  ctx.stroke();
  for (const [x,y] of points) ctx.fillRect(x-1,y-1,2,2);
}
function boxPoints([x0,y0,x1,y1]) { return [[x0,y0],[x1-1,y0],[x1-1,y1-1],[x0,y1-1]]; }
function boxBetween(a,b) {
  return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0])+1,Math.max(a[1],b[1])+1];
}
function draw() {
  ctx.clearRect(0,0,canvas.width,canvas.height);
  if (!photo) return;
  ctx.drawImage(photo,0,0);
  const m=mark(), stamp=frame().stamp;
  if (!m) return;
  if (group==="parts" && m.fit_stamp===stamp) {
    drawRing(m.outline,"#ffc628");
    for (const hole of m.exclude) drawRing(hole,"#ff57a4");
  } else if (group==="patches") {
    const i=m.fit_stamps.indexOf(stamp);
    if (i>=0) drawRing(m.polygons ? m.polygons[i] : boxPoints(m.boxes_xyxy[i]),"#ffc628");
    if (drag) drawRing(boxPoints(boxBetween(drag.start,drag.end)),"#a3f8bd");
  }
}
function list() {
  const items=el("items");
  items.replaceChildren();
  for (const key of ["parts","patches"]) {
    config[key].forEach((m,i)=>items.add(new Option((key==="parts"?"Part":"Patch")+" · "+m.name,key+"/"+i)));
  }
  items.value=group+"/"+index;
  el("up").disabled=index<=0;
  el("down").disabled=index<0 || index>=config[group].length-1;
  el("remove").disabled=!mark();
}
function editor() {
  const m=mark(), isPart=group==="parts", stamp=frame().stamp;
  el("editor").hidden=!m;
  el("help").textContent="Add a part to outline captured geometry, or a patch to fit a plane across views.";
  if (!m) return;
  el("name").value=m.name;
  el("partFields").hidden=!isPart; el("patchFields").hidden=isPart;
  if (isPart) {
    const rings=el("ring"); rings.replaceChildren(new Option("Outline","outline"));
    m.exclude.forEach((_,i)=>rings.add(new Option("Exclusion "+(i+1),String(i))));
    rings.add(new Option("+ New exclusion","new")); rings.value=ring;
    const filter=m.normal_filter;
    const axis=filter?.axis.findIndex((n,i,a)=>Math.abs(n)===1 && a.every((v,j)=>j===i || v===0));
    el("normal").value=filter ? (axis<0?"custom":String(axis)) : "";
    el("cutoff").value=filter?.min_abs_dot ?? .8; el("cutoff").disabled=!filter;
    el("editable").checked=m.editable_material;
    el("clickTool").disabled=ring!=="outline";
    if (m.fit_stamp!==stamp && (hasVertices(m) || ring!=="outline"))
      el("help").textContent="This part belongs to fit "+m.fit_stamp+". Select it in the list to return to that frame.";
    else if (m.fit_stamp!==stamp)
      el("help").textContent="Use a wand or Shift+Click to start this empty part on the current frame.";
    else if (ring!=="outline")
      el("help").textContent="Click vertices around the area to exclude.";
    else
      el("help").textContent="Click to draw vertices or use a wand to replace the outline. While drawing, Shift+Click uses the object wand.";
  } else {
    const regions=el("regions"); regions.replaceChildren(new Option("Choose a marked frame",""));
    m.fit_stamps.forEach(t=>regions.add(new Option(String(t),String(t))));
    regions.value=m.fit_stamps.includes(stamp)?String(stamp):"";
    el("removeRegion").disabled=!m.fit_stamps.includes(stamp);
    for (const key of ["min_rgb","max_rgb"]) el(key).value=m[key] ?? "";
    el("visual").checked=m.visual_only;
    el("help").textContent=m.polygons ? "Click to append polygon vertices on this frame. Remove its region to redraw."
      : "Drag a box around a measured plane. Switch frames and mark the same surface again.";
  }
}
function thumbnails(i) {
  const strip=el("thumbnails"), start=i-i%5;
  if (strip.dataset.start!==String(start)) {
    strip.replaceChildren();
    for (const f of state.frames.slice(start,start+5)) {
      const button=document.createElement("button"), img=new Image();
      img.alt=""; img.src="/api/frame?stamp="+encodeURIComponent(f.stamp);
      button.title="Fit "+f.stamp; button.append(img,String(f.index+1));
      button.onclick=()=>showFrame(f.index); strip.append(button);
    }
    strip.dataset.start=String(start);
  }
  Array.from(strip.children).forEach((button,j)=>button.setAttribute("aria-current",String(start+j===i)));
}
function showFrame(i) {
  frameIndex=i;
  const f=frame(), token=++loadId;
  el("frames").value=String(i); el("prev").disabled=i===0; el("next").disabled=i===state.frames.length-1;
  el("frameInfo").textContent=f.time_s.toFixed(2)+" s · "+f.size.join(" × ")+" px · "+(100*f.depth_valid_fraction).toFixed(1)+"% valid depth";
  el("risk").textContent=f.risk ? (f.risk.high?"High risk · ":"")+"Related review interval "+f.risk.from_s.toFixed(1)+"–"+
    f.risk.to_s.toFixed(1)+" s · "+(100*f.risk.value).toFixed(1)+"% "+(f.risk.metric==="actual_risk"?"measured":"predicted")+" risk" : "";
  photo=null; drag=null;
  [canvas.width,canvas.height]=f.size;
  editor(); draw(); thumbnails(i);
  const img=new Image();
  img.onload=()=>{if (token===loadId) {photo=img; draw();}};
  img.onerror=()=>{if (token===loadId) note("Could not load fit "+f.stamp,true);};
  img.src="/api/frame?stamp="+encodeURIComponent(f.stamp)+"&depth="+Number(el("depth").checked);
}
function select(key,i) {
  group=key; index=i; ring="outline"; list();
  const m=mark(), stamp=group==="parts"?m?.fit_stamp:m?.fit_stamps[0];
  const target=state.frames.findIndex(f=>f.stamp===stamp);
  showFrame(target>=0?target:frameIndex);
}
function add(key) {
  let n=1, prefix=key==="parts"?"Part":"Patch";
  const names=[...config.parts,...config.patches].map(m=>m.name);
  while (names.includes(prefix+" "+n)) n++;
  const m=key==="parts"?{fit_stamp:frame().stamp,outline:[],exclude:[],editable_material:true}
                       :{fit_stamps:[],boxes_xyxy:[],visual_only:true};
  m.name=prefix+" "+n; config[key].push(m);
  changed(); select(key,config[key].length-1);
}
function move(delta) {
  const entries=config[group];
  entries.splice(index+delta,0,entries.splice(index,1)[0]); index+=delta; changed(); list();
}
el("newPart").onclick=()=>add("parts"); el("newPatch").onclick=()=>add("patches");
el("up").onclick=()=>move(-1); el("down").onclick=()=>move(1);
el("remove").onclick=()=>{config[group].splice(index,1); changed(); select(group,Math.min(index,config[group].length-1));};
el("items").onchange=()=>{const [key,i]=el("items").value.split("/"); select(key,Number(i));};
el("items").onclick=()=>{const m=mark(); if (group==="parts" && m && m.fit_stamp!==frame().stamp) select(group,index);};
el("frames").onchange=e=>showFrame(Number(e.target.value));
el("prev").onclick=()=>showFrame(frameIndex-1); el("next").onclick=()=>showFrame(frameIndex+1);
el("depth").onchange=()=>showFrame(frameIndex);
el("name").oninput=e=>{mark().name=e.target.value; changed(); list();};
el("editable").onchange=e=>{mark().editable_material=e.target.checked; changed();};
el("visual").onchange=e=>{mark().visual_only=e.target.checked; changed();};
el("normal").onchange=e=>{
  const axis=[0,0,0], value=e.target.value;
  if (value==="") delete mark().normal_filter;
  else {axis[Number(value)]=1; mark().normal_filter={axis,min_abs_dot:Number(el("cutoff").value)};}
  changed(); editor();
};
el("cutoff").oninput=e=>{mark().normal_filter.min_abs_dot=e.target.valueAsNumber; changed();};
for (const key of ["min_rgb","max_rgb"]) el(key).oninput=e=>{
  if (e.target.value==="") delete mark()[key]; else mark()[key]=e.target.valueAsNumber;
  changed();
};
el("ring").onchange=e=>{ring=e.target.value; editor();};
function hasVertices(m) {return m.outline.length>0 || m.exclude.some(hole=>hole.length>0);}
function points() {return ring==="outline"?mark().outline:mark().exclude[Number(ring)];}
function trimRing(clear) {
  const poly=points();
  if (!poly) return;
  if (clear) poly.length=0; else poly.pop();
  if (!poly.length && ring!=="outline") {mark().exclude.splice(Number(ring),1); ring="new";}
  changed(); editor(); draw();
}
el("undo").onclick=()=>trimRing(false); el("clearRing").onclick=()=>trimRing(true);
el("regions").onchange=e=>{if (e.target.value!=="") showFrame(state.frames.findIndex(f=>f.stamp===Number(e.target.value)));};
el("removeRegion").onclick=()=>{
  const m=mark(), i=m.fit_stamps.indexOf(frame().stamp);
  m.fit_stamps.splice(i,1); (m.polygons ?? m.boxes_xyxy).splice(i,1); changed(); editor(); draw();
};
function pixel(e) {
  const r=canvas.getBoundingClientRect();
  return [[e.clientX-r.left,r.width,canvas.width],[e.clientY-r.top,r.height,canvas.height]]
    .map(([p,scale,size])=>Math.max(0,Math.min(size-1,Math.floor(p*size/scale))));
}
canvas.onpointerdown=async e=>{
  const m=mark();
  if (!m || !photo || !e.isPrimary || e.button!==0) return;
  const p=pixel(e), stamp=frame().stamp;
  if (group==="parts") {
    const tool=el("clickTool").value;
    if (ring==="outline" && (tool!=="draw" || e.shiftKey)) {
      if (busy || (m.fit_stamp!==stamp && hasVertices(m))) return;
      busy=true; el("workspace").inert=el("actions").inert=true;
      note("Finding the clicked surface…");
      try {
        const res=await api("/api/wand",{stamp,x:p[0],y:p[1],mode:tool==="draw"?"object":tool,name:m.name});
        m.fit_stamp=stamp; m.outline=res.outline;
        changed(); editor(); draw();
        const extra=res.mode==="multiview"?" ("+res.backend+", "+res.views_voted+" views, "+res.voted_faces+" 3D faces)":"";
        note("Selected "+res.pixels+" pixels"+extra+". Preview to check the mesh faces.");
      } catch (err) {note(err.message,true);}
      finally {busy=false; el("workspace").inert=el("actions").inert=false;}
      return;
    }
    if (m.fit_stamp!==stamp) return;
    if (ring==="new") {ring=String(m.exclude.length); m.exclude.push([]);}
    points().push(p);
  } else if (m.polygons) {
    let i=m.fit_stamps.indexOf(stamp);
    if (i<0) {i=m.fit_stamps.length; m.fit_stamps.push(stamp); m.polygons.push([]);}
    m.polygons[i].push(p);
  } else {
    drag={start:p,end:p}; canvas.setPointerCapture(e.pointerId); draw(); return;
  }
  changed(); editor(); draw();
};
canvas.onpointermove=e=>{if (drag) {drag.end=pixel(e); draw();}};
canvas.onpointercancel=()=>{drag=null; draw();};
canvas.onpointerup=e=>{
  if (!drag) return;
  const m=mark(), stamp=frame().stamp, box=boxBetween(drag.start,pixel(e));
  let i=m.fit_stamps.indexOf(stamp);
  if (i<0) {i=m.fit_stamps.length; m.fit_stamps.push(stamp);}
  m.boxes_xyxy[i]=box; drag=null; changed(); editor(); draw();
};
async function submit(save) {
  if (busy) return;
  const start=revision;
  confirmExit=false;
  busy=true; el("finish").disabled=el("save").disabled=el("preview").disabled=true;
  note(save?"Validating and saving…":"Fitting selection…");
  try {
    const res=await api(save?"/api/save":"/api/preview",config);
    if (save) savedRevision=start;
    if (start!==revision) {note(save?"Saved the submitted version. Current edits are unsaved.":"Selection changed. Preview again."); return;}
    const data=save?res.preview:res, board=el("results");
    board.replaceChildren();
    for (const item of [...data.parts,...data.patches]) {
      const fig=document.createElement("figure"), title=document.createElement("strong"), image=new Image();
      title.textContent=item.name+" · "+item.faces+" triangles";
      image.src="data:image/png;base64,"+item.png_base64; image.alt=item.name+" fit overlay";
      const caption=document.createElement("figcaption");
      caption.textContent=item.bounds ? (100*item.coverage).toFixed(1)+"% coverage · "+
        (item.containment===null?"no visible pixels":(100*item.containment).toFixed(1)+"% containment")+
        " · span "+item.bounds.span.join(" × ")+" m"
        :item.vertices+" mesh vertices · "+item.valid_depth_samples+" valid depth samples";
      fig.append(title,image,caption); board.append(fig);
    }
    note(save?"Saved "+res.saved+"\n"+state.export_command:"Preview complete.");
  } catch (err) {note(err.message,true);}
  finally {busy=false; el("finish").disabled=el("save").disabled=el("preview").disabled=false;}
}
el("save").onclick=()=>submit(true); el("preview").onclick=()=>submit(false);
el("finish").onclick=async ()=>{
  if (busy) return;
  if (revision>savedRevision && !confirmExit) {
    confirmExit=true;
    note("Unsaved changes in editor. Save first or click Done & close again to exit.");
    return;
  }
  busy=true; el("workspace").inert=el("actions").inert=true;
  try {
    await api("/api/shutdown",{});
    note("Picker closed. You can safely close this tab.\nNext export command (requires a saved selection):\n"+state.export_command);
  } catch (err) {
    busy=false; confirmExit=false; el("workspace").inert=el("actions").inert=false;
    note(err.message,true);
  }
};
async function init() {
  state=await api("/api/state"); config=state.selection;
  if (state.saved) savedRevision=revision;
  el("capture").textContent=state.capture_id;
  for (const f of state.frames) el("frames").add(new Option((f.index+1)+" · "+f.stamp+(f.risk?.high?" · high risk":""),String(f.index)));
  const key=config.parts.length?"parts":"patches";
  select(key,config[key].length?0:-1); note();
  el("workspace").inert=false; el("actions").inert=false;
}
init().catch(err=>note(err.message,true));
</script></body></html>"""

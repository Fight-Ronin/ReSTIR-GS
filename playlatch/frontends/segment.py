"""Pluggable single-click / box multi-view 3D instance segmentation into PlayLatch selection.json.

Supports an optional SAM2 backend (Apple Silicon MPS / CUDA / CPU, lazy-imported only when
installed) and a zero-dependency calibrated RGB-D 3D region-growing backend (`DepthRegionBackend`)
that works everywhere offline. Both feed the exact same multi-view 3D triangle voting pipeline and
export both a standard PlayLatch `selection.json` part entry and an RGBA cutout PNG ready for
Image-to-3D candidate generators.
"""
from collections.abc import Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import threading
from typing import Protocol

import cv2
import numpy as np
from PIL import Image, ImageDraw

from playlatch.core.capture import CaptureSource, ViewObservation, backproject
from playlatch.core.scene_transfer import _sample_observing_views
from playlatch.core.visibility import depth_buffer


class MaskBackend(Protocol):
    name: str

    def segment_view(self, view: ViewObservation, *, point_xy=None, neg_points_xy=(),
                     box_xyxy=None) -> np.ndarray: ...

    def propagate_views(self, views: Sequence[ViewObservation], seed_index: int, seed_mask: np.ndarray,
                        *, seed_points_3d: np.ndarray | None = None) -> list[np.ndarray]: ...


def _up_vector_capture(capture_to_gltf: np.ndarray) -> np.ndarray:
    up = np.linalg.inv(np.asarray(capture_to_gltf, float))[:3, :3] @ np.array([0.0, 1.0, 0.0])
    return up / max(float(np.linalg.norm(up)), 1e-12)


def _largest_component_containing(mask: np.ndarray, point_xy=None) -> np.ndarray:
    mask_u8 = (mask > 0).astype(np.uint8)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(mask_u8, connectivity=8)
    if num <= 1:
        return mask_u8.astype(bool)
    if point_xy is not None:
        h, w = mask_u8.shape
        x = int(np.clip(round(point_xy[0]), 0, w - 1))
        y = int(np.clip(round(point_xy[1]), 0, h - 1))
        lbl = int(labels[y, x])
        if lbl > 0:
            return labels == lbl
        # Snap to nearest foreground pixel if the click landed 1-2 px off.
        ys, xs = np.nonzero(mask_u8)
        if len(ys):
            nearest = int(np.argmin((xs - x) ** 2 + (ys - y) ** 2))
            return labels == labels[ys[nearest], xs[nearest]]
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return labels == best


def _estimate_support_height(world_pts: np.ndarray, up: np.ndarray, seed_pt: np.ndarray) -> float | None:
    """Estimate a dominant horizontal support surface below seed_pt (e.g. floor or table)."""
    if len(world_pts) < 50:
        return None
    heights = world_pts @ up
    seed_h = float(seed_pt @ up)
    # Consider points within 1.4m horizontally of the seed and at least 6cm below it.
    diff = world_pts - seed_pt
    lateral = np.linalg.norm(diff - (diff @ up)[:, None] * up, axis=1)
    below = (lateral <= 1.4) & (heights <= seed_h - 0.06) & (heights >= seed_h - 1.5)
    if int(below.sum()) < 40:
        return None
    h_below = heights[below]
    # Find the highest-density 3cm height bin below the seed (floor/rug/tabletop).
    h_lo, h_hi = float(np.percentile(h_below, 2)), float(np.percentile(h_below, 98))
    if h_hi - h_lo < 0.03:
        return float(np.median(h_below))
    bins = max(4, int(np.ceil((h_hi - h_lo) / 0.03)))
    hist, edges = np.histogram(h_below, bins=bins, range=(h_lo, h_hi))
    peak = int(np.argmax(hist))
    if hist[peak] < max(25, 0.12 * len(h_below)):
        return None
    band = (h_below >= edges[peak] - 0.02) & (h_below <= edges[peak + 1] + 0.02)
    return float(np.median(h_below[band]))


class DepthRegionBackend:
    """Zero-ML calibrated 3D depth-continuity + support-plane + GrabCut segmentation backend."""

    name = "depth_region"

    def __init__(self, capture_to_gltf: np.ndarray | None = None, *, use_grabcut: bool = True):
        self.capture_to_gltf = np.eye(4) if capture_to_gltf is None else np.asarray(capture_to_gltf, float)
        self.use_grabcut = use_grabcut

    def segment_view(self, view: ViewObservation, *, point_xy=None, neg_points_xy=(),
                     box_xyxy=None) -> np.ndarray:
        h, w = view.depth_m.shape
        depth = np.asarray(view.depth_m, float)
        valid = depth > 0
        if point_xy is None and box_xyxy is None:
            raise ValueError("Provide point_xy or box_xyxy to segment a view")
        if point_xy is None:
            x0, y0, x1, y1 = box_xyxy
            point_xy = (0.5 * (x0 + x1), 0.5 * (y0 + y1))
        px = int(np.clip(round(point_xy[0]), 0, w - 1))
        py = int(np.clip(round(point_xy[1]), 0, h - 1))

        # Backproject all valid pixels into metric capture-world 3D.
        ys, xs = np.nonzero(valid)
        if not len(ys):
            return np.zeros((h, w), bool)
        world = np.full((h, w, 3), np.nan, dtype=np.float32)
        pts_3d = backproject(np.column_stack((xs, ys)), depth[ys, xs], view.k, view.world_to_cam)
        world[ys, xs] = pts_3d

        # Snap seed pixel to nearest valid depth pixel within 5px if clicked on a depth hole.
        if not valid[py, px]:
            patch = valid[max(0, py - 5):min(h, py + 6), max(0, px - 5):min(w, px + 6)]
            if not patch.any():
                return np.zeros((h, w), bool)
            ry, rx = np.nonzero(patch)
            dy = ry + max(0, py - 5) - py
            dx = rx + max(0, px - 5) - px
            k_best = int(np.argmin(dx * dx + dy * dy))
            py, px = int(py + dy[k_best]), int(px + dx[k_best])

        seed_pt = world[py, px].astype(float)
        up = _up_vector_capture(self.capture_to_gltf)
        support_h = _estimate_support_height(pts_3d, up, seed_pt)

        # Build pixel-graph 3D geodesic connectivity: two 4-adjacent pixels connect iff
        # their metric 3D distance is small (no depth jump) and neither lies on the support plane.
        allowed = valid.copy()
        if support_h is not None:
            heights = np.full((h, w), np.nan, dtype=np.float32)
            heights[ys, xs] = (pts_3d @ up).astype(np.float32)
            allowed &= heights > (support_h + 0.03)
        if box_xyxy is not None:
            x0, y0, x1, y1 = [int(round(v)) for v in box_xyxy]
            x0, x1 = min(x0, x1), max(x0, x1)
            y0, y1 = min(y0, y1), max(y0, y1)
            in_box = np.zeros((h, w), bool)
            in_box[max(0, y0):min(h, y1 + 1), max(0, x0):min(w, x1 + 1)] = True
            allowed &= in_box
        # Exclude 3D neighborhoods around any negative clicks.
        for nx, ny in neg_points_xy:
            nix, niy = int(np.clip(round(nx), 0, w - 1)), int(np.clip(round(ny), 0, h - 1))
            if valid[niy, nix]:
                neg_pt = world[niy, nix].astype(float)
                d_neg = np.linalg.norm(world - neg_pt, axis=-1)
                allowed &= ~(d_neg < 0.12)

        # Iterative 4-connected BFS in 3D metric space (fast C-speed OpenCV/NumPy wave).
        step_tol = max(0.05, 0.025 * float(depth[py, px]))
        max_radius = 1.6 if box_xyxy is None else 3.0
        within_r = np.zeros((h, w), bool)
        within_r[ys, xs] = np.linalg.norm(pts_3d - seed_pt, axis=1) <= max_radius
        allowed &= within_r
        allowed[py, px] = True

        # Precompute 4-neighbor metric edge validity.
        dh = np.linalg.norm(world[:, 1:] - world[:, :-1], axis=-1)
        dv = np.linalg.norm(world[1:, :] - world[:-1, :], axis=-1)
        edge_h = np.isfinite(dh) & (dh <= step_tol) & allowed[:, 1:] & allowed[:, :-1]
        edge_v = np.isfinite(dv) & (dv <= step_tol) & allowed[1:, :] & allowed[:-1, :]

        region = np.zeros((h, w), bool)
        region[py, px] = True
        frontier = region.copy()
        while frontier.any():
            nxt = np.zeros_like(region)
            nxt[:, 1:] |= frontier[:, :-1] & edge_h
            nxt[:, :-1] |= frontier[:, 1:] & edge_h
            nxt[1:, :] |= frontier[:-1, :] & edge_v
            nxt[:-1, :] |= frontier[1:, :] & edge_v
            nxt &= ~region
            region |= nxt
            frontier = nxt

        # Clean tiny 1-2px noise holes inside the 3D region.
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        cleaned = cv2.morphologyEx(region.astype(np.uint8), cv2.MORPH_CLOSE, kernel).astype(bool)
        if self.use_grabcut and int(cleaned.sum()) >= 80 and int((~cleaned).sum()) >= 200:
            # Optional light RGB refinement strictly constrained around the 3D depth mask.
            gc_mask = np.full((h, w), cv2.GC_BGD, dtype=np.uint8)
            dil = cv2.dilate(cleaned.astype(np.uint8), kernel, iterations=2).astype(bool)
            ero = cv2.erode(cleaned.astype(np.uint8), kernel, iterations=1).astype(bool)
            gc_mask[dil] = cv2.GC_PR_BGD
            gc_mask[cleaned] = cv2.GC_PR_FGD
            if int(ero.sum()) >= 30:
                gc_mask[ero] = cv2.GC_FGD
            else:
                gc_mask[py, px] = cv2.GC_FGD
            if box_xyxy is None:
                bgd_m = np.zeros((1, 65), np.float64)
                fgd_m = np.zeros((1, 65), np.float64)
                try:
                    cv2.grabCut(cv2.cvtColor(view.rgb, cv2.COLOR_RGB2BGR), gc_mask, None,
                                bgd_m, fgd_m, 2, cv2.GC_INIT_WITH_MASK)
                    refined = (gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD)
                    if int(refined.sum()) >= 40 and refined[py, px]:
                        cleaned = refined
                except cv2.error:
                    pass
        return _largest_component_containing(cleaned, (px, py))

    def propagate_views(self, views: Sequence[ViewObservation], seed_index: int, seed_mask: np.ndarray,
                        *, seed_points_3d: np.ndarray | None = None) -> list[np.ndarray]:
        masks = []
        for idx, vw in enumerate(views):
            if idx == seed_index:
                masks.append(seed_mask.astype(bool))
                continue
            if seed_points_3d is None or len(seed_points_3d) == 0:
                masks.append(np.zeros(vw.depth_m.shape, bool))
                continue
            h, w = vw.depth_m.shape
            cam = seed_points_3d @ vw.world_to_cam[:3, :3].T + vw.world_to_cam[:3, 3]
            z = cam[:, 2]
            in_front = z > 0.1
            if not in_front.any():
                masks.append(np.zeros((h, w), bool))
                continue
            uv = cam[in_front, :2] / z[in_front, None] * vw.k.diagonal()[:2] + vw.k[:2, 2]
            u = np.rint(uv[:, 0]).astype(int)
            v = np.rint(uv[:, 1]).astype(int)
            ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
            if not ok.any():
                masks.append(np.zeros((h, w), bool))
                continue
            u, v, z_ok = u[ok], v[ok], z[in_front][ok]
            obs_d = vw.depth_m[v, u]
            margin = np.maximum(0.08, 0.03 * z_ok)
            vis = (obs_d > 0) & (np.abs(obs_d - z_ok) <= margin)
            if int(vis.sum()) < 15:
                masks.append(np.zeros((h, w), bool))
                continue
            # Build projected seed mask and expand by 1-2px to bridge sampling sparsity.
            proj = np.zeros((h, w), np.uint8)
            proj[v[vis], u[vis]] = 1
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
            proj = cv2.morphologyEx(proj, cv2.MORPH_CLOSE, kernel)
            masks.append(proj.astype(bool))
        return masks


_SAM2_PREDICTOR_CACHE: dict[tuple[str, str], object] = {}
_SAM2_LOCK = threading.RLock()


class SAM2Backend:
    """Optional SAM2 backend (Apple Silicon MPS / CUDA / CPU) guided by calibrated 3D points."""

    name = "sam2"

    def __init__(self, model_id: str = "facebook/sam2.1-hiera-small", *, device: str | None = None):
        self.model_id = model_id
        self.device = device
        self._predictor = None

    def _load(self):
        if self._predictor is not None:
            return self._predictor
        import sys
        if sys.platform == "darwin" and "pycolmap" in sys.modules and "torch" not in sys.modules:
            raise RuntimeError(
                "Skipping in-process SAM2/torch load because pycolmap's OpenMP runtime is already "
                "initialized in this macOS process (prevents duplicate libomp SIGABRT/SIGSEGV). "
                "Run auto-select in a separate process or use backend='depth_region'."
            )
        try:
            import torch
            from sam2.sam2_image_predictor import SAM2ImagePredictor
        except ImportError as exc:
            raise RuntimeError(
                "SAM2 backend requires 'torch' and 'sam2' installed (e.g. pip install torch torchvision sam2). "
                "Use backend='depth_region' or backend='auto' for zero-dependency RGB-D segmentation."
            ) from exc
        dev = self.device
        if dev is None:
            if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                dev = "mps"
            elif torch.cuda.is_available():
                dev = "cuda"
            else:
                dev = "cpu"
        self.device = dev
        cache_key = (self.model_id, dev)
        with _SAM2_LOCK:
            cached = _SAM2_PREDICTOR_CACHE.get(cache_key)
            if cached is not None:
                self._predictor = cached
                return self._predictor
            self._predictor = SAM2ImagePredictor.from_pretrained(self.model_id, device=dev)
            _SAM2_PREDICTOR_CACHE[cache_key] = self._predictor
            return self._predictor

    def segment_view(self, view: ViewObservation, *, point_xy=None, neg_points_xy=(),
                     box_xyxy=None) -> np.ndarray:
        predictor = self._load()
        pts, labels = [], []
        if point_xy is not None:
            pts.append([float(point_xy[0]), float(point_xy[1])])
            labels.append(1)
        for nx, ny in neg_points_xy:
            pts.append([float(nx), float(ny)])
            labels.append(0)
        kwargs = dict(multimask_output=True)
        if pts:
            kwargs["point_coords"] = np.asarray(pts, dtype=np.float32)
            kwargs["point_labels"] = np.asarray(labels, dtype=np.int32)
        if box_xyxy is not None:
            kwargs["box"] = np.asarray(box_xyxy, dtype=np.float32)
        with _SAM2_LOCK:
            predictor.set_image(np.ascontiguousarray(view.rgb))
            masks, scores, _ = predictor.predict(**kwargs)
        best = int(np.argmax(scores))
        return _largest_component_containing(masks[best] > 0.0, point_xy)

    def propagate_views(self, views: Sequence[ViewObservation], seed_index: int, seed_mask: np.ndarray,
                        *, seed_points_3d: np.ndarray | None = None) -> list[np.ndarray]:
        masks = []
        for idx, vw in enumerate(views):
            if idx == seed_index:
                masks.append(seed_mask.astype(bool))
                continue
            if seed_points_3d is None or len(seed_points_3d) == 0:
                masks.append(np.zeros(vw.depth_m.shape, bool))
                continue
            h, w = vw.depth_m.shape
            cam = seed_points_3d @ vw.world_to_cam[:3, :3].T + vw.world_to_cam[:3, 3]
            z = cam[:, 2]
            in_front = z > 0.1
            if not in_front.any():
                masks.append(np.zeros((h, w), bool))
                continue
            uv = cam[in_front, :2] / z[in_front, None] * vw.k.diagonal()[:2] + vw.k[:2, 2]
            u = np.rint(uv[:, 0]).astype(int)
            v = np.rint(uv[:, 1]).astype(int)
            ok = (u >= 0) & (u < w) & (v >= 0) & (v < h)
            if not ok.any():
                masks.append(np.zeros((h, w), bool))
                continue
            u, v, z_ok = u[ok], v[ok], z[in_front][ok]
            obs_d = vw.depth_m[v, u]
            margin = np.maximum(0.08, 0.03 * z_ok)
            vis = (obs_d > 0) & (np.abs(obs_d - z_ok) <= margin)
            if int(vis.sum()) < 20:
                masks.append(np.zeros((h, w), bool))
                continue
            vis_uv = np.column_stack((u[vis], v[vis])).astype(float)
            # Prompt SAM2 with the projected bounding box + central positive point.
            center = np.median(vis_uv, axis=0)
            x0, y0 = np.percentile(vis_uv, 2, axis=0)
            x1, y1 = np.percentile(vis_uv, 98, axis=0)
            box = [max(0.0, float(x0) - 4.0), max(0.0, float(y0) - 4.0),
                   min(float(w - 1), float(x1) + 4.0), min(float(h - 1), float(y1) + 4.0)]
            masks.append(self.segment_view(vw, point_xy=tuple(center), box_xyxy=box))
        return masks


def resolve_backend(backend: str | MaskBackend, capture_to_gltf: np.ndarray,
                    *, model_id: str = "facebook/sam2.1-hiera-small") -> MaskBackend:
    if not isinstance(backend, str):
        return backend
    if backend == "depth_region":
        return DepthRegionBackend(capture_to_gltf)
    if backend == "sam2":
        return SAM2Backend(model_id=model_id)
    if backend == "auto":
        import importlib.util
        import sys
        if sys.platform == "darwin" and "pycolmap" in sys.modules and "torch" not in sys.modules:
            return DepthRegionBackend(capture_to_gltf)
        if importlib.util.find_spec("sam2") is not None and importlib.util.find_spec("torch") is not None:
            return SAM2Backend(model_id=model_id)
        return DepthRegionBackend(capture_to_gltf)
    raise ValueError(f"Unknown segmentation backend: {backend!r} (expected 'auto', 'sam2', or 'depth_region')")


def _mask_to_polygon(mask: np.ndarray, *, epsilon_frac: float = 0.008, max_vertices: int = 36) -> list[list[int]]:
    contours, _ = cv2.findContours((mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise ValueError("Segmented mask is empty; could not extract a 2D outline polygon")
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 16:
        raise ValueError("Segmented mask area is too small to form a valid part selection")
    peri = cv2.arcLength(contour, True)
    eps = max(1.5, epsilon_frac * peri)
    approx = cv2.approxPolyDP(contour, eps, True).reshape(-1, 2)
    while len(approx) > max_vertices:
        eps *= 1.35
        approx = cv2.approxPolyDP(contour, eps, True).reshape(-1, 2)
    if len(approx) < 3 or cv2.contourArea(approx.astype(np.float32)) < 1.0:
        approx = cv2.convexHull(contour).reshape(-1, 2)
    return [[int(x), int(y)] for x, y in approx]


def _extract_rgba_cutout(view: ViewObservation, mask: np.ndarray, *, pad_frac: float = 0.08) -> Image.Image:
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    h, w = mask.shape
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    pad = int(round(max(y1 - y0, x1 - x0) * pad_frac))
    y0, y1 = max(0, y0 - pad), min(h, y1 + pad)
    x0, x1 = max(0, x0 - pad), min(w, x1 + pad)
    rgb = view.rgb[y0:y1, x0:x1]
    alpha = (mask[y0:y1, x0:x1].astype(np.uint8) * 255)
    rgba = np.dstack((rgb, alpha))
    return Image.fromarray(rgba, mode="RGBA")


def _save_segment_preview(seed_view: ViewObservation, seed_mask: np.ndarray, voted_mask: np.ndarray,
                          outline: list[list[int]], cutout: Image.Image, point_xy, out_png: Path):
    h, w = seed_view.rgb.shape[:2]
    left = seed_view.rgb.astype(np.float32)
    left[seed_mask] = 0.55 * left[seed_mask] + 0.45 * np.array([50, 220, 110])
    left_img = Image.fromarray(np.rint(left).clip(0, 255).astype(np.uint8))
    d1 = ImageDraw.Draw(left_img)
    if point_xy is not None:
        px, py = int(round(point_xy[0])), int(round(point_xy[1]))
        d1.ellipse([px - 6, py - 6, px + 6, py + 6], fill=(255, 60, 60), outline=(255, 255, 255), width=2)
    d1.rectangle([0, 0, w, 22], fill=(20, 24, 32))
    d1.text((6, 4), "1. Seed Click + 2D Mask", fill=(255, 230, 120))

    mid = seed_view.rgb.astype(np.float32)
    mid[voted_mask] = 0.5 * mid[voted_mask] + 0.5 * np.array([60, 190, 255])
    mid_img = Image.fromarray(np.rint(mid).clip(0, 255).astype(np.uint8))
    d2 = ImageDraw.Draw(mid_img)
    if len(outline) >= 3:
        pts = [tuple(p) for p in outline] + [tuple(outline[0])]
        d2.line(pts, fill=(255, 215, 0), width=2)
    d2.rectangle([0, 0, w, 22], fill=(20, 24, 32))
    d2.text((6, 4), "2. Multi-View 3D Voted Mesh + Outline", fill=(130, 235, 255))

    # Paste RGBA cutout onto checkerboard card of size (w, h).
    right_img = Image.new("RGB", (w, h), (34, 38, 46))
    cw, ch = cutout.size
    scale = min((w - 24) / max(cw, 1), (h - 40) / max(ch, 1))
    nw, nh = max(1, int(round(cw * scale))), max(1, int(round(ch * scale)))
    resized = cutout.resize((nw, nh), Image.Resampling.LANCZOS)
    right_img.paste(resized, ((w - nw) // 2, 26 + (h - 26 - nh) // 2), resized)
    d3 = ImageDraw.Draw(right_img)
    d3.rectangle([0, 0, w, 22], fill=(20, 24, 32))
    d3.text((6, 4), "3. Best-View RGBA Cutout (Img23D Ready)", fill=(150, 255, 170))

    sheet = Image.new("RGB", (w * 3, h))
    sheet.paste(left_img, (0, 0))
    sheet.paste(mid_img, (w, 0))
    sheet.paste(right_img, (w * 2, 0))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png)


@dataclass
class AutoSelectResult:
    selection: dict
    part: dict
    voted_faces: np.ndarray
    cutout_path: Path | None
    preview_path: Path | None
    stats: dict
    cutout_paths: tuple[Path, ...] = ()


def auto_select_from_arrays(
    vertices: np.ndarray,
    faces: np.ndarray,
    fit_stamps: Sequence[float] | np.ndarray,
    source: CaptureSource,
    name: str,
    seed_stamp: float,
    *,
    point_xy=None,
    neg_points_xy=(),
    box_xyxy=None,
    backend: str | MaskBackend = "auto",
    model_id: str = "facebook/sam2.1-hiera-small",
    max_views: int = 8,
    min_vote_ratio: float = 0.45,
    output_dir: str | Path | None = None,
    capture_id: str | None = None,
    existing_selection: dict | None = None,
) -> AutoSelectResult:
    """In-memory multi-view 3D triangle voting segmentation from 1 click or box."""
    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(faces, dtype=int)
    fit_stamps = np.asarray(fit_stamps, dtype=float)

    # Snap seed_stamp to the closest valid fit_stamp so export-room accepts it cleanly.
    snap_idx = int(np.argmin(np.abs(fit_stamps - float(seed_stamp))))
    fit_stamp = float(fit_stamps[snap_idx])
    seed_view = source.observation(fit_stamp)

    seg_backend = resolve_backend(backend, source.capture_to_gltf, model_id=model_id)
    try:
        seed_mask = seg_backend.segment_view(seed_view, point_xy=point_xy, neg_points_xy=neg_points_xy,
                                             box_xyxy=box_xyxy)
    except Exception:
        if backend == "auto" and isinstance(seg_backend, SAM2Backend):
            seg_backend = DepthRegionBackend(source.capture_to_gltf)
            seed_mask = seg_backend.segment_view(seed_view, point_xy=point_xy, neg_points_xy=neg_points_xy,
                                                 box_xyxy=box_xyxy)
        else:
            raise
    if int(seed_mask.sum()) < 25:
        raise ValueError(f"Segmentation produced too few pixels ({int(seed_mask.sum())}) for {name!r}")

    # Backproject valid depth pixels of the seed mask to 3D world space.
    sy, sx = np.nonzero(seed_mask & (seed_view.depth_m > 0))
    if len(sy) < 15:
        raise ValueError(f"Seed mask for {name!r} has insufficient valid depth ({len(sy)} pixels)")
    seed_pts_3d = backproject(np.column_stack((sx, sy)), seed_view.depth_m[sy, sx],
                              seed_view.k, seed_view.world_to_cam)
    # Trim extreme 3D outliers before computing centroid and propagating.
    med = np.median(seed_pts_3d, axis=0)
    dists = np.linalg.norm(seed_pts_3d - med, axis=1)
    keep_3d = dists <= max(0.35, float(np.percentile(dists, 92)) * 1.35)
    seed_pts_3d = seed_pts_3d[keep_3d]
    center_3d = seed_pts_3d.mean(axis=0)

    # Sample angularly diverse observing fit frames around center_3d directly from fit_stamps
    # so high-frame-rate captures don't discard candidates after sampling.
    obs_pairs = _sample_observing_views(
        source, fit_stamp, center_3d, max_views=max_views, allowed_stamps=fit_stamps
    )
    if not any(abs(t - fit_stamp) < 1e-6 for t, _ in obs_pairs):
        obs_pairs.insert(0, (fit_stamp, seed_view))
    obs_pairs = obs_pairs[:max_views]
    seed_idx = next(i for i, (t, _) in enumerate(obs_pairs) if abs(t - fit_stamp) < 1e-6)
    obs_views = [vw for _, vw in obs_pairs]
    try:
        view_masks = seg_backend.propagate_views(obs_views, seed_idx, seed_mask, seed_points_3d=seed_pts_3d)
    except RuntimeError:
        if backend != "auto":
            raise
        seg_backend = DepthRegionBackend(source.capture_to_gltf)
        view_masks = seg_backend.propagate_views(obs_views, seed_idx, seed_mask, seed_points_3d=seed_pts_3d)

    # Multi-view 3D triangle voting on the frozen mesh.
    n_faces = len(faces)
    vis_votes = np.zeros(n_faces, dtype=np.int32)
    in_votes = np.zeros(n_faces, dtype=np.int32)
    view_projs = []
    for vw, vmask in zip(obs_views, view_masks, strict=True):
        rot = vw.world_to_cam[:3, :3]
        eye = -rot.T @ vw.world_to_cam[:3, 3]
        depth, owner = depth_buffer(vertices, faces, rot, eye, vw.k, vw.size, 0.05)
        view_projs.append((depth, owner))
        hit = owner >= 0
        obs_d = vw.depth_m
        consistent = hit & ((obs_d <= 0) | (np.abs(depth - obs_d) <= np.maximum(0.08, 0.03 * np.maximum(obs_d, 0.1))))
        vis_counts = np.bincount(owner[consistent], minlength=n_faces)
        in_counts = np.bincount(owner[consistent & vmask], minlength=n_faces)
        seen_f = vis_counts > 0
        vis_votes[seen_f] += 1
        # Require >= 50% of a triangle's visible pixels in that view to lie inside the mask,
        # preventing large background floor/wall triangles from being pulled in by 1-pixel edge touch.
        in_votes[seen_f & (in_counts >= 0.5 * vis_counts)] += 1

    # Always require seed-view presence plus multi-view vote ratio >= min_vote_ratio.
    seed_depth, seed_owner = view_projs[seed_idx]
    ratio = in_votes / np.maximum(vis_votes, 1)
    voted = (vis_votes >= 1) & (ratio >= min_vote_ratio)
    # Project voted 3D triangles back onto the seed view to obtain a geometrically clean 2D mask.
    voted_seed_mask = (seed_owner >= 0) & voted[np.maximum(seed_owner, 0)]
    if int(voted_seed_mask.sum()) < 25:
        voted_seed_mask = seed_mask
    else:
        voted_seed_mask = _largest_component_containing(voted_seed_mask, point_xy)
    # When the coarse v1 TSDF mesh misses thin features (e.g. chair backs/legs on mono-depth
    # video scans), keep the crisp seed 2D mask for the selection polygon so export-room and
    # Verifier 2.0 preserve the object's true silhouette.
    overlap_with_seed = int((voted_seed_mask & seed_mask).sum())
    outline_mask = seed_mask if overlap_with_seed < 0.55 * max(1, int(seed_mask.sum())) else voted_seed_mask

    outline = _mask_to_polygon(outline_mask)
    part_entry = dict(
        name=name,
        fit_stamp=fit_stamp,
        outline=outline,
        normal_filter=None,
        editable_material=True,
    )

    cap_id = capture_id or (existing_selection or {}).get("capture") or "capture"
    if existing_selection is not None:
        selection = dict(
            capture=existing_selection.get("capture", cap_id),
            parts=[p for p in existing_selection.get("parts", []) if p.get("name") != name] + [part_entry],
            patches=list(existing_selection.get("patches", [])),
        )
    else:
        selection = dict(capture=cap_id, parts=[part_entry], patches=[])

    # Choose the best unclipped primary view plus up to 3 angularly-diverse unclipped sibling views
    # for multi-image-to-3D cloud generation (e.g. Meshy multi-image-to-3d).
    def _border_clips(m: np.ndarray) -> int:
        if not m.any():
            return 4
        ys, xs = np.nonzero(m)
        h_m, w_m = m.shape[:2]
        return int(xs.min() <= 3) + int(xs.max() >= w_m - 4) + int(ys.min() <= 3) + int(ys.max() >= h_m - 4)

    mask_areas = [int(m.sum()) for m in view_masks]
    clips = [_border_clips(m) for m in view_masks]
    cutout_scores = [float(mask_areas[i]) * (0.30 ** clips[i]) for i in range(len(obs_views))]
    best_i = max(range(len(obs_views)), key=lambda i: cutout_scores[i])
    best_area = max(mask_areas[best_i], 1)
    has_unclipped = any(c == 0 and mask_areas[i] >= 400 for i, c in enumerate(clips))

    def _view_dir(vw: ViewObservation) -> np.ndarray:
        rot = vw.world_to_cam[:3, :3]
        eye = -rot.T @ vw.world_to_cam[:3, 3]
        vec = eye - center_3d
        n = float(np.linalg.norm(vec))
        return vec / n if n > 1e-6 else np.array([1.0, 0.0, 0.0])

    view_dirs = [_view_dir(vw) for vw in obs_views]
    min_sep_cos = float(np.cos(np.deg2rad(12.0)))
    selected_cutout_ids = [best_i]
    eligible = [
        i for i in range(len(obs_views))
        if i != best_i
        and mask_areas[i] >= max(400, int(0.30 * best_area))
        and (not has_unclipped or clips[i] == 0)
    ]
    while len(selected_cutout_ids) < 4 and eligible:
        # Greedy farthest-viewpoint selection maximizing minimum viewing angle separation.
        best_next = None
        best_min_angle = -1.0
        for cand_i in eligible:
            max_cos = max(float(np.clip(view_dirs[cand_i] @ view_dirs[s], -1.0, 1.0)) for s in selected_cutout_ids)
            if max_cos > min_sep_cos:
                continue
            min_ang = float(np.arccos(max_cos))
            if min_ang > best_min_angle:
                best_min_angle = min_ang
                best_next = cand_i
        if best_next is None:
            break
        selected_cutout_ids.append(best_next)
        eligible.remove(best_next)

    def _render_cutout(idx_v: int) -> tuple[float, Image.Image]:
        st = obs_pairs[idx_v][0]
        hd_vw = getattr(source, "texture_observation", source.observation)(st)
        msk = view_masks[idx_v]
        if hd_vw.size != obs_views[idx_v].size:
            msk = cv2.resize(msk.astype(np.uint8), hd_vw.size,
                             interpolation=cv2.INTER_NEAREST).astype(bool)
        return st, _extract_rgba_cutout(hd_vw, msk)

    best_stamp, cutout_img = _render_cutout(best_i)

    cutout_path = preview_path = None
    saved_cutout_paths: list[Path] = []
    if output_dir is not None:
        out_root = Path(output_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        cutout_path = out_root / f"{name}_cutout.png"
        cutout_img.save(cutout_path)
        saved_cutout_paths.append(cutout_path)
        manifest_entries = [dict(
            path=cutout_path.name,
            stamp=float(best_stamp),
            mask_px=int(mask_areas[best_i]),
            view_dir=[round(float(x), 4) for x in view_dirs[best_i]],
        )]
        for k_idx, v_i in enumerate(selected_cutout_ids[1:], start=1):
            st_k, img_k = _render_cutout(v_i)
            p_k = out_root / f"{name}_cutout_v{k_idx}.png"
            img_k.save(p_k)
            saved_cutout_paths.append(p_k)
            manifest_entries.append(dict(
                path=p_k.name,
                stamp=float(st_k),
                mask_px=int(mask_areas[v_i]),
                view_dir=[round(float(x), 4) for x in view_dirs[v_i]],
            ))
        if len(manifest_entries) >= 2:
            import json
            (out_root / f"{name}_cutouts.json").write_text(
                json.dumps(dict(part=name, cutouts=manifest_entries), indent=2) + "\n"
            )
        preview_path = out_root / f"{name}_segment_preview.png"
        _save_segment_preview(seed_view, seed_mask, voted_seed_mask, outline, cutout_img, point_xy, preview_path)

    voted_idx = np.flatnonzero(voted)
    stats = dict(
        backend=seg_backend.name,
        fit_stamp=fit_stamp,
        views_voted=len(obs_views),
        seed_mask_px=int(seed_mask.sum()),
        voted_seed_px=int(voted_seed_mask.sum()),
        voted_faces=int(len(voted_idx)),
        outline_vertices=len(outline),
        best_cutout_stamp=best_stamp,
        best_cutout_size=list(cutout_img.size),
        multiview_cutouts=len(selected_cutout_ids),
    )
    return AutoSelectResult(selection=selection, part=part_entry, voted_faces=voted_idx,
                            cutout_path=cutout_path, preview_path=preview_path, stats=stats,
                            cutout_paths=tuple(saved_cutout_paths))


def auto_select_part(
    frozen_dir: str | Path,
    source: CaptureSource,
    name: str,
    seed_stamp: float,
    *,
    point_xy=None,
    neg_points_xy=(),
    box_xyxy=None,
    backend: str | MaskBackend = "auto",
    model_id: str = "facebook/sam2.1-hiera-small",
    max_views: int = 8,
    min_vote_ratio: float = 0.45,
    output_dir: str | Path | None = None,
    capture_id: str | None = None,
    existing_selection: dict | None = None,
) -> AutoSelectResult:
    """Segment an object from 1 click (or box), vote across multiple calibrated views in 3D,
    and emit a standard PlayLatch selection.json entry plus an Image-to-3D RGBA cutout."""
    frozen = Path(frozen_dir)
    with np.load(frozen / "mesh.npz") as mesh_data:
        vertices = np.asarray(mesh_data["vertices"], dtype=float)
        faces = np.asarray(mesh_data["faces"], dtype=int)
    with np.load(frozen / "prediction.npz") as pred_data:
        fit_stamps = np.asarray(pred_data["fit_stamps"], dtype=float)
    default_cap = getattr(source, "capture_id", None) or frozen.resolve().parent.name or "capture"
    return auto_select_from_arrays(
        vertices, faces, fit_stamps, source, name, seed_stamp,
        point_xy=point_xy, neg_points_xy=neg_points_xy, box_xyxy=box_xyxy,
        backend=backend, model_id=model_id, max_views=max_views, min_vote_ratio=min_vote_ratio,
        output_dir=output_dir, capture_id=capture_id or default_cap,
        existing_selection=existing_selection,
    )

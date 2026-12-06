"""Pluggable external 3D candidate providers (asset library, CLI/Blender scripts, HTTP & Cloud Image-to-3D).

Every provider consumes a PlayLatch PartBrief JSON (+ optional best-view RGBA cutout PNG)
and emits standard glTF 2.0 `.glb` paths ready for `upgrade-room --candidate PART=PATH.glb`.
"""
import base64
from collections.abc import Callable, Sequence
import functools
import inspect
import json
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import sys
import time
from typing import Protocol
import urllib.error
import urllib.error
import urllib.parse
import urllib.request
import uuid


class CandidateProvider(Protocol):
    name: str

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]: ...


class LocalLibraryProvider:
    """Discover candidate `.glb` assets from a local folder or per-part subfolder."""

    name = "local_library"

    def __init__(self, library_dir: str | Path, *, max_candidates: int = 8):
        self.library_dir = Path(library_dir)
        self.max_candidates = max_candidates

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]:
        if round_idx != 1 or not self.library_dir.is_dir():
            return []
        part_dir = self.library_dir / part_name
        candidates = sorted(part_dir.glob("*.glb")) if part_dir.is_dir() else []
        if not candidates:
            # Match files whose stem contains the part name (case-insensitive) or all top-level GLBs.
            all_glbs = sorted(self.library_dir.glob("*.glb"))
            matched = [p for p in all_glbs if part_name.lower() in p.stem.lower()]
            candidates = matched or all_glbs
        return candidates[:self.max_candidates]


class CommandCandidateProvider:
    """Run any local generator command (e.g. Blender bpy script or local Image-to-3D CLI)."""

    name = "command"

    def __init__(self, command_template: str | Sequence[str], *, timeout_s: float = 300.0):
        self.command_template = command_template
        self.timeout_s = timeout_s

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        out_glb = output_dir / f"{part_name}_generated.glb"
        mapping = dict(
            part_name=part_name,
            brief_json=str(brief_json),
            feedback_json="" if feedback_json is None else str(feedback_json),
            round_idx=str(round_idx),
            cutout_png="" if cutout_png is None else str(cutout_png),
            output_glb=str(out_glb),
            output_dir=str(output_dir),
        )
        if isinstance(self.command_template, str):
            cmd = [token.format(**mapping) for token in shlex.split(self.command_template)]
        else:
            cmd = [str(token).format(**mapping) for token in self.command_template]
        env = {**os.environ, **{f"PLAYLATCH_{k.upper()}": v for k, v in mapping.items()}}
        subprocess.run(cmd, check=True, timeout=self.timeout_s, env=env)
        return [out_glb] if out_glb.is_file() else sorted(output_dir.glob(f"{part_name}*.glb"))


def _encode_multipart(fields: dict[str, str], files: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"PlayLatchBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, val in fields.items():
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{val}\r\n".encode())
    for field_name, filename, content_type, data in files:
        header = (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"{field_name}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
        chunks.append(header + data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class HttpImageTo3DProvider:
    """Generic HTTP multipart client for remote Image-to-3D services (TRELLIS, Hunyuan3D, Tripo/Meshy bridge).

    POSTs `cutout` (RGBA PNG) + `brief` (PartBrief JSON) + `part_name` to `endpoint_url`.
    Accepts either a raw binary glTF `.glb` response or a JSON response containing `{"glb_url": "..."}`.
    """

    name = "http_img23d"

    def __init__(self, endpoint_url: str, *, api_key: str | None = None, timeout_s: float = 180.0,
                 extra_fields: dict[str, str] | None = None):
        self.endpoint_url = endpoint_url
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.extra_fields = dict(extra_fields or {})

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]:
        if cutout_png is None or not Path(cutout_png).is_file():
            raise ValueError(f"HttpImageTo3DProvider requires an existing cutout_png for {part_name!r}")
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        fields = dict(self.extra_fields, part_name=part_name, round_idx=str(round_idx))
        files = [
            ("image", Path(cutout_png).name, "image/png", Path(cutout_png).read_bytes()),
            ("brief", Path(brief_json).name, "application/json", Path(brief_json).read_bytes()),
        ]
        if feedback_json is not None:
            feedback = Path(feedback_json)
            files.append(("feedback", feedback.name, "application/json", feedback.read_bytes()))
        body, content_type = _encode_multipart(fields, files)
        headers = {"Content-Type": content_type}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        _validate_http_url(self.endpoint_url)
        req = urllib.request.Request(self.endpoint_url, data=body, headers=headers, method="POST")
        try:
            with _urlopen(req, timeout=self.timeout_s) as resp:
                payload = _read_bounded(resp, _MAX_GLB_BYTES)
                ctype = (resp.headers.get("Content-Type") or "").lower()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(4096).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            raise RuntimeError(f"HTTP {exc.code} from {self.endpoint_url}: {detail or exc.reason}") from exc

        out_glb = output_dir / f"{part_name}_img23d.glb"
        if payload[:4] == b"glTF":
            out_glb.write_bytes(payload)
            return [out_glb]
        if "json" in ctype or payload[:1] == b"{":
            meta = json.loads(payload.decode("utf-8"))
            url = meta.get("glb_url")
            if not url:
                raise RuntimeError(f"Image-to-3D service returned JSON without 'glb_url': {meta}")
            _validate_http_url(url)
            # Only forward Authorization to the same origin; pre-signed S3/GCS URLs reject extra auth headers.
            dl_headers = {"Authorization": f"Bearer {self.api_key}"} if (self.api_key and _same_origin(url, self.endpoint_url)) else {}
            dl_req = urllib.request.Request(url, headers=dl_headers)
            with _urlopen(dl_req, timeout=self.timeout_s) as dl_resp:
                glb_bytes = _read_bounded(dl_resp, _MAX_GLB_BYTES)
            if glb_bytes[:4] != b"glTF":
                raise RuntimeError("Downloaded Image-to-3D asset is not a valid binary glTF (.glb)")
            out_glb.write_bytes(glb_bytes)
            return [out_glb]
        raise RuntimeError(f"Unexpected response from Image-to-3D endpoint ({ctype}, {len(payload)} bytes)")


_MAX_JSON_BYTES = 16 * 1024 * 1024
_MAX_GLB_BYTES = 512 * 1024 * 1024


def _read_bounded(resp, max_bytes: int) -> bytes:
    try:
        data = resp.read(max_bytes + 1)
    except TypeError:
        data = resp.read()
    if len(data) > max_bytes:
        raise RuntimeError(f"Remote response exceeded maximum allowed size ({max_bytes} bytes)")
    return data


def _same_origin(url_a: str, url_b: str) -> bool:
    a, b = urllib.parse.urlparse(str(url_a)), urllib.parse.urlparse(str(url_b))
    return a.scheme.lower() == b.scheme.lower() and a.netloc.lower() == b.netloc.lower()


def _trusted_auth_target(url: str, base_url: str, *, allowed_suffixes: tuple[str, ...] = ()) -> None:
    _validate_http_url(url)
    if _same_origin(url, base_url):
        return
    a, b = urllib.parse.urlparse(str(url)), urllib.parse.urlparse(str(base_url))
    host = (a.hostname or "").lower()
    if a.scheme.lower() == "https" and b.scheme.lower() == "https" and any(
        host == suf.lstrip(".") or host.endswith(suf) for suf in allowed_suffixes
    ):
        return
    raise ValueError(f"Refusing to send credentials to untrusted origin {url!r} (expected {base_url!r})")


@functools.lru_cache(maxsize=4)
def _cached_ssl_context(cert_file: str | None, cert_dir: str | None):
    if cert_file or cert_dir:
        return ssl.create_default_context(cafile=cert_file or None, capath=cert_dir or None)
    cafile = None
    if sys.platform == "darwin" and Path("/etc/ssl/cert.pem").is_file():
        cafile = "/etc/ssl/cert.pem"
    else:
        try:
            import certifi
            cafile = certifi.where()
        except ImportError:
            cafile = None
    return ssl.create_default_context(cafile=cafile)


def _ssl_context():
    """Build an SSL context respecting SSL_CERT_FILE/SSL_CERT_DIR, falling back to macOS CA bundle or certifi."""
    return _cached_ssl_context(os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR"))


_ORIG_URLOPEN = urllib.request.urlopen


def _urlopen(req, *, timeout: float):
    fn = urllib.request.urlopen
    if fn is _ORIG_URLOPEN:
        return fn(req, timeout=timeout, context=_ssl_context())
    return fn(req, timeout=timeout)


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Refusing non-HTTP(S) remote URL: {url!r}")
    return str(url)


def _png_data_uri(cutout_png: Path) -> str:
    b64 = base64.b64encode(Path(cutout_png).read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _json_request(url: str, *, headers: dict[str, str], payload: dict | None = None,
                  method: str | None = None, timeout_s: float = 60.0) -> dict:
    _validate_http_url(url)
    req_headers = dict(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method or ("POST" if data is not None else "GET"))
    try:
        with _urlopen(req, timeout=max(1.0, float(timeout_s))) as resp:
            raw = _read_bounded(resp, _MAX_JSON_BYTES)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(4096).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        raise RuntimeError(f"HTTP {exc.code} from {url}: {detail or exc.reason}") from exc
    return json.loads(raw.decode("utf-8"))


def _download_glb(url: str, out_glb: Path, *, headers: dict[str, str] | None = None,
                  timeout_s: float = 180.0) -> Path:
    _validate_http_url(url)
    req = urllib.request.Request(url, headers=dict(headers or {}))
    with _urlopen(req, timeout=max(1.0, float(timeout_s))) as resp:
        glb_bytes = _read_bounded(resp, _MAX_GLB_BYTES)
    if glb_bytes[:4] != b"glTF":
        raise RuntimeError(f"Downloaded asset from {url} is not a valid binary glTF (.glb)")
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    out_glb.write_bytes(glb_bytes)
    return out_glb


def _remaining_timeout(deadline: float, cap_s: float = 60.0) -> float:
    rem = deadline - time.monotonic()
    if rem <= 0:
        raise TimeoutError("Cloud Image-to-3D request timed out")
    return min(cap_s, max(1.0, rem))


class FalImageTo3DProvider:
    """Async REST client for fal.ai Image-to-3D queue models (TRELLIS, Hunyuan3D-2, Hyper3D Rodin).

    Submits a cutout PNG as a data URI to ``https://queue.fal.run/{model_id}``, polls
    ``status_url`` until ``COMPLETED``, fetches ``response_url``, and downloads ``model_mesh.url``.
    """

    name = "fal_img23d"
    default_env_var = "FAL_KEY"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_id: str = "fal-ai/trellis",
        queue_base: str = "https://queue.fal.run",
        poll_interval_s: float = 2.0,
        timeout_s: float = 300.0,
        extra_params: dict | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.api_key = api_key if api_key is not None else os.environ.get(self.default_env_var)
        self.model_id = model_id.strip("/")
        self.queue_base = queue_base.rstrip("/")
        self.poll_interval_s = poll_interval_s
        self.timeout_s = timeout_s
        self.extra_params = dict(extra_params or {})
        self._sleep = sleep_fn

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]:
        if not self.api_key:
            raise RuntimeError(
                f"FalImageTo3DProvider requires an API key (set {self.default_env_var} or pass api_key=...)."
            )
        if cutout_png is None or not Path(cutout_png).is_file():
            raise ValueError(f"FalImageTo3DProvider requires an existing cutout_png for {part_name!r}")

        headers = {"Authorization": f"Key {self.api_key}"}
        data_uri = _png_data_uri(Path(cutout_png))
        model_l = self.model_id.lower()
        if "rodin" in model_l:
            payload = {"input_image_urls": [data_uri], **self.extra_params}
        elif "hunyuan" in model_l:
            payload = {"input_image_url": data_uri, **self.extra_params}
        else:
            payload = {"image_url": data_uri, **self.extra_params}
        if "seed" not in payload and round_idx > 1:
            payload["seed"] = 1000 + int(round_idx)

        deadline = time.monotonic() + self.timeout_s
        submit_url = f"{self.queue_base}/{self.model_id}"
        submitted = _json_request(submit_url, headers=headers, payload=payload, timeout_s=_remaining_timeout(deadline))
        status_url = submitted.get("status_url")
        response_url = submitted.get("response_url")
        if not status_url or not response_url:
            raise RuntimeError(f"Fal queue submit returned unexpected payload: {submitted}")
        _trusted_auth_target(status_url, self.queue_base, allowed_suffixes=(".fal.run", ".fal.ai"))
        _trusted_auth_target(response_url, self.queue_base, allowed_suffixes=(".fal.run", ".fal.ai"))

        while True:
            state = _json_request(status_url, headers=headers, timeout_s=_remaining_timeout(deadline))
            status = str(state.get("status", "")).upper()
            if status == "COMPLETED":
                break
            if status in ("FAILED", "CANCELLED", "ERROR"):
                raise RuntimeError(f"Fal Image-to-3D task failed for {part_name!r}: {state}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for Fal Image-to-3D task ({self.model_id}) after {self.timeout_s}s")
            self._sleep(min(self.poll_interval_s, max(0.0, deadline - time.monotonic())))

        result = _json_request(response_url, headers=headers, timeout_s=_remaining_timeout(deadline))
        mesh_obj = result.get("model_mesh") or result.get("model_file") or result.get("glb")
        glb_url = mesh_obj.get("url") if isinstance(mesh_obj, dict) else (mesh_obj if isinstance(mesh_obj, str) else None)
        if not glb_url:
            glb_url = result.get("glb_url")
        if not glb_url:
            raise RuntimeError(f"Fal response missing model_mesh.url for {part_name!r}: {result}")

        out_glb = Path(output_dir) / f"{part_name}_fal_r{round_idx}.glb"
        return [_download_glb(glb_url, out_glb, timeout_s=_remaining_timeout(deadline, cap_s=self.timeout_s))]


class TripoImageTo3DProvider:
    """Async REST client for Tripo3D v3 (default) and legacy v2 Image-to-3D APIs.

    Uploads ``cutout_png`` via ``POST /files`` to obtain a ``file_token``, submits
    ``POST /generation/image-to-model`` with PBR textures enabled, polls ``GET /tasks/{task_id}``
    until ``status == 'success'``, and downloads ``output.model_url``.
    """

    name = "tripo_img23d"
    default_env_var = "TRIPO_API_KEY"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "v3.1-20260211",
        api_base: str = "https://openapi.tripo3d.ai/v3",
        pbr: bool = True,
        texture: bool = True,
        poll_interval_s: float = 2.0,
        timeout_s: float = 300.0,
        extra_params: dict | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.api_key = api_key if api_key is not None else os.environ.get(self.default_env_var)
        self.model = model
        self.api_base = api_base.rstrip("/")
        self.pbr = pbr
        self.texture = texture
        self.poll_interval_s = poll_interval_s
        self.timeout_s = timeout_s
        self.extra_params = dict(extra_params or {})
        self._sleep = sleep_fn

    def _check_tripo_response(self, payload: dict, stage: str):
        code = payload.get("code")
        if isinstance(code, int) and code != 0:
            msg = payload.get("message") or payload.get("suggestion") or payload
            raise RuntimeError(f"Tripo API error during {stage} (code={code}): {msg}")

    def _is_v2(self) -> bool:
        return self.api_base.endswith("/v2") or "/v2/" in self.api_base

    def _upload_file(self, cutout_png: Path, headers: dict[str, str], deadline: float) -> str:
        body, content_type = _encode_multipart(
            {}, [("file", cutout_png.name, "image/png", cutout_png.read_bytes())]
        )
        up_headers = {**headers, "Content-Type": content_type}
        upload_url = f"{self.api_base}/upload" if self._is_v2() else f"{self.api_base}/files"
        _validate_http_url(upload_url)
        req = urllib.request.Request(upload_url, data=body, headers=up_headers, method="POST")
        try:
            with _urlopen(req, timeout=_remaining_timeout(deadline)) as resp:
                payload = json.loads(_read_bounded(resp, _MAX_JSON_BYTES).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(4096).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            raise RuntimeError(f"HTTP {exc.code} from {upload_url}: {detail or exc.reason}") from exc
        self._check_tripo_response(payload, "file upload")
        data = payload.get("data") or payload
        token = data.get("file_token") or data.get("image_token")
        if not token:
            raise RuntimeError(f"Tripo file upload did not return file_token: {payload}")
        return str(token)

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]:
        if not self.api_key:
            raise RuntimeError(
                f"TripoImageTo3DProvider requires an API key (set {self.default_env_var} or pass api_key=...)."
            )
        if cutout_png is None or not Path(cutout_png).is_file():
            raise ValueError(f"TripoImageTo3DProvider requires an existing cutout_png for {part_name!r}")

        deadline = time.monotonic() + self.timeout_s
        headers = {"Authorization": f"Bearer {self.api_key}"}
        file_token = self._upload_file(Path(cutout_png), headers, deadline)

        is_v2 = self._is_v2()
        if is_v2:
            submit_url = f"{self.api_base}/task"
            body = dict(
                type="image_to_model",
                file=dict(type="png", file_token=file_token),
                model_version=self.model,
                texture=self.texture,
                pbr=self.pbr,
                **self.extra_params,
            )
        else:
            submit_url = f"{self.api_base}/generation/image-to-model"
            body = dict(
                input=file_token,
                model=self.model,
                texture=self.texture,
                pbr=self.pbr,
                **self.extra_params,
            )
        if "model_seed" not in body and round_idx > 1:
            body["model_seed"] = 1000 + int(round_idx)

        created = _json_request(submit_url, headers=headers, payload=body, timeout_s=_remaining_timeout(deadline))
        self._check_tripo_response(created, "task submit")
        task_id = (created.get("data") or created).get("task_id")
        if not task_id:
            raise RuntimeError(f"Tripo task submission did not return task_id: {created}")

        safe_id = urllib.parse.quote(str(task_id), safe="")
        poll_url = f"{self.api_base}/task/{safe_id}" if is_v2 else f"{self.api_base}/tasks/{safe_id}"
        while True:
            polled = _json_request(poll_url, headers=headers, timeout_s=_remaining_timeout(deadline))
            self._check_tripo_response(polled, f"poll {task_id}")
            data = polled.get("data") or polled
            status = str(data.get("status", "")).lower()
            if status == "success":
                break
            if status in ("failed", "cancelled", "banned", "expired"):
                raise RuntimeError(f"Tripo Image-to-3D task {task_id} failed for {part_name!r}: {data}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for Tripo task {task_id} after {self.timeout_s}s")
            self._sleep(min(self.poll_interval_s, max(0.0, deadline - time.monotonic())))

        output = data.get("output") or {}
        glb_url = output.get("model_url") or output.get("pbr_model") or output.get("model") or output.get("base_model")
        if isinstance(glb_url, dict):
            glb_url = glb_url.get("url")
        if not glb_url:
            raise RuntimeError(f"Tripo task {task_id} succeeded without a model URL: {data}")

        out_glb = Path(output_dir) / f"{part_name}_tripo_r{round_idx}.glb"
        return [_download_glb(glb_url, out_glb, timeout_s=_remaining_timeout(deadline, cap_s=self.timeout_s))]


def _discover_multiview_cutouts(cutout_png: Path, *, max_images: int = 4) -> list[Path]:
    """Return up to ``max_images`` multi-view cutout PNGs starting with ``cutout_png``.

    Discovers sibling ``<Part>_cutouts.json`` manifests or ``<Part>_cutout_v{1..3}.png`` files
    emitted by ``auto-select``.
    """
    primary = Path(cutout_png).resolve()
    paths: list[Path] = [primary]
    stem = primary.stem
    base_name = stem[:-len("_cutout")] if stem.endswith("_cutout") else stem
    manifest = primary.parent / f"{base_name}_cutouts.json"
    if manifest.is_file():
        try:
            meta = json.loads(manifest.read_text())
            for item in meta.get("cutouts", []):
                rel = item.get("path") if isinstance(item, dict) else None
                if rel:
                    cand = (primary.parent / rel).resolve()
                    if cand.is_file() and cand not in paths:
                        paths.append(cand)
        except (OSError, ValueError, TypeError):
            pass
    for sib in sorted(primary.parent.glob(f"{stem}_v*.png")):
        cand = sib.resolve()
        if cand.is_file() and cand not in paths:
            paths.append(cand)
    return paths[:max_images]


class MeshyImageTo3DProvider:
    """Async REST client for Meshy OpenAPI v1 Image-to-3D & Multi-Image-to-3D.

    Automatically uses ``POST /multi-image-to-3d`` when 2-4 sibling multi-view cutouts exist
    beside ``cutout_png`` (falling back to single-image ``/image-to-3d`` when only 1 view is
    available or if the remote endpoint declines multi-image).
    """

    name = "meshy_img23d"
    default_env_var = "MESHY_API_KEY"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        ai_model: str = "meshy-6-lite",
        api_base: str = "https://api.meshy.ai/openapi/v1",
        should_remesh: bool = True,
        target_polycount: int | None = 6000,
        should_texture: bool = True,
        enable_pbr: bool = True,
        use_multi_image: bool = True,
        poll_interval_s: float = 2.0,
        timeout_s: float = 360.0,
        extra_params: dict | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.api_key = api_key if api_key is not None else os.environ.get(self.default_env_var)
        self.ai_model = ai_model
        self.api_base = api_base.rstrip("/")
        self.should_remesh = should_remesh
        self.target_polycount = target_polycount
        self.should_texture = should_texture
        self.enable_pbr = enable_pbr
        self.use_multi_image = use_multi_image
        self.poll_interval_s = poll_interval_s
        self.timeout_s = timeout_s
        self.extra_params = dict(extra_params or {})
        self._sleep = sleep_fn

    def generate(self, part_name: str, brief_json: Path, *, cutout_png: Path | None = None,
                 output_dir: Path, feedback_json: Path | None = None, round_idx: int = 1) -> list[Path]:
        if not self.api_key:
            raise RuntimeError(
                f"MeshyImageTo3DProvider requires an API key (set {self.default_env_var} or pass api_key=...)."
            )
        if cutout_png is None or not Path(cutout_png).is_file():
            raise ValueError(f"MeshyImageTo3DProvider requires an existing cutout_png for {part_name!r}")

        headers = {"Authorization": f"Bearer {self.api_key}"}
        cutout_paths = _discover_multiview_cutouts(Path(cutout_png), max_images=4) if self.use_multi_image else [Path(cutout_png)]
        multi = len(cutout_paths) >= 2
        common = dict(
            ai_model=self.ai_model,
            should_remesh=self.should_remesh,
            should_texture=self.should_texture,
            enable_pbr=self.enable_pbr,
            **self.extra_params,
        )
        if self.target_polycount is not None and "target_polycount" not in common:
            common["target_polycount"] = int(self.target_polycount)

        deadline = time.monotonic() + self.timeout_s
        endpoint = "multi-image-to-3d" if multi else "image-to-3d"
        if multi:
            payload = dict(image_urls=[_png_data_uri(p) for p in cutout_paths], **common)
        else:
            payload = dict(image_url=_png_data_uri(cutout_paths[0]), **common)

        submit_url = f"{self.api_base}/{endpoint}"
        try:
            created = _json_request(submit_url, headers=headers, payload=payload, timeout_s=_remaining_timeout(deadline))
        except (urllib.error.HTTPError, RuntimeError) as exc:
            http_err = exc if isinstance(exc, urllib.error.HTTPError) else exc.__cause__
            if multi and isinstance(http_err, urllib.error.HTTPError) and http_err.code in (400, 404, 422):
                endpoint = "image-to-3d"
                submit_url = f"{self.api_base}/{endpoint}"
                payload = dict(image_url=_png_data_uri(cutout_paths[0]), **common)
                created = _json_request(submit_url, headers=headers, payload=payload, timeout_s=_remaining_timeout(deadline))
            else:
                raise
        task_id = created.get("result") or created.get("id")
        if not task_id:
            raise RuntimeError(f"Meshy task submission did not return task ID: {created}")

        safe_id = urllib.parse.quote(str(task_id), safe="")
        poll_url = f"{self.api_base}/{endpoint}/{safe_id}"
        while True:
            data = _json_request(poll_url, headers=headers, timeout_s=_remaining_timeout(deadline))
            status = str(data.get("status", "")).upper()
            if status == "SUCCEEDED":
                break
            if status in ("FAILED", "EXPIRED", "CANCELED", "CANCELLED"):
                raise RuntimeError(f"Meshy Image-to-3D task {task_id} failed for {part_name!r}: {data}")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Timed out waiting for Meshy task {task_id} after {self.timeout_s}s")
            self._sleep(min(self.poll_interval_s, max(0.0, deadline - time.monotonic())))

        model_urls = (data.get("output") or {}).get("model_urls") or data.get("model_urls") or {}
        glb_url = model_urls.get("glb")
        if not glb_url:
            raise RuntimeError(f"Meshy task {task_id} succeeded without model_urls.glb: {data}")

        out_glb = Path(output_dir) / f"{part_name}_meshy_r{round_idx}.glb"
        return [_download_glb(glb_url, out_glb, timeout_s=_remaining_timeout(deadline, cap_s=self.timeout_s))]


CLOUD_PROVIDERS = {
    "fal": (FalImageTo3DProvider, "FAL_KEY"),
    "tripo": (TripoImageTo3DProvider, "TRIPO_API_KEY"),
    "meshy": (MeshyImageTo3DProvider, "MESHY_API_KEY"),
}


def build_cloud_provider(
    provider_name: str,
    *,
    api_key: str | None = None,
    api_key_env: str | None = None,
    model: str | None = None,
    target_polycount: int | None = None,
    **kwargs,
) -> CandidateProvider:
    """Instantiate a native cloud Image-to-3D provider ('fal', 'tripo', or 'meshy')."""
    key = provider_name.strip().lower()
    if key not in CLOUD_PROVIDERS:
        raise ValueError(f"Unknown cloud Image-to-3D provider {provider_name!r}; expected one of {sorted(CLOUD_PROVIDERS)}")
    cls, default_env = CLOUD_PROVIDERS[key]
    resolved_key = api_key if api_key is not None else os.environ.get(api_key_env or default_env)
    if model:
        if key == "fal":
            kwargs["model_id"] = model
        elif key == "tripo":
            kwargs["model"] = model
        elif key == "meshy":
            kwargs["ai_model"] = model
    if target_polycount is not None:
        if key == "meshy":
            kwargs["target_polycount"] = int(target_polycount)
        elif key == "tripo":
            kwargs.setdefault("extra_params", {})["face_limit"] = int(target_polycount)
    return cls(api_key=resolved_key, **kwargs)


def collect_candidates(
    providers: Sequence[CandidateProvider],
    part_name: str,
    brief_json: str | Path,
    *,
    cutout_png: str | Path | None = None,
    output_dir: str | Path,
    feedback_json: Path | None = None,
    round_idx: int = 1,
) -> dict[str, list[Path]]:
    """Run all configured providers and return an extra_candidates mapping for upgrade_room."""
    brief_path = Path(brief_json)
    cutout_path = None if cutout_png is None else Path(cutout_png)
    out_root = Path(output_dir)
    found: list[Path] = []
    for idx, provider in enumerate(providers):
        sub = out_root / f"{idx:02d}_{provider.name}"
        options = dict(feedback_json=feedback_json, round_idx=round_idx)
        try:
            params = inspect.signature(provider.generate).parameters
        except (TypeError, ValueError):
            # Some extension callables expose only the original provider protocol.
            params = {}
        if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            options = {k: v for k, v in options.items() if k in params and
                       params[k].kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)}
        for path in provider.generate(part_name, brief_path, cutout_png=cutout_path, output_dir=sub, **options):
            p = Path(path)
            if p.is_file() and p not in found:
                found.append(p)
    return {part_name: found} if found else {}

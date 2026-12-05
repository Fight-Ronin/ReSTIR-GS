"""Pluggable external 3D candidate providers (asset library, CLI/Blender scripts, HTTP Image-to-3D).

Every provider consumes a PlayLatch PartBrief JSON (+ optional best-view RGBA cutout PNG)
and emits standard glTF 2.0 `.glb` paths ready for `upgrade-room --candidate PART=PATH.glb`.
"""
from collections.abc import Sequence
import inspect
import json
import os
from pathlib import Path
import shlex
import subprocess
from typing import Protocol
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
        req = urllib.request.Request(self.endpoint_url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            payload = resp.read()
            ctype = (resp.headers.get("Content-Type") or "").lower()

        out_glb = output_dir / f"{part_name}_img23d.glb"
        if payload[:4] == b"glTF":
            out_glb.write_bytes(payload)
            return [out_glb]
        if "json" in ctype or payload[:1] == b"{":
            meta = json.loads(payload.decode("utf-8"))
            url = meta.get("glb_url")
            if not url:
                raise RuntimeError(f"Image-to-3D service returned JSON without 'glb_url': {meta}")
            dl_headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            dl_req = urllib.request.Request(url, headers=dl_headers)
            with urllib.request.urlopen(dl_req, timeout=self.timeout_s) as dl_resp:
                glb_bytes = dl_resp.read()
            if glb_bytes[:4] != b"glTF":
                raise RuntimeError("Downloaded Image-to-3D asset is not a valid binary glTF (.glb)")
            out_glb.write_bytes(glb_bytes)
            return [out_glb]
        raise RuntimeError(f"Unexpected response from Image-to-3D endpoint ({ctype}, {len(payload)} bytes)")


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

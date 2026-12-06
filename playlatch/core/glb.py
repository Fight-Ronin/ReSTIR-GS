"""Read and extend embedded glTF 2.0 binary assets."""
import hashlib
import json
import os
from pathlib import Path
import struct
from tempfile import NamedTemporaryFile

import numpy as np


_COMPONENT_DTYPES = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_TYPE_DIMS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


def load_glb(path):
    raw = Path(path).read_bytes()
    if len(raw) < 28:
        raise ValueError("Expected an embedded binary glTF 2.0 asset")
    magic, version, total, length, kind = struct.unpack_from("<4sIII4s", raw)
    if (magic, version, total, kind) != (b"glTF", 2, len(raw), b"JSON") or length > len(raw)-28:
        raise ValueError("Invalid binary glTF header")
    binary_size, kind = struct.unpack_from("<I4s", raw, 20+length)
    if kind != b"BIN\0" or 28+length+binary_size != len(raw):
        raise ValueError("Expected a single embedded binary buffer")
    doc = json.loads(raw[20:20+length])
    if len(doc["buffers"]) != 1 or "uri" in doc["buffers"][0] or any(
        "uri" in image and not image["uri"].startswith("data:") for image in doc.get("images", [])
    ):
        raise ValueError("Pack external buffers and images into the input GLB")
    return doc, bytearray(raw[28+length:])


def array(doc, binary, index):
    acc = doc["accessors"][index]
    dtype = np.dtype(_COMPONENT_DTYPES[acc["componentType"]])
    dim = _TYPE_DIMS[acc["type"]]
    count = int(acc["count"])
    if "bufferView" not in acc:
        out = np.zeros((count, dim), dtype=dtype)
    else:
        view = doc["bufferViews"][acc["bufferView"]]
        offset = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = view.get("byteStride")
        elem_bytes = dtype.itemsize * dim
        if count == 0:
            out = np.empty((0, dim), dtype=dtype)
        elif stride and stride != elem_bytes:
            if stride < elem_bytes:
                raise ValueError(f"Invalid glTF bufferView byteStride {stride} < {elem_bytes}")
            raw_bytes = memoryview(binary)[offset:offset + (count - 1) * stride + elem_bytes]
            strided = np.lib.stride_tricks.as_strided(
                np.frombuffer(raw_bytes, dtype=np.uint8),
                shape=(count, elem_bytes),
                strides=(stride, 1),
            )
            out = np.ascontiguousarray(strided).view(dtype).reshape(count, dim).copy()
        else:
            out = np.frombuffer(binary, dtype, count * dim, offset).reshape(count, dim).copy()
    if acc.get("normalized"):
        ctype = acc["componentType"]
        if ctype == 5121:
            out = out.astype(np.float32) / 255.0
        elif ctype == 5123:
            out = out.astype(np.float32) / 65535.0
        elif ctype == 5120:
            out = np.maximum(out.astype(np.float32) / 127.0, -1.0)
        elif ctype == 5122:
            out = np.maximum(out.astype(np.float32) / 32767.0, -1.0)
    return out


def append_bytes(doc, binary, payload):
    binary.extend(bytes(-len(binary) % 4))
    doc["bufferViews"].append(dict(buffer=0, byteOffset=len(binary), byteLength=len(payload)))
    binary.extend(payload)
    return len(doc["bufferViews"]) - 1


def append_array(doc, binary, values, kind, component, target):
    binary.extend(bytes(-len(binary) % 4))
    values = np.ascontiguousarray(values)
    view = dict(buffer=0, byteOffset=len(binary), byteLength=values.nbytes, target=target)
    acc = dict(bufferView=len(doc["bufferViews"]), count=len(values), componentType=component, type=kind)
    doc["bufferViews"].append(view)
    doc["accessors"].append(acc)
    binary.extend(values.tobytes())
    return len(doc["accessors"])-1


def save_glb(path, doc, binary):
    dest = Path(path)
    doc["buffers"][0]["byteLength"] = len(binary)
    header = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    header += b" " * (-len(header) % 4)
    bin_pad = bytes(-len(binary) % 4)
    bin_len = len(binary) + len(bin_pad)
    size = 28 + len(header) + bin_len
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with NamedTemporaryFile(dir=dest.parent, prefix=".glb-", suffix=".tmp", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(struct.pack("<4sIII4s", b"glTF", 2, size, len(header), b"JSON"))
            tmp.write(header)
            tmp.write(struct.pack("<I4s", bin_len, b"BIN\0"))
            tmp.write(binary)
            if bin_pad:
                tmp.write(bin_pad)
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def srgb_to_linear(srgb):
    x = srgb.astype(float)/255
    return np.where(x <= 0.04045, x/12.92, ((x+0.055)/1.055)**2.4)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

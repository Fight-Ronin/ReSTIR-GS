"""Read and extend embedded glTF 2.0 binary assets."""
import hashlib
import json
import struct

import numpy as np


def load_glb(path):
    raw = path.read_bytes()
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
    view = doc["bufferViews"][acc["bufferView"]]
    dtype = {5123: "<u2", 5125: "<u4", 5126: "<f4"}[acc["componentType"]]
    dim = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc["type"]]
    return np.frombuffer(binary, dtype, acc["count"]*dim,
                         view.get("byteOffset", 0)+acc.get("byteOffset", 0)).reshape(-1, dim).copy()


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
    doc["buffers"][0]["byteLength"] = len(binary)
    header = json.dumps(doc, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    binary.extend(bytes(-len(binary) % 4))
    size = 28 + len(header) + len(binary)
    path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, size, len(header), b"JSON") + header
                     + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def srgb_to_linear(srgb):
    x = srgb.astype(float)/255
    return np.where(x <= 0.04045, x/12.92, ((x+0.055)/1.055)**2.4)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

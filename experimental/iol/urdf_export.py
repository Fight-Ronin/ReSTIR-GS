"""Export a URDF visual tree and portable IOL controller as a self-contained GLB."""
import argparse
from collections import defaultdict
from copy import deepcopy
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image
import trimesh
from scipy.spatial.transform import Rotation

from playlatch.core import glb
from .iol_contract import revolute_lock_cabinet_bundle, toaster_cycle_bundle, validate_iol_bundle


Z_TO_Y = np.array([[1., 0., 0.], [0., 0., 1.], [0., -1., 0.]])
PRESETS = {"cabinet": revolute_lock_cabinet_bundle, "toaster": toaster_cycle_bundle}


def _vector(text, length):
    values = np.array([float(x) for x in text.split()])
    if values.shape != (length,) or not np.isfinite(values).all():
        raise ValueError(f"Expected {length} finite coordinates, got {text!r}")
    return values


def _origin(element, basis):
    attrs = element.attrib if element is not None else {}
    result = np.eye(4)
    rpy = _vector(attrs.get("rpy", "0 0 0"), 3)
    result[:3, :3] = basis @ Rotation.from_euler("xyz", rpy).as_matrix() @ basis.T
    result[:3, 3] = basis @ _vector(attrs.get("xyz", "0 0 0"), 3)
    return result


def _indexed(elements):
    by_name = {}
    for element in elements:
        name = element.attrib["name"]
        if not name or name in by_name:
            raise ValueError(f"Empty or duplicate URDF name {name!r}")
        by_name[name] = element
    return by_name


def _joint_tree(robot, links, basis):
    children = defaultdict(list)
    parents = set()
    movable = {}
    for name, joint in _indexed(robot.findall("joint")).items():
        parent = joint.find("parent").attrib["link"]
        child = joint.find("child").attrib["link"]
        if parent not in links or child not in links or child in parents:
            raise ValueError(f"Invalid parent or child on joint {name!r}")
        parents.add(child)
        kind = joint.attrib["type"]
        if kind not in ("fixed", "revolute", "continuous", "prismatic"):
            raise ValueError(f"Unsupported joint type {kind!r}")
        fixed = kind == "fixed"
        children[parent].append((child, _origin(joint.find("origin"), basis), None if fixed else name))
        if fixed:
            continue
        axis = joint.find("axis")
        coords = _vector("1 0 0" if axis is None else axis.attrib["xyz"], 3)
        limit = joint.find("limit")
        if kind == "continuous":
            limits = [-math.pi, math.pi]
        elif limit is not None:
            limits = [float(limit.get(key, 0)) for key in ("lower", "upper")]
        else:
            raise ValueError(f"Missing limits for {kind} joint {name!r}")
        movable[name] = dict(name=name, node=child, axis=(basis @ coords).tolist(), limit=limits,
                             type="revolute" if kind == "continuous" else kind)
    roots = links.keys() - parents
    if len(roots) != 1:
        raise ValueError("Expected a URDF tree with one root link")
    return roots.pop(), children, movable


def _bind(name, movable, bundle, preset):
    if preset is not None:
        if bundle is not None or preset not in PRESETS:
            raise ValueError("Choose one IOL bundle or one known preset")
        bundle = PRESETS[preset]()
    if bundle is None:
        bundle = dict(schema_version=1, name=name, joints=list(movable.values()), aps={},
                      controller=None, relations=[])
    else:
        bundle = deepcopy(bundle)
        bound = set()
        for joint in bundle["joints"]:
            key = joint["name"]
            if key not in movable:
                raise ValueError(f"IOL joint {key!r} has no movable URDF joint")
            joint.update({field: movable[key][field] for field in ("node", "type", "axis")})
            bound.add(key)
        bundle["joints"].extend(j for k, j in movable.items() if k not in bound)
    return validate_iol_bundle(bundle)


def _asset_path(filename, directory):
    if filename.startswith("package://"):
        package, _, relative = filename.removeprefix("package://").partition("/")
        for parent in (directory, *directory.parents):
            if parent.name == package:
                return parent / relative
        raise ValueError(f"Cannot locate mesh package {package!r} for {filename!r}")
    return directory / filename.removeprefix("file://")


def _parts(geometry, directory):
    """Yield source meshes and their affine transforms into the visual frame."""
    tag, attrs = geometry.tag, geometry.attrib
    if tag == "mesh":
        path = _asset_path(attrs["filename"], directory)
        scale = _vector(attrs.get("scale", "1 1 1"), 3)
        if np.any(scale == 0):
            raise ValueError(f"Mesh scale is singular for {path}")
        scene = trimesh.load(path, force="scene")
        if not scene.graph.nodes_geometry:
            raise ValueError(f"No geometry in {path}")
        for node in scene.graph.nodes_geometry:
            transform, key = scene.graph[node]
            mesh = scene.geometry[key]
            yield mesh, np.diag([*scale, 1]) @ transform
        return
    if tag == "box":
        mesh = trimesh.creation.box(extents=_vector(attrs["size"], 3))
        mesh.unmerge_vertices()  # Keep the six faces flat shaded.
    elif tag == "cylinder":
        mesh = trimesh.creation.cylinder(radius=float(attrs["radius"]), height=float(attrs["length"]))
    elif tag == "sphere":
        mesh = trimesh.creation.icosphere(radius=float(attrs["radius"]))
    else:
        raise ValueError(f"Unsupported visual geometry {tag!r}")
    yield mesh, np.eye(4)


def _visual_material(material, definitions, directory):
    if material is None:
        return None, None
    definition = definitions.get(material.get("name"), material)
    color = material.find("color")
    if color is None:
        color = definition.find("color")
    rgba = _vector(color.attrib["rgba"], 4).tolist() if color is not None else None
    texture = material.find("texture")
    if texture is None:
        texture = definition.find("texture")
    image = None
    if texture is not None:
        with Image.open(_asset_path(texture.attrib["filename"], directory)) as source:
            image = source.convert("RGBA")
    return rgba, image


class _Asset:
    def __init__(self):
        self.doc = dict(asset={"version": "2.0"}, scene=0, scenes=[{"nodes": [0]}], nodes=[],
                        meshes=[], materials=[], buffers=[{}], bufferViews=[], accessors=[])
        self.binary = bytearray()
        self.images = {}
        self.materials = {}
        self.min_y = math.inf
        self.triangles = 0
        self.vertices = 0

    def node(self, name, parent, pose, joint=None):
        node = dict(name=name, translation=pose[:3, 3].tolist(),
                    rotation=Rotation.from_matrix(pose[:3, :3]).as_quat().tolist())
        if joint is not None:
            node["extras"] = {"iol_joint": joint}
        index = len(self.doc["nodes"])
        self.doc["nodes"].append(node)
        if parent is not None:
            self.doc["nodes"][parent].setdefault("children", []).append(index)
        return index

    def texture(self, image):
        pixels = image.convert("RGBA")
        key = (pixels.size, hashlib.sha256(pixels.tobytes()).digest())
        if key in self.images:
            return self.images[key]
        stream = BytesIO()
        pixels.save(stream, format="PNG")
        index = len(self.images)
        view = glb.append_bytes(self.doc, self.binary, stream.getvalue())
        self.doc.setdefault("images", []).append(dict(bufferView=view, mimeType="image/png"))
        self.doc.setdefault("textures", []).append(dict(source=index))
        self.images[key] = (index, pixels.getchannel("A").getextrema()[0] < 255)
        return self.images[key]

    def material(self, source, visual_material):
        rgba, urdf_image = visual_material
        image = getattr(source, "baseColorTexture", None)
        if image is None:
            image = getattr(source, "image", None)
        if image is None:
            image = urdf_image
        texture = None
        transparent = False
        if image is not None:
            texture, transparent = self.texture(image)
            rgba = [1., 1., 1., 1.]
        elif rgba is None:
            color = np.asarray(getattr(source, "main_color", [200, 200, 200, 255]))
            rgba = [*glb.srgb_to_linear(color[:3]), color[3] / 255.]
        key = (tuple(rgba), texture)
        if key not in self.materials:
            pbr = dict(baseColorFactor=rgba, metallicFactor=0., roughnessFactor=.72)
            if texture is not None:
                pbr["baseColorTexture"] = {"index": texture}
            material = dict(pbrMetallicRoughness=pbr, doubleSided=True)
            if rgba[3] < 1 or transparent:
                material["alphaMode"] = "BLEND"
            self.materials[key] = len(self.doc["materials"])
            self.doc["materials"].append(material)
        return self.materials[key]

    def array(self, values, kind):
        return glb.append_array(self.doc, self.binary, np.asarray(values, dtype="<f4"), kind, 5126, 34962)

    def primitives(self, mesh, affine, basis, world, visual_material):
        linear = basis @ affine[:3, :3]
        positions = (mesh.vertices @ linear.T + basis @ affine[:3, 3]).astype("<f4")
        normals = mesh.vertex_normals @ np.linalg.inv(linear)
        lengths = np.linalg.norm(normals, axis=1, keepdims=True)
        normals /= np.where(lengths == 0, 1., lengths)
        normals[lengths[:, 0] == 0] = [0, 1, 0]
        attrs = dict(POSITION=self.array(positions, "VEC3"), NORMAL=self.array(normals, "VEC3"))
        self.doc["accessors"][attrs["POSITION"]].update(min=positions.min(0).tolist(),
                                                        max=positions.max(0).tolist())
        self.min_y = min(self.min_y, float((positions @ world[1, :3]).min() + world[1, 3]))
        uv = getattr(mesh.visual, "uv", None)
        if uv is not None:
            uv = uv.copy()
            uv[:, 1] = 1. - uv[:, 1]
            attrs["TEXCOORD_0"] = self.array(uv, "VEC2")

        faces = mesh.faces[:, ::-1] if np.linalg.det(linear) < 0 else mesh.faces
        self.vertices += len(positions)
        self.triangles += len(faces)
        material = getattr(mesh.visual, "material", None)
        groups = [(faces, material)]
        if isinstance(material, trimesh.visual.material.MultiMaterial):
            ids = mesh.visual.face_materials
            groups = [(faces[ids == i], material.get(i)) for i in np.unique(ids)]
        primitives = []
        for triangles, source in groups:
            indices = glb.append_array(self.doc, self.binary, triangles.flatten().astype("<u4"),
                                       "SCALAR", 5125, 34963)
            primitives.append(dict(attributes=attrs, indices=indices, material=self.material(source, visual_material)))
        return primitives


def import_urdf_to_glb(urdf_path, output_glb, *, iol_bundle=None, iol_preset=None,
                       scale=1.0, root_name=None, ground=False, up_axis="z") -> dict:
    """Write a standalone articulated GLB and return geometry and packaging counts."""
    path = Path(urdf_path).resolve()
    robot = ET.parse(path).getroot()
    if robot.tag != "robot" or up_axis not in ("z", "y") or not math.isfinite(scale) or scale <= 0:
        raise ValueError("Expected a URDF robot, z/y up axis and a positive finite root scale")
    basis = Z_TO_Y if up_axis == "z" else np.eye(3)
    links = _indexed(robot.findall("link"))
    materials = _indexed(robot.findall("material"))
    root_link, children, movable = _joint_tree(robot, links, basis)
    name = root_name or robot.get("name") or path.stem
    bundle = _bind(name, movable, iol_bundle, iol_preset)
    asset = _Asset()
    root = asset.node(name, None, np.eye(4))
    doc = asset.doc
    doc["nodes"][root]["extras"] = dict(part_id=name, physics_mode="articulated", playlatch_iol=bundle)
    visited = set()
    reserved = set(links) | {name}

    def visit(link_name, parent, pose, parent_world, joint):
        visited.add(link_name)
        link = links[link_name]
        visuals = link.findall("visual")
        # Fold empty fixed frames into their children, preserving movable pivots.
        if joint is None and not visuals and len(link) == 0:
            for child, origin, driver in children[link_name]:
                visit(child, parent, pose @ origin, parent_world, driver)
            return
        index = asset.node(link_name, parent, pose, joint)
        world = parent_world @ pose
        for i, visual in enumerate(visuals):
            origin = _origin(visual.find("origin"), basis)
            geometry, = visual.find("geometry")
            mesh_name = f"{link_name}_visual_{i}"
            while mesh_name in reserved:
                mesh_name += "_"
            reserved.add(mesh_name)
            mesh_node = asset.node(mesh_name, index, origin, joint)
            primitives = []
            material = _visual_material(visual.find("material"), materials, path.parent)
            for mesh, affine in _parts(geometry, path.parent):
                primitives.extend(asset.primitives(mesh, affine, basis, world @ origin, material))
            doc["nodes"][mesh_node]["mesh"] = len(doc["meshes"])
            doc["meshes"].append(dict(name=mesh_name, primitives=primitives))
        for child, origin, driver in children[link_name]:
            visit(child, index, origin, world, driver or joint)

    visit(root_link, root, np.eye(4), np.eye(4), None)
    if visited != links.keys() or not doc["meshes"]:
        raise ValueError("Expected one connected URDF tree containing visual geometry")
    if ground:
        doc["nodes"][root]["translation"] = [0., -asset.min_y * scale, 0.]
    if scale != 1.:
        doc["nodes"][root]["scale"] = [scale] * 3
    output = Path(output_glb)
    glb.save_glb(output, doc, asset.binary)
    return dict(nodes=len(doc["nodes"]), joints=len(bundle["joints"]), meshes=len(doc["meshes"]),
                primitives=sum(len(m["primitives"]) for m in doc["meshes"]), vertices=asset.vertices,
                triangles=asset.triangles, materials=len(asset.materials), images=len(asset.images),
                bytes=output.stat().st_size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urdf_path", type=Path)
    parser.add_argument("output_glb", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--iol-json", type=Path)
    group.add_argument("--iol-preset", choices=PRESETS)
    parser.add_argument("--scale", type=float, default=1.)
    parser.add_argument("--name")
    parser.add_argument("--ground", action="store_true")
    parser.add_argument("--up-axis", choices=("z", "y"), default="z")
    args = parser.parse_args()
    bundle = json.loads(args.iol_json.read_text()) if args.iol_json else None
    result = import_urdf_to_glb(args.urdf_path, args.output_glb, iol_bundle=bundle,
                                iol_preset=args.iol_preset, scale=args.scale, root_name=args.name,
                                ground=args.ground, up_axis=args.up_axis)
    print(json.dumps(result))


if __name__ == "__main__":
    main()

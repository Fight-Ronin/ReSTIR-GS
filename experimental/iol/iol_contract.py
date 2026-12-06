"""Portable JSON contract, reference simulator and glTF packaging for articulated assets."""
from collections import deque
from copy import deepcopy
from graphlib import TopologicalSorter
import math
import operator
from pathlib import Path

import numpy as np

from playlatch.core import glb


_COMPARISONS = {"<": operator.lt, "<=": operator.le, ">": operator.gt,
                ">=": operator.ge, "==": operator.eq, "!=": operator.ne}


def _fields(obj, required, optional=()):
    if not isinstance(obj, dict):
        raise TypeError("Expected an object")
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"Invalid fields: missing {missing}, unexpected {extra}")


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Expected a non-empty name, got {value!r}")
    return value


def _known(value, names):
    if _name(value) not in names:
        raise ValueError(f"Unknown name: {value!r}")
    return value


def _choice(value, options):
    if value not in options:
        raise ValueError(f"Expected one of {tuple(options)}, got {value!r}")
    return value


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise TypeError(f"Expected a number, got {value!r}")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError("Number too large") from exc
    if not math.isfinite(value):
        raise ValueError("Expected a finite number")
    return value


def _vector(value, size):
    if not isinstance(value, (tuple, list, np.ndarray)) or len(value) != size:
        raise ValueError(f"Expected a vector of length {size}")
    return [_number(x) for x in value]


def _boolean(value):
    if type(value) is not bool:
        raise TypeError("Expected a boolean")
    return value


def _list(value):
    if not isinstance(value, list):
        raise TypeError("Expected a list")
    return value


def _unique(names):
    if len(set(names)) != len(names):
        raise ValueError(f"Duplicate names in {names}")
    return names


def _joint(j):
    _fields(j, ("name", "node", "type", "axis", "limit"), ("pivot", "rest"))
    axis = _vector(j["axis"], 3)
    # Scale first so both subnormal and very large finite axes normalize correctly.
    scale = max(map(abs, axis))
    if not scale:
        raise ValueError("Expected a nonzero joint axis")
    axis = [x / scale for x in axis]
    length = math.hypot(*axis)
    lo, hi = _vector(j["limit"], 2)
    rest = _number(j.get("rest", max(lo, min(hi, 0.0))))
    if not lo <= rest <= hi:
        raise ValueError(f"Invalid rest or joint limits for {j['name']!r}")
    return dict(name=_name(j["name"]), node=_name(j["node"]),
                type=_choice(j["type"], ("revolute", "prismatic")),
                axis=[x / length for x in axis], pivot=_vector(j.get("pivot", [0, 0, 0]), 3),
                limit=[lo, hi], rest=rest)


def _expr(expr, joints, aps, refs):
    if not isinstance(expr, dict):
        raise TypeError("Expected a predicate object")
    if "ap" in expr:
        _fields(expr, ("ap",))
        ref = _known(expr["ap"], aps)
        refs.add(ref)
        return {"ap": ref}
    if "const" in expr:
        _fields(expr, ("const",))
        return {"const": _boolean(expr["const"])}
    op = expr.get("op")
    if op in _COMPARISONS:
        _fields(expr, ("op", "joint", "value"), ("field",))
        return dict(op=op, joint=_known(expr["joint"], joints),
                    field=_choice(expr.get("field", "q"), ("q", "qdot")), value=_number(expr["value"]))
    if op in ("and", "or"):
        _fields(expr, ("op", "args"))
        if not _list(expr["args"]):
            raise ValueError(f"{op} requires at least one argument")
        return dict(op=op, args=[_expr(arg, joints, aps, refs) for arg in expr["args"]])
    if op == "not":
        _fields(expr, ("op", "arg"))
        return dict(op=op, arg=_expr(expr["arg"], joints, aps, refs))
    if op in ("xor", "iff"):
        _fields(expr, ("op", "left", "right"))
        return dict(op=op, left=_expr(expr["left"], joints, aps, refs),
                    right=_expr(expr["right"], joints, aps, refs))
    raise ValueError(f"Unknown predicate operator: {op!r}")


def _int_key(key):
    if not isinstance(key, str) or str(int(key)) != key:
        raise ValueError(f"Expected decimal integer key, got {key!r}")
    return int(key)


def _controller(c, aps):
    if c is None:
        return None
    _fields(c, ("env_aps", "sys_aps", "init_state", "transitions"))
    env = _unique([_known(k, aps) for k in _list(c["env_aps"])])
    sys = _unique([_name(k) for k in _list(c["sys_aps"])])
    if set(env).intersection(sys):
        raise ValueError("Input and output names overlap")
    table = c["transitions"]
    if not isinstance(table, dict):
        raise TypeError("Expected a transition table")
    initial = c["init_state"]
    if type(initial) is not int or str(initial) not in table:
        raise ValueError("Unknown initial state")
    transitions = {}
    for key, row in table.items():
        _int_key(key)
        if not isinstance(row, dict) or len(row) != 1 << len(env):
            raise ValueError(f"Incomplete transition row for state {key}")
        result = {}
        for bits, pair in row.items():
            if not 0 <= _int_key(bits) < 1 << len(env):
                raise ValueError(f"Invalid environment mask {bits}")
            if len(_list(pair)) != 2:
                raise ValueError("Expected [next_state, sys_mask]")
            state, mask = pair
            if type(state) is not int or str(state) not in table:
                raise ValueError(f"Invalid next state {state!r}")
            if type(mask) is not int or not 0 <= mask < 1 << len(sys):
                raise ValueError(f"Invalid output mask {mask!r}")
            result[bits] = [state, mask]
        transitions[key] = result
    return dict(env_aps=env, sys_aps=sys, init_state=initial, transitions=transitions)


def _relation(rel, joints, aps):
    if not isinstance(rel, dict):
        raise TypeError("Expected a relation object")
    kind = _choice(rel.get("type"), ("freeze", "steady_velocity", "drive", "coupling"))
    base = ("name", "type", "when")
    if kind == "coupling":
        _fields(rel, (*base, "driver", "target", "scale", "offset"), ("clamp",))
        fields = dict(driver=_known(rel["driver"], joints), target=_known(rel["target"], joints),
                      scale=_number(rel["scale"]), offset=_number(rel["offset"]),
                      clamp=_boolean(rel.get("clamp", True)))
        if fields["target"] == fields["driver"]:
            raise ValueError("Coupling must target another joint")
    else:
        required = (*base, "joint")
        if kind != "freeze":
            required += ("velocity",)
        _fields(rel, required, ("target",) if kind == "steady_velocity" else ())
        fields = dict(joint=_known(rel["joint"], joints))
        if kind == "drive":
            law = rel["velocity"]
            _fields(law, ("kind", "v0", "a"))
            fields["velocity"] = dict(kind=_choice(law["kind"], ("affine",)),
                                      v0=_number(law["v0"]), a=_number(law["a"]))
        elif kind == "steady_velocity":
            fields["velocity"] = _number(rel["velocity"])
            if "target" in rel:
                fields["target"] = _number(rel["target"])
    return dict(name=_name(rel["name"]), type=kind,
                when=_expr(rel["when"], joints, aps, set()), **fields)


def validate_iol_bundle(bundle):
    """Return an independent canonical JSON object. AP definitions may refer forward."""
    _fields(bundle, ("schema_version", "name", "joints", "aps", "controller", "relations"))
    if type(bundle["schema_version"]) is not int or bundle["schema_version"] != 1:
        raise ValueError("Expected schema_version 1")
    joints = [_joint(j) for j in _list(bundle["joints"])]
    if not joints:
        raise ValueError("Expected at least one joint")
    names = set(_unique([j["name"] for j in joints]))
    aps = bundle["aps"]
    if not isinstance(aps, dict):
        raise TypeError("Expected an AP dictionary")
    predicates, dependencies = {}, {}
    for key, expr in aps.items():
        refs = set()
        predicates[_name(key)] = _expr(expr, names, aps, refs)
        dependencies[key] = sorted(refs)
    # Topological order also permits one evaluation per predicate per step.
    predicates = {k: predicates[k] for k in TopologicalSorter(dependencies).static_order()}
    controller = _controller(bundle["controller"], predicates)
    guard_names = set(aps).union(controller["sys_aps"] if controller else ())
    relations = [_relation(r, names, guard_names) for r in _list(bundle["relations"])]
    _unique([r["name"] for r in relations])
    return dict(schema_version=1, name=_name(bundle["name"]), joints=joints,
                aps=predicates, controller=controller, relations=relations)


def _evaluate(expr, joints, values):
    if "ap" in expr:
        return values[expr["ap"]]
    if "const" in expr:
        return expr["const"]
    op = expr["op"]
    if op in _COMPARISONS:
        return _COMPARISONS[op](joints[expr["joint"]][expr["field"]], expr["value"])
    if op == "not":
        return not _evaluate(expr["arg"], joints, values)
    if op in ("and", "or"):
        reduce_args = all if op == "and" else any
        return reduce_args(_evaluate(arg, joints, values) for arg in expr["args"])
    equal = _evaluate(expr["left"], joints, values) == _evaluate(expr["right"], joints, values)
    return equal if op == "iff" else not equal


def _mask(names, values):
    return sum(1 << i for i, name in enumerate(names) if values[name])


def _bits(names, mask):
    return {name: bool(mask & (1 << i)) for i, name in enumerate(names)}


def _clamp(q, limits):
    lo, hi = limits
    return min(hi, max(lo, q))


def _motion(q, qdot=0.0, qddot=0.0):
    return dict(q=q, qdot=qdot, qddot=qddot)


def _steady(rel, prev_q, limits, dt):
    velocity = rel["velocity"]
    target = rel.get("target")
    if target is None:
        raw = prev_q + velocity * dt
    elif prev_q == target:
        raw, velocity = prev_q, 0.0
    else:
        velocity = abs(velocity) if prev_q < target else -abs(velocity)
        advance = prev_q + velocity * dt
        raw = min(advance, target) if prev_q < target else max(advance, target)
    q = _clamp(raw, limits)
    return _motion(q, velocity if q == raw and q != target else 0.0)


def _drive(rel, prev_q, limits, dt, desc):
    elapsed = desc["elapsed"]
    increment = dt - desc["elapsed_compensation"]
    end = elapsed + increment
    desc.update(active=True, elapsed=end, elapsed_compensation=(end - elapsed) - increment)
    v0, a = rel["velocity"]["v0"], rel["velocity"]["a"]
    v_start = v0 + a * elapsed
    raw = prev_q + (v_start + 0.5 * a * dt) * dt
    q = _clamp(raw, limits)
    return _motion(q, v0 + a * end, a) if q == raw else _motion(q)


def _couple(rel, driver, limits):
    scale = rel["scale"]
    raw = scale * driver["q"] + rel["offset"]
    q = _clamp(raw, limits) if rel["clamp"] else raw
    return _motion(q, scale * driver["qdot"], scale * driver["qddot"]) if q == raw else _motion(q)


def _descriptor(kind):
    if kind == "drive":
        return dict(active=False, elapsed=0.0, elapsed_compensation=0.0)
    return dict(active=False)


def _timestep(dt):
    dt = _number(dt)
    if dt < 0:
        raise ValueError("Expected a nonnegative timestep")
    return dt


class IOLReferenceRuntime:
    """Evaluate controllers on committed state and project proposals in declaration order."""

    def __init__(self, bundle):
        self.bundle = validate_iol_bundle(bundle)
        self._limits = {j["name"]: j["limit"] for j in self.bundle["joints"]}
        self.reset()

    def reset(self):
        self.joints = {j["name"]: _motion(j["rest"]) for j in self.bundle["joints"]}
        c = self.bundle["controller"]
        self.monitor_state = c["init_state"] if c else 0
        self.descriptors = {r["name"]: _descriptor(r["type"]) for r in self.bundle["relations"]
                            if r["type"] in ("drive", "steady_velocity")}
        self._pending = None

    def eval_aps(self, joints_state=None):
        joints = self.joints if joints_state is None else joints_state
        values = {}
        for name, expr in self.bundle["aps"].items():
            values[name] = _evaluate(expr, joints, values)
        return values

    def begin(self, dt):
        dt = _timestep(dt)
        if self._pending is not None:
            raise RuntimeError("A transition is already pending")
        aps = self.eval_aps()
        c = self.bundle["controller"]
        next_state, sys = self.monitor_state, {}
        if c:
            row = c["transitions"][str(self.monitor_state)]
            next_state, outputs = row[str(_mask(c["env_aps"], aps))]
            sys = _bits(c["sys_aps"], outputs)
        values = {**aps, **sys}
        relations = self.bundle["relations"]
        active = [_evaluate(r["when"], self.joints, values) for r in relations]
        frozen = list(dict.fromkeys(r["joint"] for r, on in zip(relations, active)
                                    if on and r["type"] == "freeze"))
        summary = dict(ap_values=aps, sys_aps=sys, frozen_joints=frozen, next_state=next_state)
        self._pending = dt, active, summary
        return deepcopy(summary)

    def resolve(self, proposed_q, dt, *, commit=True):
        """Project a step. A preview consumes its preparation without changing committed state."""
        dt = _timestep(dt)
        if not isinstance(proposed_q, dict):
            raise TypeError("Expected proposed joint positions keyed by name")
        joints = {name: state.copy() for name, state in self.joints.items()}
        for name, position in proposed_q.items():
            _known(name, joints)
            q = _clamp(_number(position), self._limits[name])
            prev_q = self.joints[name]["q"]
            if q != prev_q:
                joints[name] = _motion(q, (q - prev_q) / dt if dt else 0.0)
        if self._pending is None:
            self.begin(dt)
        pending_dt, active, summary = self._pending
        if dt != pending_dt:
            raise ValueError("resolve timestep differs from pending begin")
        descriptors = {name: desc.copy() for name, desc in self.descriptors.items()}
        relations = self.bundle["relations"]
        for r, on in zip(relations, active):
            desc = descriptors.get(r["name"])
            if not on and desc and desc["active"]:
                descriptors[r["name"]] = _descriptor(r["type"])
                joints[r["joint"]].update(qdot=0.0, qddot=0.0)
        for r, on in zip(relations, active):
            if not on:
                continue
            kind = r["type"]
            if kind == "coupling":
                target = r["target"]
                joints[target] = _couple(r, joints[r["driver"]], self._limits[target])
                continue
            name = r["joint"]
            prev_q = self.joints[name]["q"]
            if kind == "freeze":
                joints[name] = _motion(prev_q)
            elif kind == "steady_velocity":
                descriptors[r["name"]]["active"] = True
                joints[name] = _steady(r, prev_q, self._limits[name], dt)
            else:
                joints[name] = _drive(r, prev_q, self._limits[name], dt, descriptors[r["name"]])
        self._pending = None
        next_state = summary["next_state"]
        if commit:
            self.joints, self.monitor_state, self.descriptors = joints, next_state, descriptors
        return dict(q={k: v["q"] for k, v in joints.items()},
                    qdot={k: v["qdot"] for k, v in joints.items()}, ap_values=summary["ap_values"],
                    sys_aps=summary["sys_aps"], frozen_joints=summary["frozen_joints"],
                    monitor_state=next_state)


def _enumerate(initial, env, sys, reaction):
    """Number reachable states in BFS order, visiting input masks low to high."""
    ids = {initial: 0}
    queue = deque([initial])
    table = {}
    while queue:
        state = queue.popleft()
        row = {}
        for mask in range(1 << len(env)):
            successor, outputs = reaction(state, _bits(env, mask))
            if set(outputs) != set(sys):
                raise ValueError("Controller reaction must supply every declared output")
            if any(not isinstance(v, (bool, int, np.integer, np.bool_)) or v not in (0, 1)
                   for v in outputs.values()):
                raise ValueError("Expected Boolean controller outputs")
            if successor not in ids:
                ids[successor] = len(ids)
                queue.append(successor)
            row[str(mask)] = [ids[successor], _mask(sys, outputs)]
        table[str(ids[state])] = row
    return dict(env_aps=env, sys_aps=sys, init_state=0, transitions=table)


def export_from_beyond_articulation(controller, *, name, joints, aps, relations):
    """Extract a portable table using only the enumerated controller's public interface."""
    initial, = controller.states.initial
    env = _unique([_known(k, aps) for k in controller.inputs])
    sys = _unique([_name(k) for k in controller.outputs])
    table = _enumerate(initial, env, sys, controller.reaction)
    return validate_iol_bundle(dict(schema_version=1, name=name, joints=joints, aps=aps,
                                    controller=table, relations=relations))


def _demo_joint(name, node, kind, axis, upper):
    return dict(name=name, node=node, type=kind, axis=axis, limit=[0.0, upper])


def revolute_lock_cabinet_bundle():
    """The two interlocks of the RevoluteLockCabinetIOL specification."""
    joints = [_demo_joint("door_hinge", "DoorLink", "revolute", [0, -1, 0], 2.0944),
              _demo_joint("lock_lever_joint", "LockLeverLink", "revolute", [0, 1, 0], 1.5708)]
    aps = dict(door_hinge_near_closed=dict(op="<=", joint="door_hinge", value=0.08),
               lock_turn_unlocked=dict(op=">=", joint="lock_lever_joint", value=1.2))
    sys = ["door_hinge_blocked", "lock_turn_blocked"]

    def reaction(state, inputs):
        closed = inputs["door_hinge_near_closed"]
        return state, dict(door_hinge_blocked=closed and not inputs["lock_turn_unlocked"],
                           lock_turn_blocked=not closed)

    relations = [dict(name="freeze_door_hinge_until_lock_unlocked", type="freeze",
                      joint="door_hinge", when={"ap": sys[0]}),
                 dict(name="freeze_lock_turn_while_door_open", type="freeze",
                      joint="lock_lever_joint", when={"ap": sys[1]})]
    return validate_iol_bundle(dict(schema_version=1, name="RevoluteLockCabinetIOL", joints=joints,
                                    aps=aps, controller=_enumerate(0, list(aps), sys, reaction),
                                    relations=relations))


def toaster_cycle_bundle():
    """Enumerate the ToasterCycleIOL safety equations, with a distinct Mealy entry state."""
    slider, knob = "slider_joint_0", "knob_joint_0"
    buttons = [f"button_joint_{i}" for i in range(3)]
    joints = [_demo_joint(slider, "LeverLink", "revolute", [-1, 0, 0], 0.44999997),
              _demo_joint(knob, "KnobLink", "revolute", [0, 0, -1], math.tau)]
    button_nodes = ["StopButtonLink", "StopButtonLink1", "StopButtonLink2"]
    joints.extend(_demo_joint(key, node, "prismatic", [0, 0, 1], 0.10000002)
                  for key, node in zip(buttons, button_nodes))
    aps = dict(stop_pressed=dict(op="or", args=[dict(op=">=", joint=k, value=0.06) for k in buttons]),
               timer_set=dict(op=">=", joint=knob, value=0.35),
               timer_zero=dict(op="<=", joint=knob, value=0.05),
               lever_pressed=dict(op=">=", joint=slider, value=0.38),
               lever_up=dict(op="<=", joint=slider, value=0.005))
    sys = ["cycle_active", "timer_running", "lever_locked", "stop_release_requested",
           "timer_done_release_requested", "invalid_lever_release_requested",
           "lever_release_active", "lever_should_pop_up"]

    def reaction(state, inputs):
        cycle, release = (False, False) if state is None else state
        stop, zero = inputs["stop_pressed"], inputs["timer_zero"]
        pressed, timer = inputs["lever_pressed"], inputs["timer_set"]
        running = cycle and not zero and not stop
        invalid = pressed and not timer and not cycle
        pop = release or (cycle and (stop or zero)) or invalid
        next_cycle = not (zero or stop or release) and (cycle or (pressed and timer))
        next_release = not inputs["lever_up"] and pop
        return (next_cycle, next_release), dict(
            cycle_active=cycle, timer_running=running, lever_locked=running,
            stop_release_requested=cycle and stop, timer_done_release_requested=cycle and zero,
            invalid_lever_release_requested=invalid, lever_release_active=release, lever_should_pop_up=pop)

    relations = [dict(name="timer_countdown", type="steady_velocity", joint=knob,
                      velocity=0.35, target=0.0, when={"ap": "timer_running"}),
                 dict(name="hold_lever_during_cycle", type="freeze", joint=slider,
                      when={"ap": "lever_locked"}),
                 dict(name="release_lever_after_cycle", type="steady_velocity", joint=slider,
                      velocity=0.18, target=0.0, when={"ap": "lever_should_pop_up"})]
    return validate_iol_bundle(dict(schema_version=1, name="ToasterCycleIOL", joints=joints, aps=aps,
                                    controller=_enumerate(None, list(aps), sys, reaction),
                                    relations=relations))


def _root_pose(transform):
    """Accept glTF TRS, a glTF column-major matrix, or a conventional 4x4 matrix."""
    if transform is None:
        return {}
    if isinstance(transform, dict) and "matrix" not in transform:
        _fields(transform, (), ("translation", "rotation", "scale"))
        result = {k: _vector(v, 4 if k == "rotation" else 3) for k, v in transform.items()}
        if "rotation" in result and not math.isclose(math.hypot(*result["rotation"]), 1.0, abs_tol=1e-6):
            raise ValueError("Expected a unit rotation quaternion")
        return result
    if isinstance(transform, dict):
        _fields(transform, ("matrix",))
        transform = transform["matrix"]
    matrix = np.asarray(transform)
    if matrix.shape == (4, 4):
        matrix = matrix.T.ravel()
    flat = _vector(matrix, 16)
    if flat[3::4] != [0, 0, 0, 1]:
        raise ValueError("Expected an affine root transform")
    # glTF requires matrices decomposable into translation, rotation and scale.
    basis = np.reshape(flat, (4, 4))[:3, :3]
    scale = np.max(np.abs(basis), axis=1, keepdims=True)
    basis = basis / np.where(scale == 0, 1, scale)
    lengths = np.linalg.norm(basis, axis=1, keepdims=True)
    unit = basis / np.where(lengths == 0, 1, lengths)
    if not np.allclose(np.triu(unit @ unit.T, 1), 0, atol=1e-6):
        raise ValueError("Root transform contains shear")
    return {"matrix": flat}


def _add_mesh(doc, binary, link):
    vertices = np.asarray(link["vertices"])
    faces = np.asarray(link["faces"])
    if vertices.ndim != 2 or vertices.shape[1] != 3 or not len(vertices) or vertices.dtype.kind not in "fiu":
        raise ValueError("Expected a nonempty V x 3 vertex array")
    vertices = vertices.astype("<f4")
    if not np.isfinite(vertices).all():
        raise ValueError("Expected finite float32 positions")
    if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or faces.dtype.kind not in "iu"
            or faces.min() < 0 or faces.max() >= len(vertices)):
        raise ValueError("Expected F x 3 integer triangles indexing the vertex array")
    triangles = vertices[faces].astype(float)
    face_normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals = np.zeros(vertices.shape)
    for corner in faces.T:
        np.add.at(normals, corner, face_normals)
    lengths = np.linalg.norm(normals, axis=1)
    normals[lengths == 0] = [0, 1, 0]
    normals /= np.where(lengths == 0, 1, lengths)[:, None]

    rgb = np.asarray(link["color"])
    if rgb.shape != (3,) or rgb.dtype.kind not in "iuf" or not np.isfinite(rgb).all():
        raise ValueError("Expected three sRGB color components")
    maximum = 1 if rgb.dtype.kind == "f" else 255
    if rgb.min() < 0 or rgb.max() > maximum:
        raise ValueError("sRGB color is out of range")
    linear = glb.srgb_to_linear(rgb.astype(float) * (255 / maximum))
    material = dict(baseColorFactor=[*linear.tolist(), 1.0], roughnessFactor=0.75, metallicFactor=0.0)
    material_id = len(doc["materials"])
    doc["materials"].append(dict(pbrMetallicRoughness=material, doubleSided=True))

    pos = glb.append_array(doc, binary, vertices, "VEC3", 5126, 34962)
    doc["accessors"][pos].update(min=vertices.min(axis=0).tolist(), max=vertices.max(axis=0).tolist())
    normal = glb.append_array(doc, binary, normals.astype("<f4"), "VEC3", 5126, 34962)
    indices = glb.append_array(doc, binary, faces.ravel().astype("<u4"), "SCALAR", 5125, 34963)
    primitive = dict(attributes=dict(POSITION=pos, NORMAL=normal), indices=indices, material=material_id)
    doc["meshes"].append(dict(name=link["name"], primitives=[primitive]))
    return len(doc["meshes"]) - 1


def build_articulated_glb(path, *, root_name, links, iol_bundle, root_transform=None):
    """Pack link-local geometry, parent pivots and validated operational logic into one GLB."""
    bundle = validate_iol_bundle(iol_bundle)
    root = dict(name=_name(root_name), extras=dict(part_id=root_name, physics_mode="articulated",
                                                   playlatch_iol=bundle), **_root_pose(root_transform))
    names = [_name(link["name"]) for link in _list(links)]
    _unique([root_name, *names])
    indices = {name: i for i, name in enumerate([root_name, *names])}
    joint_nodes = {j["name"]: _known(j["node"], names) for j in bundle["joints"]}
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])], nodes=[root],
               meshes=[], materials=[], buffers=[{}], bufferViews=[], accessors=[])
    parents = {}
    binary = bytearray()
    for link in links:
        name = link["name"]
        parent = link.get("parent")
        parents[name] = root_name if parent is None else _known(parent, indices)
        node = dict(name=name, mesh=_add_mesh(doc, binary, link),
                    translation=_vector(link.get("translation", [0, 0, 0]), 3))
        if link.get("joint") is not None:
            joint = _known(link["joint"], joint_nodes)
            if joint_nodes[joint] != name:
                raise ValueError(f"Joint {joint!r} drives {joint_nodes[joint]!r}, not {name!r}")
            node["extras"] = dict(iol_joint=joint)
        doc["nodes"].append(node)
    TopologicalSorter({name: [parent] for name, parent in parents.items()}).prepare()
    for name, parent in parents.items():
        doc["nodes"][indices[parent]].setdefault("children", []).append(indices[name])
    glb.save_glb(Path(path), doc, binary)

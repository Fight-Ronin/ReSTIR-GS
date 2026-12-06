extends Node

var joints := {}
var targets := {}
var base_transforms := {}
var state := {}
var pending_proposals := {}
var monitor_state: Variant

var _bodies: Array[Node] = []
var _aps: Dictionary
var _controller: Dictionary
var _relations: Array
var _descriptors := {}
var _sys_aps := {}
var _frozen := {}


func setup(root_node: Node3D, spec: Dictionary) -> void:
    _aps = spec.aps
    _controller = spec.controller if spec.controller != null else {}
    _relations = spec.relations
    for joint: Dictionary in spec.joints:
        joints[joint.name] = joint
        var target := root_node.find_child(joint.node, true, false) as Node3D
        if target:
            targets[joint.name] = target
            base_transforms[joint.name] = target.transform
        else:
            push_error("Missing IOL joint node %s under %s" % [joint.node, root_node.name])
    reset_iol()


func reset_iol() -> void:
    monitor_state = int(_controller.init_state) if _controller.has("init_state") else null
    pending_proposals.clear()
    _sys_aps.clear()
    _frozen.clear()
    _descriptors.clear()
    for joint: Dictionary in joints.values():
        var rest := clampf(joint.get("rest", 0.0), joint.limit[0], joint.limit[1])
        state[joint.name] = _motion(rest)
    for rel: Dictionary in _relations:
        if rel.type in ["steady_velocity", "drive"]:
            _descriptors[rel.name] = {"active": false, "elapsed": 0.0, "elapsed_compensation": 0.0}
    _apply_transforms(0.0)


func _motion(q: float, qdot: float = 0.0, qddot: float = 0.0) -> Dictionary:
    return {"q": q, "qdot": qdot, "qddot": qddot}


func _eval(expr: Dictionary, values: Dictionary) -> bool:
    if expr.has("const"):
        return expr["const"]
    if expr.has("ap"):
        var ap: String = expr.ap
        if not values.has(ap):
            values[ap] = _eval(_aps[ap], values)
        return values[ap]
    match expr.op:
        "and":
            for arg in expr.args:
                if not _eval(arg, values):
                    return false
            return true
        "or":
            for arg in expr.args:
                if _eval(arg, values):
                    return true
            return false
        "not": return not _eval(expr.arg, values)
        "xor": return _eval(expr.left, values) != _eval(expr.right, values)
        "iff": return _eval(expr.left, values) == _eval(expr.right, values)
    var field: float = state[expr.joint][expr.get("field", "q")]
    match expr.op:
        "<": return field < expr.value
        "<=": return field <= expr.value
        ">": return field > expr.value
        ">=": return field >= expr.value
        "==": return field == expr.value
        "!=": return field != expr.value
    return false


func _react(values: Dictionary) -> Variant:
    _sys_aps = {}
    if _controller.get("transitions", {}).is_empty():
        return monitor_state
    var mask := 0
    for i in _controller.env_aps.size():
        if values[_controller.env_aps[i]]:
            mask |= 1 << i
    var transition: Array = _controller.transitions[str(monitor_state)][str(mask)]
    for i in _controller.sys_aps.size():
        _sys_aps[_controller.sys_aps[i]] = (int(transition[1]) & (1 << i)) != 0
    return int(transition[0])


func _steady(rel: Dictionary, prev_q: float, dt: float) -> Dictionary:
    var vel: float = rel.velocity
    var raw_q := prev_q + vel * dt
    if rel.has("target"):
        vel = absf(vel) * signf(rel.target - prev_q)
        raw_q = prev_q + vel * dt
        if (prev_q < rel.target and raw_q >= rel.target) or (prev_q > rel.target and raw_q <= rel.target):
            raw_q = rel.target
    var limits: Array = joints[rel.joint].limit
    var q := clampf(raw_q, limits[0], limits[1])
    if q != raw_q or (rel.has("target") and q == rel.target):
        vel = 0.0
    return _motion(q, vel)


func _drive(rel: Dictionary, desc: Dictionary, prev_q: float, dt: float) -> Dictionary:
    var elapsed: float = desc.elapsed
    var end := elapsed
    if dt > 0.0:
        var increment: float = dt - desc.elapsed_compensation
        end = elapsed + increment
        desc.elapsed_compensation = (end - elapsed) - increment
        desc.elapsed = end
    var a: float = rel.velocity.a
    var v_start: float = rel.velocity.v0 + a * elapsed
    var raw_q := prev_q + ((v_start + 0.5 * a * dt) * dt if dt > 0.0 else 0.0)
    var limits: Array = joints[rel.joint].limit
    var q := clampf(raw_q, limits[0], limits[1])
    if q != raw_q:
        return _motion(q)
    return _motion(q, rel.velocity.v0 + a * end, a)


func _couple(rel: Dictionary, driver: Dictionary) -> Dictionary:
    var raw_q: float = rel.scale * driver.q + rel.offset
    if rel.get("clamp", true):
        var limits: Array = joints[rel.target].limit
        var q := clampf(raw_q, limits[0], limits[1])
        if q != raw_q:
            return _motion(q)
    return _motion(raw_q, rel.scale * driver.qdot, rel.scale * driver.qddot)


func step_iol(dt: float, proposals: Dictionary = {}) -> Dictionary:
    # Sample all predicates and guards on the same committed state.
    var ap_values := {}
    for ap in _aps:
        if not ap_values.has(ap):
            ap_values[ap] = _eval(_aps[ap], ap_values)
    var next_state = _react(ap_values)
    var values := ap_values.merged(_sys_aps)
    var active: Array[Dictionary] = []
    var working := state.duplicate()
    for joint in proposals:
        var limits: Array = joints[joint].limit
        var prev_q := get_joint_q(joint)
        var q := clampf(proposals[joint], limits[0], limits[1])
        if q != prev_q:
            working[joint] = _motion(q, (q - prev_q) / dt if dt > 0.0 else 0.0)

    # Retiring velocity writers release their derivatives before any new writer runs.
    for rel: Dictionary in _relations:
        if _eval(rel.when, values):
            active.append(rel)
        elif _descriptors.has(rel.name):
            var desc: Dictionary = _descriptors[rel.name]
            if desc.active:
                desc.active = false
                desc.elapsed = 0.0
                desc.elapsed_compensation = 0.0
                working[rel.joint] = _motion(working[rel.joint].q)

    _frozen = {}
    for rel in active:
        match rel.type:
            "freeze":
                _frozen[rel.joint] = true
                working[rel.joint] = _motion(get_joint_q(rel.joint))
            "steady_velocity":
                _descriptors[rel.name].active = true
                working[rel.joint] = _steady(rel, get_joint_q(rel.joint), dt)
            "drive":
                var desc: Dictionary = _descriptors[rel.name]
                desc.active = true
                working[rel.joint] = _drive(rel, desc, get_joint_q(rel.joint), dt)
            "coupling":
                working[rel.target] = _couple(rel, working[rel.driver])

    state = working
    monitor_state = next_state
    _apply_transforms(dt)
    var positions := {}
    var velocities := {}
    for joint in state:
        positions[joint] = state[joint].q
        velocities[joint] = state[joint].qdot
    return {"q": positions, "qdot": velocities, "ap_values": ap_values,
        "sys_aps": get_sys_aps(), "frozen_joints": _frozen.keys(), "monitor_state": monitor_state}


func _vector(coords: Array) -> Vector3:
    return Vector3(coords[0], coords[1], coords[2])


func register_joint_body(body: AnimatableBody3D) -> void:
    _bodies.append(body)


func _apply_transforms(dt: float) -> void:
    for joint_name in targets:
        var joint: Dictionary = joints[joint_name]
        var axis := _vector(joint.axis).normalized()
        var q := get_joint_q(joint_name)
        var local_delta := Transform3D(Basis.IDENTITY, axis * q)
        if joint.type == "revolute":
            var pivot := _vector(joint.get("pivot", [0, 0, 0]))
            var rotation := Basis(axis, q)
            local_delta = Transform3D(rotation, pivot - rotation * pivot)
        var target: Node3D = targets[joint_name]
        var pose: Transform3D = base_transforms[joint_name] * local_delta
        if target.transform != pose:
            target.transform = pose
    # All ancestors have their final pose before submitting the bodies to physics.
    for body in _bodies:
        body.sync_link(dt)


func _physics_process(delta: float) -> void:
    step_iol(delta, pending_proposals)
    pending_proposals.clear()


func propose_joint_target(joint_name: String, target_q: float) -> void:
    if joints.has(joint_name):
        var limits: Array = joints[joint_name].limit
        pending_proposals[joint_name] = clampf(target_q, limits[0], limits[1])


func propose_joint_delta(joint_name: String, delta_q: float) -> void:
    var q: float = pending_proposals.get(joint_name, get_joint_q(joint_name))
    propose_joint_target(joint_name, q + delta_q)


func toggle_joint(joint_name: String) -> float:
    var limits: Array = joints[joint_name].limit
    var target: float = limits[1] if get_joint_q(joint_name) < (limits[0] + limits[1]) * 0.5 else limits[0]
    propose_joint_target(joint_name, target)
    return target


func get_joint_q(joint_name: String) -> float:
    return state[joint_name].q


func get_joint_limits(joint_name: String) -> Vector2:
    var limits: Array = joints[joint_name].limit
    return Vector2(limits[0], limits[1])


func get_sys_aps() -> Dictionary:
    return _sys_aps.duplicate()


func is_joint_frozen(joint_name: String) -> bool:
    return _frozen.has(joint_name)


func get_active_sys_ap_names() -> PackedStringArray:
    var names := PackedStringArray()
    for ap in _sys_aps:
        if _sys_aps[ap]:
            names.append(ap)
    return names

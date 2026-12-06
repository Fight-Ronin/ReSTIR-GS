extends Node3D


# room_sync can apply a pending translation long after the body starts simulating.
class PendingTranslation extends Node3D:
    var body: RigidBody3D

    func _ready() -> void:
        set_notify_transform(true)

    func _notification(what: int) -> void:
        if what == NOTIFICATION_TRANSFORM_CHANGED and is_inside_tree():
            var part := get_parent_node_3d()
            if not part.get_meta("playlatch_pending", false):
                if is_instance_valid(body):
                    body.global_position = part.global_position
                set_notify_transform(false)
                queue_free()


# Godot Physics sweeps kinematic broad-phase bounds by translation only. Move
# the body at the link center and orient its shape before the sweep so even the
# far tip of a rotating door is queryable on the very next physics frame.
class JointBody extends AnimatableBody3D:
    var link: MeshInstance3D
    var center: Vector3
    var collider: CollisionShape3D
    var shape_offset: Transform3D
    var submitted_pose: Transform3D

    func sync_link(dt: float) -> void:
        var pose := link.global_transform
        if pose == submitted_pose:
            if constant_angular_velocity != Vector3.ZERO:
                constant_angular_velocity = Vector3.ZERO
            return
        var spin := Vector3.ZERO
        if pose.basis != submitted_pose.basis:
            collider.transform = Transform3D(pose.basis, Vector3.ZERO) * shape_offset
            if dt > 0.0:
                var rotation := pose.basis.orthonormalized()
                var previous := submitted_pose.basis.orthonormalized()
                var turn := (rotation * previous.transposed()).get_rotation_quaternion()
                if turn.w < 0.0:
                    turn = -turn
                spin = turn.get_axis() * (turn.get_angle() / dt)
        constant_angular_velocity = spin
        submitted_pose = pose
        global_transform = Transform3D(Basis.IDENTITY, pose * center)


func _part_extras(part: MeshInstance3D) -> Dictionary:
    var extras: Dictionary = part.get_parent().get_meta("extras", {}).duplicate()
    extras.merge(part.get_meta("extras", {}), true)
    return extras


func _runtime_script() -> Script:
    var script_dir := (get_script() as Script).resource_path.get_base_dir()
    var paths: Array[String] = []
    for node in [self, get_parent()]:
        if node and node.has_meta("playlatch_iol_runtime"):
            paths.append(script_dir.path_join(node.get_meta("playlatch_iol_runtime")))
    paths.append(script_dir.path_join("iol_runtime.gd"))
    paths.append(script_dir.get_base_dir().path_join("iol_runtime.gd"))
    for path in paths:
        if ResourceLoader.exists(path):
            return load(path) as Script
    push_error("Cannot locate the articulated room's iol_runtime.gd")
    return null


func _setup_articulated(root: Node3D, extras: Dictionary) -> void:
    var runtime = root.get_node_or_null("PlayLatchIOLRuntime")
    if not runtime:
        var script := _runtime_script()
        if not script:
            return
        runtime = script.new()
        runtime.name = "PlayLatchIOLRuntime"
        root.add_child(runtime)
        runtime.setup(root, extras.playlatch_iol)
    var subtree := root.find_children("*", "", true, false)
    subtree.append(root)
    for node in subtree:
        node.set_meta("playlatch_articulated", true)
        if node is MeshInstance3D:
            node.set_meta("iol_runtime", runtime)


func _add_joint_body(part: MeshInstance3D, joint: String, part_id: String) -> void:
    if part.get_children().any(func(child): return child.is_in_group("playlatch_iol_joint")):
        return
    var collider := _convex_collider(part.mesh)
    var body := JointBody.new()
    body.link = part
    body.center = part.get_aabb().get_center()
    body.collider = collider
    body.shape_offset = Transform3D(Basis.IDENTITY, collider.position - body.center)
    body.top_level = true
    body.transform = Transform3D(Basis.IDENTITY, part.to_global(body.center))
    body.submitted_pose = part.global_transform
    collider.transform = Transform3D(part.global_basis, Vector3.ZERO) * body.shape_offset
    body.sync_to_physics = true
    body.add_to_group("playlatch_iol_joint")
    body.set_meta("iol_runtime", part.get_meta("iol_runtime"))
    body.set_meta("iol_joint", joint)
    body.set_meta("part_id", part_id)
    body.set_meta("playlatch_mesh", part)
    body.add_child(collider)
    part.add_child(body)
    part.get_meta("iol_runtime").register_joint_body(body)


func _ready() -> void:
    var nodes := find_children("*", "Node3D", true, false)
    nodes.push_front(self)
    for node in nodes:
        var metadata: Dictionary = node.get_meta("extras", {})
        if metadata.get("physics_mode") == "articulated" and metadata.has("playlatch_iol"):
            _setup_articulated(node, metadata)
    for part: MeshInstance3D in find_children("*", "MeshInstance3D", true, false):
        var extras := _part_extras(part)
        var part_id: String = extras.get("part_id", part.name)
        part.set_meta("part_id", part_id)
        if part.mesh is ArrayMesh:
            for surf in range(part.mesh.get_surface_count()):
                if (part.mesh.surface_get_format(surf) & Mesh.ARRAY_FORMAT_COLOR) != 0:
                    var mat := part.get_active_material(surf)
                    if mat is BaseMaterial3D and mat.resource_name == "PlayLatchVertexColor" and mat.albedo_texture == null and not mat.vertex_color_use_as_albedo:
                        var copy := mat.duplicate() as BaseMaterial3D
                        copy.vertex_color_use_as_albedo = true
                        part.set_surface_override_material(surf, copy)
        if part.get_meta("playlatch_articulated", false):
            if extras.has("iol_joint") and part.mesh:
                _add_joint_body(part, extras.iol_joint, part_id)
                continue
        elif extras.get("visual_only", false):
            part.set_meta("playlatch_visual_only", true)
            continue
        elif extras.get("physics_mode", "static") == "dynamic" and part_id != "RoomShell":
            var room := get_parent()
            if room.has_method("confirm_part") and not room.is_node_ready():
                # Start at the pose transferred by the revision wrapper's _ready().
                room.ready.connect(_start_revision_body.bind(part), CONNECT_ONE_SHOT)
            else:
                make_dynamic(part)
            continue
        if not part.mesh:
            continue
        if part.has_meta("playlatch_dynamic_body") and is_instance_valid(part.get_meta("playlatch_dynamic_body")):
            continue
        if part.get_children().any(func(child): return child.is_in_group("playlatch_collider")):
            continue
        var shape := part.mesh.create_trimesh_shape()
        if not shape:
            continue
        shape.backface_collision = true
        var collider := CollisionShape3D.new()
        collider.shape = shape
        var body := StaticBody3D.new()
        body.set_meta("part_id", part_id)
        body.add_to_group("playlatch_collider")
        body.add_child(collider)
        part.add_child(body)


func _start_revision_body(part: MeshInstance3D) -> void:
    var body := make_dynamic(part)
    if body and part.get_meta("playlatch_pending", false):
        var pending := PendingTranslation.new()
        pending.body = body
        part.add_child(pending, false, Node.INTERNAL_MODE_BACK)


func _set_static_disabled(part: MeshInstance3D, disabled: bool) -> void:
    for body in part.get_children():
        if body is StaticBody3D and body.is_in_group("playlatch_collider"):
            for collider in body.get_children():
                if collider is CollisionShape3D:
                    collider.disabled = disabled


func _convex_collider(mesh: Mesh) -> CollisionShape3D:
    var aabb := mesh.get_aabb()
    var collider := CollisionShape3D.new()
    if aabb.size[aabb.size.min_axis_index()] >= 0.02:
        collider.shape = mesh.create_convex_shape(true, true)
    if not collider.shape:
        var box := BoxShape3D.new()
        box.size = aabb.size.max(Vector3.ONE * 0.04)
        collider.shape = box
        collider.position = aabb.get_center()
    return collider


func make_dynamic(part: MeshInstance3D) -> RigidBody3D:
    if not is_instance_valid(part) or not part.mesh or not part.is_inside_tree():
        return null
    if part.get_meta("playlatch_articulated", false):
        return null
    var extras := _part_extras(part)
    var part_id := str(part.get_meta("part_id", extras.get("part_id", part.name)))
    if part_id == "RoomShell" or extras.get("visual_only", false) or part.get_meta("playlatch_visual_only", false):
        return null
    if part.has_meta("playlatch_dynamic_body"):
        var existing = part.get_meta("playlatch_dynamic_body")
        if is_instance_valid(existing):
            return existing

    var aabb := part.mesh.get_aabb()
    var collider := _convex_collider(part.mesh)
    _set_static_disabled(part, true)
    var body := RigidBody3D.new()
    body.name = str(part.name) + "_DynamicBody"
    body.transform = part.transform
    body.center_of_mass_mode = RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM
    body.center_of_mass = aabb.get_center()
    var vol := maxf(aabb.size.x * aabb.size.y * aabb.size.z, 0.005)
    body.mass = clampf(vol * 35.0, 1.0, 40.0)
    body.linear_damp = 0.25
    body.angular_damp = 0.5
    body.continuous_cd = true
    var material := PhysicsMaterial.new()
    # A downward-aimed shove should still slide the prop along the floor.
    material.friction = 0.35
    body.physics_material_override = material
    body.add_to_group("playlatch_dynamic_body")
    body.set_meta("part_id", part_id)
    body.set_meta("playlatch_mesh", part)
    body.add_child(collider)
    var remote := RemoteTransform3D.new()
    remote.update_position = true
    remote.update_rotation = true
    remote.update_scale = false
    body.add_child(remote)
    part.get_parent().add_child(body)
    remote.remote_path = remote.get_path_to(part)
    part.set_meta("playlatch_dynamic_body", body)
    part.set_meta("playlatch_local_center", aabb.get_center())
    part.set_meta("playlatch_radius", maxf(aabb.size.length() * 0.5, 0.15))
    return body


func restore_static(part: MeshInstance3D, original_transform: Transform3D) -> void:
    if not is_instance_valid(part):
        return
    if part.has_meta("playlatch_dynamic_body"):
        var body = part.get_meta("playlatch_dynamic_body")
        part.remove_meta("playlatch_dynamic_body")
        if is_instance_valid(body):
            for child in body.get_children():
                if child is RemoteTransform3D:
                    child.remote_path = NodePath("")
            body.get_parent().remove_child(body)
            body.queue_free()
    part.transform = original_transform
    _set_static_disabled(part, false)

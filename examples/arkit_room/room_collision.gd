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
                    body.linear_velocity = Vector3.ZERO
                    body.angular_velocity = Vector3.ZERO
                    body.freeze = false
                    body.sleeping = false
                set_notify_transform(false)
                queue_free()


func _part_extras(part: MeshInstance3D) -> Dictionary:
    var extras: Dictionary = part.get_parent().get_meta("extras", {}).duplicate()
    extras.merge(part.get_meta("extras", {}), true)
    return extras


func _ready() -> void:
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
        if extras.get("visual_only", false):
            part.set_meta("playlatch_visual_only", true)
            continue
        if extras.get("physics_mode", "static") == "dynamic" and part_id not in ["SceneShell", "RoomShell"]:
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
    if not body:
        return
    if part.get_meta("playlatch_blocked", false):
        body.freeze_mode = RigidBody3D.FREEZE_MODE_STATIC
        body.freeze = true
        return
    if part.get_meta("playlatch_pending", false):
        body.freeze_mode = RigidBody3D.FREEZE_MODE_KINEMATIC
        body.freeze = true
        var pending := PendingTranslation.new()
        pending.body = body
        part.add_child(pending, false, Node.INTERNAL_MODE_BACK)


func _set_static_disabled(part: MeshInstance3D, disabled: bool) -> void:
    for body in part.get_children():
        if body is StaticBody3D and body.is_in_group("playlatch_collider"):
            for collider in body.get_children():
                if collider is CollisionShape3D:
                    collider.disabled = disabled


func make_dynamic(part: MeshInstance3D) -> RigidBody3D:
    if not is_instance_valid(part) or not part.mesh or not part.is_inside_tree():
        return null
    var extras := _part_extras(part)
    var part_id := str(part.get_meta("part_id", extras.get("part_id", part.name)))
    if part_id in ["SceneShell", "RoomShell"] or extras.get("visual_only", false) or part.get_meta("playlatch_visual_only", false):
        return null
    if part.has_meta("playlatch_dynamic_body"):
        var existing = part.get_meta("playlatch_dynamic_body")
        if is_instance_valid(existing):
            return existing

    var aabb := part.mesh.get_aabb()
    var part_scale := part.transform.basis.get_scale().abs()
    var scaled_size := aabb.size * part_scale
    var scaled_center := aabb.get_center() * part_scale
    var collider := CollisionShape3D.new()
    if scaled_size[scaled_size.min_axis_index()] >= 0.02:
        collider.shape = part.mesh.create_convex_shape(true, true)
        if collider.shape and not part_scale.is_equal_approx(Vector3.ONE):
            collider.scale = part_scale
    if not collider.shape:
        var box := BoxShape3D.new()
        box.size = scaled_size.max(Vector3.ONE * 0.04)
        collider.shape = box
        collider.position = scaled_center

    _set_static_disabled(part, true)
    var body := RigidBody3D.new()
    body.name = str(part.name) + "_DynamicBody"
    body.transform = Transform3D(part.transform.basis.orthonormalized(), part.transform.origin)
    body.center_of_mass_mode = RigidBody3D.CENTER_OF_MASS_MODE_CUSTOM
    body.center_of_mass = scaled_center
    var vol := maxf(scaled_size.x * scaled_size.y * scaled_size.z, 0.005)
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
    part.set_meta("playlatch_local_center", scaled_center)
    part.set_meta("playlatch_radius", maxf(scaled_size.length() * 0.5, 0.15))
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

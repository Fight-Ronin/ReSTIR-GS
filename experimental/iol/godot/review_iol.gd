extends Node3D

const EYE_HEIGHT := 1.35
const PICK_RANGE := 12.0

@onready var walker: CharacterBody3D = $Walker
@onready var camera: Camera3D = $Camera
@onready var frames: Array = $Room.get_meta("route").get_meta("frames")
@onready var source_size: Vector2i = $Room.get_meta("route").get_meta("source_size")
var index := 0
var clock := 0.0
var playing := false
var free := false
var walking := false
var landing_pending := false
var wheel_steps := 0.0
var edit_pending := false
var moved_part: MeshInstance3D
var saved_transform: Transform3D
var visual_faces := {}
var held_part: MeshInstance3D
var held_body: RigidBody3D
var held_distance := 1.35
var grab_pending := false
var toss_pending := false
var promoted_parts := {}


func _ready() -> void:
    for part: MeshInstance3D in $Room.find_children("*", "MeshInstance3D", true, false):
        if part.get_meta("playlatch_visual_only", false):
            visual_faces[part] = part.mesh.get_faces()
    seek(0)


func set_view(frame: Array) -> void:
    camera.transform = frame[1]
    var k: Vector4 = frame[2]
    var near_z := 0.015
    var center := (Vector2(source_size) - Vector2.ONE) / 2.0
    var offset := Vector2((center.x - k.z) / k.x, (k.w - center.y) / k.y) * near_z
    camera.set_frustum(near_z * source_size.y / k.y, offset, near_z, 50.0)


func seek(i: int) -> void:
    index = clampi(i, 0, frames.size() - 1)
    clock = frames[index][0]
    set_view(frames[index])
    update_status()


func update_status() -> void:
    if walking:
        $HUD/Status.text = "Walk   ·   WASD move   ·   RMB look   ·   E move   ·   G grab   ·   T toss   ·   P return"
    elif free:
        $HUD/Status.text = "Free camera   ·   WASD move   ·   Q/E down/up   ·   RMB look   ·   F return   ·   P walk"
    else:
        $HUD/Status.text = "%.2f s   ·   Space play/pause   ·   ← → step   ·   R restart   ·   F free camera   ·   P walk" % frames[index][0]

    $HUD/Status.text += "\n1–4 style: " + $Camera/Style.style_name($Camera/Style.current_style())
    if $Room.has_method("pending_confirmations"):
        var pending: Array = $Room.pending_confirmations()
        if not pending.is_empty():
            $HUD/Status.text += "   ·   C confirm: " + ", ".join(pending)
        for warning in $Room.diagnostics():
            $HUD/Status.text += "\n" + warning
    $HUD/Target.position.y = $HUD/Status.position.y + $HUD/Status.get_minimum_size().y + 4


func set_style(style_index: int) -> void:
    $Camera/Style.set_style(style_index)
    update_status()


func start_walk() -> void:
    walking = true
    free = false
    playing = false
    var forward := -camera.global_basis.z.normalized()
    camera.global_rotation = Vector3(asin(clampf(forward.y, -1, 1)), atan2(-forward.x, -forward.z), 0)
    camera.set_perspective(70.0, 0.015, 50.0)
    walker.global_position = camera.global_position - Vector3.UP * EYE_HEIGHT
    walker.velocity = Vector3.ZERO
    landing_pending = true
    $HUD/Crosshair.show()
    $HUD/Target.show()
    update_status()


func restore_part() -> void:
    if moved_part:
        moved_part.transform = saved_transform
        if moved_part.has_meta("playlatch_dynamic_body"):
            var body: RigidBody3D = moved_part.get_meta("playlatch_dynamic_body")
            body.transform = saved_transform
            body.freeze = false
        moved_part = null


func stop_walk() -> void:
    restore_part()
    restore_dynamic_parts()
    for runtime in $Room.find_children("PlayLatchIOLRuntime", "", true, false):
        runtime.reset_iol()
    wheel_steps = 0.0
    walking = false
    edit_pending = false
    grab_pending = false
    toss_pending = false
    $HUD/Crosshair.hide()
    $HUD/Target.hide()
    Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
    seek(index)


func _collision_controller(part: MeshInstance3D) -> Node:
    var node := part.get_parent()
    while node:
        if node.has_method("make_dynamic"):
            return node
        if node == $Room:
            break
        node = node.get_parent()
    return null


func _is_editable_part(part: MeshInstance3D) -> bool:
    return (is_instance_valid(part) and not part.get_meta("playlatch_visual_only", false)
        and not part.get_meta("playlatch_pending", false) and not part.get_meta("playlatch_blocked", false)
        and not part.get_meta("playlatch_articulated", false)
        and str(part.get_meta("part_id", part.name)) != "RoomShell")


func _ensure_dynamic(part: MeshInstance3D) -> RigidBody3D:
    var ctrl := _collision_controller(part)
    if not ctrl:
        return null
    var original := saved_transform if part == moved_part else part.transform
    var already_dynamic := (part.has_meta("playlatch_dynamic_body")
        and is_instance_valid(part.get_meta("playlatch_dynamic_body")))
    var body: RigidBody3D = ctrl.make_dynamic(part)
    if body:
        if not promoted_parts.has(part):
            promoted_parts[part] = {"transform": original, "was_static": not already_dynamic}
        if part == moved_part:
            moved_part = null
    return body


func grab_or_drop_aimed() -> bool:
    if held_part and is_instance_valid(held_body):
        held_body.freeze = false
        held_body.sleeping = false
        held_part = null
        held_body = null
        return true
    var part := aimed_part()
    if not _is_editable_part(part):
        return false
    var body := _ensure_dynamic(part)
    if not body:
        return false
    held_part = part
    held_body = body
    var radius: float = part.get_meta("playlatch_radius", 0.3)
    held_distance = clampf(radius + 0.75, 1.1, 2.4)
    body.freeze_mode = RigidBody3D.FREEZE_MODE_KINEMATIC
    body.freeze = true
    body.linear_velocity = Vector3.ZERO
    body.angular_velocity = Vector3.ZERO
    _update_held_body()
    return true


func toss_aimed() -> bool:
    var forward := -camera.global_basis.z.normalized()
    var body := held_body
    var lift := 0.2
    if held_part and is_instance_valid(body):
        held_part = null
        held_body = null
    else:
        var part := aimed_part()
        if not _is_editable_part(part):
            return false
        body = _ensure_dynamic(part)
        if not body:
            return false
        lift = 0.25
    body.freeze = false
    body.sleeping = false
    body.apply_central_impulse((forward + Vector3.UP * lift).normalized() * 5.0 * body.mass)
    return true


func restore_dynamic_parts() -> void:
    held_part = null
    held_body = null
    for part in promoted_parts:
        if not is_instance_valid(part):
            continue
        var entry: Dictionary = promoted_parts[part]
        if entry.was_static:
            _collision_controller(part).restore_static(part, entry.transform)
        else:
            var body: RigidBody3D = part.get_meta("playlatch_dynamic_body")
            body.transform = entry.transform
            body.linear_velocity = Vector3.ZERO
            body.angular_velocity = Vector3.ZERO
            body.freeze = false
    promoted_parts.clear()


func _update_held_body() -> void:
    var local_center: Vector3 = held_part.get_meta("playlatch_local_center", Vector3.ZERO)
    var target_center := camera.global_position - camera.global_basis.z.normalized() * held_distance
    held_body.global_position = target_center - held_body.global_basis * local_center


func _held_exclude() -> Array[RID]:
    var exclude: Array[RID] = []
    if is_instance_valid(held_body):
        exclude.append(held_body.get_rid())
    return exclude


func ray_hit(start: Vector3, end: Vector3, exclude: Array[RID] = []) -> Dictionary:
    var query := PhysicsRayQueryParameters3D.create(start, end)
    query.exclude = exclude
    return get_world_3d().direct_space_state.intersect_ray(query)


func _aim_ray() -> Dictionary:
    var start := camera.global_position
    return ray_hit(start, start - camera.global_basis.z * PICK_RANGE, _held_exclude())


func aimed_part() -> MeshInstance3D:
    return _pick_part(_aim_ray())


func _pick_part(hit: Dictionary) -> MeshInstance3D:
    var start := camera.global_position
    var end := start - camera.global_basis.z * PICK_RANGE
    var target: MeshInstance3D
    var nearest := start.distance_squared_to(end)
    if not hit.is_empty():
        nearest = start.distance_squared_to(hit.position)
        if hit.collider.is_in_group("playlatch_collider"):
            target = hit.collider.get_parent()
        elif hit.collider.is_in_group("playlatch_dynamic_body") or hit.collider.is_in_group("playlatch_iol_joint"):
            target = hit.collider.get_meta("playlatch_mesh", null)
    # Visual patches have no physics shape. Test their rendered triangles only
    # in mesh coordinates and keep hits in front of the nearest solid.
    for part: MeshInstance3D in visual_faces:
        var a := part.to_local(start)
        var b := part.to_local(end)
        if not part.is_visible_in_tree() or part.get_aabb().intersects_segment(a, b) == null:
            continue
        var faces: PackedVector3Array = visual_faces[part]
        for i in range(0, faces.size(), 3):
            var point = Geometry3D.segment_intersects_triangle(a, b, faces[i], faces[i+1], faces[i+2])
            if point != null:
                var distance := start.distance_squared_to(part.to_global(point))
                if distance <= nearest:
                    nearest = distance
                    target = part
    return target


func _iol_hit(hit: Dictionary, part: MeshInstance3D) -> Dictionary:
    if hit.is_empty() or not hit.collider.is_in_group("playlatch_iol_joint"):
        return {}
    if part != hit.collider.get_meta("playlatch_mesh"):
        return {}
    return {"part": part, "runtime": hit.collider.get_meta("iol_runtime"),
        "joint": hit.collider.get_meta("iol_joint")}


func aimed_iol_hit() -> Dictionary:
    var hit := _aim_ray()
    return _iol_hit(hit, _pick_part(hit))


func actuate_aimed_iol(target_q: float) -> bool:
    var hit := aimed_iol_hit()
    if not walking or hit.is_empty():
        return false
    hit.runtime.propose_joint_target(hit.joint, target_q)
    return true


func nudge_aimed_iol(delta_q: float) -> bool:
    var hit := aimed_iol_hit()
    if not walking or hit.is_empty():
        return false
    hit.runtime.propose_joint_delta(hit.joint, delta_q)
    return true


func inspect_target(forward: Vector3) -> void:
    var adjustment := wheel_steps
    wheel_steps = 0.0
    if held_part:
        $HUD/Target.text = str(held_part.get_meta("part_id", held_part.name)) + "  [held]   ·   G drop   ·   T toss"
        edit_pending = false
        return
    var hit := _aim_ray()
    var part := _pick_part(hit)
    var iol := _iol_hit(hit, part)
    if not iol.is_empty():
        var runtime = iol.runtime
        var joint: String = iol.joint
        var limits: Vector2 = runtime.get_joint_limits(joint)
        if edit_pending:
            edit_pending = false
            runtime.toggle_joint(joint)
        if adjustment != 0.0:
            runtime.propose_joint_delta(joint, adjustment * 0.15 * (limits.y - limits.x))
        var label := "%s · %s [%.2f / %.2f]" % [part.get_meta("part_id"), joint,
            runtime.get_joint_q(joint), limits.y]
        if runtime.is_joint_frozen(joint):
            label += "  [LOCKED by IOL]"
        var tags: PackedStringArray = runtime.get_active_sys_ap_names()
        if not tags.is_empty():
            label += "  " + ", ".join(tags)
        $HUD/Target.text = label + "   ·   E actuate   ·   Wheel adjust"
        return
    var caption := "—"
    var editable := _is_editable_part(part)
    if part:
        caption = str(part.get_meta("part_id"))
        if part.get_meta("playlatch_visual_only", false):
            caption += "  [visual-only]"
        elif part.get_meta("playlatch_pending", false):
            caption += "  [awaiting confirmation]"
        elif part.get_meta("playlatch_blocked", false):
            caption += "  [blocked]"
    if edit_pending:
        edit_pending = false
        if moved_part:
            restore_part()
        elif editable:
            moved_part = part
            saved_transform = part.transform
            if part.has_meta("playlatch_dynamic_body"):
                var body: RigidBody3D = part.get_meta("playlatch_dynamic_body")
                body.freeze = true
                body.global_position += forward * 1.5
            else:
                part.global_position += forward * 1.5
    if moved_part:
        caption += "   ·   E restore " + str(moved_part.name)
    elif editable:
        caption += "   ·   E move aside   ·   G grab   ·   T toss"
    $HUD/Target.text = caption


func _physics_process(delta: float) -> void:
    if not walking:
        return
    if landing_pending:
        landing_pending = false
        var floor_hit := ray_hit(camera.global_position, camera.global_position + Vector3.DOWN * 1.8, _held_exclude())
        if not floor_hit.is_empty() and floor_hit.normal.y > 0.7:
            walker.global_position = floor_hit.position + Vector3.UP * walker.safe_margin
    var forward := Vector3.FORWARD.rotated(Vector3.UP, camera.global_rotation.y)
    var right := forward.cross(Vector3.UP)
    var wish := (forward * (int(Input.is_physical_key_pressed(KEY_W)) - int(Input.is_physical_key_pressed(KEY_S)))
        + right * (int(Input.is_physical_key_pressed(KEY_D)) - int(Input.is_physical_key_pressed(KEY_A))))
    var horizontal := wish.normalized() * 1.4
    walker.velocity.x = horizontal.x
    walker.velocity.z = horizontal.z
    walker.velocity.y -= 9.8 * delta
    walker.move_and_slide()
    camera.global_position = walker.global_position + Vector3.UP * EYE_HEIGHT
    if grab_pending:
        grab_pending = false
        grab_or_drop_aimed()
    if toss_pending:
        toss_pending = false
        toss_aimed()
    if held_part:
        _update_held_body()
    inspect_target(forward)


func _process(delta: float) -> void:
    if free:
        var v := Vector3(
            int(Input.is_physical_key_pressed(KEY_D)) - int(Input.is_physical_key_pressed(KEY_A)),
            int(Input.is_physical_key_pressed(KEY_E)) - int(Input.is_physical_key_pressed(KEY_Q)),
            int(Input.is_physical_key_pressed(KEY_S)) - int(Input.is_physical_key_pressed(KEY_W)))
        camera.position += (camera.basis * v.normalized()) * delta * 1.4
    elif playing:
        clock += delta
        while index + 1 < frames.size() and frames[index + 1][0] <= clock:
            index += 1
            set_view(frames[index])
            update_status()
        if index == frames.size() - 1:
            playing = false


func _unhandled_input(event: InputEvent) -> void:
    if event is InputEventKey and event.pressed and not event.echo:
        match event.keycode:
            KEY_1, KEY_2, KEY_3, KEY_4:
                set_style(event.keycode - KEY_1)
            KEY_C:
                if $Room.has_method("pending_confirmations"):
                    var failed := false
                    for part_name in $Room.pending_confirmations():
                        if not $Room.confirm_part(part_name):
                            failed = true
                    update_status()
                    if failed:
                        $HUD/Status.text += "   ·   Could not save confirmation"
            KEY_P:
                if walking:
                    stop_walk()
                else:
                    start_walk()
            KEY_E:
                if walking:
                    edit_pending = true
            KEY_G:
                if walking:
                    grab_pending = true
            KEY_T:
                if walking:
                    toss_pending = true
            KEY_F:
                if walking:
                    stop_walk()
                free = not free
                playing = false
                if free:
                    update_status()
                else:
                    Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
                    seek(index)
            KEY_R:
                if walking:
                    stop_walk()
                Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
                free = false
                seek(0)
                playing = true
            KEY_SPACE:
                if not free and not walking:
                    if index == frames.size() - 1:
                        seek(0)
                    playing = not playing
            KEY_LEFT, KEY_RIGHT:
                if not free and not walking:
                    playing = false
                    seek(index + (1 if event.keycode == KEY_RIGHT else -1))
            KEY_ESCAPE:
                Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
    elif walking and event is InputEventMouseButton and event.pressed and event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
        wheel_steps += event.factor if event.button_index == MOUSE_BUTTON_WHEEL_UP else -event.factor
    elif (free or walking) and event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_RIGHT:
        Input.mouse_mode = Input.MOUSE_MODE_CAPTURED if event.pressed else Input.MOUSE_MODE_VISIBLE
    elif (free or walking) and event is InputEventMouseMotion and Input.mouse_mode == Input.MOUSE_MODE_CAPTURED:
        if walking:
            var angles := camera.global_rotation
            angles.y -= event.relative.x * 0.002
            angles.x = clampf(angles.x - event.relative.y * 0.002, -PI * 0.49, PI * 0.49)
            camera.global_rotation = angles
        else:
            camera.global_rotate(Vector3.UP, -event.relative.x * 0.002)
            camera.rotate_object_local(Vector3.RIGHT, -event.relative.y * 0.002)

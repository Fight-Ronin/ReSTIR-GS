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
var edit_pending := false
var moved_part: MeshInstance3D
var saved_transform: Transform3D
var visual_faces := {}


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
        $HUD/Status.text = "Walk   ·   WASD move   ·   RMB look   ·   P return"
    elif free:
        $HUD/Status.text = "Free camera   ·   WASD move   ·   Q/E down/up   ·   RMB look   ·   F return   ·   P walk"
    else:
        $HUD/Status.text = "%.2f s   ·   Space play/pause   ·   ← → step   ·   R restart   ·   F free camera   ·   P walk" % frames[index][0]

    $HUD/Status.text += "\n1–4 style: " + $Camera/Style.style_name($Camera/Style.current_style())
    if $Room.has_method("pending_confirmations"):
        var pending: Array = $Room.pending_confirmations()
        if not pending.is_empty():
            $HUD/Status.text += "   ·   C confirm split: " + ", ".join(pending)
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
        moved_part = null


func stop_walk() -> void:
    restore_part()
    walking = false
    edit_pending = false
    $HUD/Crosshair.hide()
    $HUD/Target.hide()
    Input.mouse_mode = Input.MOUSE_MODE_VISIBLE
    seek(index)


func ray_hit(start: Vector3, end: Vector3) -> Dictionary:
    var query := PhysicsRayQueryParameters3D.create(start, end)
    return get_world_3d().direct_space_state.intersect_ray(query)


func aimed_part() -> MeshInstance3D:
    var start := camera.global_position
    var end := start - camera.global_basis.z * PICK_RANGE
    var hit := ray_hit(start, end)
    var target: MeshInstance3D
    var nearest := start.distance_squared_to(end)
    if not hit.is_empty():
        nearest = start.distance_squared_to(hit.position)
        if hit.collider.is_in_group("playlatch_collider"):
            target = hit.collider.get_parent()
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


func inspect_target(forward: Vector3) -> void:
    var part := aimed_part()
    var caption := "—"
    var editable := false
    if part:
        caption = str(part.get_meta("part_id"))
        if part.get_meta("playlatch_visual_only", false):
            caption += "  [visual-only]"
        elif part.get_meta("playlatch_pending", false):
            caption += "  [awaiting confirmation]"
        elif part.get_meta("playlatch_blocked", false):
            caption += "  [blocked]"
        else:
            editable = caption != "RoomShell"
    if edit_pending:
        edit_pending = false
        if moved_part:
            restore_part()
        elif editable:
            moved_part = part
            saved_transform = part.transform
            part.global_position += forward * 1.5
    if moved_part:
        caption += "   ·   E restore " + str(moved_part.name)
    elif editable:
        caption += "   ·   E move aside"
    $HUD/Target.text = caption


func _physics_process(delta: float) -> void:
    if not walking:
        return
    if landing_pending:
        landing_pending = false
        var floor_hit := ray_hit(camera.global_position, camera.global_position + Vector3.DOWN * 1.8)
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

extends SceneTree

var failures: Array[String] = []


func _initialize() -> void:
    run.call_deferred()


func check(ok: bool, message: String) -> void:
    if not ok:
        failures.append(message)
        push_error(message)


func key(review, code: Key) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    review._unhandled_input(event)


func physical_key(code: Key, pressed: bool) -> void:
    var event := InputEventKey.new()
    event.physical_keycode = code
    event.pressed = pressed
    Input.parse_input_event(event)
    Input.flush_buffered_events()


func sync_physics() -> void:
    await physics_frame
    await physics_frame


func short_ray(part: MeshInstance3D, center: Vector3) -> Dictionary:
    var dy := Vector3.UP * 0.02
    return part.get_world_3d().direct_space_state.intersect_ray(
        PhysicsRayQueryParameters3D.create(center + dy, center - dy))


func checked_body(part: MeshInstance3D) -> StaticBody3D:
    var bodies := part.find_children("*", "StaticBody3D", true, false)
    check(bodies.size() == 1, "%s needs exactly one body" % part.name)
    if bodies.size() != 1:
        return null
    var body: StaticBody3D = bodies[0]
    check(body.get_parent() == part and body.is_in_group("playlatch_collider")
        and str(body.get_meta("part_id", "")) == str(part.name), "Collider identity: " + str(part.name))
    var shapes := body.find_children("*", "CollisionShape3D", true, false)
    check(shapes.size() == 1 and shapes[0].shape is ConcavePolygonShape3D
        and shapes[0].shape.backface_collision, "Two-sided trimesh: " + str(part.name))
    return body


func check_layout(room: Node3D, repaired: bool) -> void:
    var shell: MeshInstance3D = room.get_node("RoomGeometry/RoomShell")
    var table: MeshInstance3D = room.get_node("RoomGeometry/DiningTabletop")
    var screen := room.get_node_or_null("RoomGeometry/ObservedScreen") as MeshInstance3D
    # Repeat the assembly pass to catch duplicate colliders on re-entry.
    room._ready()
    checked_body(shell)
    var body := checked_body(table)
    check(is_instance_valid(screen) == repaired, "Unexpected repair revision")
    if screen:
        check(screen.get_meta("playlatch_visual_only", false)
            and screen.find_children("*", "CollisionObject3D", true, false).is_empty(), "Visual patch has physics")
    if not body:
        return
    var faces := table.mesh.get_faces()
    var center := table.to_global((faces[0] + faces[1] + faces[2]) / 3.0)
    var original := table.transform
    var body_start := body.global_position
    var offset := Vector3(8, 0, 0)
    check(short_ray(table, center).get("collider") == body, "Table ray missed original position")
    table.global_position += offset
    await sync_physics()
    check(body.global_position.is_equal_approx(body_start + offset), "Body did not follow mesh")
    check(short_ray(table, center).is_empty(), "Old position still occupied")
    check(short_ray(table, center + offset).get("collider") == body, "New position missed moved table")
    table.transform = original
    await sync_physics()
    check(short_ray(table, center).get("collider") == body, "Restored table missed")


func check_route(review, calibrated_viewport: bool) -> void:
    review.set_process(false)
    key(review, KEY_R)
    for i in range(1, review.frames.size()):
        review._process(review.frames[i][0] - review.frames[i-1][0] + (0.000001 if i == 1 else 0.0))
        check(review.index == i and review.camera.transform.is_equal_approx(review.frames[i][1]), "Replay frame %d" % i)
        if calibrated_viewport:
            var camera: Camera3D = review.camera
            var k: Vector4 = review.frames[i][2]
            var actual := camera.unproject_position(camera.to_global(Vector3(0.2, 0.1, -1)))
            actual *= Vector2(review.source_size) / root.get_visible_rect().size
            var expected := Vector2(k.x * 0.2 + k.z, k.w - k.y * 0.1) + Vector2(0.5, 0.5)
            check(actual.distance_to(expected) < 0.15, "Source pixel projection at frame %d" % i)
    check(not review.playing, "Playback endpoint")
    key(review, KEY_SPACE)
    check(review.index == 0 and review.playing, "Space at endpoint")
    key(review, KEY_RIGHT)
    check(review.index == 1 and not review.playing, "Right step")
    key(review, KEY_LEFT)
    check(review.index == 0, "Left step")
    review.seek(8)
    var start: Transform3D = review.camera.transform
    key(review, KEY_F)
    for code: Key in [KEY_A, KEY_D]:
        review.camera.transform = start
        physical_key(code, true)
        review._process(0.35 / 1.4)
        physical_key(code, false)
        var expected := Vector3.LEFT if code == KEY_A else Vector3.RIGHT
        check((start.affine_inverse() * review.camera.position).is_equal_approx(expected * 0.35), "Free A/D displacement")
    key(review, KEY_F)
    check(not review.free and review.camera.transform.is_equal_approx(start), "Return to recorded view")


func check_walk(review) -> void:
    var table: MeshInstance3D = review.get_node("Room/RoomGeometry/DiningTabletop")
    var screen := review.get_node_or_null("Room/RoomGeometry/ObservedScreen") as MeshInstance3D
    review.seek(0)
    key(review, KEY_P)
    for i in 30:
        await physics_frame
    check(review.walker.is_on_floor(), "P from the opening route view did not land")
    key(review, KEY_P)
    # Isolate the real imported tabletop so other scan triangles cannot catch the player.
    table.global_position += Vector3(8, 0, 0)
    await sync_physics()
    var faces := table.mesh.get_faces()
    var center := table.to_global((faces[0] + faces[1] + faces[2]) / 3.0)
    review.camera.global_position = center + Vector3(0, 1.6, 0.02)
    review.camera.look_at(center)
    key(review, KEY_P)
    for i in 10:
        await physics_frame
    check(review.walking and review.walker.is_on_floor(), "Walk capsule did not land on tabletop")
    check(review.get_node("HUD/Target").text.contains("DiningTabletop"), "Walk HUD missed solid table")
    var before: Transform3D = table.transform
    var start: Vector3 = review.walker.position
    key(review, KEY_E)
    await sync_physics()
    check(is_equal_approx(table.position.distance_to(before.origin), 1.5), "E did not move the table")
    physical_key(KEY_W, true)
    for i in 12:
        await physics_frame
    physical_key(KEY_W, false)
    var travel: Vector3 = review.walker.position - start
    check(Vector2(travel.x, travel.z).length() > 0.15 and travel.y < -0.05, "Walk input or gravity failed in cleared space")
    key(review, KEY_E)
    await sync_physics()
    check(table.transform.is_equal_approx(before), "E did not restore the authored transform")
    if screen:
        # Look at the exposed side of the patch, away from the backing shell.
        faces = screen.mesh.get_faces()
        var normal := (faces[1] - faces[0]).cross(faces[2] - faces[0]).normalized()
        center = screen.to_global((faces[0] + faces[1] + faces[2]) / 3.0)
        review.walker.global_position = center - normal * 0.03 - Vector3.UP * review.EYE_HEIGHT
        review.walker.velocity = Vector3.ZERO
        review.camera.global_position = review.walker.global_position + Vector3.UP * review.EYE_HEIGHT
        review.camera.look_at(center)
        # Inspect at this pose before the next gravity step.
        review.inspect_target(Vector3.FORWARD)
        check(review.get_node("HUD/Target").text.contains("ObservedScreen  [visual-only]"), "Walk HUD missed visual patch")
        key(review, KEY_E)
        review.inspect_target(Vector3.FORWARD)
        check(review.moved_part == null, "Visual-only patch accepted an edit")
    key(review, KEY_P)
    check(not review.walking and review.camera.transform.is_equal_approx(review.frames[review.index][1]), "P return")


func run() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 3:
        quit(2)
        return
    var folder := args[0]
    var repaired := args[1] == "repaired"
    var edited := args[2] == "edited"
    var layout = load(folder.path_join("generated/layout.tscn")).instantiate()
    root.add_child(layout)
    await sync_physics()
    await check_layout(layout, repaired)
    layout.free()
    var review = load(folder.path_join("review.tscn")).instantiate()
    root.add_child(review)
    await sync_physics()
    var table: MeshInstance3D = review.get_node("Room/RoomGeometry/DiningTabletop")
    check(table.position.is_equal_approx(Vector3(0.4, 0, 0) if edited else Vector3.ZERO), "Authored tabletop translation")
    check(is_equal_approx(table.material_override.roughness, 0.35 if edited else 1.0), "Authored tabletop finish")
    await check_layout(review.get_node("Room"), repaired)
    check_route(review, folder == "res://")
    await check_walk(review)
    print("ARKIT_ROOM ", JSON.stringify({"folder": folder, "revision": args[1], "authored": args[2],
        "shell_faces": review.get_node("Room/RoomGeometry/RoomShell").mesh.get_faces().size() / 3,
        "replayed_frames": review.frames.size(), "failures": failures}))
    quit(0 if failures.is_empty() else 1)

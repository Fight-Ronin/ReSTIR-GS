extends SceneTree

var review
var dest: String
var worst_projection := 0.0


func _initialize() -> void:
    run.call_deferred()


func key(code: Key) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    review._unhandled_input(event)


func capture(name_: String) -> bool:
    await process_frame
    await RenderingServer.frame_post_draw
    return root.get_texture().get_image().save_png(dest.path_join(name_ + ".png")) == OK


func run() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 2:
        quit(2)
        return
    var mode := args[0]
    dest = args[1]
    if DirAccess.make_dir_recursive_absolute(dest) != OK:
        quit(2)
        return
    review = load("res://review.tscn").instantiate()
    root.add_child(review)
    await process_frame
    review.get_node("HUD").visible = false
    review.set_process(false)
    var shell: MeshInstance3D = review.get_node("Room/RoomGeometry/RoomShell")
    var top: MeshInstance3D = review.get_node("Room/RoomGeometry/DiningTabletop")
    var finish := top.material_override as StandardMaterial3D
    var corrected: bool = review.has_node("Room/RoomGeometry/ObservedScreen")
    var edited := Color(0.12, 0.65, 0.48, 1.0)
    if not finish or finish.resource_path != "res://tabletop.tres" or shell.get_active_material(0) == finish or not shell.get_active_material(0).vertex_color_use_as_albedo:
        push_error("Authored finish did not resolve on the tabletop alone")
        quit(1)
        return
    if mode == "save":
        finish.albedo_color = edited
        if ResourceSaver.save(finish) != OK:
            quit(1)
            return
    var expect_edit := mode in ["save", "reopen", "revised"]
    if not finish.albedo_color.is_equal_approx(edited if expect_edit else Color.WHITE):
        push_error("Unexpected finish after loading the room")
        quit(1)
        return
    if corrected != (mode in ["candidate", "revised"]):
        push_error("Unexpected geometry revision")
        quit(1)
        return
    review.set_view(review.get_node("Room").get_meta("route").get_meta("tabletop_view"))
    if not await capture("tabletop"):
        quit(1)
        return
    if mode in ["baseline", "candidate"]:
        key(KEY_R)
        for i in review.frames.size():
            if i > 0:
                var delta: float = review.frames[i][0] - review.frames[i-1][0]
                review._process(delta + (0.000001 if i == 1 else 0.0))
            if review.index != i:
                push_error("Timestamp replay missed camera %d" % i)
                quit(1)
                return
            # Calibrated off-axis point at one metre, projected into source pixels.
            var k: Vector4 = review.frames[i][2]
            var camera: Camera3D = review.camera
            var actual := camera.unproject_position(camera.to_global(Vector3(0.2, 0.1, -1)))
            actual *= Vector2(review.source_size) / root.get_visible_rect().size
            var expected := Vector2(k.x * 0.2 + k.z, k.w - k.y * 0.1) + Vector2(0.5, 0.5)
            worst_projection = maxf(worst_projection, actual.distance_to(expected))
            if not await capture("frame-%03d" % i):
                quit(1)
                return
        if review.playing or worst_projection > 0.15:
            push_error("Route calibration or endpoint failed: %.3f source px" % worst_projection)
            quit(1)
            return
        review.seek(8)
        key(KEY_F)
        var start: Transform3D = review.camera.transform
        for side in [-1, 1]:
            # Use the same physical-key movement path as the interactive viewer.
            review.camera.transform = start
            var move := InputEventKey.new()
            move.physical_keycode = KEY_A if side < 0 else KEY_D
            move.pressed = true
            Input.parse_input_event(move)
            Input.flush_buffered_events()
            review._process(0.35 / 1.4)
            move = move.duplicate()
            move.pressed = false
            Input.parse_input_event(move)
            Input.flush_buffered_events()
            var local: Vector3 = start.affine_inverse() * review.camera.position
            if not local.is_equal_approx(Vector3(side * 0.35, 0, 0)):
                push_error("Free movement failed: %s" % local)
                quit(1)
                return
            if not await capture("left" if side < 0 else "right"):
                quit(1)
                return
        key(KEY_F)
        if review.free or not start.is_equal_approx(review.camera.transform):
            quit(1)
            return
    print("ROUTE_ROOM ", JSON.stringify({"mode": mode, "frames": review.frames.size(),
        "edited": expect_edit, "corrected": corrected, "max_projection_px": worst_projection}))
    quit(0)

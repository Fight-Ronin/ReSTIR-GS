extends SceneTree

# Run with the editor binary and a graphical renderer from the Godot project.
# Images are unscaled viewport pixels. Poses map camera-local into radio-local
# coordinates, with +Y up and -Z forward. Distances are metres.
func _initialize() -> void:
    capture.call_deferred()

func capture() -> void:
    var level := preload("res://radio.tscn").instantiate()
    root.add_child(level)
    var radio: Node3D = level.get_node("Radio")
    var camera: Camera3D = level.get_node("Camera")
    level.get_node("Readout").hide()
    level.get_node("Help").hide()
    var views := {
        "source_volume": Vector3(-0.12, 0.04, 0.43),
        "source_station": Vector3(0.12, 0.04, 0.43),
        "heldout_left": Vector3(-0.14, 0.08, 0.55),
        "heldout_right": Vector3(0.16, 0.025, 0.55)
    }
    var out := ProjectSettings.globalize_path("res://../../outputs/playlatch/views/")
    if DirAccess.make_dir_recursive_absolute(out) != OK:
        quit(1)
        return
    var metadata := {}
    for key in views:
        camera.global_position = radio.to_global(views[key])
        camera.look_at(radio.global_position, Vector3.UP)
        await RenderingServer.frame_post_draw
        var frame := root.get_texture().get_image()
        if frame.save_png(out + key + ".png") != OK:
            quit(1)
            return
        var pose := radio.global_transform.affine_inverse() * camera.global_transform
        var rows := []
        for i in range(3):
            rows.append([pose.basis.x[i], pose.basis.y[i], pose.basis.z[i], pose.origin[i]])
        rows.append([0, 0, 0, 1])
        var focal := frame.get_height() / (2 * tan(deg_to_rad(camera.fov / 2)))
        metadata[key] = {"camera_to_radio": rows, "w": frame.get_width(), "h": frame.get_height(),
            "fx": focal, "fy": focal, "cx": frame.get_width()/2.0, "cy": frame.get_height()/2.0}
    var file := FileAccess.open(out + "cameras.json", FileAccess.WRITE)
    if file == null:
        quit(1)
        return
    file.store_string(JSON.stringify(metadata, "  ") + "\n")
    level.get_node("Radio/Audio").stop()
    level.queue_free()
    await process_frame
    await process_frame
    quit()

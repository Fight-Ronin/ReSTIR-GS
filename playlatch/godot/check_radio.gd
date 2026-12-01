extends SceneTree

# Exercise the same viewport events as a player. The --write-movie option can
# record this short playthrough with the normal renderer.
var failed := false

func _initialize() -> void:
    run.call_deferred()

func check(ok: bool, description: String) -> void:
    if ok:
        print("PASS ", description)
    else:
        failed = true
        push_error(description)

func drag(start: Vector2, displacement: float) -> void:
    var button := InputEventMouseButton.new()
    button.button_index = MOUSE_BUTTON_LEFT
    button.position = start
    button.pressed = true
    root.push_input(button, true)
    for i in range(1, 21):
        var motion := InputEventMouseMotion.new()
        motion.position = start + Vector2(displacement * i / 20, 0)
        motion.button_mask = MOUSE_BUTTON_MASK_LEFT
        root.push_input(motion, true)
        await process_frame
    button.position = start + Vector2(displacement, 0)
    button.pressed = false
    root.push_input(button, true)

func run() -> void:
    var level := preload("res://radio.tscn").instantiate()
    root.add_child(level)
    await physics_frame
    await physics_frame
    var radio = level.get_node("Radio")
    var camera: Camera3D = level.get_node("Camera")
    var left := camera.unproject_position(radio.get_node("Volume").global_position)
    var right := camera.unproject_position(radio.get_node("Station").global_position)
    var fixed: int = radio.rig.find_bone("Fixed")
    var initial_plate: Transform3D = radio.rig.get_bone_global_pose(fixed)
    var initial_pose: Transform3D = radio.rig.get_bone_global_pose(radio.tuner)
    var placement: Transform3D = radio.global_transform
    await drag(left, -150)
    check(radio.volume == 0 and radio.audio.volume_linear < 0.001 and radio.station == 0, "volume reaches mute on station A")
    await drag(left, 150)
    check(radio.volume == 1 and radio.station == 0 and initial_pose.is_equal_approx(radio.rig.get_bone_global_pose(radio.tuner)), "maximum volume leaves tuning unchanged")
    var source: AudioStream = radio.audio.stream
    var left_pose: Transform3D = radio.knob.transform
    await drag(right, 150)
    var pose: Transform3D = radio.rig.get_bone_global_pose(radio.tuner)
    check(radio.station == 1 and radio.audio.stream != source and radio.volume == 1 and radio.knob.transform.is_equal_approx(left_pose), "station B changes audio independently")
    check(not initial_pose.basis.is_equal_approx(pose.basis) and initial_pose.origin.is_equal_approx(pose.origin), "tuner rotates about its authored pivot")
    check(initial_plate.is_equal_approx(radio.rig.get_bone_global_pose(fixed)), "dial support stays fixed")
    await drag((left + right) / 2, -150)
    check(radio.volume == 1 and radio.station == 1, "gap misses both controls")
    await drag(right, -150)
    check(radio.station == 0 and radio.audio.stream == source and radio.volume == 1, "station A restored independently")
    check(radio.global_transform.is_equal_approx(placement), "level placement preserved during play")
    radio.audio.stop()
    level.queue_free()
    await process_frame
    await process_frame
    quit(1 if failed else 0)

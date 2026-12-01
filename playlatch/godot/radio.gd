extends Node3D

const PROGRAMS = [preload("res://assets/station_a.wav"), preload("res://assets/station_b.wav")]
const DRAG_PIXELS := 140.0

var volume := 0.5
var station := 0
var tuning := 0.0
var active_control: CollisionObject3D
var press_x := 0.0
var press_value := 0.0
@onready var audio: AudioStreamPlayer = $Audio
@onready var knob: Node3D = $Visual.find_child("VolumeKnob", true, false)
@onready var rig: Skeleton3D = $Visual.find_children("*", "Skeleton3D", true, false)[0]
@onready var tuner := rig.find_bone("Tuner")

func _ready() -> void:
    _update_radio()

func _unhandled_input(event: InputEvent) -> void:
    if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
        active_control = null
        if event.pressed:
            var camera := get_viewport().get_camera_3d()
            var origin := camera.project_ray_origin(event.position)
            var end := origin + camera.project_ray_normal(event.position) * 2
            var query := PhysicsRayQueryParameters3D.create(origin, end)
            active_control = get_world_3d().direct_space_state.intersect_ray(query).get("collider")
            press_x = event.position.x
            press_value = volume if active_control == $Volume else tuning
    elif event is InputEventMouseMotion and active_control != null:
        var value := clampf(press_value + (event.position.x - press_x) / DRAG_PIXELS, 0, 1)
        if active_control == $Volume:
            volume = value
        elif active_control == $Station:
            tuning = value
        _update_radio()

func _update_radio() -> void:
    knob.rotation.z = lerpf(1.9, -1.9, volume)
    var rest := rig.get_bone_global_rest(tuner)
    var axis := (rig.global_basis * rest.basis).inverse() * global_basis.z
    var rotation_offset := Quaternion(axis.normalized(), lerpf(1.9, -1.9, tuning))
    rig.set_bone_pose_rotation(tuner, rig.get_bone_rest(tuner).basis.get_rotation_quaternion() * rotation_offset)
    station = roundi(tuning)
    if audio.stream != PROGRAMS[station]:
        audio.stream = PROGRAMS[station]
        audio.play()
    audio.volume_linear = volume
    get_node("../Readout").text = "Volume  %d%%      Station  %s" % [roundi(volume * 100), ["A", "B"][station]]

@tool
extends EditorPlugin

const RoomPanel := preload("panel.gd")
var panel: VBoxContainer


func _enter_tree() -> void:
    panel = RoomPanel.new()
    add_control_to_bottom_panel(panel, "PlayLatch")


func _exit_tree() -> void:
    remove_control_from_bottom_panel(panel)
    panel.queue_free()

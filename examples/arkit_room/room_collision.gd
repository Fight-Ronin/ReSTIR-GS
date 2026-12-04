extends Node3D


func _ready() -> void:
    for part: MeshInstance3D in find_children("*", "MeshInstance3D", true, false):
        var extras: Dictionary = part.get_parent().get_meta("extras", {}).duplicate()
        extras.merge(part.get_meta("extras", {}), true)
        var part_id: String = extras.get("part_id", part.name)
        part.set_meta("part_id", part_id)
        if extras.get("visual_only", false):
            part.set_meta("playlatch_visual_only", true)
            continue
        if not part.mesh or part.get_children().any(func(child): return child.is_in_group("playlatch_collider")):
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

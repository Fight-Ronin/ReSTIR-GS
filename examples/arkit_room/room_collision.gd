extends Node3D


func _ready() -> void:
    for part: MeshInstance3D in find_children("*", "MeshInstance3D", true, false):
        var extras: Dictionary = part.get_parent().get_meta("extras", {}).duplicate()
        extras.merge(part.get_meta("extras", {}), true)
        var part_id: String = extras.get("part_id", part.name)
        part.set_meta("part_id", part_id)
        if part.mesh:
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

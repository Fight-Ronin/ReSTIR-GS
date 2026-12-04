extends SceneTree

# Replace only the in-process resource cache entry, then instantiate the real inherited scene.
func _initialize() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 2:
        quit(2)
        return
    var data := PackedByteArray()
    var length := args[1].to_int()
    while data.size() < length:
        var chunk := OS.read_buffer_from_stdin(mini(65536, length - data.size()))
        if chunk.is_empty():
            quit(2)
            return
        data.append_array(chunk)
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_buffer(data, "", state) != OK:
        quit(2)
        return
    var base := doc.generate_scene(state)
    var packed := PackedScene.new()
    if packed.pack(base) != OK:
        base.free()
        quit(2)
        return
    base.free()
    packed.take_over_path(args[0])
    var finish := load("res://tabletop.tres") as StandardMaterial3D
    finish.albedo_color = Color.CYAN
    var room := (load("res://room.tscn") as PackedScene).instantiate()
    var matches: Array[MeshInstance3D] = []
    var painted: Array[String] = []
    var triangles := 0
    for part: MeshInstance3D in room.find_children("*", "MeshInstance3D", true, false):
        if part.material_override == finish:
            painted.append(str(part.name))
        if part.get_meta("extras", {}).get("part_id") == "tabletop":
            matches.append(part)
            triangles += part.mesh.get_faces().size() / 3
    # Apply the two v1 edits by exact ID only when there is a unique recipient.
    var moved: Array[String] = []
    if matches.size() == 1:
        var target := matches[0]
        var start := target.position
        target.material_override = finish
        target.position += Vector3(0.5, 0.0, 0.0)
        if target.position.is_equal_approx(start + Vector3(0.5, 0.0, 0.0)):
            moved.append(str(target.name))
    print("RESULT ", JSON.stringify({"inherited_material": painted, "id_matches": matches.size(),
            "matched_triangles": triangles, "moved": moved}))
    room.free()
    quit()

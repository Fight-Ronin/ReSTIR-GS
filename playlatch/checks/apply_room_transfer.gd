extends SceneTree


func _initialize() -> void:
    call_deferred("run")


func run() -> void:
    var args := OS.get_cmdline_user_args()
    if args.size() != 3 and not (args.size() == 4 and args[3] == "--confirm-split"):
        quit(2)
        return
    var manifest = JSON.parse_string(FileAccess.get_file_as_string(args[1]))
    if not manifest is Dictionary or manifest.get("schema_version") != 1 or manifest.parts.size() != 1:
        push_error("Expected a single edited part in a WP-2A manifest")
        quit(2)
        return
    var bytes := FileAccess.get_file_as_bytes(args[0])
    var hash_ctx := HashingContext.new()
    hash_ctx.start(HashingContext.HASH_SHA256)
    hash_ctx.update(bytes)
    if hash_ctx.finish().hex_encode() != manifest.v2_sha256:
        push_error("Manifest belongs to a different GLB")
        quit(2)
        return
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    if doc.append_from_buffer(bytes, "", state) != OK:
        quit(2)
        return
    var base := doc.generate_scene(state)
    var packed := PackedScene.new()
    if base == null or packed.pack(base) != OK:
        quit(2)
        return
    base.free()
    packed.take_over_path(args[2])
    var layout := (load("res://generated/layout.tscn") as PackedScene).instantiate()
    root.add_child(layout)
    var inherited := load("res://room.tscn") as PackedScene
    var finish := load("res://tabletop.tres") as StandardMaterial3D
    var result := {}
    var methods := ["baseline_exact_id", "source_backed"]
    if manifest.parts[0].source_backed.translation_requires_confirmation and args.size() == 4:
        methods.insert(1, "source_pending_confirmation")
    for method in methods:
        var room := inherited.instantiate()
        root.add_child(room)
        var confirmed: bool = method == "source_backed" and args.size() == 4
        result[method] = measure_scene(state, layout, room, manifest, finish, method, confirmed)
        room.free()
        if result[method].is_empty():
            layout.free()
            quit(1)
            return
    layout.free()
    print("RESULT ", JSON.stringify(result))
    quit()


func measure_scene(state: GLTFState, layout: Node, room: Node, manifest: Dictionary,
        finish: StandardMaterial3D, method: String, confirmed: bool) -> Dictionary:
    var part: Dictionary = manifest.parts[0]
    var rgba: Array = part.edits.material_rgba
    finish.albedo_color = Color(rgba[0], rgba[1], rgba[2], rgba[3])
    finish.vertex_color_use_as_albedo = false
    var xyz: Array = part.edits.translation_world_m
    var step := Vector3(xyz[0], xyz[1], xyz[2])
    var instances := {}
    var starts := {}
    var matches := []
    for entry: Dictionary in manifest.nodes:
        var i := int(entry.index)
        var path := state.get_nodes()[i].get_scene_node_path(state)
        var node := room.get_node_or_null(path) as MeshInstance3D
        var original := layout.get_node_or_null(path) as MeshInstance3D
        if node == null or original == null:
            push_error("Missing imported mesh at " + str(path))
            return {}
        instances[i] = node
        starts[i] = original.global_transform
        if node.get_meta("extras", {}).get("part_id") == part.part_id:
            matches.append(i)
        # Remove only the tested inherited finish before source-backed replay.
        if method != "baseline_exact_id" and node.material_override == finish:
            node.material_override = original.material_override

    var recipients: Array = part.source_backed.recipients
    if method == "baseline_exact_id":
        if PackedInt32Array(matches) != PackedInt32Array(part.baseline_exact_id.matches):
            push_error("Godot exact ID matches %s differ from manifest %s" % [matches, part.baseline_exact_id.matches])
            return {}
        recipients = matches if matches.size() == 1 else []
    elif part.source_backed.blocked != recipients.is_empty():
        return {}

    for id in recipients:
        var target: MeshInstance3D = instances[int(id)]
        var initial: Transform3D = starts[int(id)]
        target.material_override = finish
        if method == "baseline_exact_id" or not part.source_backed.translation_requires_confirmation or confirmed:
            target.global_position = initial.origin + step

    var observations := {}
    for i in instances:
        var node: MeshInstance3D = instances[i]
        var start: Transform3D = starts[i]
        var delta := node.global_position - start.origin
        if not node.global_basis.is_equal_approx(start.basis) or (not delta.is_zero_approx() and not delta.is_equal_approx(step)):
            push_error("Unexpected world transform " + str(node.name))
            return {}
        var painted := 0
        var faces := 0
        for surface in node.mesh.get_surface_count():
            var vertices: int = node.mesh.surface_get_array_len(surface)
            var indices: int = node.mesh.surface_get_array_index_len(surface)
            var triangles := (indices if indices > 0 else vertices) / 3
            var material := node.get_active_material(surface) as StandardMaterial3D
            faces += triangles
            if material == finish and material.albedo_color.is_equal_approx(Color(rgba[0], rgba[1], rgba[2], rgba[3])) and not material.vertex_color_use_as_albedo:
                painted += triangles
        observations[state.json.nodes[i].name] = {"faces": faces, "painted": painted,
                "moved": delta.is_equal_approx(step)}
    return observations

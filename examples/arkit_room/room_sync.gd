extends Node3D

@export var manifest_name: String
@export var repair_store_path: String
var _hash: String
var _pending := {}
var _alerts := PackedStringArray()


func pending_confirmations() -> Array:
    return _pending.keys()


func diagnostics() -> PackedStringArray:
    return _alerts.duplicate()


func _read_records() -> Variant:
    if not FileAccess.file_exists(repair_store_path):
        return []
    var records = JSON.parse_string(FileAccess.get_file_as_string(repair_store_path))
    if records is Array and records.all(func(record): return record is Dictionary):
        return records
    return null


func _record(part: Dictionary) -> Dictionary:
    return {"v2_sha256": _hash, "part_name": part.name, "decision": "confirmed_split",
        "recipients": part.source_backed.recipients}


func _move(group: Dictionary) -> void:
    # A mesh may parent another mesh. Preserve every other mesh's world position
    # and compute all destinations before moving any parent.
    var destinations := {}
    for mesh: MeshInstance3D in $Geometry.find_children("*", "MeshInstance3D", true, false):
        destinations[mesh] = mesh.global_position
        if mesh in group.nodes:
            destinations[mesh] += group.delta
            mesh.set_meta("playlatch_pending", false)
    for mesh: MeshInstance3D in destinations:
        if mesh.global_position != destinations[mesh]:
            mesh.global_position = destinations[mesh]


func confirm_part(part_name: String) -> bool:
    if not _pending.has(part_name):
        return false
    var group: Dictionary = _pending[part_name]
    var records = _read_records()
    if records == null:
        return false
    var record := _record(group.part)
    if not record in records:
        records.append(record)
        var path := ProjectSettings.globalize_path(repair_store_path)
        if DirAccess.make_dir_recursive_absolute(path.get_base_dir()) != OK:
            return false
        var temporary := path + "." + Crypto.new().generate_random_bytes(12).hex_encode()
        var file := FileAccess.open(temporary, FileAccess.WRITE)
        if file == null:
            return false
        var saved := file.store_string(JSON.stringify(records) + "\n")
        file.close()
        if not saved or DirAccess.rename_absolute(temporary, path) != OK:
            DirAccess.remove_absolute(temporary)
            return false
    _move(group)
    _pending.erase(part_name)
    return true


func _mesh_at(entry: Dictionary) -> MeshInstance3D:
    var node: Node = $Geometry/Revision
    for slot in entry.path_indices:
        if int(slot) < 0 or int(slot) >= node.get_child_count():
            return null
        node = node.get_child(int(slot))
    var mesh := node as MeshInstance3D
    if mesh == null or mesh.mesh == null or mesh.mesh.get_faces().size() != int(entry.faces) * 3:
        return null
    var bounds := mesh.get_aabb()
    var lo: Array = entry.local_bounds[0]
    var hi: Array = entry.local_bounds[1]
    if not bounds.position.is_equal_approx(Vector3(lo[0], lo[1], lo[2])) or (
        not bounds.end.is_equal_approx(Vector3(hi[0], hi[1], hi[2]))):
        return null
    if entry.part_id != null and mesh.get_meta("extras", {}).get("part_id") != entry.part_id:
        return null
    return mesh


func _apply(part: Dictionary, indexed: Dictionary, records: Array) -> void:
    var decision: Dictionary = part.source_backed
    if decision.blocked:
        _alerts.append("%s · %s" % [part.name, decision.status])
        for metric in decision.metrics:
            if metric.inside_px > 0 and indexed.has(int(metric.node)):
                indexed[int(metric.node)].set_meta("playlatch_blocked", true)
        return
    var targets: Array[MeshInstance3D] = []
    for id in decision.recipients:
        targets.append(indexed[int(id)])
    var anchor := $RoomGeometry.get_node_or_null(NodePath(part.reference_node)) as MeshInstance3D
    if anchor == null:
        _alerts.append("%s · authored edit path unavailable" % part.name)
        return
    var edit: Dictionary = part.edits
    var delta := global_basis * anchor.position
    if edit.has("translation_world_m"):
        var xyz: Array = edit.translation_world_m
        delta = Vector3(xyz[0], xyz[1], xyz[2])
    var finish := anchor.material_override
    if edit.has("material_path"):
        var path: String = edit.material_path
        if path.is_relative_path():
            path = get_script().resource_path.get_base_dir().get_base_dir().path_join(path)
        finish = load(path) as Material
        if finish == null:
            _alerts.append("%s · material unavailable" % part.name)
            return
    if edit.has("material_rgba"):
        var color: Array = edit.material_rgba
        if finish == null:
            finish = StandardMaterial3D.new()
        if not finish is BaseMaterial3D:
            _alerts.append("%s · material does not support albedo" % part.name)
            return
        finish = finish.duplicate()
        finish.albedo_color = Color(color[0], color[1], color[2], color[3])
        finish.vertex_color_use_as_albedo = false
    for node in targets:
        if finish:
            node.material_override = finish
    var group := {"part": part, "nodes": targets, "delta": delta}
    if decision.status == "matched_split" and not _record(part) in records:
        _pending[part.name] = group
        for node in targets:
            node.set_meta("playlatch_pending", true)
    else:
        _move(group)


func _ready() -> void:
    var generated: String = get_script().resource_path.get_base_dir()
    var manifest = JSON.parse_string(FileAccess.get_file_as_string(generated.path_join(manifest_name)))
    if not manifest is Dictionary or manifest.get("schema_version") != 1 or manifest.room_id != get_meta("playlatch_room"):
        _alerts.append("Transfer manifest unavailable")
        return
    _hash = manifest.v2_sha256
    var glb: String = $Geometry/Revision.scene_file_path
    if glb.get_file() != "room-" + _hash.left(20) + ".glb" or (
        FileAccess.file_exists(glb) and FileAccess.get_sha256(glb) != _hash):
        _alerts.append("Transfer geometry hash mismatch")
        return
    if repair_store_path.is_empty():
        repair_store_path = "user://playlatch_repairs/%s.json" % str(manifest.room_id).validate_filename()
    var records = _read_records()
    if records == null:
        _alerts.append("Cannot read split confirmations")
        records = []
    var indexed := {}
    for entry in manifest.nodes:
        var node := _mesh_at(entry)
        if node == null:
            _alerts.append("Imported mesh path mismatch · %s" % entry.name)
            return
        indexed[int(entry.index)] = node
    for part in manifest.parts:
        _apply(part, indexed, records)
    $RoomGeometry.free()

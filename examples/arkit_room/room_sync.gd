extends Node3D

@export var manifest_name: String
@export var repair_store_path: String
var _hash: String
var _pending := {}
var _alerts := PackedStringArray()
var _imported_meshes: Array[MeshInstance3D] = []
const CONFIRMATIONS := {"matched_split": "confirmed_split", "matched_relocated": "confirmed_relocated"}


func pending_confirmations() -> Array:
    return _pending.keys()


func diagnostics() -> PackedStringArray:
    var messages := _alerts.duplicate()
    for part_name in _pending:
        var count: int = _pending[part_name].attachment_count
        if count > 0:
            messages.append("%s · %d pending attachment(s)" % [part_name, count])
    return messages


func _read_records() -> Variant:
    if not FileAccess.file_exists(repair_store_path):
        return []
    var records = JSON.parse_string(FileAccess.get_file_as_string(repair_store_path))
    if records is Array and records.all(func(record): return record is Dictionary):
        return records
    return null


func _record(part: Dictionary) -> Dictionary:
    return {"v2_sha256": _hash, "part_name": part.name, "decision": CONFIRMATIONS[part.source_backed.status],
        "recipients": part.source_backed.recipients}


func _move(group: Dictionary) -> void:
    # A mesh may parent another mesh. Preserve every other mesh's world position
    # and compute all destinations before moving any parent.
    var destinations := {}
    for mesh in _imported_meshes:
        if not is_instance_valid(mesh) or not $Geometry.is_ancestor_of(mesh):
            continue
        destinations[mesh] = mesh.global_position
        if mesh in group.nodes:
            destinations[mesh] += group.delta
            if mesh.has_meta("playlatch_pending"):
                mesh.remove_meta("playlatch_pending")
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
    for node in group.suspended:
        if is_instance_valid(node):
            for property in group.suspended[node]:
                node.set(property, group.suspended[node][property])
            node.remove_meta("playlatch_pending")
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


func _suspend(node: Node, flag: StringName, saved: Dictionary) -> void:
    var state := {"process_mode": node.process_mode}
    if node is Area3D:
        state.monitoring = node.monitoring
        state.monitorable = node.monitorable
        node.monitoring = false
        node.monitorable = false
    elif node is CollisionShape3D:
        state.disabled = node.disabled
        node.disabled = true
    node.process_mode = Node.PROCESS_MODE_DISABLED
    node.set_meta(flag, true)
    saved[node] = state
    for child in node.get_children():
        _suspend(child, flag, saved)


func _hold(anchor: MeshInstance3D, part_name: String, reason: String) -> void:
    var count := anchor.get_child_count() if anchor != null else 0
    if count == 0:
        _alerts.append("%s · %s" % [part_name, reason])
        return
    var container := get_node_or_null("BlockedAttachments")
    if container == null:
        container = Node3D.new()
        container.name = "BlockedAttachments"
        add_child(container)
    for child in anchor.get_children():
        _suspend(child, &"playlatch_blocked", {})
        anchor.remove_child(child)
        container.add_child(child, true)
    _alerts.append("%s · blocked · held %d attachment(s) (%s)" % [part_name, count, reason])


func _attach(anchor: MeshInstance3D, targets: Array[MeshInstance3D], group: Dictionary, pending: bool) -> void:
    # Remove the authored translation from the coordinate frame. _move applies it once.
    var rest := Transform3D(anchor.global_basis, anchor.get_parent_node_3d().global_position)
    if group.part.source_backed.status == "matched_relocated":
        var relocation: Dictionary = group.part.source_backed.relocation
        var q: Array = relocation.rotation_quat_xyzw
        var t: Array = relocation.translation_m
        var fitted := Transform3D(Basis(Quaternion(q[0], q[1], q[2], q[3])), Vector3(t[0], t[1], t[2]))
        rest = $Geometry.global_transform * fitted * global_transform.affine_inverse() * rest
    for child in anchor.get_children():
        var target := targets[0]
        if pending:
            _suspend(child, &"playlatch_pending", group.suspended)
        anchor.remove_child(child)
        if child is Node3D:
            var pose: Transform3D = rest * child.transform
            if targets.size() > 1 and not child.position.is_zero_approx():
                var nearest := INF
                for piece in targets:
                    var center := piece.to_global(piece.get_aabb().get_center())
                    var distance := center.distance_squared_to(pose.origin)
                    if distance < nearest:
                        nearest = distance
                        target = piece
            child.transform = target.global_transform.affine_inverse() * pose
        target.add_child(child, true)


func _apply(part: Dictionary, indexed: Dictionary, records: Array) -> void:
    var decision: Dictionary = part.source_backed
    var anchor := $RoomGeometry.get_node_or_null(NodePath(part.reference_node)) as MeshInstance3D
    if decision.blocked:
        _hold(anchor, part.name, decision.status)
        for metric in decision.metrics:
            if metric.inside_px > 0 and indexed.has(int(metric.node)):
                indexed[int(metric.node)].set_meta("playlatch_blocked", true)
        return
    var targets: Array[MeshInstance3D] = []
    for id in decision.recipients:
        targets.append(indexed[int(id)])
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
            _hold(anchor, part.name, "material unavailable")
            return
    if edit.has("material_rgba"):
        var color: Array = edit.material_rgba
        if finish == null:
            finish = StandardMaterial3D.new()
        if not finish is BaseMaterial3D:
            _hold(anchor, part.name, "material does not support albedo")
            return
        finish = finish.duplicate()
        finish.albedo_color = Color(color[0], color[1], color[2], color[3])
        finish.vertex_color_use_as_albedo = false
    for node in targets:
        if finish:
            node.material_override = finish
    var group := {"part": part, "nodes": targets, "delta": delta,
        "attachment_count": anchor.get_child_count(), "suspended": {}}
    var pending: bool = CONFIRMATIONS.has(decision.status) and not _record(part) in records
    _attach(anchor, targets, group, pending)
    if pending:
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
        _alerts.append("Cannot read repair confirmations")
        records = []
    var indexed := {}
    for entry in manifest.nodes:
        var node := _mesh_at(entry)
        if node == null:
            _alerts.append("Imported mesh path mismatch · %s" % entry.name)
            return
        indexed[int(entry.index)] = node
    _imported_meshes.assign($Geometry.find_children("*", "MeshInstance3D", true, false))
    for part in manifest.parts:
        _apply(part, indexed, records)
    $RoomGeometry.free()

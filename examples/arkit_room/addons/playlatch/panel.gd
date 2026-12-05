@tool
extends VBoxContainer

const DECISIONS := {"matched_split": "confirmed_split", "matched_relocated": "confirmed_relocated"}

var project_root := "res://"
var room_id := ""
var manifest_name := ""
var v2_sha256 := ""
var repair_store_path := ""
var _manifest := {}
var _records: Variant
var _blocked_report := false
var _message := ""
var _header: Label
var _rows: VBoxContainer
var _notice: Label
var _paths := {}
var _preview: MeshInstance3D


func _read_json(path: String) -> Variant:
    var file := FileAccess.open(path, FileAccess.READ)
    if file == null:
        return null
    var parser := JSON.new()
    if parser.parse(file.get_as_text()) != OK:
        return null
    return parser.data


func _read_records() -> Variant:
    if not FileAccess.file_exists(repair_store_path):
        return []
    var records = _read_json(repair_store_path)
    if records is Array and records.all(func(entry): return entry is Dictionary):
        return records
    return null


func _load_manifest(filename: String) -> bool:
    _manifest = {}
    if filename != filename.get_file() or not filename.match("transfer-*.json"):
        return false
    var data = _read_json(project_root.path_join("generated").path_join(filename))
    if not data is Dictionary or data.get("schema_version") != 1 or data.get("room_id") != room_id:
        return false
    if not data.get("v2_sha256") is String or data.v2_sha256.length() != 64:
        return false
    if not data.get("parts") is Array or not data.get("nodes") is Array:
        return false
    for node in data.nodes:
        if not node is Dictionary or not node.has("index") or not node.get("name") is String:
            return false
    for part in data.parts:
        if not part is Dictionary or not part.get("name") is String or not part.get("source_backed") is Dictionary:
            return false
        var decision: Dictionary = part.source_backed
        if not decision.get("status") is String or not decision.get("recipients") is Array:
            return false
    _manifest = data
    return true


func refresh(root: String = "res://") -> void:
    project_root = root
    _blocked_report = false
    _manifest = {}
    _message = ""
    var fields := {}
    var file := FileAccess.open(root.path_join("generated/layout.tscn"), FileAccess.READ)
    if file:
        # Read the generated root's serialized strings before GLB import is available.
        var in_root := false
        while file.get_position() < file.get_length():
            var line := file.get_line().strip_edges()
            if line.begins_with("[node "):
                if in_root:
                    break
                in_root = true
            elif in_root:
                var key := line.get_slice("=", 0).strip_edges()
                if key in ["metadata/playlatch_room", "manifest_name", "repair_store_path"]:
                    var value = JSON.parse_string(line.substr(line.find("=") + 1))
                    if value is String:
                        fields[key] = value
    room_id = fields.get("metadata/playlatch_room", "")
    manifest_name = fields.get("manifest_name", "")
    repair_store_path = fields.get("repair_store_path", "")
    if repair_store_path.is_empty():
        repair_store_path = "user://playlatch_repairs/%s.json" % room_id.validate_filename()
    _records = _read_records()
    if room_id.is_empty():
        _message = "Cannot read the room ID from generated/layout.tscn."
    elif not manifest_name.is_empty() and not _load_manifest(manifest_name):
        _message = "Cannot read the active transfer report: " + manifest_name
    elif _records == null:
        _message = "Cannot read confirmations: " + repair_store_path
    v2_sha256 = _manifest.get("v2_sha256", "")
    _render()


func _record(part: Dictionary) -> Dictionary:
    return {"v2_sha256": _manifest.v2_sha256, "part_name": part.name,
        "decision": DECISIONS[part.source_backed.status], "recipients": part.source_backed.recipients}


func _can_confirm(decision: Dictionary) -> bool:
    return (not _blocked_report and _records != null and DECISIONS.has(decision.status)
        and not decision.get("blocked", false) and not decision.recipients.is_empty())


func part_summaries() -> Array[Dictionary]:
    var summaries: Array[Dictionary] = []
    var names := {}
    for node in _manifest.get("nodes", []):
        names[int(node.index)] = node.name
    for part in _manifest.get("parts", []):
        var decision: Dictionary = part.source_backed
        var recipients := PackedStringArray()
        for id in decision.recipients:
            recipients.append(names.get(int(id), "#%s" % id))
        var eligible := _can_confirm(decision)
        var confirmed: bool = eligible and _record(part) in _records
        summaries.append({"name": part.name, "status": decision.status, "recipients": recipients,
            "reason": decision.get("reason", ""), "confirmed": confirmed, "pending": eligible and not confirmed,
            "blocked": decision.get("blocked", false) or decision.status in ["rejected_overscope", "unresolved"]})
    return summaries


func _confirmation(part_name: String) -> Dictionary:
    for part in _manifest.get("parts", []):
        if part.name == part_name and _can_confirm(part.source_backed):
            return _record(part)
    return {}


func confirm_part(part_name: String) -> bool:
    var record := _confirmation(part_name)
    if record.is_empty():
        return false
    # The CLI or the running game may have changed the revision or store since display.
    refresh(project_root)
    if record != _confirmation(part_name):
        return false
    if record in _records:
        return true
    var path := ProjectSettings.globalize_path(repair_store_path)
    var saved := false
    if DirAccess.make_dir_recursive_absolute(path.get_base_dir()) == OK:
        var temporary := path + "." + Crypto.new().generate_random_bytes(12).hex_encode()
        var file := FileAccess.open(temporary, FileAccess.WRITE)
        if file:
            var updated: Array = _records.duplicate()
            updated.append(record)
            saved = file.store_string(JSON.stringify(updated) + "\n")
            file.close()
            saved = saved and DirAccess.rename_absolute(temporary, path) == OK
            if not saved:
                DirAccess.remove_absolute(temporary)
    refresh(project_root)
    if not saved:
        _message = "Could not save confirmations: " + repair_store_path
        _render()
    return saved


func build_revise_args(v2_glb: String, selection: String, raw_dir: String) -> PackedStringArray:
    return PackedStringArray(["-m", "playlatch", "revise-room", ProjectSettings.globalize_path(project_root),
        ProjectSettings.globalize_path(v2_glb), ProjectSettings.globalize_path(selection),
        ProjectSettings.globalize_path(raw_dir)])


func run_revise(python: String, v2_glb: String, selection: String, raw_dir: String) -> int:
    var output := []
    var code := OS.execute(python, build_revise_args(v2_glb, selection, raw_dir), output, true)
    refresh(project_root)
    var log_text := "\n".join(output).strip_edges()
    if code == 0:
        if Engine.is_editor_hint():
            EditorInterface.get_resource_filesystem().scan()
    else:
        var result := JSON.new()
        if (code == 1 and result.parse(log_text) == OK and result.data is Dictionary
                and result.data.get("published") == false and result.data.get("manifest") is String):
            var report: String = result.data.manifest
            if report.get_base_dir() == "generated" and _load_manifest(report.get_file()):
                _blocked_report = true
                _message = "Revision blocked · %s · Refresh to view active parts." % report
        if not _blocked_report:
            _message = "revise-room failed (%d)\n%s" % [code, log_text]
    _render()
    return code


func _button(parent: Control, caption: String, action: Callable) -> Button:
    var button := Button.new()
    button.text = caption
    button.pressed.connect(action)
    parent.add_child(button)
    return button


func _label(parent: Control, caption: String) -> Label:
    var label := Label.new()
    label.text = caption
    parent.add_child(label)
    return label


func _ready() -> void:
    var bar := HBoxContainer.new()
    add_child(bar)
    _header = _label(bar, "")
    _header.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    _button(bar, "Refresh", func(): refresh(project_root))
    _label(bar, "3D preview")
    var styles := OptionButton.new()
    bar.add_child(styles)
    for title in ["Clean PBR", "Cel / Toon", "Painterly / Kuwahara", "Retro PS1 / Lo-Fi"]:
        styles.add_item(title)
    styles.item_selected.connect(_set_style)
    var scroll := ScrollContainer.new()
    scroll.custom_minimum_size.y = 90
    scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
    add_child(scroll)
    _rows = VBoxContainer.new()
    _rows.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    scroll.add_child(_rows)
    _notice = _label(self, "")
    _notice.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
    var grid := GridContainer.new()
    grid.columns = 6
    add_child(grid)
    _path_field(grid, "v2.glb", "*.glb", FileDialog.FILE_MODE_OPEN_FILE)
    _path_field(grid, "Selection", "*.json", FileDialog.FILE_MODE_OPEN_FILE)
    _path_field(grid, "Raw directory", "", FileDialog.FILE_MODE_OPEN_DIR)
    _path_field(grid, "Python", "", FileDialog.FILE_MODE_OPEN_FILE)
    _paths.Python.text = "python3"
    _button(self, "Revise from GLB...", _revise_clicked)
    refresh(project_root)


func _path_field(grid: GridContainer, caption: String, filter: String, mode: FileDialog.FileMode) -> void:
    _label(grid, caption)
    var field := LineEdit.new()
    field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    grid.add_child(field)
    _paths[caption] = field
    _button(grid, "Browse…", func():
        var dialog := FileDialog.new()
        dialog.title = caption
        dialog.access = FileDialog.ACCESS_FILESYSTEM
        dialog.file_mode = mode
        if not filter.is_empty():
            dialog.add_filter(filter)
        add_child(dialog)
        dialog.file_selected.connect(func(path): field.text = path)
        dialog.dir_selected.connect(func(path): field.text = path)
        dialog.visibility_changed.connect(func():
            if not dialog.visible:
                dialog.queue_free())
        dialog.popup_centered_ratio(0.65))


func _revise_clicked() -> void:
    for key in _paths:
        if _paths[key].text.strip_edges().is_empty():
            _message = "Choose a path for %s." % key
            _render()
            return
    run_revise(_paths.Python.text, _paths["v2.glb"].text, _paths.Selection.text, _paths["Raw directory"].text)


func _render() -> void:
    if not _rows:
        return
    var revision := "v1 initial room" if manifest_name.is_empty() else manifest_name
    if not v2_sha256.is_empty():
        revision = v2_sha256.left(12)
    if _blocked_report:
        revision += " active · %s blocked" % _manifest.v2_sha256.left(12)
    _header.text = "%s · %s" % [room_id, revision]
    _notice.text = _message
    _notice.visible = not _message.is_empty()
    for child in _rows.get_children():
        _rows.remove_child(child)
        child.queue_free()
    for part in part_summaries():
        var row := HBoxContainer.new()
        _rows.add_child(row)
        var caption := "%s · %s" % [part.name, part.status]
        if part.blocked:
            caption = "⚠ Blocked · " + caption
        if not part.recipients.is_empty():
            caption += " → " + ", ".join(part.recipients)
        var label := _label(row, caption + "\n" + part.reason)
        label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
        label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
        if part.pending:
            _button(row, "Confirm", confirm_part.bind(part.name))
        elif part.confirmed:
            _label(row, "Confirmed")


func _clear_preview() -> void:
    if is_instance_valid(_preview):
        _preview.free()
    _preview = null


func _set_style(index: int) -> void:
    _clear_preview()
    if index == 0 or not Engine.is_editor_hint():
        return
    var camera := EditorInterface.get_editor_viewport_3d(0).get_camera_3d()
    if not camera or not ResourceLoader.exists("res://room_postprocess.gdshader"):
        _message = "Open the room in the 3D viewport to preview its shader."
        _render()
        return
    var material := ShaderMaterial.new()
    material.shader = load("res://room_postprocess.gdshader")
    material.set_shader_parameter("style", index)
    var quad := QuadMesh.new()
    quad.size = Vector2(2, 2)
    _preview = MeshInstance3D.new()
    _preview.mesh = quad
    _preview.material_override = material
    _preview.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    _preview.position.z = -1
    camera.add_child(_preview, false, Node.INTERNAL_MODE_BACK)


func _exit_tree() -> void:
    _clear_preview()

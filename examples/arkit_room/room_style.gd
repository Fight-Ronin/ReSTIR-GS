extends MeshInstance3D

const NAMES := ["Clean PBR", "Cel / Toon", "Painterly / Kuwahara", "Retro PS1 / Lo-Fi"]

@export var world: WorldEnvironment
@export var light: DirectionalLight3D
@onready var clean_environment := world.environment
@onready var clean_energy := light.light_energy
@onready var clean_color := light.light_color
@onready var effect: ShaderMaterial = material_override
var selected := 0


func current_style() -> int:
    return selected


func style_count() -> int:
    return NAMES.size()


func style_name(index: int) -> String:
    return NAMES[index] if index >= 0 and index < style_count() else ""


func set_style(index: int) -> void:
    if index < 0 or index >= style_count() or index == selected:
        return
    selected = index
    visible = index != 0
    effect.set_shader_parameter("style", index)
    if index == 0:
        world.environment = clean_environment
        light.light_energy = clean_energy
        light.light_color = clean_color
        return

    # Each preset starts from the preview's authored environment.
    var env := clean_environment.duplicate() as Environment
    match index:
        1:
            env.ambient_light_energy = 0.85
            env.background_color = Color("#647789")
            light.light_energy = 0.32
            light.light_color = Color.WHITE
        2:
            env.ambient_light_color = Color("#fff1df")
            env.background_color = Color("#a3917c")
            light.light_energy = 0.48
            light.light_color = Color("#fff2dd")
        3:
            env.ambient_light_color = Color("#dcd8ef")
            env.background_color = Color("#756588")
            light.light_energy = 0.52
            light.light_color = Color("#f4d6bd")
    world.environment = env

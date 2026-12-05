shader_type spatial;
render_mode unshaded, fog_disabled, cull_disabled, depth_test_disabled, depth_draw_never;

uniform sampler2D scene_color : hint_screen_texture, repeat_disable, filter_nearest;
uniform sampler2D scene_depth : hint_depth_texture, repeat_disable, filter_nearest;
uniform int style = 1;
const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

void vertex() {
    POSITION = vec4(VERTEX.xy, 1.0, 1.0); // Near plane in reversed Z.
}

vec3 view_position(vec2 uv, mat4 inv_proj) {
    float depth = textureLod(scene_depth, uv, 0.0).r;
    vec4 view = inv_proj * vec4(uv * 2.0 - 1.0, depth, 1.0);
    return view.xyz / view.w;
}

float ink(vec2 uv, vec2 pixel, mat4 inv_proj) {
    // A shared 4x4 footprint supplies forward differences at all nine Sobel taps.
    vec3 p[16];
    for (int y = 0; y < 4; y++) {
        for (int x = 0; x < 4; x++) {
            vec2 sample_uv = clamp(uv + vec2(float(x-1), float(y-1)) * pixel,
                                   0.5 * pixel, vec2(1.0) - 0.5 * pixel);
            p[4*y+x] = view_position(sample_uv, inv_proj);
        }
    }
    vec4 gx = vec4(0.0);
    vec4 gy = vec4(0.0);
    for (int y = 0; y < 3; y++) {
        for (int x = 0; x < 3; x++) {
            int i = 4*y+x;
            vec3 n = cross(p[i+1] - p[i], p[i+4] - p[i]);
            n /= max(length(n), 1e-12);
            // Relative view depth keeps the silhouette threshold stable with distance.
            vec4 feature = vec4(n, clamp(p[i].z / p[5].z, 0.0, 2.0));
            gx += feature * float(x-1) * (y == 1 ? 2.0 : 1.0);
            gy += feature * float(y-1) * (x == 1 ? 2.0 : 1.0);
        }
    }
    float crease = smoothstep(1.0, 2.4, max(length(gx.xyz), length(gy.xyz)));
    float silhouette = smoothstep(0.12, 0.4, length(vec2(gx.w, gy.w)));
    return max(crease, silhouette);
}

vec3 toon(vec2 uv, vec2 pixel, mat4 inv_proj) {
    vec3 color = textureLod(scene_color, uv, 0.0).rgb;
    if (textureLod(scene_depth, uv, 0.0).r == 0.0) {
        return color;
    }
    float luma = dot(color, LUMA);
    float band = (min(floor(sqrt(luma) * 4.0), 3.0) + 0.5) / 4.0;
    vec3 saturated = mix(vec3(luma), color, 1.15);
    vec3 shaded = max(saturated, vec3(0.0)) * (band * band / max(luma, 0.001));
    return mix(shaded, vec3(0.012, 0.009, 0.018), ink(uv, pixel, inv_proj) * 0.9);
}

vec3 painterly(vec2 uv, vec2 pixel, vec2 screen_pixel, vec2 viewport) {
    // Resolution-independent brush footprint so Retina/HiDPI displays keep bold strokes.
    float stroke = max(1.0, viewport.y / 360.0);
    vec2 step_uv = pixel * stroke * 1.35;
    float best_variance = 1e20;
    float worst_variance = 0.0;
    vec3 best = vec3(0.0);
    for (int q = 0; q < 4; q++) {
        vec2 quadrant = vec2((q % 2 == 0) ? -1.0 : 1.0, (q < 2) ? -1.0 : 1.0);
        vec3 sum = vec3(0.0);
        vec3 squares = vec3(0.0);
        for (int y = 0; y <= 3; y++) {
            for (int x = 0; x <= 3; x++) {
                vec2 sample_uv = clamp(uv + quadrant * vec2(float(x), float(y)) * step_uv,
                                       0.5 * pixel, vec2(1.0) - 0.5 * pixel);
                vec3 c = textureLod(scene_color, sample_uv, 0.0).rgb;
                sum += c;
                squares += c * c;
            }
        }
        vec3 mean = sum / 16.0;
        float variance = dot(max(squares / 16.0 - mean * mean, vec3(0.0)), vec3(1.0));
        worst_variance = max(worst_variance, variance);
        if (variance < best_variance) {
            best = mean;
            best_variance = variance;
        }
    }
    // Split-tone oil palette: cool slate shadows, warm ochre highlights, stronger chroma.
    float luma = dot(best, LUMA);
    vec3 vivid = max(mix(vec3(luma), best, 1.38), vec3(0.0));
    vec3 graded = mix(vivid * vec3(0.84, 0.90, 1.08), vivid * vec3(1.16, 1.03, 0.84), smoothstep(0.08, 0.65, luma));
    // Gouache/watercolor pigment pooling along stroke boundaries.
    float edge_pigment = smoothstep(0.008, 0.06, worst_variance - best_variance);
    graded *= 1.0 - 0.34 * edge_pigment;
    // Woven canvas grain scaled to virtual pixels so it remains visible on HiDPI screens.
    vec2 p = screen_pixel / stroke;
    float weave = 0.5 * sin(p.x * 1.45 + 0.35 * sin(p.y * 0.6)) + 0.5 * cos(p.y * 1.55);
    return graded * (1.0 + 0.055 * weave) + vec3(0.022, 0.015, 0.008);
}

const int BAYER[16] = {0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5};

vec3 retro(vec2 uv, vec2 viewport, mat4 inv_proj) {
    vec2 grid = vec2(round(192.0 * viewport.x / viewport.y), 192.0);
    vec2 cell = floor(uv * grid);
    vec2 center = (cell + 0.5) / grid;
    vec3 c = textureLod(scene_color, center, 0.0).rgb;
    float distance_m = -view_position(center, inv_proj).z;
    c = mix(c, vec3(0.18, 0.13, 0.27), smoothstep(0.8, 9.0, distance_m) * 0.8);
    float threshold = (float(BAYER[(int(cell.y) % 4) * 4 + int(cell.x) % 4]) + 0.5) / 16.0;
    vec3 levels = floor(sqrt(clamp(c, vec3(0.0), vec3(1.0))) * 15.0 + threshold) / 15.0;
    return levels * levels;
}

void fragment() {
    vec2 pixel = 1.0 / VIEWPORT_SIZE;
    if (style == 1) {
        ALBEDO = toon(SCREEN_UV, pixel, INV_PROJECTION_MATRIX);
    } else if (style == 2) {
        ALBEDO = painterly(SCREEN_UV, pixel, FRAGCOORD.xy, VIEWPORT_SIZE);
    } else {
        ALBEDO = retro(SCREEN_UV, VIEWPORT_SIZE, INV_PROJECTION_MATRIX);
    }
}

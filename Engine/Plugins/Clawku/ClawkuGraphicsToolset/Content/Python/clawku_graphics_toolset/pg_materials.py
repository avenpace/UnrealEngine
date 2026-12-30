# Clawku fork (UE 5.9): materials whose surface is written as HLSL in a Custom node, built and compiled from code.
#
# make_material() builds the whole graph (input nodes -> one Custom node -> material outputs), compiles it and
# returns the compiler's own errors. A material is named by a digest of everything that shapes it, so changed
# code makes a new asset and an unchanged one is reused.

import hashlib
import json

import unreal

MEL = unreal.MaterialEditingLibrary
OUT_TYPES = {
    'float1': unreal.CustomMaterialOutputType.CMOT_FLOAT1, 'float2': unreal.CustomMaterialOutputType.CMOT_FLOAT2,
    'float3': unreal.CustomMaterialOutputType.CMOT_FLOAT3, 'float4': unreal.CustomMaterialOutputType.CMOT_FLOAT4,
}
PROPERTIES = {
    'BaseColor': unreal.MaterialProperty.MP_BASE_COLOR, 'Metallic': unreal.MaterialProperty.MP_METALLIC,
    'Specular': unreal.MaterialProperty.MP_SPECULAR, 'Roughness': unreal.MaterialProperty.MP_ROUGHNESS,
    'EmissiveColor': unreal.MaterialProperty.MP_EMISSIVE_COLOR, 'Normal': unreal.MaterialProperty.MP_NORMAL,
    'AmbientOcclusion': unreal.MaterialProperty.MP_AMBIENT_OCCLUSION, 'Opacity': unreal.MaterialProperty.MP_OPACITY,
    'OpacityMask': unreal.MaterialProperty.MP_OPACITY_MASK, 'WorldPositionOffset': unreal.MaterialProperty.MP_WORLD_POSITION_OFFSET,
    'SubsurfaceColor': unreal.MaterialProperty.MP_SUBSURFACE_COLOR,
}
# Built-in inputs a Custom node can be fed: name -> expression class.
SOURCES = {
    'WorldPosition': unreal.MaterialExpressionWorldPosition, 'VertexNormalWS': unreal.MaterialExpressionVertexNormalWS,
    'CameraVectorWS': unreal.MaterialExpressionCameraVectorWS, 'ReflectionVectorWS': unreal.MaterialExpressionReflectionVectorWS,
    'Time': unreal.MaterialExpressionTime, 'VertexColor': unreal.MaterialExpressionVertexColor,
}
DEFAULT_TEXTURE = '/Engine/EngineResources/DefaultTexture'


class CompileError(RuntimeError):
    def __init__(self, errors):
        super().__init__('; '.join(errors))
        self.errors = errors


def _node(material, kind, x, y):
    """One input node from its description: a SOURCES name, 'TexCoord<n>', ('scalar', name, default),
    ('color', name, (r, g, b)), ('texture', name), ('instance', index, default) or ('instance3', index, (r, g, b))."""
    if isinstance(kind, str):
        if kind.startswith('TexCoord'):
            n = MEL.create_material_expression(material, unreal.MaterialExpressionTextureCoordinate, x, y)
            n.set_editor_property('coordinate_index', int(kind[8:] or 0))
            return n
        if kind not in SOURCES:
            raise ValueError(f"unknown input source '{kind}' (known: {', '.join(sorted(SOURCES))}, TexCoord<n>)")
        return MEL.create_material_expression(material, SOURCES[kind], x, y)
    what = kind[0]
    if what == 'scalar':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionScalarParameter, x, y)
        n.set_editor_property('parameter_name', kind[1])
        n.set_editor_property('default_value', float(kind[2]))
    elif what == 'color':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionVectorParameter, x, y)
        n.set_editor_property('parameter_name', kind[1])
        n.set_editor_property('default_value', unreal.LinearColor(float(kind[2][0]), float(kind[2][1]), float(kind[2][2]), 1.0))
    elif what == 'texture':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionTextureObjectParameter, x, y)
        n.set_editor_property('parameter_name', kind[1])
        n.set_editor_property('texture', unreal.load_asset(DEFAULT_TEXTURE))
    elif what == 'instance':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionPerInstanceCustomData, x, y)
        n.set_editor_property('data_index', int(kind[1]))
        n.set_editor_property('const_default_value', float(kind[2]))
    elif what == 'instance3':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionPerInstanceCustomData3Vector, x, y)
        n.set_editor_property('data_index', int(kind[1]))
        n.set_editor_property('const_default_value', unreal.LinearColor(float(kind[2][0]), float(kind[2][1]), float(kind[2][2]), 1.0))
    elif what == 'vector4':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionVectorParameter, x, y)
        n.set_editor_property('parameter_name', kind[1])
        n.set_editor_property('default_value', unreal.LinearColor(*[float(v) for v in kind[2]]))
    elif what == 'scene_texture':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionSceneTexture, x, y)
        n.set_editor_property('scene_texture_id', kind[1])
    elif what == 'user_texture':
        n = MEL.create_material_expression(material, unreal.MaterialExpressionUserSceneTexture, x, y)
        n.set_editor_property('user_scene_texture', kind[1])
    else:
        raise ValueError(f"unknown input kind '{what}'")
    return n


# Which output pin of an input node feeds the Custom node (default: the first).
OUT_PIN = {'vector4': 'RGBA'}


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:10]


def compile_errors(material):
    """Compile the material now and return the compiler's messages (empty when it compiled)."""
    got = MEL.recompile_material(material)          # this fork's build returns the compiler's messages
    return [str(x) for x in got] if got else []


def make_material(folder, name, code, inputs, returns, extra_outputs, wiring, settings=None, reuse=True, vertex=None):
    """Build `folder/name_<digest>`: every input feeds one Custom node holding `code`; `wiring` maps the node's
    outputs ('' is its return value) to material properties. Returns (material, created). Raises CompileError.

    inputs: [(hlsl name, node description)]; returns: 'float1'..'float4'; extra_outputs: [(name, type)];
    settings: material properties to set (for example {'tangent_space_normal': False}).
    vertex: (code, inputs) of a second Custom node that returns the vertex offset (float3, centimetres, world
    space) and drives WorldPositionOffset: the vertex stage, kept apart from the pixel stage's node."""
    settings = settings or {}
    path = f"{folder}/{name}_{digest(code, inputs, returns, extra_outputs, wiring, settings, vertex)}"
    if reuse and unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.load_asset(path), False
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(path.rsplit('/', 1)[1], folder, unreal.Material, unreal.MaterialFactoryNew())
    for key, value in settings.items():          # a pair stays plain numbers until here: an engine struct prints with its address, and the name's digest must not change
        material.set_editor_property(key, unreal.IntPoint(*value) if isinstance(value, tuple) else value)
    custom = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 0)
    custom.set_editor_property('code', code)
    custom.set_editor_property('output_type', OUT_TYPES[returns])
    pins = []
    for hlsl_name, _kind in inputs:
        pin = unreal.CustomInput()
        pin.set_editor_property('input_name', hlsl_name)
        pins.append(pin)
    custom.set_editor_property('inputs', pins)
    outs = []
    for out_name, out_type in extra_outputs:
        o = unreal.CustomOutput()
        o.set_editor_property('output_name', out_name)
        o.set_editor_property('output_type', OUT_TYPES[out_type])
        outs.append(o)
    if outs:
        custom.set_editor_property('additional_outputs', outs)
    problems = []
    for i, (hlsl_name, kind) in enumerate(inputs):
        node = _node(material, kind, -800, i * 90 - 600)
        if not MEL.connect_material_expressions(node, '' if isinstance(kind, str) else OUT_PIN.get(kind[0], ''), custom, hlsl_name):
            problems.append(f"could not connect input '{hlsl_name}'")
    for out_name, prop in wiring.items():
        if not MEL.connect_material_property(custom, 'return' if out_name == '' and outs else out_name, PROPERTIES[prop]):
            if not MEL.connect_material_property(custom, out_name, PROPERTIES[prop]):
                problems.append(f"could not connect output '{out_name or 'return'}' to {prop}")
    if vertex:
        v_code, v_inputs = vertex
        vnode = MEL.create_material_expression(material, unreal.MaterialExpressionCustom, -400, 700)
        vnode.set_editor_property('code', v_code)
        vnode.set_editor_property('output_type', OUT_TYPES['float3'])
        v_pins = []
        for hlsl_name, _kind in v_inputs:
            pin = unreal.CustomInput()
            pin.set_editor_property('input_name', hlsl_name)
            v_pins.append(pin)
        vnode.set_editor_property('inputs', v_pins)
        for i, (hlsl_name, kind) in enumerate(v_inputs):
            node = _node(material, kind, -800, 700 + i * 90)
            if not MEL.connect_material_expressions(node, '' if isinstance(kind, str) else OUT_PIN.get(kind[0], ''), vnode, hlsl_name):
                problems.append(f"could not connect vertex input '{hlsl_name}'")
        if not MEL.connect_material_property(vnode, '', PROPERTIES['WorldPositionOffset']):
            problems.append('could not connect the vertex stage to WorldPositionOffset')
    problems += compile_errors(material)
    if problems:
        unreal.EditorAssetLibrary.delete_asset(path)
        raise CompileError(problems)
    return material, True


def pascal(key):
    return ''.join(w[:1].upper() + w[1:] for w in key.split('_'))


def instance(folder, name, parent, scalars, colors, textures):
    """A material instance of `parent` at folder/name with these parameters (made, or reset and refilled)."""
    path = f"{folder}/{name}"
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        mi = unreal.load_asset(path)
        MEL.clear_all_material_instance_parameters(mi)
    else:
        mi = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(mi, parent)
    for key, value in scalars.items():
        MEL.set_material_instance_scalar_parameter_value(mi, key, float(value))
    for key, value in colors.items():
        MEL.set_material_instance_vector_parameter_value(mi, key, unreal.LinearColor(float(value[0]), float(value[1]), float(value[2]), 1.0))
    for key, value in textures.items():
        MEL.set_material_instance_texture_parameter_value(mi, key, value)
    MEL.update_material_instance(mi)
    return mi


# ------------------------------------------------------------------ full-screen passes
# The agent writes `float4 screen_pass(float2 uv)` (and any helper functions) in HLSL. It may call scene_color(uv)
# (the picture so far, linear, any place on screen), scene_depth_m(uv) (metres from the camera), view_position(uv)
# (metres, camera space) and read pixel (one pixel in UV), time (seconds) and p0..p3 (four free float4 numbers): the
# same contract as ClawkuScreenPass in the Godot fork, in this engine's language. The code lives in a local struct
# inside one Custom node of a post-process material that runs before tone mapping; `#line 1` makes the compiler
# count lines in the agent's code (this engine numbers the line after `#line n` as n + 1).
# The result goes out without exposure: the engine multiplies it in itself after the material (PostProcessMaterialShaders.usf);
# doing it here too applied the scene's exposure once more for every pass.
PASS_HEAD = """struct ClawkuPass {
FMaterialPixelParameters Parameters;
float time; float2 pixel; float4 p0; float4 p1; float4 p2; float4 p3;
float4 scene_color(float2 u) { return SceneTextureLookup(ViewportUVToSceneTextureUV(saturate(u), 14), 14, true) * View.OneOverPreExposure; }
float scene_depth_m(float2 u) { return SceneTextureLookup(ViewportUVToSceneTextureUV(saturate(u), 1), 1, false).r * 0.01; }
float3 view_position(float2 u) { float m = scene_depth_m(u); return float3((u.x * 2.0 - 1.0) * m / View.ViewToClip[0][0], (1.0 - u.y * 2.0) * m / View.ViewToClip[1][1], -m); }
// The world as the scene's plans have it: metres, +Y up (Unreal's X, Z, Y in centimetres).
float3 clawku_world(float3 v) { return float3(v.x, v.z, v.y); }
float3 camera_position() { return clawku_world(LWCHackToFloat(ResolvedView.WorldCameraOrigin)) * 0.01; }
float3 world_direction(float3 v) { return clawku_world(mul(float3(v.x, v.y, -v.z), (float3x3)ResolvedView.ViewToTranslatedWorld)); }
float3 world_ray(float2 u) { return normalize(world_direction(float3((u.x * 2.0 - 1.0) / View.ViewToClip[0][0], (1.0 - u.y * 2.0) / View.ViewToClip[1][1], -1.0))); }
float3 world_position(float2 u) { return camera_position() + world_direction(view_position(u)); }
#line 0
"""
# A pass may keep its heavy, soft part in `float4 coarse_pass(float2 uv)`: it is drawn first into a texture of half the
# width and height (where `pixel` is one of that texture's own pixels), and `coarse(uv)` gives it back at full size: the
# four nearest coarse pixels, those at another distance from the camera counting for little. As in the Godot fork.
COARSE_NONE = "float4 coarse(float2 u) { return float4(0.0, 0.0, 0.0, 0.0); }\n"
COARSE_READ = """float4 coarse(float2 u) {
float2 size = GetSceneTextureViewSize(PPI_UserSceneTexture0).xy;
float2 pos = u * size - 0.5; float2 base = floor(pos); float2 f = pos - base;
float d = min(scene_depth_m(u), 1000000.0);
float4 sum = float4(0.0, 0.0, 0.0, 0.0); float weights = 0.0;
for (int i = 0; i < 4; i++) {
float2 o = float2(float(i & 1), float(i >> 1));
float2 q = (clamp(base + o, float2(0.0, 0.0), size - 1.0) + 0.5) / size;
float w = (o.x < 0.5 ? 1.0 - f.x : f.x) * (o.y < 0.5 ? 1.0 - f.y : f.y) / (0.02 + abs(min(scene_depth_m(q), 1000000.0) - d) / max(d, 0.001));
float4 t = SceneTextureLookup(ViewportUVToSceneTextureUV(q, PPI_UserSceneTexture0), PPI_UserSceneTexture0, false);
sum += float4(t.rgb * View.OneOverPreExposure, t.a) * w; weights += w;
}
return sum / weights;
}
"""
PASS_TAIL = """
};
ClawkuPass clawku_pass;
clawku_pass.Parameters = Parameters;
clawku_pass.time = ClawkuTime; clawku_pass.pixel = View.ViewSizeAndInvSize.zw$scale;
clawku_pass.p0 = P0; clawku_pass.p1 = P1; clawku_pass.p2 = P2; clawku_pass.p3 = P3;
float4 clawku_result = clawku_pass.$pass(GetViewportUV(Parameters));
Kept = clawku_result.a;
return float3(clawku_result.rgb) + 0.0 * (ClawkuColor.rgb + ClawkuDepth.rgb);"""


def has_coarse(code):
    """Does the code define coarse_pass (outside comments)?"""
    import re
    return re.search(r'\bcoarse_pass\s*\([^)]*\)\s*\{', re.sub(r'//[^\n]*|/\*.*?\*/', ' ', code, flags=re.S)) is not None


def make_screen_pass(folder, name, code, params=None, reuse=True):
    """Post-process materials from the agent's `float4 screen_pass(float2 uv)`: one, or two in drawing order when the code
    has a coarse_pass. Returns (materials, created); raises CompileError with the compiler's messages (lines counted in
    the agent's code)."""
    values = [list(v) for v in (params or [])][:4]
    values += [[0.0, 0.0, 0.0, 0.0]] * (4 - len(values))
    inputs = [('ClawkuColor', ('scene_texture', unreal.SceneTextureId.PPI_POST_PROCESS_INPUT0)),
              ('ClawkuDepth', ('scene_texture', unreal.SceneTextureId.PPI_SCENE_DEPTH)),
              ('ClawkuTime', 'Time')]
    inputs += [(f'P{i}', ('vector4', f'P{i}', values[i])) for i in range(4)]
    settings = {'material_domain': unreal.MaterialDomain.MD_POST_PROCESS, 'blendable_location': PASS_LOCATION}
    line = '#line 0\n'
    head = PASS_HEAD[:PASS_HEAD.rindex(line)]
    tail = lambda fn, scale: PASS_TAIL.replace('$pass', fn).replace('$scale', scale)
    if not has_coarse(code):
        text = head + COARSE_NONE + line + code + tail('screen_pass', '')
        m, made = make_material(folder, name, text, inputs, 'float3', [('Kept', 'float1')], {'': 'EmissiveColor'}, settings, reuse)
        return [m], made
    # Each pass writes its own texture: two passes in one scene must not read each other's.
    texture = 'ClawkuCoarse_' + digest(name, code, values)
    small = {**settings, 'user_scene_texture': texture, 'user_texture_divisor': (2, 2), 'blendable_output_alpha': True}
    first, made_first = make_material(folder, name + '_coarse', head + COARSE_NONE + line + code + tail('coarse_pass', ' * 2.0'), inputs, 'float3',
                                      [('Kept', 'float1')], {'': 'EmissiveColor', 'Kept': 'Opacity'}, small, reuse)
    text = head + COARSE_READ + line + code + tail('screen_pass', '').replace('ClawkuDepth.rgb)', 'ClawkuDepth.rgb + ClawkuCoarseTex.rgb)')
    m, made = make_material(folder, name, text, inputs + [('ClawkuCoarseTex', ('user_texture', texture))], 'float3', [('Kept', 'float1')],
                            {'': 'EmissiveColor'}, settings, reuse)
    return [first, m], made or made_first


def _pass_location():
    for key in ('BL_SCENE_COLOR_BEFORE_BLOOM', 'BL_SCENE_COLOR_AFTER_DOF', 'BL_BEFORE_TONEMAPPING'):
        if hasattr(unreal.BlendableLocation, key):
            return getattr(unreal.BlendableLocation, key)
    raise RuntimeError('this engine has no blendable location before tone mapping')


PASS_LOCATION = _pass_location()


_AT = None


def read_error(errors):
    """(line, message) of the first compiler error among the engine's messages; the line is in the agent's code."""
    global _AT
    import re
    _AT = _AT or re.compile(r'Material\.ush:(\d+):\d+: error: ([^\n]*)')
    for text in errors:
        m = _AT.search(str(text))
        if m:
            return int(m.group(1)), m.group(2).strip()
    return None, (str(errors[0]).strip().split('\n')[0] if errors else '')

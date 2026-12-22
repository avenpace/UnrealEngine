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
    else:
        raise ValueError(f"unknown input kind '{what}'")
    return n


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:10]


def compile_errors(material):
    """Compile the material now and return the compiler's messages (empty when it compiled)."""
    got = MEL.recompile_material(material)          # this fork's build returns the compiler's messages
    return [str(x) for x in got] if got else []


def make_material(folder, name, code, inputs, returns, extra_outputs, wiring, settings=None, reuse=True):
    """Build `folder/name_<digest>`: every input feeds one Custom node holding `code`; `wiring` maps the node's
    outputs ('' is its return value) to material properties. Returns (material, created). Raises CompileError.

    inputs: [(hlsl name, node description)]; returns: 'float1'..'float4'; extra_outputs: [(name, type)];
    settings: material properties to set (for example {'tangent_space_normal': False})."""
    settings = settings or {}
    path = f"{folder}/{name}_{digest(code, inputs, returns, extra_outputs, wiring, settings)}"
    if reuse and unreal.EditorAssetLibrary.does_asset_exist(path):
        return unreal.load_asset(path), False
    if unreal.EditorAssetLibrary.does_asset_exist(path):
        unreal.EditorAssetLibrary.delete_asset(path)
    material = unreal.AssetToolsHelpers.get_asset_tools().create_asset(path.rsplit('/', 1)[1], folder, unreal.Material, unreal.MaterialFactoryNew())
    for key, value in settings.items():
        material.set_editor_property(key, value)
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
        if not MEL.connect_material_expressions(node, '', custom, hlsl_name):
            problems.append(f"could not connect input '{hlsl_name}'")
    for out_name, prop in wiring.items():
        if not MEL.connect_material_property(custom, 'return' if out_name == '' and outs else out_name, PROPERTIES[prop]):
            if not MEL.connect_material_property(custom, out_name, PROPERTIES[prop]):
                problems.append(f"could not connect output '{out_name or 'return'}' to {prop}")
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

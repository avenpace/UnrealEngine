# Clawku fork (UE 5.9): whole procedural scenes from Clawku geometry plans, and the pictures to judge them by.
#
# A scene description (clawku-scene, the same one the Godot fork builds) lists assets (each a clawku-plan/1 file
# placed in the world), materials per slot, a semantic lighting rig and an optional ground. build_scene() makes it a
# real level: every plan part is a StaticMesh made from raw buffers, drawn by an InstancedStaticMeshComponent with
# seven numbers per instance (tint + four shader numbers); materials are HLSL (pg_shaders.py); collision boxes,
# lamps, sky, fog and a post-process volume come from the same description. Plan space (metres, +Y up, front +Z)
# becomes Unreal's by (x, y, z) -> (x, z, y) * 100.

import hashlib
import json
import math
import os
import time

import unreal

import toolset_registry

from clawku_graphics_toolset import pg_materials, pg_shaders, pg_shapes, pg_solids

ROOT = '/Game/Clawku/Procgen'
TAG = 'clawku_procgen'
MESH_VERSION = 3
LENS = 2.0                 # a far form's distance is meant for a lens this long (1 / tan of half its height: 53 degrees); a longer one keeps the detail further
IMPORT_YAW = 0.0            # turn that brings an imported model's own front to the plan's front (+Z)
VIEWS = ('final', 'clay', 'wireframe', 'uv', 'normals', 'depth', 'albedo', 'roughness', 'lighting')

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary


def _actors():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def _world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def _vec(p):
    return unreal.Vector(float(p[0]) * 100.0, float(p[2]) * 100.0, float(p[1]) * 100.0)


def _light(c):
    """A screen colour (sRGB, as a scene states its colours) as the light a material works in."""
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (float(c[0]), float(c[1]), float(c[2]))]


def _color(c, a=1.0):
    return unreal.LinearColor(float(c[0]), float(c[1]), float(c[2]), a)


def _turn(p, yaw_deg):
    """A plan point turned about +Y by yaw (the plan's own right-handed turn)."""
    c, s = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
    return (p[0] * c + p[2] * s, p[1], -p[0] * s + p[2] * c)


_ROT = {}


def _rotator(yaw_deg, pitch_deg):
    """Unreal's rotation for the plan's turn Ry(yaw) * Rx(pitch), from where it sends the three axes."""
    key = (round(yaw_deg, 4), round(pitch_deg, 4))
    if key not in _ROT:
        cy, sy = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
        cp, sp = math.cos(math.radians(pitch_deg)), math.sin(math.radians(pitch_deg))
        ex = (cy, 0.0, -sy)                       # where the plan's X goes
        ez = (cp * sy, -sp, cp * cy)              # the plan's Z (Unreal's Y)
        ey = (sp * sy, cp, sp * cy)               # the plan's Y (Unreal's Z)
        u = lambda v: unreal.Vector(v[0], v[2], v[1])
        _ROT[key] = unreal.MathLibrary.make_rotation_from_axes(u(ex), u(ez), u(ey))
    return _ROT[key]


def _add_component(actor, cls):
    subobjects = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    root = subobjects.k2_gather_subobject_data_for_instance(actor)[0]
    handle, reason = subobjects.add_new_subobject(unreal.AddNewSubobjectParams(parent_handle=root, new_class=cls))
    library = unreal.SubobjectDataBlueprintFunctionLibrary
    component = library.get_object(library.get_data(handle))
    if component is None:
        raise RuntimeError(f'could not add a {cls.get_name()}: {reason}')
    return component


def _spawn(cls, label, folder, location=None, rotation=None):
    actor = _actors().spawn_actor_from_class(cls, location or unreal.Vector(), rotation or unreal.Rotator())
    actor.set_actor_label(label)
    actor.set_folder_path(folder)
    actor.tags = [TAG]
    return actor


# ------------------------------------------------------------------ meshes
def _buffers(b):
    buffers = unreal.GeometryScriptSimpleMeshBuffers()
    buffers.vertices = [unreal.Vector(*p) for p in b.positions]
    buffers.normals = [unreal.Vector(*n) for n in b.normals]
    buffers.uv0 = [unreal.Vector2D(u, v) for u, v in b.uv0]
    if b.uv1:
        buffers.uv1 = [unreal.Vector2D(u, v) for u, v in b.uv1]
    buffers.triangles = [unreal.IntVector(b.indices[i], b.indices[i + 1], b.indices[i + 2]) for i in range(0, len(b.indices), 3)]
    return buffers


def _plain(part):
    """The part as its distant stand-in (no bevel, half the sides), or None when it is already that plain."""
    shape, bevel = part.get('shape', 'box'), float(part.get('bevel') or 0.0)
    if int(part.get('tier', 1)) >= 2:
        return None
    if shape == 'box' and bevel > 0.0:
        return {**part, 'bevel': 0.0, 'segments': 0}
    if shape == 'cyl' and (bevel > 0.0 or int(part.get('sides') or 12) > 8):
        return {**part, 'bevel': 0.0, 'sides': max(6, int(part.get('sides') or 12) // 2)}
    return None


def _shadow_method(world):
    """The engine's virtual shadow maps speckle thin close parts that shade themselves (petals, blades) when a
    picture is a single frame with nothing earlier to smooth it. A rig may ask for plain shadow maps instead
    ("unreal_shadow_maps": "plain"); the scene's Look volume carries the choice, so it holds after a reload."""
    plain = any('shadows:plain' in [str(t) for t in a.tags] for a in _actors().get_all_level_actors())
    unreal.SystemLibrary.execute_console_command(world, 'r.Shadow.Virtual.Enable ' + ('0' if plain else '1'))


class _Meshes:
    def __init__(self):
        self.scratch = unreal.DynamicMesh()
        self.made = self.reused = self.lods = self.solids = 0
        self.solid_volume = 0.0
        self.uv = {'scale_min': 1e9, 'scale_max': 0.0, 'degenerate': 0, 'triangles': 0}
        self.cache = {}

    def get(self, part):
        """(StaticMesh, triangles) for one plan part; the asset is named by what shapes it, so it is made once."""
        shape = {k: part.get(k) for k in ('shape', 'size', 'bevel', 'segments', 'sides')}
        if part.get('shape') == 'mesh':
            shape['data'] = hashlib.sha256(json.dumps([part['vertices'], part['uv2']]).encode()).hexdigest()
            if part.get('far'):
                shape['far'] = hashlib.sha256(json.dumps([[LENS, f['from_m'], f['vertices'], f['normals']] for f in part['far']]).encode()).hexdigest()
        if part.get('shape') == 'solid':
            shape['tree'] = part.get('tree')
        shape['plain'] = _plain(part) is not None
        key = hashlib.sha256(json.dumps([MESH_VERSION, shape], sort_keys=True).encode()).hexdigest()[:16]
        if key in self.cache:
            return self.cache[key]
        path = f'{ROOT}/Meshes/SM_{key}'
        if part.get('shape') == 'solid':
            return self._solid(part, key, path)
        b = pg_shapes.part(part)
        self.uv['triangles'] += b.triangles
        self.uv['degenerate'] += b.degenerate
        if b.uv_scale_max > 0.0:
            self.uv['scale_min'] = min(self.uv['scale_min'], b.uv_scale_min)
            self.uv['scale_max'] = max(self.uv['scale_max'], b.uv_scale_max)
        if EAL.does_asset_exist(path):
            asset = unreal.load_asset(path)
            self.reused += 1
        else:
            self.scratch.reset()
            unreal.GeometryScript_MeshEdits.append_buffers_to_mesh(self.scratch, _buffers(b))
            options = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
            options.enable_recompute_normals = False
            options.enable_recompute_tangents = True
            options.enable_collision = False
            options.enable_nanite = False
            asset, outcome = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(self.scratch, path, options)
            if outcome != unreal.GeometryScriptOutcomePins.SUCCESS or asset is None:
                raise RuntimeError(f'could not create {path}')
            self.made += 1
            # Further levels of detail in the same asset, picked by the engine for each instance by its size on screen:
            # the part without bevels and with half the sides, or the plan's own far forms.
            radius = 0.5 * math.sqrt(sum(float(x) ** 2 for x in part['size']))
            plain = _plain(part)
            # The stand-in takes over where the part is small on screen: its bounding radius seen from about 45 m (the
            # plan's detail distance). Left to itself the engine swaps far too early, and stones a few metres from
            # the camera lose their rounded edges.
            forms = [(plain, max(0.004, min(0.3, radius / 45.0)))] if plain is not None else []
            forms += [({**part, **form}, LENS * radius / float(form['from_m'])) for form in part.get('far') or []]
            if forms:
                asset.set_num_source_models(1 + len(forms))
                for n, (form, _) in enumerate(forms, 1):
                    self.scratch.reset()
                    unreal.GeometryScript_MeshEdits.append_buffers_to_mesh(self.scratch, _buffers(pg_shapes.part(form)))
                    copy = unreal.GeometryScriptCopyMeshToAssetOptions()
                    copy.enable_recompute_normals = False
                    copy.enable_recompute_tangents = True
                    copy.emit_transaction = False
                    lod = unreal.GeometryScriptMeshWriteLOD()
                    lod.lod_index = n
                    unreal.GeometryScript_AssetUtils.copy_mesh_to_static_mesh(self.scratch, asset, copy, lod)
                unreal.load_module('StaticMeshEditor')          # its subsystem exists only once the module is in
                if not unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem).set_lod_screen_sizes(asset, [1.0] + [size for _, size in forms]):
                    raise RuntimeError(f'could not set the stand-in distance of {path}')
                self.lods += 1
        self.cache[key] = (asset, b.triangles)
        return self.cache[key]


    def _solid(self, part, key, path):
        """A part cut and joined from simple solids by the engine itself (pg_solids). The measurements are taken
        again even when the asset exists, so a report always carries them."""
        mesh, measured = pg_solids.build(part.get('tree') or {})
        self.solids += 1
        self.solid_volume += measured['volume_m3']
        if EAL.does_asset_exist(path):
            asset = unreal.load_asset(path)
            self.reused += 1
        else:
            options = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
            options.enable_recompute_normals = False
            options.enable_recompute_tangents = True
            options.enable_collision = False
            options.enable_nanite = False
            asset, outcome = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(mesh, path, options)
            if outcome != unreal.GeometryScriptOutcomePins.SUCCESS or asset is None:
                raise RuntimeError(f'could not create {path}')
            self.made += 1
        self.cache[key] = (asset, measured['triangles'])
        return self.cache[key]


# ------------------------------------------------------------------ materials
def _surface_inputs():
    inputs = [('P', 'WorldPosition'), ('N', 'VertexNormalWS'), ('UV', 'TexCoord0'), ('FoldUV', 'TexCoord1'), ('Tint', ('instance3', 0, (1, 1, 1))),
              ('C0', ('instance', 3, 0)), ('C1', ('instance', 4, 0)), ('C2', ('instance', 5, 0)), ('C3', ('instance', 6, 0)),
              ('BaseColor', ('color', 'BaseColor', (0.6, 0.6, 0.6))), ('WearTone', ('color', 'WearTone', (0.2, 0.18, 0.15))),
              ('Emission', ('color', 'Emission', (0, 0, 0)))]
    for name, default in (('Roughness', 0.8), ('Metallic', 0), ('NormalStrength', 1), ('TileM', 2), ('DampHeight', 1.6), ('Damp', 0),
                          ('Streaks', 0), ('Dirt', 0), ('Wet', 0), ('Crease', 0), ('EmissionEnergy', 0), ('UseMaps', 0), ('UseInstanceGlow', 0), ('DebugView', 0)):
        inputs.append((name, ('scalar', name, default)))
    return inputs + [(name, ('texture', name)) for name in ('AlbedoTex', 'NormalTex', 'OrmTex')]


def _window_inputs():
    return [('P', 'WorldPosition'), ('N', 'VertexNormalWS'), ('V', 'CameraVectorWS'), ('R', 'ReflectionVectorWS'), ('UV', 'TexCoord0'),
            ('Pane', 'TexCoord1'), ('C0', ('instance', 3, 0)), ('C1', ('instance', 4, 0)), ('C2', ('instance', 5, 0)), ('C3', ('instance', 6, 0)),
            ('RoomDepth', ('scalar', 'RoomDepth', 3.2)), ('Energy', ('scalar', 'Energy', 1.5)), ('Dirt', ('scalar', 'Dirt', 0.3)),
            ('Curtains', ('scalar', 'Curtains', 1)), ('OutsideView', ('scalar', 'OutsideView', 0)),
            ('SkyTop', ('color', 'SkyTop', (0.25, 0.45, 0.8))), ('SkyHorizon', ('color', 'SkyHorizon', (0.85, 0.8, 0.7))),
            ('GlassTint', ('color', 'GlassTint', (0.55, 0.65, 0.7)))]


def masters():
    """The three HLSL master materials (made and compiled once per version of their code)."""
    folder = f'{ROOT}/Materials'
    surface, _ = pg_materials.make_material(
        folder, 'M_PgSurface', pg_shaders.SURFACE, _surface_inputs(), 'float3',
        [('Rough', 'float1'), ('Metal', 'float1'), ('AO', 'float1'), ('WN', 'float3'), ('Glow', 'float3')],
        {'': 'BaseColor', 'Rough': 'Roughness', 'Metal': 'Metallic', 'AO': 'AmbientOcclusion', 'WN': 'Normal', 'Glow': 'EmissiveColor'},
        {'tangent_space_normal': False})
    window, _ = pg_materials.make_material(
        folder, 'M_PgWindow', pg_shaders.WINDOW, _window_inputs(), 'float3', [('Base', 'float3'), ('Rough', 'float1')],
        {'': 'EmissiveColor', 'Base': 'BaseColor', 'Rough': 'Roughness'}, {})
    sky, _ = pg_materials.make_material(
        folder, 'M_PgSky', pg_shaders.SKY,
        [('V', 'CameraVectorWS'), ('Top', ('color', 'Top', (0.3, 0.5, 0.85))), ('Horizon', ('color', 'Horizon', (0.7, 0.8, 0.9))),
         ('Ground', ('color', 'Ground', (0.2, 0.2, 0.22))), ('Energy', ('scalar', 'Energy', 1))],
        'float3', [], {'': 'EmissiveColor'}, {'shading_model': unreal.MaterialShadingModel.MSM_UNLIT, 'two_sided': True, 'is_sky': True})
    sheet, _ = pg_materials.make_material(
        folder, 'M_PgSheet', pg_shaders.SHEET,
        [('UV', 'TexCoord0'), ('Pane', 'TexCoord1'), ('Tint', ('instance3', 0, (1, 1, 1))), ('C0', ('instance', 3, 0)), ('C1', ('instance', 4, 0)),
         ('Cols', ('scalar', 'Cols', 4)), ('Rows', ('scalar', 'Rows', 2)), ('Energy', ('scalar', 'Energy', 0.9)), ('SheetTex', ('texture', 'SheetTex'))],
        'float3', [('Glow', 'float3')], {'': 'BaseColor', 'Glow': 'EmissiveColor'}, {})
    for m in (surface, window, sheet):
        MEL.set_material_usage(m, unreal.MaterialUsage.MATUSAGE_INSTANCED_STATIC_MESHES)
    return {'surface': surface, 'window': window, 'sky': sky, 'sheet': sheet}


def _texture(file_path, linear):
    """A picture file as a Texture2D asset, imported once. Named by its file AND its folder: Studio keeps every texture
    set in a folder named by its content key, and many sets hold a file of the same name (concrete_albedo.png)."""
    clean = lambda s: ''.join(c if c.isalnum() else '_' for c in s)
    name = 'T_' + clean(os.path.splitext(os.path.basename(file_path))[0]) + '_' + clean(os.path.basename(os.path.dirname(file_path)))[-12:]
    path = f'{ROOT}/Textures/{name}'
    if EAL.does_asset_exist(path):
        return unreal.load_asset(path)
    task = unreal.AssetImportTask()
    task.filename, task.destination_path, task.destination_name = file_path, f'{ROOT}/Textures', name
    task.automated, task.replace_existing, task.save = True, False, False
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    tex = unreal.load_asset(path)
    if tex is None:
        raise RuntimeError(f'could not import {file_path}')
    if linear:
        tex.set_editor_property('srgb', False)
        tex.set_editor_property('compression_settings', unreal.TextureCompressionSettings.TC_BC7)
    return tex


SCALARS = ('roughness', 'metallic', 'normal_strength', 'tile_m', 'damp_height', 'damp', 'streaks', 'dirt', 'wet', 'crease', 'emission_energy',
           'room_depth', 'energy')
COLORS = ('base_color', 'wear_tone', 'emission', 'sky_top', 'sky_horizon', 'glass_tint')
FLAGS = ('use_instance_glow', 'curtains', 'outside_view')


def _input(entry):
    """One "Name=Source" input of an HLSL Custom node as pg_materials takes it."""
    hlsl_name, _, source = entry.partition('=')
    kind, _, arg = source.partition(':')
    if kind == 'scalar':
        return hlsl_name, ('scalar', hlsl_name, float(arg or 0.0))
    if kind == 'color':
        return hlsl_name, ('color', hlsl_name, tuple(float(x) for x in (arg or '1,1,1').split(',')))
    if kind == 'texture':
        return hlsl_name, ('texture', hlsl_name)
    if kind == 'instance':
        return hlsl_name, ('instance', int(arg or 0), 0.0)
    if kind == 'instance3':
        return hlsl_name, ('instance3', int(arg or 0), (1, 1, 1))
    return hlsl_name, source


def _material_settings(settings):
    """A custom shader's settings as material properties. cast_shadow is the component's (set where parts are placed);
    shading_model and blend_mode are given by name ("unlit", "default_lit", ...; "masked", ...)."""
    out = {}
    for key, value in settings.items():
        if key == 'cast_shadow':
            continue
        if key == 'shading_model' and isinstance(value, str):
            value = getattr(unreal.MaterialShadingModel, 'MSM_' + value.upper())
        if key == 'blend_mode' and isinstance(value, str):
            value = getattr(unreal.BlendMode, 'BLEND_' + value.upper())
        out[key] = value
    return out


def _custom_material(folder, slot, m):
    """A slot whose surface the agent wrote: `hlsl` is the pixel stage (one Custom node; its return and extra outputs
    go to material properties by `wire`), `vertex_hlsl` the vertex stage (a second Custom node returning the offset
    in centimetres). Its params are material parameters named in PascalCase and inputs of that name in both stages.
    Raises pg_materials.CompileError; lines are counted in the given code."""
    params = m.get('params') or {}
    shared = []
    for key, value in params.items():
        name = pg_materials.pascal(key)
        shared.append((name, ('color', name, tuple(value)) if isinstance(value, (list, tuple)) else ('scalar', name, float(value))))
    # Pictures the shader reads: `textures` is {name: file}; each is a texture input named in PascalCase (in the code
    # Texture2DSample(Name, NameSampler, uv)), set on the slot's instance.
    pictures = {pg_materials.pascal(k): str(v) for k, v in (m.get('textures') or {}).items()}
    shared = shared + [(name, ('texture', name)) for name in pictures]
    inputs = [_input(e) for e in m.get('inputs') or []] + shared
    vertex = None
    if m.get('vertex_hlsl'):
        vertex = ('#line 0\n' + str(m['vertex_hlsl']), [_input(e) for e in m.get('vertex_inputs') or []] + shared)
    safe = ''.join(c if c.isalnum() else '_' for c in str(m.get('name') or slot))
    master, _made = pg_materials.make_material(f'{ROOT}/Materials', f'M_PgCustom_{safe}', '#line 0\n' + str(m.get('hlsl', '')), inputs, str(m.get('returns', 'float3')),
                                               [tuple(x) for x in m.get('extra_outputs') or []], dict(m.get('wire') or {}),
                                               _material_settings(m.get('settings') or {}),
                                               vertex=vertex)
    EAL.save_asset(master.get_path_name().split('.')[0])
    scalars = {pg_materials.pascal(k): v for k, v in params.items() if not isinstance(v, (list, tuple))}
    colors = {pg_materials.pascal(k): v for k, v in params.items() if isinstance(v, (list, tuple))}
    return pg_materials.instance(folder, 'MI_' + ''.join(c if c.isalnum() else '_' for c in slot), master, scalars, colors,
                                 {name: _texture(path, False) for name, path in pictures.items()})


def _slot_materials(scene_name, spec, base, notes=None, counts=None):
    folder = f'{ROOT}/Scenes/{scene_name}/Materials'
    out, textures = {}, 0
    for slot, m in spec.items():
        if m.get('shader') == 'custom':
            try:
                out[slot] = _custom_material(folder, slot, m)
                if counts is not None:
                    counts['custom_shaders'] = counts.get('custom_shaders', 0) + 1
            except pg_materials.CompileError as e:
                line, message = pg_materials.read_error(e.errors)
                if notes is not None:
                    notes.append(f"Slot '{slot}': its custom shader does not compile (line {line}: {message}); the plain surface stands in.")
                out[slot] = pg_materials.instance(folder, 'MI_' + ''.join(c if c.isalnum() else '_' for c in slot), base['surface'], {}, {}, {})
            continue
        if m.get('shader') == 'sheet':
            picture = (m.get('maps') or {}).get('albedo')
            tex = {'SheetTex': _texture(picture, linear=False)} if picture and os.path.isfile(picture) else {}
            textures += len(tex)
            out[slot] = pg_materials.instance(folder, 'MI_' + ''.join(c if c.isalnum() else '_' for c in slot), base['sheet'],
                                              {'Cols': m.get('cols', 4), 'Rows': m.get('rows', 2), 'Energy': m.get('energy', 0.9)}, {}, tex)
            continue
        window = m.get('shader') == 'window'
        scalars = {pg_materials.pascal(k): m[k] for k in SCALARS if k in m}
        scalars.update({pg_materials.pascal(k): 1.0 if m[k] else 0.0 for k in FLAGS if k in m})
        colors = {pg_materials.pascal(k): _light(m[k]) for k in COLORS if k in m}
        tex = {}
        maps = m.get('maps') or {}
        if not window and maps.get('albedo') and os.path.isfile(maps['albedo']):
            scalars['UseMaps'] = 1.0
            for kind, param in (('albedo', 'AlbedoTex'), ('normal', 'NormalTex'), ('orm', 'OrmTex')):
                if maps.get(kind) and os.path.isfile(maps[kind]):
                    tex[param] = _texture(maps[kind], linear=kind != 'albedo')
                    textures += 1
        out[slot] = pg_materials.instance(folder, 'MI_' + ''.join(c if c.isalnum() else '_' for c in slot),
                                          base['window' if window else 'surface'], scalars, colors, tex)
    if '_default' not in out:
        out['_default'] = pg_materials.instance(folder, 'MI__default', base['surface'], {}, {}, {})
    return out, textures


# ------------------------------------------------------------------ lighting
def _light_rotation(d):
    """Where a rig light points: it starts looking along the plan's -Z, is tipped by pitch, then turned by yaw."""
    p, y = math.radians(float(d.get('pitch', -40.0))), math.radians(float(d.get('yaw', 30.0)))
    direction = (-math.cos(p) * math.sin(y), math.sin(p), -math.cos(p) * math.cos(y))
    return unreal.MathLibrary.find_look_at_rotation(unreal.Vector(), _vec(direction))


def _lighting(rig, folder, base, scene_name, notes, passes=None, counts=None):
    count = 0
    sky = rig.get('sky') or {}
    amb = rig.get('ambient') or {}
    # The sky: a dome that only emits its colours; the sky light gathers them for the shadows.
    dome = _spawn(unreal.StaticMeshActor, 'Sky', folder)
    comp = dome.static_mesh_component
    comp.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Sphere'))
    dome.set_actor_scale3d(unreal.Vector(40000.0, 40000.0, 40000.0))
    comp.set_material(0, pg_materials.instance(f'{ROOT}/Scenes/{scene_name}/Materials', 'MI__sky', base['sky'], {'Energy': float(sky.get('energy', 1.0))},
                                               {'Top': _light(sky.get('top', [0.3, 0.5, 0.85])), 'Horizon': _light(sky.get('horizon', [0.7, 0.8, 0.9])),
                                                'Ground': _light(sky.get('ground', [0.2, 0.2, 0.22]))}, {}))
    comp.set_cast_shadow(False)
    comp.set_collision_profile_name('NoCollision')
    sl = _spawn(unreal.SkyLight, 'SkyLight', folder)
    slc = sl.light_component
    slc.set_mobility(unreal.ComponentMobility.MOVABLE)
    # Gathered once the scene stands (r.SkylightRecapture, at the end of build and before each picture). The
    # renderer's own real-time gathering is skipped for scene captures, which is what draws our pictures.
    slc.set_editor_property('real_time_capture', False)
    slc.set_editor_property('sky_distance_threshold', 1000000.0)
    slc.set_intensity(float(amb.get('energy', 0.5)) * float(rig.get('sky_light_per_ambient', 8.0)))
    if rig.get('sky_light_matches_ambient') and amb.get('color'):
        # Gathering the dome shades everything in the sky's deep blue, and by how much depends on what else stands in
        # the scene. A rig that asks for it gets an even light of its ambient colour from all round instead (the
        # engine's plain grey cube, tinted), as the Godot adapter's ambient is.
        cube = unreal.load_asset('/Engine/EngineResources/GrayLightTextureCube') or unreal.load_asset('/Engine/EngineResources/GrayTextureCube')
        if cube:
            slc.set_editor_property('source_type', unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
            slc.set_cubemap(cube)
            slc.set_editor_property('lower_hemisphere_is_black', False)
            slc.set_light_color(_color(amb['color']))
        else:
            notes.append("The sky light could not be given the rig's ambient colour (no plain cube texture in this engine); it gathers the sky.")
    for name, shadows in (('key', True), ('fill', False), ('rim', False)):
        d = rig.get(name)
        if not isinstance(d, dict):
            continue
        a = _spawn(unreal.DirectionalLight, name.title(), folder, None, _light_rotation(d))
        lc = a.light_component
        lc.set_mobility(unreal.ComponentMobility.MOVABLE)
        # Lux that give the same diffuse light as the rig's energy; a rig may scale its suns for this engine (set by eye
        # where its film curve and the Godot adapter's part ways).
        lc.set_intensity(float(d.get('energy', 1.0)) * math.pi * float(rig.get('unreal_sun_scale', 1.0)))
        lc.set_light_color(_color(d.get('color', [1, 1, 1])))
        lc.set_cast_shadows(bool(shadows and d.get('shadows', True)))
        lc.set_editor_property('light_source_angle', float(d.get('softness_deg', 1.0)))
        lc.set_editor_property('atmosphere_sun_light', False)
        # Past this distance the engine leaves large things out of the sun's shadow maps (200 m unless told): towers half
        # a kilometre off threw the shadow of their caps only. A rig's own distance is taken when it asks for more.
        lc.set_dynamic_shadow_distance_movable_light(100.0 * max(200.0, float(d.get('shadow_distance_m', 0.0))))
        count += 1
    fog = rig.get('fog') or {}
    if float(fog.get('density', 0.0)) > 0.0:
        f = _spawn(unreal.ExponentialHeightFog, 'Fog', folder)
        fc = f.component
        fc.set_fog_density(float(fog['density']) * 10.0)                 # per metre in the rig; Unreal's unit is per 10 m
        fc.set_fog_height_falloff(0.02)
        fc.set_fog_cutoff_distance(300000.0)                               # the air ends before the sky dome
        fc.set_fog_inscattering_color(_color(fog.get('color', [0.5, 0.6, 0.7])))
        fc.set_volumetric_fog(bool(fog.get('volumetric', False)))
    pp = _spawn(unreal.PostProcessVolume, 'Look', folder)
    pp.set_editor_property('unbound', True)
    if rig.get('unreal_shadow_maps') == 'plain':
        pp.tags = [TAG, 'shadows:plain']
    s = pp.settings
    def put(key, value):
        s.set_editor_property('override_' + key, True)
        s.set_editor_property(key, value)
    put('auto_exposure_method', unreal.AutoExposureMethod.AEM_MANUAL)
    put('auto_exposure_bias', float(rig.get('exposure_ev', 0.0)) + float(rig.get('unreal_exposure_offset_ev', 0.4)))
    put('auto_exposure_apply_physical_camera_exposure', False)
    glow = rig.get('glow') or {}
    put('bloom_intensity', float(glow.get('intensity', 0.0)))
    put('bloom_threshold', float(glow.get('threshold', 1.0)) if glow.get('intensity') else -1.0)
    put('ambient_occlusion_intensity', 0.6 if rig.get('ssao') else 0.0)
    put('vignette_intensity', 0.0)
    blend, drawn = [], 0
    for i, d in enumerate(passes or []):
        pass_name = ''.join(c if c.isalnum() else '_' for c in str(d.get('name', f'pass_{i}')))
        try:
            made, _new = pg_materials.make_screen_pass(f'{ROOT}/Materials', f'M_PgPass_{pass_name}', str(d.get('hlsl', '')), d.get('params'))
        except pg_materials.CompileError as e:
            line, message = pg_materials.read_error(e.errors)
            notes.append(f"Screen pass '{pass_name}' left out: line {line}: {message}")
            continue
        for m in made:
            EAL.save_asset(m.get_path_name().split('.')[0])
            blend.append(unreal.WeightedBlendable(1.0, m))
        drawn += 1
    if blend:
        s.set_editor_property('weighted_blendables', unreal.WeightedBlendables(blend))
    if counts is not None:
        counts['screen_passes'] = drawn
    grade = rig.get('grade') or {}
    if grade:
        sat, con, gain = float(grade.get('saturation', 1.0)), float(grade.get('contrast', 1.0)), float(grade.get('brightness', 1.0))
        put('color_saturation', unreal.Vector4(sat, sat, sat, 1.0))
        put('color_contrast', unreal.Vector4(con, con, con, 1.0))
        put('color_gain', unreal.Vector4(gain, gain, gain, 1.0))
    if rig.get('unreal_tone_curve') is not None:
        # How much of Unreal's film curve is applied (1: all of it, which greys strong sky blues; 0: none, colours as
        # the shaders gave them, clipped at white).
        put('tone_curve_amount', float(rig['unreal_tone_curve']))
        put('expand_gamut', 0.0)
        put('blue_correction', 0.0)
    elif str(rig.get('tonemap', 'aces')) != 'aces':
        notes.append(f"Tonemap '{rig.get('tonemap')}' is not set: Unreal's own filmic curve is used.")
    pp.set_editor_property('settings', s)
    return count


# ------------------------------------------------------------------ the scene
def _clear():
    gone = 0
    for a in _actors().get_all_level_actors():
        if TAG in [str(t) for t in a.tags]:
            _actors().destroy_actor(a)
            gone += 1
    return gone


def _open_level(path):
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if EAL.does_asset_exist(path):
        current = _world().get_path_name().split('.')[0]
        if current != path:
            les.load_level(path)
        return False
    les.new_level(path)
    return True


def build(spec):
    t0 = time.time()
    name = ''.join(c if c.isalnum() or c == '_' else '_' for c in str(spec.get('name', 'Procgen')))
    level = f'{ROOT}/Maps/{name}'
    notes = []
    new = _open_level(level)
    cleared = 0 if new else _clear()
    folder = f'Clawku/{name}'
    counts = {'assets': 0, 'parts': 0, 'instances': 0, 'triangles': 0, 'draw_calls': 0, 'solids': 0, 'lights': 0, 'screen_passes': 0, 'custom_shaders': 0}
    t = time.time()
    base = masters()
    mats, textures = _slot_materials(name, spec.get('materials') or {}, base, notes, counts)
    timing = {'materials_s': round(time.time() - t, 2)}
    t = time.time()
    counts['lights'] += _lighting(spec.get('lighting') or {}, folder, base, name, notes, spec.get('screen_passes'), counts)
    ground = spec.get('ground')
    if isinstance(ground, dict):
        size = ground.get('size', [200, 200])
        g = _spawn(unreal.StaticMeshActor, 'Ground', folder)
        g.static_mesh_component.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Plane'))
        g.set_actor_scale3d(unreal.Vector(float(size[0]), float(size[1]), 1.0))
        g.static_mesh_component.set_material(0, mats.get(str(ground.get('slot', 'ground')), mats['_default']))
    timing['lighting_s'] = round(time.time() - t, 2)
    meshes = _Meshes()
    lod = spec.get('lod') or {}
    t_mesh = t_inst = 0.0
    for a in spec.get('assets') or []:
        with open(a['plan'], 'r', encoding='utf-8') as fh:
            plan = json.load(fh)
        if plan.get('schema') != 'clawku-plan/1':
            notes.append(f"{a['plan']} is not a clawku-plan/1 file")
            continue
        at, yaw = [float(x) for x in a.get('at', [0, 0, 0])], float(a.get('yaw', 0.0))
        actor = _spawn(unreal.Actor, str(a.get('id', plan.get('asset', 'asset'))), folder)
        actor.tags = [TAG, 'plan:' + os.path.basename(a['plan'])]
        rows = {}
        for row in plan.get('instances') or []:
            rows.setdefault(row[0], []).append(row)
        for i, (key, part) in enumerate((plan.get('parts') or {}).items()):
            mine = rows.get(key)
            if not mine:
                continue
            t = time.time()
            try:
                mesh, tris = meshes.get(part)
            except pg_solids.SolidError as e:
                notes.append(f'A solid part could not be made ({e}); it is left out.')
                continue
            t_mesh += time.time() - t
            t = time.time()
            comp = _add_component(actor, unreal.InstancedStaticMeshComponent.static_class())
            comp.set_static_mesh(mesh)
            comp.set_material(0, mats.get(part.get('slot'), mats['_default']))
            comp.set_num_custom_data_floats(7)
            comp.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
            comp.component_tags = ['slot:' + str(part.get('slot')), 'part:' + str(key), 'tier:' + str(part.get('tier', 1))]
            slot_material = (spec.get('materials') or {}).get(part.get('slot'), {})
            if slot_material.get('shader') == 'sheet':
                comp.set_cast_shadow(False)                # a picture (a sign's face, a window's view) is not a wall: light passes
            if (slot_material.get('settings') or {}).get('cast_shadow') is False:
                comp.set_cast_shadow(False)                # a custom shader that asks for it (a cloud that moves in its vertex stage)
            tier = int(part.get('tier', 1))
            if tier == 1:
                comp.set_cull_distances(0, int(float(lod.get('medium_end_m', 150.0)) * 100))
            elif tier == 2:
                comp.set_cull_distances(0, int(float(lod.get('small_end_m', 60.0)) * 100))
                if not part.get('shadow'):
                    comp.set_cast_shadow(False)
            transforms = []
            for r in mine:
                p = _turn((r[1], r[2], r[3]), yaw)
                transforms.append(unreal.Transform(_vec((p[0] + at[0], p[1] + at[1], p[2] + at[2])), _rotator(r[4] + yaw, r[5]), unreal.Vector(1, 1, 1)))
            comp.add_instances(transforms, False, True)
            last = len(mine) - 1
            for k, r in enumerate(mine):
                for j in range(7):
                    comp.set_custom_data_value(k, j, float(r[6 + j]), k == last and j == 6)
            t_inst += time.time() - t
            counts['parts'] += 1
            counts['draw_calls'] += 1
            counts['instances'] += len(mine)
            counts['triangles'] += tris * len(mine)
        solids = plan.get('collision') or []
        if solids:
            body = _spawn(unreal.Actor, str(a.get('id', 'asset')) + '_Collision', folder)
            if len(solids) > 256:
                # A town can have tens of thousands of boxes. Add them in one call.
                comp = _add_component(body, unreal.InstancedStaticMeshComponent.static_class())
                comp.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Cube'))
                comp.set_collision_profile_name('BlockAll')
                comp.set_visibility(False, False)
                comp.set_hidden_in_game(True, False)
                comp.set_cast_shadow(False)
                comp.component_tags = ['clawku_solids']
                transforms = []
                rotation = _rotator(yaw, 0.0)
                for s in solids:
                    centre = _turn(((s[0] + s[3]) * 0.5, (s[1] + s[4]) * 0.5, (s[2] + s[5]) * 0.5), yaw)
                    location = _vec((centre[0] + at[0], centre[1] + at[1], centre[2] + at[2]))
                    scale = unreal.Vector(s[3] - s[0], s[5] - s[2], s[4] - s[1])
                    transforms.append(unreal.Transform(location, rotation, scale))
                comp.add_instances(transforms, False, True)
                counts['solids'] += len(solids)
            else:
                for s in solids:
                    box = _add_component(body, unreal.BoxComponent.static_class())
                    centre = _turn(((s[0] + s[3]) * 0.5, (s[1] + s[4]) * 0.5, (s[2] + s[5]) * 0.5), yaw)
                    box.set_world_location_and_rotation(_vec((centre[0] + at[0], centre[1] + at[1], centre[2] + at[2])), _rotator(yaw, 0.0), False, False)
                    box.set_box_extent(unreal.Vector((s[3] - s[0]) * 50.0, (s[5] - s[2]) * 50.0, (s[4] - s[1]) * 50.0), False)
                    box.set_collision_profile_name('BlockAll')
                    counts['solids'] += 1
        if a.get('lights', True):
            for k, l in enumerate(plan.get('lights') or []):
                p = _turn(l['pos'], yaw)
                lamp = _spawn(unreal.PointLight, f"{a.get('id', 'asset')}_Lamp{k}", folder, _vec((p[0] + at[0], p[1] + at[1], p[2] + at[2])))
                lc = lamp.light_component
                lc.set_mobility(unreal.ComponentMobility.MOVABLE)
                lc.set_editor_property('intensity_units', unreal.LightUnits.CANDELAS)
                lc.set_intensity(float(l.get('energy', 1.0)) * float(spec.get('lamp_candela_per_energy', 36.0)))
                lc.set_light_color(_color(l['color']))
                lc.set_attenuation_radius(float(l.get('range', 6.0)) * 100.0)
                lc.set_cast_shadows(bool(l.get('shadow', False)))
                counts['lights'] += 1
        counts['assets'] += 1
    counts['imports'] = _imports(spec.get('imports') or [], folder, notes, counts)
    world = {}
    if isinstance(spec.get('world'), dict) and spec['world']:
        from clawku_graphics_toolset import pg_world
        world = pg_world.build(spec['world'], name, folder, mats, notes)
    timing['meshes_s'], timing['instances_s'] = round(t_mesh, 2), round(t_inst, 2)
    unreal.SystemLibrary.execute_console_command(_world(), 'r.SkylightRecapture')
    _shadow_method(_world())
    t = time.time()
    unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True, True)
    timing['save_s'] = round(time.time() - t, 2)
    # What is looked at from here on is the level as saved, freshly loaded: straight after a build the first picture was
    # not settled, and once its towers were stained dark and red (2026-12-30; the cause of the stains was not found).
    t = time.time()
    unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(level)
    timing['reload_s'] = round(time.time() - t, 2)
    uv = meshes.uv
    if uv['scale_max'] == 0.0:
        uv['scale_min'] = 0.0
    _cap['sky_for'] = None
    return {'scene': level, 'engine': unreal.SystemLibrary.get_engine_version(), 'counts': counts, 'uv': uv, 'notes': notes,
            'world': world,
            'meshes_made': meshes.made, 'meshes_reused': meshes.reused, 'meshes_with_stand_in': meshes.lods, 'solid_parts': meshes.solids, 'solid_volume_m3': round(meshes.solid_volume, 4), 'textures': textures, 'cleared_actors': cleared,
            'materials': {k: v.get_path_name().split('.')[0] for k, v in mats.items()}, 'timing': timing,
            'seconds': round(time.time() - t0, 2)}


_prop = {}


def _prop_master():
    """The material of a model that brings its own picture: the picture as its colour, one roughness."""
    if 'm' not in _prop:
        _prop['m'], _ = pg_materials.make_material(f'{ROOT}/Materials', 'M_PgProp', 'Rough = Roughness;\nreturn lerp(float3(1.0, 1.0, 1.0), Texture2DSample(PropTex, PropTexSampler, UV).rgb, UseTex) * Tint;',
                                                [('UV', 'TexCoord0'), ('Roughness', ('scalar', 'Roughness', 0.7)), ('UseTex', ('scalar', 'UseTex', 0.0)),
                                                 ('Tint', ('color', 'Tint', (1, 1, 1))), ('PropTex', ('texture', 'PropTex'))],
                                                'float3', [('Rough', 'float1')], {'': 'BaseColor', 'Rough': 'Roughness'}, {})
    return _prop['m']


def _imports(items, folder, notes, counts):
    """Models that already exist, stood in place: [{id, model (a file), h_cm or len_cm, at [x, y, z] m, yaw, collision}].
    Each is imported once by the engine's own importer, sized by its recorded height (or its longest side on the
    floor) and stands with the middle of its base on `at`."""
    made = 0
    for item in items:
        src = str(item.get('model', ''))
        if not os.path.isfile(src):
            notes.append(f"import {item.get('id')}: {src} does not exist")
            continue
        if not item.get('pieces'):
            notes.append(f"import {item.get('id')}: no mesh buffers were sent for {os.path.basename(src)}")
            continue
        meshes, skins = [], []
        for n_, piece in enumerate(item['pieces']):
            path = f"{ROOT}/Imports/SM_{item['key']}_{n_}"
            if EAL.does_asset_exist(path):
                mesh = unreal.load_asset(path)
            else:
                with open(piece['buffers'], 'r', encoding='utf-8') as fh:
                    raw = json.load(fh)
                v, nn, uv, idx = raw['vertices'], raw['normals'], raw['uv'], raw['indices']
                b = pg_shapes.Buffers([0.0, 0.0, 0.0])
                for t_ in range(len(idx) // 3):
                    ids = idx[t_ * 3:t_ * 3 + 3]
                    b.tri([v[i * 3:i * 3 + 3] for i in ids], [nn[i * 3:i * 3 + 3] for i in ids], [tuple(uv[i * 2:i * 2 + 2]) for i in ids])
                dyn = unreal.DynamicMesh()
                unreal.GeometryScript_MeshEdits.append_buffers_to_mesh(dyn, _buffers(b))
                options = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
                options.enable_recompute_normals = False
                options.enable_recompute_tangents = True
                options.enable_collision = False
                options.enable_nanite = False
                mesh, outcome = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(dyn, path, options)
                if outcome != unreal.GeometryScriptOutcomePins.SUCCESS or mesh is None:
                    notes.append(f"import {item.get('id')}: the engine could not make piece {n_}")
                    continue
            has = bool(piece.get('albedo')) and os.path.isfile(str(piece['albedo']))
            meshes.append(mesh)
            skins.append(pg_materials.instance(f'{ROOT}/Imports/Materials', f"MI_{item['key']}_{n_}", _prop_master(),
                                               {'Roughness': float(piece.get('roughness', 0.7)), 'UseTex': 1.0 if has else 0.0},
                                               {'Tint': piece.get('color', [1, 1, 1])}, {'PropTex': _texture(piece['albedo'], linear=False)} if has else {}))
        if not meshes:
            continue
        lo, hi = [1e18] * 3, [-1e18] * 3
        for m in meshes:
            b = m.get_bounding_box()
            for i, (a_, b_) in enumerate(((b.min.x, b.max.x), (b.min.y, b.max.y), (b.min.z, b.max.z))):
                lo[i], hi[i] = min(lo[i], a_), max(hi[i], b_)
        size = [hi[i] - lo[i] for i in range(3)]
        k = 1.0
        if item.get('h_cm'):
            k = float(item['h_cm']) / max(size[2], 1e-4)
        elif item.get('len_cm'):
            k = float(item['len_cm']) / max(size[0], size[1], 1e-4)
        at = [float(x) for x in item.get('at', [0, 0, 0])]
        rot = _rotator(float(item.get('yaw', 0.0)) + float(item.get('model_yaw', IMPORT_YAW)), 0.0)
        base = unreal.Vector((lo[0] + hi[0]) * 0.5 * k, (lo[1] + hi[1]) * 0.5 * k, lo[2] * k)
        place = unreal.Vector(at[0] * 100.0, at[2] * 100.0, at[1] * 100.0) - rot.rotate_vector(base) if hasattr(rot, 'rotate_vector') else None
        if place is None:
            place = unreal.Vector(at[0] * 100.0, at[2] * 100.0, at[1] * 100.0) - unreal.MathLibrary.greater_greater_vector_rotator(base, rot)
        for n, m in enumerate(meshes):
            actor = _spawn(unreal.StaticMeshActor, f"Import_{item['id']}" + (f'_{n}' if n else ''), folder, place, rot)
            actor.set_actor_scale3d(unreal.Vector(k, k, k))
            actor.static_mesh_component.set_mobility(unreal.ComponentMobility.MOVABLE)
            actor.static_mesh_component.set_static_mesh(m)
            actor.static_mesh_component.set_material(0, skins[n])
            actor.static_mesh_component.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
        if item.get('collision'):
            body = _spawn(unreal.Actor, f"Import_{item['id']}_Collision", folder)
            box = _add_component(body, unreal.BoxComponent.static_class())
            box.set_world_location_and_rotation(unreal.Vector(at[0] * 100.0, at[2] * 100.0, at[1] * 100.0 + size[2] * k * 0.5), rot, False, False)
            box.set_box_extent(unreal.Vector(size[0] * k * 0.5, size[1] * k * 0.5, size[2] * k * 0.5), False)
            box.set_collision_profile_name('BlockAll')
            counts['solids'] += 1
        made += 1
    return made


# ------------------------------------------------------------------ pictures
SETTLE_DRAWS = 128          # at most, for one picture
_cap = {'rt': None, 'size': None, 'actor': None, 'pp': {}}


def _debug_post(view, far_cm):
    """A post-process material that shows one G-buffer channel in place of the picture."""
    code = {
        'normals': ('float3 n = SceneTextureLookup(GetDefaultSceneTextureUV(Parameters, 8), 8, false).xyz; return n.xzy * 0.5 + 0.5;', []),
        'albedo': ('return SceneTextureLookup(GetDefaultSceneTextureUV(Parameters, 2), 2, false).rgb;', []),
        'roughness': ('float r = SceneTextureLookup(GetDefaultSceneTextureUV(Parameters, 11), 11, false).r; return float3(r, r, r);', []),
        'depth': ('float d = SceneTextureLookup(GetDefaultSceneTextureUV(Parameters, 1), 1, false).r; float k = 1.0 - saturate(d / Far); return float3(k, k, k);',
                  [('Far', ('scalar', 'Far', far_cm))]),
    }[view]
    # A SceneTexture node of the same channel must exist in the graph, or the lookup is not set up for it.
    ids = {'normals': unreal.SceneTextureId.PPI_WORLD_NORMAL, 'albedo': unreal.SceneTextureId.PPI_BASE_COLOR,
           'roughness': unreal.SceneTextureId.PPI_ROUGHNESS, 'depth': unreal.SceneTextureId.PPI_SCENE_DEPTH}
    name = f'M_PgView_{view}'
    path = f"{ROOT}/Materials/{name}_{pg_materials.digest(code, far_cm if view == 'depth' else 0)}"
    if EAL.does_asset_exist(path):
        return unreal.load_asset(path)
    m = unreal.AssetToolsHelpers.get_asset_tools().create_asset(path.rsplit('/', 1)[1], f'{ROOT}/Materials', unreal.Material, unreal.MaterialFactoryNew())
    m.set_editor_property('material_domain', unreal.MaterialDomain.MD_POST_PROCESS)
    m.set_editor_property('blendable_location', unreal.BlendableLocation.BL_SCENE_COLOR_AFTER_TONEMAPPING)
    st = MEL.create_material_expression(m, unreal.MaterialExpressionSceneTexture, -800, 0)
    st.set_editor_property('scene_texture_id', ids[view])
    custom = MEL.create_material_expression(m, unreal.MaterialExpressionCustom, -400, 0)
    custom.set_editor_property('output_type', unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    pins = [unreal.CustomInput()]
    pins[0].set_editor_property('input_name', 'Seed')
    extra = None
    if code[1]:
        pins.append(unreal.CustomInput())
        pins[1].set_editor_property('input_name', 'Far')
        extra = MEL.create_material_expression(m, unreal.MaterialExpressionScalarParameter, -800, 200)
        extra.set_editor_property('parameter_name', 'Far')
        extra.set_editor_property('default_value', float(far_cm))
    custom.set_editor_property('inputs', pins)
    custom.set_editor_property('code', code[0])
    MEL.connect_material_expressions(st, 'Color', custom, 'Seed')
    if extra:
        MEL.connect_material_expressions(extra, '', custom, 'Far')
    MEL.connect_material_property(custom, '', unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    errors = pg_materials.compile_errors(m)
    if errors:
        EAL.delete_asset(path)
        raise pg_materials.CompileError(errors)
    return m


def _scene_instances(scene_name):
    folder = f'{ROOT}/Scenes/{scene_name}/Materials'
    return [unreal.load_asset(p.split('.')[0]) for p in EAL.list_assets(folder, False, False)]


def _method():
    """What actually lights the picture, read from the running engine."""
    gi = unreal.SystemLibrary.get_console_variable_string_value('r.DynamicGlobalIlluminationMethod')
    return 'deferred, ' + {'0': 'no bounced light', '1': 'Lumen', '2': 'screen-space bounce'}.get(str(gi), 'method ' + str(gi))


def capture(req):
    """One picture of the open (or named) level from a fixed camera, in one of VIEWS."""
    view = str(req.get('view', 'final'))
    if view not in VIEWS:
        raise ValueError(f"unknown view '{view}' (known: {', '.join(VIEWS)})")
    out = str(req['out'])
    if not out.endswith('.png'):
        raise ValueError('out must be a .png path')
    level = req.get('scene')
    if level and _world().get_path_name().split('.')[0] != level:
        unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(level)
    w, h = int(req.get('width', 1600)), int(req.get('height', 900))
    world = _world()
    # A render target belongs to the level it was made in and goes with it, so each picture makes its own.
    _cap['rt'] = unreal.RenderingLibrary.create_render_target2d(world, w, h, unreal.TextureRenderTargetFormat.RTF_RGBA8)
    # The picture is written for a screen (gamma 2.2): without this the target holds the light's own numbers and
    # every picture comes out dark and heavy.
    _cap['rt'].set_editor_property('target_gamma', 2.2)
    loc, look = _vec(req['camera_position']), _vec(req['look_at'])
    rot = unreal.MathLibrary.find_look_at_rotation(loc, look)
    actor = _actors().spawn_actor_from_class(unreal.SceneCapture2D, loc, rot)
    actor.set_actor_label('ClawkuCapture')
    scene_name = (level or world.get_path_name().split('.')[0]).rsplit('/', 1)[1]
    changed = []
    held = []
    try:
        comp = actor.capture_component2d
        comp.set_editor_property('texture_target', _cap['rt'])
        comp.set_editor_property('capture_every_frame', False)
        comp.set_editor_property('capture_on_movement', False)
        comp.set_editor_property('always_persist_rendering_state', True)
        # The plan's field of view is measured up and down; Unreal's across.
        fov_v = math.radians(float(req.get('fov', 50.0)))
        comp.set_editor_property('fov_angle', math.degrees(2.0 * math.atan(math.tan(fov_v * 0.5) * w / h)))
        comp.set_editor_property('capture_source', unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
        flags = []
        if view != 'final':
            # A diagnostic view shows the scene itself, without the agent's screen passes; they come back afterwards.
            for a in _actors().get_all_level_actors():
                if isinstance(a, unreal.PostProcessVolume) and len(a.settings.weighted_blendables.array):
                    held.append((a, a.settings.weighted_blendables))
                    st = a.settings
                    st.set_editor_property('weighted_blendables', unreal.WeightedBlendables([]))
                    a.set_editor_property('settings', st)
        pps = comp.get_editor_property('post_process_settings')
        flat = view in ('uv', 'normals', 'depth', 'albedo', 'roughness')
        if view == 'clay':
            flags.append(('Materials', False))
        elif view == 'wireframe':
            flags.append(('Wireframe', True))
            for a in _actors().get_all_level_actors():
                if a.get_actor_label() == 'Sky':
                    comp.hide_actor_components(a)
        elif view in ('lighting', 'uv'):
            # Asked of the materials themselves, and put back when the picture is taken.
            for mi in _scene_instances(scene_name):
                if mi and MEL.set_material_instance_scalar_parameter_value(mi, 'DebugView', 3.0 if view == 'lighting' else 4.0):
                    MEL.update_material_instance(mi)
                    changed.append(mi)
            if view == 'uv':
                flags += [('Tonemapper', False), ('Fog', False), ('VolumetricFog', False), ('Bloom', False), ('EyeAdaptation', False), ('Lighting', False)]
        elif flat:
            far = float(req.get('far_m', 90.0)) * 100.0
            pps.set_editor_property('weighted_blendables', unreal.WeightedBlendables([unreal.WeightedBlendable(1.0, _debug_post(view, far))]))
            flags += [('Fog', False), ('VolumetricFog', False), ('Bloom', False)]
        if view in ('final', 'lighting') and req.get('bounced_light', True):
            # The engine leaves Lumen out of scene captures unless the capture itself asks for it. A game's camera has
            # it, so a picture without it shows shade the game does not have.
            for key, value in (('dynamic_global_illumination_method', unreal.DynamicGlobalIlluminationMethod.LUMEN),
                               ('reflection_method', unreal.ReflectionMethod.LUMEN), ('lumen_surface_cache_resolution', 1.0)):
                pps.set_editor_property('override_' + key, True)
                pps.set_editor_property(key, value)
        comp.set_editor_property('post_process_settings', pps)
        comp.set_editor_property('post_process_blend_weight', 1.0)
        comp.set_editor_property('show_flag_settings', [unreal.EngineShowFlagsSetting(show_flag_name=k, enabled=v) for k, v in flags])
        isolate = str(req.get('isolate') or '')
        shown = 0
        if isolate:
            comp.set_editor_property('primitive_render_mode', unreal.SceneCapturePrimitiveRenderMode.PRM_USE_SHOW_ONLY_LIST)
            only = []
            for a in _actors().get_all_level_actors():
                if TAG in [str(t) for t in a.tags]:
                    only += list(a.get_components_by_tag(unreal.InstancedStaticMeshComponent, 'slot:' + isolate))
            for c in only:
                comp.show_only_component(c)
            shown = len(only)
        unreal.AutomationLibrary.finish_loading_before_screenshot()
        this_world = str(world)                                    # with its address: the same level loaded again is another world, without a sky
        if _cap.get('sky_for') != this_world:
            unreal.SystemLibrary.execute_console_command(world, 'r.SkylightRecapture')      # a freshly loaded level has none
            _shadow_method(world)
            _cap['sky_for'] = this_world
        t0 = time.time()
        passes = max(1, min(int(req.get('passes', 16 if view in ('final', 'lighting', 'clay') else 2)), 64))
        for _ in range(passes):
            comp.capture_scene()
        # Bounced light gathers over many draws, and flickers by a level or two for ever. So the picture is settled when the
        # mean of none of its nine areas moves any more: noise is gone from a mean, a stain that fades is not.
        settled, drawn, drift = None, passes, None
        if view in ('final', 'lighting') and req.get('bounced_light', True):
            def areas():
                sums = [0.0] * 9
                for y in range(12):
                    for x in range(18):
                        c = unreal.RenderingLibrary.read_render_target_pixel(world, _cap['rt'], int((x + 0.5) * w / 18), int((y + 0.5) * h / 12))
                        sums[y // 4 * 3 + x // 6] += (c.r + c.g + c.b) / 72.0
                return sums
            last, settled = areas(), False
            while drawn < SETTLE_DRAWS and not settled:
                for _ in range(8):
                    comp.capture_scene()
                drawn += 8
                now = areas()
                drift = round(max(abs(a - b) for a, b in zip(last, now)), 2)
                settled, last = drift < 1.5, now
        timing = None
        frames = int(req.get('perf_frames', 0))
        t1 = time.time()
        folder, file_name = os.path.split(out)
        os.makedirs(folder, exist_ok=True)
        if os.path.isfile(out):
            os.remove(out)
        unreal.RenderingLibrary.export_render_target(world, _cap['rt'], folder, file_name)
        if not os.path.isfile(out):
            raise RuntimeError('the render target export wrote nothing')
        warm_ms = (time.time() - t0) * 1000.0
        if frames > 0:
            # Offscreen captures timed end to end (draw + read back), after the picture above warmed everything.
            samples = []
            for _ in range(min(frames, 60)):
                s = time.time()
                comp.capture_scene()
                unreal.RenderingLibrary.read_render_target_raw_pixel(world, _cap['rt'], 0, 0)
                samples.append((time.time() - s) * 1000.0)
            samples.sort()
            timing = {'what': 'one offscreen capture, drawn and read back (not a game frame)', 'frames': len(samples),
                      'median_ms': round(samples[len(samples) // 2], 2), 'min_ms': round(samples[0], 2), 'max_ms': round(samples[-1], 2)}
        return {'out': out, 'view': view, 'isolate': isolate, 'isolated_components': shown, 'method': _method(), 'width': w, 'height': h,
                'engine': unreal.SystemLibrary.get_engine_version(), 'adapter': 'SceneCapture2D offscreen', 'passes': drawn, 'settled': settled, 'drift': drift,
                'camera': {'location': [loc.x, loc.y, loc.z], 'rotation': [rot.roll, rot.pitch, rot.yaw]},
                'wall_seconds': round(warm_ms / 1000.0, 2), 'timing': timing, 'export_ms': round((time.time() - t1) * 1000.0, 1)}
    finally:
        for mi in changed:
            MEL.set_material_instance_scalar_parameter_value(mi, 'DebugView', 0.0)
            MEL.update_material_instance(mi)
        for volume, blendables in held:
            st = volume.settings
            st.set_editor_property('weighted_blendables', blendables)
            volume.set_editor_property('settings', st)
        _actors().destroy_actor(actor)


def _ready_to_touch():
    """A freshly loaded level's large batches of solids are not there for traces until the engine has finished loading:
    a body walked through every tree of a valley whose trees stop it in play (2026-12-31)."""
    unreal.AutomationLibrary.finish_loading_before_screenshot()


def walk(req):
    """Sweep a standing body (a capsule 0.3 m wide, 1.6 m tall) through the level's collision: how far it gets, what
    stops it, and whether there is floor under it all the way. Physics queries only; nothing is drawn."""
    level = req.get('scene')
    if level and _world().get_path_name().split('.')[0] != level:
        unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(level)
    _ready_to_touch()
    world = _world()
    start, yaw = [float(x) for x in req['start']], math.radians(float(req.get('yaw', 0.0)))
    wanted = float(req.get('seconds', 6.0)) * float(req.get('speed', 3.2))
    forward = (-math.sin(yaw), 0.0, -math.cos(yaw))
    trace = lambda a, b: unreal.SystemLibrary.line_trace_single(world, _vec(a), _vec(b), unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, False, [], unreal.DrawDebugTrace.NONE, True)

    def ground(x, z, feet):
        """The height of what lies under a foot that may step up 0.5 m or down 3 m; None over a hole."""
        hit = trace((x, feet + 0.5, z), (x, feet - 3.0, z))
        return None if hit is None else hit.to_tuple()[5].z / 100.0

    # Step by step on the ground it finds: one sweep at a fixed height went under every hill (2026-12-31).
    step, moved, blocker, floor, checks = 0.25, 0.0, None, 0, 0
    feet = start[1]
    here = ground(start[0], start[2], feet)
    feet = feet if here is None else here
    while moved < wanted - 1e-6 and blocker is None:
        go = min(step, wanted - moved)
        a = (start[0] + forward[0] * moved, start[2] + forward[2] * moved)
        b = (start[0] + forward[0] * (moved + go), start[2] + forward[2] * (moved + go))
        there = ground(b[0], b[1], feet)
        checks += 1
        floor += there is not None
        nxt = feet if there is None else there
        hit = unreal.SystemLibrary.capsule_trace_single(world, _vec((a[0], feet + 0.95, a[1])), _vec((b[0], nxt + 0.95, b[1])), 30.0, 80.0, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1,
                                                        False, [], unreal.DrawDebugTrace.NONE, True)
        if hit is not None:
            h = hit.to_tuple()
            moved += min(go, max(0.0, float(h[3]) / 100.0))
            comp = next((x for x in h if isinstance(x, unreal.PrimitiveComponent)), None)
            owner = comp.get_owner() if comp else None
            blocker = (owner.get_actor_label() if owner else '?')
            break
        moved, feet = moved + go, nxt
    return {'wanted_m': round(wanted, 2), 'moved_m': round(moved, 2), 'blocked': blocker is not None, 'blocked_by': blocker, 'ended_at': [round(feet, 2)],
            'floor_checks': checks, 'floor_found': floor, 'fell': floor < checks, 'method': 'capsule steps on the level collision, following the ground'}


def gate(req):
    """The scene gate's inspection of a built level (scene_gate.py): what stands in it, overlapping solids, floating
    assets, places a walking body passes through what it sees, missing floor. Physics queries and the level's own
    actors only; nothing is drawn."""
    import importlib

    from clawku_graphics_toolset import scene_gate
    importlib.reload(scene_gate)
    level = req.get('scene')
    if level and _world().get_path_name().split('.')[0] != level:
        unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(level)
    _ready_to_touch()
    out = scene_gate.run(req, _world(), _actors().get_all_level_actors())
    out['scene'] = level
    return out


# ------------------------------------------------------------------ the tools
@unreal.uclass()
class SceneBuildTools(unreal.ToolsetDefinition):
    """Whole procedural scenes from Clawku geometry plans and HLSL materials: build a level from a scene description,
    write a material's surface as HLSL and get the compiler's errors back, write full-screen passes, cut and join
    solids with the engine's own geometry, take fixed-camera pictures in diagnostic
    views (final, untextured, wireframe, UV layout, normals, depth, base colour, roughness, lighting only, one
    material slot alone), and sweep a body through the level's collision."""

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def build_scene(spec_path: str) -> str:
        """Builds the level described by a clawku-scene JSON file and returns what was made, as JSON: counts of parts,
        instances, triangles, collision boxes and lights, UV measurements, timings and anything that could not be done.

        A material slot may carry its own shader: {"shader": "custom", "hlsl": pixel stage, "inputs": ["Name=Source"],
        "returns", "extra_outputs", "wire": {output: material property}, "vertex_hlsl": vertex stage returning the
        offset in centimetres, "vertex_inputs", "params": {name: number or [r, g, b]}}. "screen_passes" is a list of
        full-screen passes ({"name", "hlsl", "params"}, see check_screen_pass). A plan part of shape "solid" carries a
        tree for build_solid.

        Args:
            spec_path: Absolute path of the scene description (JSON) on this machine.
        """
        with open(spec_path, 'r', encoding='utf-8') as fh:
            return json.dumps(build(json.load(fh)))

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def make_hlsl_material(asset_folder: str, name: str, code: str, inputs: list[str], returns: str, wire_to: str) -> str:
        """Makes a material whose surface is the given HLSL (the body of a Custom node) and compiles it. Returns JSON:
        {"ok": true, "material": path} or {"ok": false, "errors": [the compiler's messages with line and column]}.

        Args:
            asset_folder: Content folder for the material, for example /Game/Clawku/Materials.
            name: Asset name; a digest of the code is added, so changed code makes a new asset.
            code: HLSL statements ending in a return of the type named by `returns`.
            inputs: One entry per HLSL input as "Name=Source". Source is WorldPosition, VertexNormalWS, CameraVectorWS,
                ReflectionVectorWS, Time, VertexColor, TexCoord0..7, scalar:<default>, color:<r>,<g>,<b>, texture,
                instance:<index> or instance3:<index> (per-instance custom data).
            returns: float1, float2, float3 or float4.
            wire_to: The material property the returned value drives: BaseColor, EmissiveColor, Roughness, Metallic,
                Normal, Specular, AmbientOcclusion, Opacity, OpacityMask or WorldPositionOffset.
        """
        if not asset_folder.startswith('/Game/'):
            raise ValueError('asset_folder must start with /Game/')
        parsed = [_input(entry) for entry in inputs]
        try:
            material, _made = pg_materials.make_material(asset_folder, name, code, parsed, returns, [], {'': wire_to}, {})
        except pg_materials.CompileError as e:
            return json.dumps({'ok': False, 'errors': e.errors})
        EAL.save_asset(material.get_path_name().split('.')[0])
        return json.dumps({'ok': True, 'material': material.get_path_name().split('.')[0]})

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def build_solid(asset_path: str, tree_json: str) -> str:
        """Cuts and joins simple solids into one StaticMesh with the engine's own geometry (boolean and extrude) and
        returns JSON: {"ok": true, "mesh": path, "triangles", "volume_m3", "area_m2", "bounds_min", "bounds_max"} or
        {"ok": false, "error": why}.

        Args:
            asset_path: Where to save the mesh, for example /Game/Clawku/Meshes/SM_Wall.
            tree_json: A solid node as JSON, in metres with +Y up: {"box": [x,y,z], "at", "yaw"} | {"cyl": [diameter,
                length], "sides", "axis": "x"|"y"|"z", "at"} | {"prism": [[x,y],...], "depth", "at", "yaw"} (an
                outline in the XY plane pushed along Z) | {"op": "union"|"difference"|"intersection", "of": [nodes]}
                (difference: the first minus the rest).
        """
        if not asset_path.startswith('/Game/'):
            raise ValueError('asset_path must start with /Game/')
        try:
            mesh, measured = pg_solids.build(json.loads(tree_json))
        except pg_solids.SolidError as e:
            return json.dumps({'ok': False, 'error': str(e)})
        if EAL.does_asset_exist(asset_path):
            EAL.delete_asset(asset_path)
        options = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
        options.enable_recompute_normals = False
        options.enable_recompute_tangents = True
        options.enable_nanite = False
        asset, outcome = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(mesh, asset_path, options)
        if outcome != unreal.GeometryScriptOutcomePins.SUCCESS or asset is None:
            return json.dumps({'ok': False, 'error': f'could not create {asset_path}'})
        EAL.save_asset(asset_path)
        return json.dumps({'ok': True, 'mesh': asset_path, **measured})

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def check_screen_pass(code: str) -> str:
        """Compiles a full-screen pass and returns JSON: {"ok": true, "material": path} or {"ok": false, "errors":
        [the compiler's messages; lines are counted in the given code]}. Put passes in a scene description's
        screen_passes list (key "hlsl") for build_scene.

        Args:
            code: HLSL defining float4 screen_pass(float2 uv), with any helper functions. It may call scene_color(uv),
                scene_depth_m(uv) and view_position(uv), and read pixel, time and p0..p3.
        """
        try:
            made, _new = pg_materials.make_screen_pass(f'{ROOT}/Materials', 'M_PgPassCheck', code)
        except pg_materials.CompileError as e:
            line, message = pg_materials.read_error(e.errors)
            return json.dumps({'ok': False, 'line': line, 'message': message, 'errors': e.errors})
        return json.dumps({'ok': True, 'material': made[-1].get_path_name().split('.')[0]})

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def capture_view(request_json: str) -> str:
        """Draws one picture of a level from a fixed camera and writes it as a PNG. Returns JSON with the camera used
        and timings.

        Args:
            request_json: JSON object: out (absolute .png path), camera_position and look_at ([x, y, z] in metres,
                +Y up), fov (degrees, up and down), width, height, scene (level path, optional), view (final, clay,
                wireframe, uv, normals, depth, albedo, roughness or lighting), isolate (a material slot to draw
                alone), passes, perf_frames.
        """
        return json.dumps(capture(json.loads(request_json)))

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.READ)
    @staticmethod
    def inspect_scene(request_json: str) -> str:
        """Inspects a built level for the scene gate and returns JSON: every asset with its instance count, bounds,
        materials and collision boxes; solids of different assets that share space; how far each asset's lowest point
        is from what is below it; how far a walking body gets into each thing it is pushed at; whether there is floor
        at the given points. All in metres, +Y up.

        Args:
            request_json: JSON object: scene (level path, optional), walker {radius, height}, shrink_m, band [low, high],
                surface_probes, min_size_m, floor_points [[x, z], ...].
        """
        return json.dumps(gate(json.loads(request_json)))

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.READ)
    @staticmethod
    def walk_sweep(request_json: str) -> str:
        """Sweeps a standing body through a level's collision and returns JSON: how far it got, what blocked it and
        whether there was floor under it.

        Args:
            request_json: JSON object: start ([x, y, z] in metres, +Y up), yaw (degrees; 0 walks towards -Z), seconds,
                speed (metres per second), scene (level path, optional).
        """
        return json.dumps(walk(json.loads(request_json)))

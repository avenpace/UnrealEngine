"""The world of a built scene: terrain, diggable ground, physics bodies, navigation and a crowd, each made with the
engine's own system.

  terrain     a Landscape, created and filled through LandscapeEditorSubsystem from a file of 32-bit float heights
  voxels      a ClawkuVoxelGround actor (plugin ClawkuWorld): ground that can be dug and filled while the game plays
  physics     StaticMeshActors that simulate physics (Chaos), with their mass and surface
  navigation  a NavMeshBoundsVolume baked by the navigation system (Recast) and Characters steered by
              DetourCrowdAIController

The description is the one Studio checks (studio/procgen/world.py): metres, +Y up. `build` makes the actors;
`run_start` / `run_poll` play the level and measure what happens (where the ground is, how bodies fall and rest,
what the voxel ground holds after its edits, the paths navigation gives, whether the crowd arrives).
"""
import array
import json
import math
import os

import unreal

EAL = unreal.EditorAssetLibrary
TAG = 'clawku_procgen'                    # the scene builder's own tag: a rebuild clears everything that carries it
ROOT = '/Game/Clawku/Procgen'
QUADS = (63, 127, 255, 31, 15, 7)
SHOT_TAG = 'clawku_shot_camera'


def _vec(p):
    return unreal.Vector(float(p[0]) * 100.0, float(p[2]) * 100.0, float(p[1]) * 100.0)


def _back(v):
    return [round(v.x / 100.0, 4), round(v.z / 100.0, 4), round(v.y / 100.0, 4)]


def _actors():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def _editor_world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def _spawn(cls, label, folder, location=None, rotation=None):
    actor = _actors().spawn_actor_from_class(cls, location or unreal.Vector(), rotation or unreal.Rotator())
    actor.set_actor_label(label)
    actor.set_folder_path(folder)
    actor.tags = [TAG]
    return actor


def _heights(rec, what, notes):
    n = int(rec.get('samples', 0))
    path = rec.get('file') or rec.get('path') or ''
    if n < 3 or not os.path.isfile(path) or os.path.getsize(path) != n * n * 4:
        notes.append(f'{what}: {path} is not {n} x {n} 32-bit heights; left out')
        return None
    values = array.array('f')
    with open(path, 'rb') as fh:
        values.frombytes(fh.read())
    return values


# ------------------------------------------------------------------ terrain
def _terrain(t, folder, mats, notes):
    rec = t.get('heights') or {}
    values = _heights(rec, 'terrain', notes)
    if values is None:
        return {}
    n, spacing = int(rec['samples']), float(rec['spacing_m'])
    layout = next(((q, (n - 1) // q) for q in QUADS if (n - 1) % q == 0 and 1 <= (n - 1) // q <= 32), None)
    if layout is None:
        notes.append(f'terrain: {n} samples a side cannot be a Landscape (its quads are components x 7, 15, 31, 63, 127 or 255); left out')
        return {}
    quads, comps = layout
    at = [float(x) for x in t.get('at', [0, 0, 0])]
    low, high = float(rec['low_m']) + at[1], float(rec['high_m']) + at[1]
    mid = (low + high) * 0.5
    # A landscape stores heights within 256 x its Z scale either side of its own height.
    scale_z = max(100.0, (high - low) * 0.5 * 100.0 / 256.0 * 1.1)
    les = unreal.get_editor_subsystem(unreal.LandscapeEditorSubsystem)
    slot = str(t.get('slot', 'ground'))
    material = mats.get(slot, mats.get('_default'))
    land = les.create_landscape(_vec((at[0], mid, at[2])), unreal.Rotator(), unreal.Vector(spacing * 100.0, spacing * 100.0, scale_z),
                                unreal.IntPoint(comps, comps), 1, quads, material, 2)
    land.set_actor_label('Terrain')
    land.set_folder_path(folder)
    land.tags = [TAG]
    # The heights go on the landscape's first edit layer; its name is asked for in the ways this engine version offers.
    names = []
    for layer_obj in land.get_edit_layers():
        for read in (lambda o: o.get_editor_property('layer_name'), lambda o: o.get_name()):
            try:
                names.append(str(read(layer_obj)))
            except Exception:  # noqa: BLE001
                pass
        break
    names.append('Layer')
    base = at[1] * 100.0
    heights = [base + float(v) * 100.0 for v in values]
    layer, problem = None, ''
    for candidate in dict.fromkeys(names):
        try:
            les.set_heightmap_data(land, candidate, heights)
            layer = candidate
            break
        except Exception as e:  # noqa: BLE001
            problem = str(e)[:200]
    if layer is None:
        notes.append(f'terrain: the heights could not be written to the landscape ({problem}); it stays flat')
    out = {'components': comps * comps, 'quads_per_component': quads, 'samples': n, 'edit_layer': layer, 'scale_z_cm': round(scale_z, 2),
           'height_range_m': [round(low, 3), round(high, 3)], 'texture': slot}
    # What the landscape now holds, read back at the asked places (the merged result needs a rendering editor).
    try:
        merged = les.get_heightmap_data(land, '')
        res = les.get_landscape_resolution(land)
        checks = []
        for p in t.get('checks') or []:
            gx = min(max((float(p[0]) - at[0]) / spacing + (n - 1) / 2, 0.0), n - 1.0)
            gy = min(max((float(p[1]) - at[2]) / spacing + (n - 1) / 2, 0.0), n - 1.0)
            x0, y0 = min(int(gx), n - 2), min(int(gy), n - 2)
            fx, fy = gx - x0, gy - y0
            h = lambda x, y: merged[y * res.x + x]
            v = (h(x0, y0) * (1 - fx) + h(x0 + 1, y0) * fx) * (1 - fy) + (h(x0, y0 + 1) * (1 - fx) + h(x0 + 1, y0 + 1) * fx) * fy
            checks.append(round(v / 100.0, 4))
        out['heights_m'] = checks
        out['resolution'] = [res.x, res.y]
    except Exception as e:  # noqa: BLE001
        notes.append(f'terrain: the heights could not be read back ({str(e)[:160]})')
    return out


# ------------------------------------------------------------------ voxels
def _voxels(v, folder, mats, notes):
    cls = getattr(unreal, 'ClawkuVoxelGround', None)
    if cls is None:
        notes.append('this engine build has no ClawkuVoxelGround (plugin ClawkuWorld): the voxel ground is left out')
        return {}
    voxel = float(v['voxel_m'])
    size, at = [float(x) for x in v['size_m']], [float(x) for x in v['at']]
    nx, ny, nz = (int(round(size[0] / voxel)), int(round(size[1] / voxel)), int(round(size[2] / voxel)))
    actor = _spawn(cls, 'VoxelGround', folder, _vec((at[0] - size[0] / 2, at[1], at[2] - size[2] / 2)))
    actor.set_editor_property('cells', unreal.IntVector(nx, nz, ny))
    actor.set_editor_property('voxel_cm', voxel * 100.0)
    out = {'cells': [nx, ny, nz], 'voxel_m': voxel}
    if v.get('heights'):
        values = _heights(v['heights'], 'voxels', notes)
        if values is None:
            _actors().destroy_actor(actor)
            return {}
        actor.set_editor_property('heights', [float(h) * 100.0 for h in values])
        out['ground'] = 'height field'
    else:
        actor.set_editor_property('ground_cm', float(v.get('ground_m', size[1] / 2)) * 100.0)
        out['ground'] = 'flat'
    edits = []
    for e in v.get('edits') or []:
        edit = unreal.ClawkuVoxelEdit()
        edit.set_editor_property('fill', e['op'] == 'fill')
        edit.set_editor_property('box', e['shape'] == 'box')
        edit.set_editor_property('at', _vec(e['at']))
        if e['shape'] == 'box':
            s = e['size_m']
            edit.set_editor_property('size', unreal.Vector(s[0] * 100.0, s[2] * 100.0, s[1] * 100.0))
        else:
            r = float(e['radius_m']) * 100.0
            edit.set_editor_property('size', unreal.Vector(r, r, r))
        edits.append(edit)
    actor.set_editor_property('edits', edits)
    actor.set_editor_property('material', mats.get(str(v.get('slot', 'ground')), mats.get('_default')))
    actor.rebuild()
    out.update(edits=len(edits), triangles=actor.triangle_count(), chunks=actor.chunk_count())
    return out


# ------------------------------------------------------------------ physics
def _surface(friction, bounce):
    name = f'PM_f{int(round(friction * 100)):03d}_b{int(round(bounce * 100)):03d}'
    path = f'{ROOT}/Physics/{name}'
    if EAL.does_asset_exist(path):
        return unreal.load_asset(path)
    pm = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, f'{ROOT}/Physics', unreal.PhysicalMaterial, None)
    pm.set_editor_property('friction', friction)
    pm.set_editor_property('restitution', bounce)
    EAL.save_asset(path, False)
    return pm


def _physics(p, folder, mats, notes):
    bodies = p.get('bodies') or []
    jolt = str(p.get('solver', 'jolt')) == 'jolt'
    if jolt and not hasattr(unreal, 'ClawkuJoltBodyComponent'):
        notes.append('physics: the ClawkuJolt plugin is not loaded in this project, so the bodies are simulated by Chaos')
        jolt = False
    for b in bodies:
        actor = _spawn(unreal.StaticMeshActor, str(b['id']), folder + '/Bodies', _vec(b['at']), unreal.Rotator(0.0, 0.0, -float(b.get('yaw', 0.0))))
        actor.tags = [TAG, 'body']
        comp = actor.static_mesh_component
        comp.set_mobility(unreal.ComponentMobility.MOVABLE)
        if 'box' in b:
            comp.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Cube'))
            actor.set_actor_scale3d(unreal.Vector(b['box'][0], b['box'][2], b['box'][1]))
        elif 'sphere' in b:
            comp.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Sphere'))
            d = float(b['sphere']) * 2.0
            actor.set_actor_scale3d(unreal.Vector(d, d, d))
        else:
            comp.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Cylinder'))
            actor.set_actor_scale3d(unreal.Vector(b['cyl'][0], b['cyl'][0], b['cyl'][1]))
        comp.set_material(0, mats.get(str(b.get('slot', 'ground')), mats.get('_default')))
        if jolt:
            # Jolt moves the actor; its mesh simulates nothing itself and is carried along, so traces and characters
            # still meet it where Jolt has put it.
            comp.set_simulate_physics(False)
            comp.set_collision_profile_name('BlockAllDynamic')
            body = unreal.ClawkuJoltBodyComponent.add_to(actor)
            if 'box' in b:
                body.set_editor_property('shape', unreal.ClawkuJoltShape.BOX)
                body.set_editor_property('size', unreal.Vector(b['box'][0] * 100.0, b['box'][2] * 100.0, b['box'][1] * 100.0))
            elif 'sphere' in b:
                body.set_editor_property('shape', unreal.ClawkuJoltShape.SPHERE)
                body.set_editor_property('size', unreal.Vector(float(b['sphere']) * 100.0, 0.0, 0.0))
            else:
                body.set_editor_property('shape', unreal.ClawkuJoltShape.CYLINDER)
                body.set_editor_property('size', unreal.Vector(b['cyl'][0] * 50.0, 0.0, b['cyl'][1] * 100.0))
            body.set_editor_property('mass_kg', float(b['mass_kg']))
            body.set_editor_property('friction', float(b.get('friction', 0.6)))
            body.set_editor_property('bounce', float(b.get('bounce', 0.0)))
            v = b.get('velocity', [0, 0, 0])
            body.set_editor_property('start_velocity', unreal.Vector(float(v[0]) * 100.0, float(v[2]) * 100.0, float(v[1]) * 100.0))
            continue
        comp.set_simulate_physics(True)
        comp.set_mass_override_in_kg('', float(b['mass_kg']), True)
        comp.set_phys_material_override(_surface(float(b.get('friction', 0.6)), float(b.get('bounce', 0.0))))
        comp.set_collision_profile_name('PhysicsActor')
        if any(abs(float(x)) > 1e-6 for x in b.get('velocity', [0, 0, 0])):
            actor.tags = [TAG, 'body', 'velocity:' + ','.join(str(float(x)) for x in b['velocity'])]
    settings = _editor_world().get_world_settings()
    settings.set_editor_property('global_gravity_set', True)
    settings.set_editor_property('global_gravity_z', -float(p.get('gravity', 9.81)) * 100.0)
    return {'bodies': len(bodies), 'engine': 'Jolt Physics' if jolt else 'Chaos', 'gravity': float(p.get('gravity', 9.81))}


# ------------------------------------------------------------------ navigation
def _navigation(n, folder, mats, notes):
    agent = n.get('agent') or {}
    radius, height = float(agent.get('radius_m', 0.4)), float(agent.get('height_m', 1.8))
    out = {'cell_m': float(n.get('cell_m', 0.2))}
    bounds = n.get('bounds')
    if not bounds:
        notes.append('navigation: Unreal bakes inside a bounds volume; the scene gives no bounds, so nothing is baked')
        return out
    lo, hi = bounds
    centre = [(lo[i] + hi[i]) * 0.5 for i in range(3)]
    size = [hi[i] - lo[i] for i in range(3)]
    volume = _spawn(unreal.NavMeshBoundsVolume, 'NavigationBounds', folder, _vec(centre))
    b = volume.get_actor_bounds(False)[1]
    if b.x < 1.0:
        notes.append('navigation: the bounds volume was made without a shape; nothing is baked')
        return out
    volume.set_actor_scale3d(unreal.Vector(size[0] * 50.0 / b.x, size[2] * 50.0 / b.y, size[1] * 50.0 / b.z))
    world = _editor_world()
    nav = unreal.NavigationSystemV1.get_navigation_system(world)
    nav.on_navigation_bounds_updated(volume)
    # The level's RecastNavMesh actor appears with the first bounds volume. Its sizes and the bake itself are out of a
    # script's reach, so the fork's plugin does both (ClawkuWorldLibrary.BuildNavigation) and waits for the bake.
    for actor in _actors().get_all_level_actors():
        if isinstance(actor, unreal.RecastNavMesh):
            try:
                actor.set_editor_property('runtime_generation', unreal.RuntimeGenerationType.DYNAMIC)
            except Exception:  # noqa: BLE001
                pass
    library = getattr(unreal, 'ClawkuWorldLibrary', None)
    if library is None:
        notes.append("navigation: this engine build has no ClawkuWorldLibrary (plugin ClawkuWorld), so the bake uses the project's own agent size and may not be finished when the level is saved")
        unreal.SystemLibrary.execute_console_command(world, 'RebuildNavigation')
    else:
        out['tiles'] = library.build_navigation(world, radius * 100.0, height * 100.0, float(agent.get('max_slope_deg', 40.0)),
                                                float(agent.get('max_step_m', 0.35)) * 100.0, out['cell_m'] * 100.0)
        trial = unreal.NavigationSystemV1.find_path_to_location_synchronously(world, _vec([lo[0] + size[0] * 0.5, (lo[1] + hi[1]) * 0.5, lo[2] + size[2] * 0.25]),
                                                                              _vec([lo[0] + size[0] * 0.5, (lo[1] + hi[1]) * 0.5, lo[2] + size[2] * 0.3]))
        out['editor_path_points'] = len(list(trial.path_points)) if trial else 0
        if out['tiles'] <= 0:
            notes.append('navigation: the bake found no walkable ground inside the bounds')
    crowd = n.get('crowd') or {}
    count = int(crowd.get('count', 0))
    if count:
        controller = getattr(unreal, 'DetourCrowdAIController', None)
        if controller is None:
            notes.append('navigation: this engine build has no DetourCrowdAIController; the walkers use the plain controller and do not avoid each other')
            controller = unreal.AIController
        side = int(math.ceil(math.sqrt(count)))
        spread = float(crowd.get('spread_m', 4.0))
        step = spread / (side - 1) if side > 1 else 0.0
        start, goal = [float(x) for x in crowd['from']], [float(x) for x in crowd['to']]
        capsule = unreal.load_asset('/Engine/BasicShapes/Cylinder')
        for i in range(count):
            ox = (i % side) * step - (spread * 0.5 if side > 1 else 0.0)
            oz = (i // side) * step - (spread * 0.5 if side > 1 else 0.0)
            # A Character's origin is the middle of its capsule.
            pawn = _spawn(unreal.Character, f'Walker{i}', folder + '/Crowd', _vec((start[0] + ox, start[1] + height * 0.5, start[2] + oz)))
            pawn.tags = [TAG, 'walker', f'target:{goal[0] + ox},{goal[1]},{goal[2] + oz}']
            pawn.capsule_component.set_capsule_size(radius * 100.0, height * 50.0)
            pawn.set_editor_property('ai_controller_class', controller)
            pawn.set_editor_property('auto_possess_ai', unreal.AutoPossessAI.PLACED_IN_WORLD_OR_SPAWNED)
            pawn.character_movement.set_editor_property('max_walk_speed', float(crowd.get('speed', 3.0)) * 100.0)
            pawn.character_movement.set_editor_property('use_rvo_avoidance', False)       # the crowd controller steers; two systems would fight
            pawn.character_movement.set_editor_property('orient_rotation_to_movement', True)
            from clawku_graphics_toolset import scene_build_ops as sbo
            body = sbo._add_component(pawn, unreal.StaticMeshComponent.static_class())
            body.set_static_mesh(capsule)
            body.set_relative_scale3d(unreal.Vector(radius * 2.0, radius * 2.0, height))
            body.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
            body.set_material(0, mats.get(str(crowd.get('slot', '_default')), mats.get('_default')))
        out['walkers'] = count
        out['controller'] = controller.__name__
    return out


# ------------------------------------------------------------------ effects
EFFECT_FILES = ('.png', '.jpg', '.jpeg', '.tga', '.dds', '.efkmodel', '.efkcurve', '.efkmat', '.efkefc')


def _import_effect(path):
    """Import an effect file and what stands beside it (pictures, models, curves, materials, in that order, keeping the
    folder's layout, since the effect names them by relative path). Returns the effect asset or None."""
    src = os.path.dirname(os.path.abspath(path))
    base = f"{ROOT}/Effects/{''.join(c if c.isalnum() else '_' for c in os.path.basename(src))}"
    tasks = []
    for ext in EFFECT_FILES:
        for folder, _dirs, files in os.walk(src):
            for f in sorted(files):
                if not f.lower().endswith(ext) or (ext == '.efkefc' and os.path.join(folder, f) != os.path.abspath(path)):
                    continue
                rel = os.path.relpath(folder, src).replace(os.sep, '/')
                dest = base if rel == '.' else f'{base}/{rel}'
                if EAL.does_asset_exist(f"{dest}/{os.path.splitext(f)[0]}"):
                    continue
                task = unreal.AssetImportTask()
                task.set_editor_property('filename', os.path.join(folder, f))
                task.set_editor_property('destination_path', dest)
                task.set_editor_property('automated', True)
                task.set_editor_property('save', True)
                task.set_editor_property('replace_existing', False)
                tasks.append(task)
    if tasks:
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)
    asset = f"{base}/{os.path.splitext(os.path.basename(path))[0]}"
    return unreal.load_asset(asset) if EAL.does_asset_exist(asset) else None


def _effects(items, folder, notes):
    emitter_cls = getattr(unreal, 'EffekseerEmitterComponent', None)
    system_cls = getattr(unreal, 'EffekseerSystemComponent', None)
    if emitter_cls is None or system_cls is None:
        notes.append('this engine build has no Effekseer (plugin Effekseer): the effects are left out')
        return {}
    from clawku_graphics_toolset import scene_build_ops as sbo
    system = _spawn(unreal.Actor, 'EffekseerSystem', folder + '/Effects')
    system_comp = sbo._add_component(system, system_cls.static_class())
    # The system draws every effect with one of these base materials (the plugin's own); without them it has nothing
    # to draw with.
    for kind in ('Opaque', 'Translucent', 'Additive', 'Subtractive', 'Modulate', 'Lighting', 'DistortionTranslucent', 'DistortionAdditive'):
        for suffix, prop in (('', f'{kind}Material'), ('_DD', f'{kind}_DD_Material')):
            if kind == 'Lighting' and suffix:
                continue
            asset = f'/Effekseer/Materials/M_{kind}{suffix}_Inst'
            mat = unreal.load_asset(asset)           # asked for directly: the asset list may not have scanned plugin content yet
            try:
                if mat is None:
                    raise RuntimeError('the asset is missing')
                system_comp.set_editor_property(prop, mat)
            except Exception as e:  # noqa: BLE001
                notes.append(f'effects: base material {asset} could not be set on the Effekseer system ({str(e)[:100]})')
    made = []
    for e in items:
        effect = _import_effect(e['effect'])
        if effect is None:
            notes.append(f"effects: {os.path.basename(e['effect'])} could not be imported as an Effekseer effect; left out")
            continue
        actor = _spawn(unreal.Actor, str(e['id']), folder + '/Effects', _vec(e['at']))
        comp = sbo._add_component(actor, emitter_cls.static_class())
        comp.set_world_location(_vec(e['at']), False, False)
        s = float(e.get('scale', 1.0)) * 100.0                 # effect files are in metres
        comp.set_world_scale3d(unreal.Vector(s, s, s))
        comp.set_editor_property('effect', effect)
        comp.set_editor_property('system', system)
        comp.set_editor_property('is_looping', True)
        made.append(str(e['id']))
    return {'emitters': len(made), 'ids': made}


def build(world, name, folder, mats, notes):
    """Make the world's actors in the open level. Returns what each section measured; what could not be made is noted."""
    out = {}
    # Landscapes go through their own subsystem when removed; any left from an earlier build of this level are taken
    # out here (the scene builder's clearing has already removed the plain actors).
    les = unreal.get_editor_subsystem(unreal.LandscapeEditorSubsystem)
    for actor in _actors().get_all_level_actors():
        tags = [str(x) for x in actor.tags]
        if 'ClawkuProcgen' in tags or (isinstance(actor, unreal.Landscape) and TAG in tags):
            if isinstance(actor, unreal.Landscape):
                les.delete_landscape(actor)
            else:
                _actors().destroy_actor(actor)
    if world.get('terrain'):
        out['terrain'] = _terrain(world['terrain'], folder, mats, notes)
    if world.get('voxels'):
        out['voxels'] = _voxels(world['voxels'], folder, mats, notes)
    if world.get('physics'):
        out['physics'] = _physics(world['physics'], folder, mats, notes)
    if world.get('navigation'):
        out['navigation'] = _navigation(world['navigation'], folder, mats, notes)
    if world.get('effects'):
        out['effects'] = _effects(world['effects'], folder, notes)
    saved = os.path.join(unreal.Paths.project_saved_dir(), 'Clawku', 'worlds')
    os.makedirs(saved, exist_ok=True)
    with open(os.path.join(saved, f'{name}.world.json'), 'w', encoding='utf-8') as fh:
        json.dump(world, fh)
    return out


# ------------------------------------------------------------------ play and measure
_run = {}


def _game_world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world()


def _trace_down(world, x, z):
    start, end = _vec((x, 2000.0, z)), _vec((x, -2000.0, z))
    hit = unreal.SystemLibrary.line_trace_single(world, start, end, unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, True, [], unreal.DrawDebugTrace.NONE, True)
    if not hit:
        return None
    t = hit.to_tuple()
    for item in t:
        if isinstance(item, unreal.Vector):
            return round(item.z / 100.0, 3)          # the first vector of a hit result is where it landed
    return None


def _velocity(actor):
    """How fast a body moves: asked of Jolt when Jolt moves it, of the actor otherwise."""
    cls = getattr(unreal, 'ClawkuJoltBodyComponent', None)
    body = actor.get_component_by_class(cls) if cls else None
    return body.get_velocity() if body is not None else actor.get_velocity()


def _tick(delta):
    r = _run
    if not r or r.get('done'):
        return
    try:
        world = _game_world()
        if world is None:
            r['waited'] = r.get('waited', 0) + 1
            if r['waited'] > 3000:
                r.update(done=True, result={'error': 'the level did not start playing'})
            return
        t = unreal.GameplayStatics.get_time_seconds(world)
        req, out = r['req'], r['out']
        if 'bodies' not in r:
            actors = unreal.GameplayStatics.get_all_actors_with_tag(world, TAG)
            r['bodies'] = [a for a in actors if 'body' in [str(x) for x in a.tags]]
            r['walkers'] = [a for a in actors if 'walker' in [str(x) for x in a.tags]]
            r['voxel'] = next((a for a in actors if a.get_class().get_name() == 'ClawkuVoxelGround'), None)
            r['targets'] = []
            for w in r['walkers']:
                goal = next(str(x) for x in w.tags if str(x).startswith('target:'))[7:].split(',')
                r['targets'].append([float(v) for v in goal])
            r['rest'], r['arrive'], r['closest'], r['moved'] = {}, {}, 1e9, False
            r['falling'], r['landed'] = {}, {}
            out['physics_engine'] = 'Chaos'
            js, get = getattr(unreal, 'ClawkuJoltSubsystem', None), getattr(unreal, 'get_world_subsystem', None)
            jolt = get(world, js) if js and get else None
            if jolt is not None and jolt.get_body_count() > 0:
                out['physics_engine'] = str(jolt.get_engine_name())
                out['jolt'] = {'bodies': jolt.get_body_count(), 'ground_pieces': jolt.get_ground_count(), 'not_taken_in': jolt.get_skipped_count()}
                r['jolt'] = jolt
            else:
                # Without the subsystem to ask, a body that Jolt has numbered says the same.
                cls = getattr(unreal, 'ClawkuJoltBodyComponent', None)
                held = [a.get_component_by_class(cls) for a in r['bodies']] if cls else []
                if any(c is not None and c.get_body_id() > 0 for c in held):
                    out['physics_engine'] = 'Jolt Physics'
            out['walker_controllers'] = sorted({w.get_controller().get_class().get_name() if w.get_controller() else 'none' for w in r['walkers']})
            if r['voxel'] is not None and req.get('voxel_box'):
                lo, hi = req['voxel_box']
                a, b = _vec(lo), _vec(hi)
                out['voxels'] = {'edits_applied': True, 'solid_cells': r['voxel'].solid_cells(unreal.Vector(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)),
                                                                                            unreal.Vector(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)))}
        if 'ground_m' not in out and t > 0.1:
            out['ground_m'] = [_trace_down(world, float(c[0]), float(c[1])) for c in req.get('ground_checks') or []]
        shot = req.get('shot')
        if shot and not r.get('view_set'):
            # The player looks through the camera placed for the picture from the first frame on.
            cams = unreal.GameplayStatics.get_all_actors_with_tag(world, SHOT_TAG)
            pc = unreal.GameplayStatics.get_player_controller(world, 0)
            if cams and pc:
                pc.set_view_target_with_blend(cams[0], 0.0)
                r['view_set'] = True
        shot = req.get('shot')
        if shot and not r.get('shot') and t >= float(shot.get('at_s', 1.0)):
            # A picture of the level while it plays (effects only draw then), from a camera placed for it.
            cams = unreal.GameplayStatics.get_all_actors_with_tag(world, SHOT_TAG)
            cam = cams[0] if cams else None
            unreal.AutomationLibrary.take_high_res_screenshot(int(shot.get('width', 1280)), int(shot.get('height', 720)), str(shot['out']))
            r['shot'] = True
            out['shot'] = str(shot['out'])
        if not r['moved'] and t > 0.2:
            # Navigation takes in the level over the first frames; nothing is asked of it, and no walker is sent,
            # before it can answer (or six seconds have passed, after which its silence is the result).
            asks = (r['world'].get('navigation') or {}).get('paths') or []
            probe = asks[0] if asks else ({'from': r['targets'][0], 'to': r['targets'][0]} if r['targets'] else None)
            ready = True
            if probe is not None and t < 6.0:
                trial = unreal.NavigationSystemV1.find_path_to_location_synchronously(world, _vec(probe['from']), _vec(probe['to']))
                ready = bool(trial and list(trial.path_points))
        if not r['moved'] and t > 0.2 and ready:
            out['navigation_ready_s'] = round(t, 2)
            for w, goal in zip(r['walkers'], r['targets']):
                c = w.get_controller()
                if c is not None:
                    c.move_to_location(_vec(goal), 50.0, True, True, False, True, None, True)
            paths = []
            for q in (r['world'].get('navigation') or {}).get('paths') or []:
                path = unreal.NavigationSystemV1.find_path_to_location_synchronously(world, _vec(q['from']), _vec(q['to']))
                pts = list(path.path_points) if path else []
                paths.append({'points': len(pts), 'length_m': round(path.get_path_length() / 100.0, 2) if path and pts else 0.0,
                              'ends_at': _back(pts[-1]) if pts else None})
            if (r['world'].get('navigation') or {}).get('paths'):
                out['paths'] = paths
            r['moved'] = True
        for b in r['bodies']:
            name = b.get_actor_label()
            vel = _velocity(b)
            vz = vel.z
            if vz < -100.0:
                r['falling'][name] = True
            elif name in r['falling'] and name not in r['landed'] and vz > -50.0:
                r['landed'][name] = round(t, 2)            # it was falling and something stopped it
            if name not in r['rest'] and t > 0.2 and vel.length() < 2.0:
                r['rest'][name] = round(t, 2)
        ws = r['walkers']
        for i, w in enumerate(ws):
            p = w.get_actor_location()
            goal = _vec(r['targets'][i])
            if i not in r['arrive'] and math.hypot(p.x - goal.x, p.y - goal.y) < 100.0:      # the crowd controller stops a walker within a body's width of its goal
                r['arrive'][i] = round(t - out.get('navigation_ready_s', 0.0), 2)      # counted from when it was sent
            for k in range(i + 1, len(ws)):
                q = ws[k].get_actor_location()
                r['closest'] = min(r['closest'], math.hypot(p.x - q.x, p.y - q.y) / 100.0)
        dig = req.get('dig')
        if dig and r['voxel'] is not None and not r.get('dug') and t >= float(dig.get('after_s', 1.0)):
            r['voxel'].dig(_vec(dig['at']), float(dig.get('radius_m', 1.0)) * 100.0)
            r['dug'] = True
            out['voxels']['play_dig'] = True
        if t >= float(req.get('seconds', 6.0)):
            if r['bodies']:
                if r.get('jolt') is not None:
                    lines = [str(x) for x in r['jolt'].get_ground_report()]
                    out['jolt'].update(ground_pieces=r['jolt'].get_ground_count(), not_taken_in=r['jolt'].get_skipped_count(),
                                       ground=[x for x in lines if 'VoxelGround' not in x or 'NOT' in x][:40])
                out['bodies'] = {'count': len(r['bodies']), 'landed_s': r['landed'], 'rest_s': r['rest'], 'end': {b.get_actor_label(): _back(b.get_actor_location()) for b in r['bodies']}}
            if ws:
                far = 0.0
                for i, w in enumerate(ws):
                    p, goal = w.get_actor_location(), _vec(r['targets'][i])
                    far = max(far, math.hypot(p.x - goal.x, p.y - goal.y) / 100.0)
                out['crowd'] = {'walkers': len(ws), 'arrived': len(r['arrive']), 'last_arrival_s': max(r['arrive'].values()) if r['arrive'] else None,
                                'closest_pair_m': round(r['closest'], 3) if len(ws) > 1 else None, 'farthest_from_target_m': round(far, 2)}
            if r['voxel'] is not None and req.get('voxel_box'):
                lo, hi = req['voxel_box']
                a, b = _vec(lo), _vec(hi)
                out['voxels']['solid_cells_end'] = r['voxel'].solid_cells(unreal.Vector(min(a.x, b.x), min(a.y, b.y), min(a.z, b.z)),
                                                                         unreal.Vector(max(a.x, b.x), max(a.y, b.y), max(a.z, b.z)))
                out['voxels']['triangles'] = r['voxel'].triangle_count()
                out['ground_after_dig_m'] = [_trace_down(world, float(c[0]), float(c[1])) for c in req.get('ground_checks') or []]
            out['game_seconds'] = round(t, 2)
            r.update(done=True, result=out)
            unreal.SystemLibrary.execute_console_command(world, 't.OverrideFPS 0')
            unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).editor_request_end_play()
    except Exception as e:  # noqa: BLE001
        import traceback
        r.update(done=True, result={'error': str(e)[:400], 'trace': traceback.format_exc()[-1500:], **r.get('out', {})})
        try:
            unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).editor_request_end_play()
        except Exception:  # noqa: BLE001
            pass


def run_start(req):
    """Play the level named in req['scene'] and measure its world for req['seconds'] of game time. Poll run_poll."""
    global _run
    if _run.get('handle') is not None:
        unreal.unregister_slate_post_tick_callback(_run['handle'])
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    scene = str(req['scene'])
    if _editor_world().get_path_name().split('.')[0] != scene:
        les.load_level(scene)
    name = scene.rsplit('/', 1)[-1]
    path = os.path.join(unreal.Paths.project_saved_dir(), 'Clawku', 'worlds', f'{name}.world.json')
    world = {}
    if os.path.isfile(path):
        with open(path, 'r', encoding='utf-8') as fh:
            world = json.load(fh)
    nav = unreal.NavigationSystemV1.get_navigation_system(_editor_world())
    _run = {'req': req, 'out': {'scene': scene, 'navigation_building_at_start': bool(nav.is_navigation_being_built(_editor_world())) if nav else None},
            'world': world, 'done': False}
    # Every frame counts as one thirtieth of a second of game time however long it took to draw, so a busy machine
    # slows the run down without changing what is measured.
    unreal.SystemLibrary.execute_console_command(_editor_world(), 't.OverrideFPS 30')
    shot = req.get('shot')
    if shot:
        # The play world is a copy of this level, so a camera placed here is in it; it is removed again when the run
        # has been read (run_poll), before anything is saved.
        cam = _actors().spawn_actor_from_class(unreal.CameraActor, _vec(shot['camera_position']),
                                               unreal.MathLibrary.find_look_at_rotation(_vec(shot['camera_position']), _vec(shot['look_at'])))
        cam.tags = [SHOT_TAG]
        cam.camera_component.set_field_of_view(float(shot.get('fov', 50.0)))
        cam.camera_component.set_editor_property('constrain_aspect_ratio', False)
    _run['handle'] = unreal.register_slate_post_tick_callback(_tick)
    les.editor_request_begin_play()
    return {'started': True, 'scene': scene}


def run_poll():
    if not _run:
        return {'error': 'no run was started'}
    if not _run.get('done'):
        return {'running': True, 'waited_frames': _run.get('waited', 0)}
    if _run.get('handle') is not None:
        unreal.unregister_slate_post_tick_callback(_run['handle'])
        _run['handle'] = None
    for actor in _actors().get_all_level_actors():
        if SHOT_TAG in [str(x) for x in actor.tags]:
            _actors().destroy_actor(actor)
    return _run['result']

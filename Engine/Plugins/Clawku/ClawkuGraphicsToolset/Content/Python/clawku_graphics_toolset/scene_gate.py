"""The scene gate's inspection, run inside the editor on the level as built (never on what was asked for): what
stands in it, with which materials and collision; which solids overlap; what floats; where a walking body can pass
through something it can see; where the floor is missing. It measures and reports numbers in the plan's own space
(metres, +Y up); Studio's studio/procgen/gate.py judges them against the plan. Its twin for our Godot fork is
procgen/pg_gate.gd, and the two report the same fields.

request: scene (level path), walker {radius, height}, shrink_m, band [low, high], surface_probes, min_size_m,
floor_points [[x, z], ...].
"""
import math

import unreal

TAG = 'clawku_procgen'
KNOWN = ('Ground', 'Sky')                                       # the build's own ground sheet and sky dome
STATIC = unreal.TraceTypeQuery.TRACE_TYPE_QUERY1
# A free shape (a folded sheet, a carved solid, a mesh) wider than this is ground or backdrop: its box is not where
# its surface is, so it is not pushed at. Boxes and cylinders are pushed at whatever their size.
BIG_SHAPE_M = 6.0


def _vec(p):
    return unreal.Vector(float(p[0]) * 100.0, float(p[2]) * 100.0, float(p[1]) * 100.0)


def _plan(v):
    return (v.x / 100.0, v.z / 100.0, v.y / 100.0)


def _r(box, n=3):
    return [round(float(x), n) for x in box]


def _hit(h):
    """A trace's result as plain values: (blocking, started inside, distance m, point in plan space, actor label)."""
    if h is None:
        return None
    t = h.to_tuple()
    comp = next((x for x in t if isinstance(x, unreal.PrimitiveComponent)), None)
    owner = comp.get_owner() if comp else next((x for x in t if isinstance(x, unreal.Actor)), None)
    return {'blocking': bool(t[0]), 'inside': bool(t[1]), 'distance_m': float(t[3]) / 100.0, 'point': _plan(t[5]),
            'actor': owner.get_actor_label() if owner else '?'}


def _tags(thing, attr):
    return {str(t).split(':', 1)[0]: str(t).split(':', 1)[1] for t in getattr(thing, attr) if ':' in str(t)}


def _instance_transform(comp, i):
    xf = comp.get_instance_transform(i, True)
    if isinstance(xf, tuple):
        xf = next(x for x in xf if isinstance(x, unreal.Transform))
    return xf


def _instance_box(comp, i, lo, hi):
    """One instance's box in plan space: its mesh's box carried through the instance's own place and turn."""
    xf = _instance_transform(comp, i)
    pts = [_plan(unreal.MathLibrary.transform_location(xf, unreal.Vector(x, y, z))) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
    return [min(p[k] for p in pts) for k in range(3)] + [max(p[k] for p in pts) for k in range(3)], _plan(xf.translation)


def census(actors, band, min_size):
    assets, extra, meet, bodies = [], [], [], {}
    placed = counted = 0
    for a in actors:
        if TAG not in [str(t) for t in a.tags]:
            continue
        label = a.get_actor_label()
        if label.endswith('_Collision'):
            bodies[label[:-len('_Collision')]] = a
    for a in actors:
        if TAG not in [str(t) for t in a.tags]:
            continue
        label, tags = a.get_actor_label(), _tags(a, 'tags')
        if 'plan' not in tags:
            if label.endswith('_Collision') or label in KNOWN or isinstance(a, (unreal.Light, unreal.SkyLight, unreal.SkyAtmosphere, unreal.ExponentialHeightFog,
                                                                                   unreal.PostProcessVolume, unreal.VolumetricCloud)) or label.startswith('Import_'):
                continue
            extra.append({'name': label, 'class': a.get_class().get_name()})
            continue
        total, parts, bounds, slots = 0, 0, None, {}
        feet = []                                                   # its five lowest pieces: [x, bottom, z], lowest first
        for comp in a.get_components_by_class(unreal.InstancedStaticMeshComponent):
            mesh = comp.static_mesh
            n = comp.get_instance_count()
            if mesh is None or n == 0:
                continue
            ct = _tags(comp, 'component_tags')
            slot = ct.get('slot', '?')
            parts += 1
            total += n
            if slot not in slots:
                slots[slot] = {'material': comp.get_material(0) is not None, 'textured': None, 'shader': None}
            mb = mesh.get_bounding_box()
            for i in range(n):
                b, origin = _instance_box(comp, i, mb.min, mb.max)
                if abs(origin[0]) + abs(origin[1]) + abs(origin[2]) > 1e-6:
                    placed += 1
                bounds = b if bounds is None else [min(bounds[k], b[k]) for k in range(3)] + [max(bounds[k + 3], b[k + 3]) for k in range(3)]
                if len(feet) < 5 or b[1] < feet[-1][1]:
                    feet.append([(b[0] + b[3]) / 2.0, b[1], (b[2] + b[5]) / 2.0])
                    feet.sort(key=lambda f: f[1])
                    del feet[5:]
                reach = min(b[4], band[1]) - max(b[1], band[0])
                key = ct.get('part', '')
                exact = key.startswith('box:') or key.startswith('cyl:')
                if reach >= 0.5 and max(b[3] - b[0], b[5] - b[2]) >= min_size and (exact or max(b[3] - b[0], b[5] - b[2]) <= BIG_SHAPE_M):
                    meet.append(((b[3] - b[0]) * (b[5] - b[2]) * reach, label, ct.get('part', ''), slot, b))
        body = bodies.get(label)
        solids = 0
        if body:
            solids = len(body.get_components_by_class(unreal.BoxComponent))
            solids += sum(comp.get_instance_count() for comp in body.get_components_by_tag(unreal.InstancedStaticMeshComponent, 'clawku_solids'))
        at = None
        assets.append({'id': label, 'plan': tags['plan'], 'at': at, 'yaw': None, 'instances': total, 'parts': parts, 'bounds': _r(bounds) if bounds else [],
                       'slots': slots, 'solids': solids, 'feet': [_r(f) for f in feet]})
        counted += total
    return {'assets': assets, 'extra': extra, 'meet': meet, 'bodies': bodies, 'readable': counted < 8 or placed * 4 > counted}


def _half_sizes(x, y, z, yaw_deg):
    # Overlap queries use world axes. Turn the half sizes, then put height second for the plan.
    yaw = math.radians(yaw_deg)
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    return (c * x + s * y, z, s * x + c * y)


def _solid_box(box):
    e = box.get_scaled_box_extent()
    return _plan(box.get_world_location()), _half_sizes(e.x / 100.0, e.y / 100.0, e.z / 100.0, box.get_world_rotation().yaw)


def _solid_boxes(body):
    for box in body.get_components_by_class(unreal.BoxComponent):
        yield _solid_box(box)
    for comp in body.get_components_by_tag(unreal.InstancedStaticMeshComponent, 'clawku_solids'):
        for i in range(comp.get_instance_count()):
            location, rotation, scale = _instance_transform(comp, i).to_tuple()
            yield _plan(location), _half_sizes(scale.x * 0.5, scale.y * 0.5, scale.z * 0.5, rotation.yaw)


def overlaps(world, bodies, shrink, limit=200):
    out, seen = [], set()
    kinds = [unreal.ObjectTypeQuery.OBJECT_TYPE_QUERY1, unreal.ObjectTypeQuery.OBJECT_TYPE_QUERY2]
    for aid, body in bodies.items():
        for c, h in _solid_boxes(body):
            if min(h) * 2.0 <= shrink * 2.0 + 0.01:
                continue
            half = unreal.Vector((h[0] - shrink) * 100.0, (h[2] - shrink) * 100.0, (h[1] - shrink) * 100.0)
            hit = unreal.SystemLibrary.box_overlap_actors(world, _vec(c), half, kinds, None, [body]) or []
            for other in hit:
                who = other.get_actor_label()
                if not who.endswith('_Collision'):
                    continue                                        # the ground and the terrain: a post may stand in them
                who = who[:-len('_Collision')]
                pair = tuple(sorted((aid, who)))
                if pair in seen or who == aid:
                    continue
                seen.add(pair)
                deep = 0.0
                for oc, oh in _solid_boxes(other):
                    share = [min(c[k] + h[k], oc[k] + oh[k]) - max(c[k] - h[k], oc[k] - oh[k]) for k in range(3)]
                    if min(share) > 0.0:
                        deep = max(deep, min(share))
                out.append({'a': pair[0], 'b': pair[1], 'depth_m': round(deep, 3), 'at': _r(c, 2), 'solid': _r((h[0] * 2, h[1] * 2, h[2] * 2), 2)})
                if len(out) >= limit:
                    return out
    return out


def resting(world, assets, bodies):
    out = []
    for a in assets:
        b = a['bounds']
        if not b:
            continue
        own = [bodies[a['id']]] if a['id'] in bodies else []
        gaps = []
        for fx, fz in ((0.5, 0.5), (0.15, 0.15), (0.85, 0.15), (0.15, 0.85), (0.85, 0.85)):
            x, z = b[0] + (b[3] - b[0]) * fx, b[2] + (b[5] - b[2]) * fz
            h = _hit(unreal.SystemLibrary.line_trace_single(world, _vec((x, b[1] + 2.0, z)), _vec((x, b[1] - 200.0, z)), STATIC, False, own,
                                                             unreal.DrawDebugTrace.NONE, True))
            gaps.append(round(b[1] - h['point'][1], 3) if h and h['blocking'] else None)
        by = 'box'
        if all(g is None for g in gaps) and a.get('feet'):
            # Spread over ground that rises (trees up a valley side), the box's lowest corner is under the ground almost
            # everywhere. Its own lowest pieces are measured instead, each over what is under it.
            gaps, by = [], 'pieces'
            for fx, fy, fz in a['feet']:
                h = _hit(unreal.SystemLibrary.line_trace_single(world, _vec((fx, fy + 2.0, fz)), _vec((fx, fy - 200.0, fz)), STATIC, False, own,
                                                                 unreal.DrawDebugTrace.NONE, True))
                gaps.append(round(fy - h['point'][1], 3) if h and h['blocking'] else None)
        out.append({'id': a['id'], 'lowest_y': b[1], 'gaps_m': gaps, 'by': by})
    return out


def surface(world, meet, walker, band, most):
    meet.sort(key=lambda m: -m[0])
    step = max(1.0, len(meet) / max(1.0, float(most)))
    radius = float(walker.get('radius', 0.3))
    height = min(float(walker.get('height', 1.75)), band[1] - band[0])
    run, rows, tried, k = 1.0, [], 0, 0.0
    while int(k) < len(meet) and len(rows) < most:
        _, asset, part, slot, b = meet[int(k)]
        k += step
        mid = ((b[0] + b[3]) / 2.0, band[0] + height / 2.0 + 0.02, (b[2] + b[5]) / 2.0)
        worst, sides = -1.0, 0
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            half = abs(dx) * (b[3] - b[0]) / 2.0 + abs(dz) * (b[5] - b[2]) / 2.0
            reach = run + radius + half
            start = (mid[0] + dx * (half + radius + run), mid[1], mid[2] + dz * (half + radius + run))
            end = (start[0] - dx * reach, mid[1], start[2] - dz * reach)
            h = _hit(unreal.SystemLibrary.capsule_trace_single(world, _vec(start), _vec(end), radius * 100.0, height * 50.0, STATIC, False, [],
                                                                unreal.DrawDebugTrace.NONE, True))
            if h and h['inside']:
                continue                                            # no room to stand on this side
            under = _hit(unreal.SystemLibrary.line_trace_single(world, _vec(start), _vec((start[0], start[1] - height / 2.0 - 3.0, start[2])), STATIC, False, [],
                                                                 unreal.DrawDebugTrace.NONE, True))
            if not (under and under['blocking']):
                continue                                            # nothing to stand on there: nobody comes from this side
            sides += 1
            worst = max(worst, (h['distance_m'] if h and h['blocking'] else reach) - run)
        if not sides:
            continue
        tried += 1
        rows.append({'asset': asset, 'part': part, 'slot': slot, 'box': _r(b), 'sides': sides, 'exact': part.startswith('box:') or part.startswith('cyl:'),
                     'went_in_m': round(worst, 3),
                     'depth_m': round(min(b[3] - b[0], b[5] - b[2]), 3)})
    return {'candidates': len(meet), 'pushed': tried, 'rows': rows}


def floor_at(world, points):
    out = []
    for p in points:
        h = _hit(unreal.SystemLibrary.line_trace_single(world, _vec((p[0], 60.0, p[1])), _vec((p[0], -60.0, p[1])), STATIC, False, [],
                                                         unreal.DrawDebugTrace.NONE, True))
        found = bool(h and h['blocking'])
        out.append({'at': [p[0], p[1]], 'found': found, 'y': round(h['point'][1], 3) if found else None})
    return out


def run(req, world, actors):
    band = [float(x) for x in req.get('band', [0.2, 1.7])]
    walker = req.get('walker') or {}
    c = census(actors, band, float(req.get('min_size_m', 0.4)))
    return {'schema': 'clawku-gate-report/1', 'engine': 'unreal', 'readable': c['readable'], 'assets': c['assets'], 'extra': c['extra'],
            'overlaps': overlaps(world, c['bodies'], float(req.get('shrink_m', 0.05))),
            'resting': resting(world, c['assets'], c['bodies']),
            'surface': surface(world, c['meet'], walker, band, int(req.get('surface_probes', 400))),
            'floor': floor_at(world, req.get('floor_points') or []),
            'physics': {'walker': {'radius': float(walker.get('radius', 0.3)), 'height': float(walker.get('height', 1.75))}, 'band': band}}

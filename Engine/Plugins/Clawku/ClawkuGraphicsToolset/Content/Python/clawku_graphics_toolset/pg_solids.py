# Clawku fork (UE 5.9): a closed shape cut and joined from simple solids, worked out by the engine's own geometry
# (Geometry Script booleans and extrusion), not by the caller. The same tree the Godot fork takes
# (modules/clawku_graphics/clawku_solid.cpp), written in plan space (metres, +Y up):
#
#   {"box": [x, y, z], "at": [x, y, z], "yaw": degrees}                         centred on `at`
#   {"cyl": [diameter, length], "sides": n, "axis": "x"|"y"|"z", "at": [...]}   centred on `at`
#   {"prism": [[x, y], ...], "depth": d, "at": [...], "yaw": degrees}           an outline in the XY plane (x across,
#                                                                               y up), pushed `depth` along Z, centred
#   {"op": "union"|"difference"|"intersection", "of": [node, node, ...]}        difference: the first minus the rest
#
# A plan point (x, y, z) is Unreal's (x, z, y) * 100; the shapes are made directly in Unreal space.

import unreal

CM = 100.0
PRIM = unreal.GeometryScript_Primitives
BOOL = unreal.GeometryScript_MeshBooleans
MOVE = unreal.GeometryScript_MeshTransforms
OPS = {'union': unreal.GeometryScriptBooleanOperation.UNION, 'difference': unreal.GeometryScriptBooleanOperation.SUBTRACT,
       'intersection': unreal.GeometryScriptBooleanOperation.INTERSECTION}
CENTER = unreal.GeometryScriptPrimitiveOriginMode.CENTER
BASE = unreal.GeometryScriptPrimitiveOriginMode.BASE


class SolidError(ValueError):
    pass


def _stand_up():
    """The rotation that sends a shape's own +Y to Unreal's +Z (up), found by asking the engine, not assumed."""
    for roll in (90.0, -90.0):
        r = unreal.Rotator(roll=roll, pitch=0.0, yaw=0.0)
        t = unreal.Transform(unreal.Vector(0, 0, 0), r, unreal.Vector(1, 1, 1))
        if unreal.MathLibrary.transform_direction(t, unreal.Vector(0, 1, 0)).z > 0.9:
            return r
    raise RuntimeError('no roll sends +Y to +Z')


def _place(mesh, node):
    """Turn the shape about the plan's +Y by `yaw` and move it to `at`."""
    yaw = float(node.get('yaw', 0.0))
    if yaw:
        # The plan's right-handed turn about +Y is Unreal's yaw the other way (the two spaces mirror each other).
        MOVE.transform_mesh(mesh, unreal.Transform(unreal.Vector(0, 0, 0), unreal.Rotator(roll=0.0, pitch=0.0, yaw=-yaw), unreal.Vector(1, 1, 1)))
    at = [float(v) for v in (node.get('at') or [0, 0, 0])]
    if len(at) != 3:
        raise SolidError('at is [x, y, z].')
    MOVE.translate_mesh(mesh, unreal.Vector(at[0] * CM, at[2] * CM, at[1] * CM))
    return mesh


def _node(node, depth=0):
    if not isinstance(node, dict) or depth > 32:
        raise SolidError('A solid node must be an object (and trees at most 32 deep).')
    options = unreal.GeometryScriptPrimitiveOptions()
    here = unreal.Transform()
    if 'box' in node:
        s = [float(v) for v in node['box']]
        if len(s) != 3 or min(s) <= 0.0:
            raise SolidError('box needs three sizes above zero.')
        m = unreal.DynamicMesh()
        PRIM.append_box(m, options, here, s[0] * CM, s[2] * CM, s[1] * CM, 0, 0, 0, CENTER)
        return _place(m, node)
    if 'cyl' in node:
        s = [float(v) for v in node['cyl']]
        if len(s) != 2 or min(s) <= 0.0:
            raise SolidError('cyl needs a diameter and a length above zero.')
        sides = max(3, min(256, int(node.get('sides', 24))))
        m = unreal.DynamicMesh()
        PRIM.append_cylinder(m, options, here, s[0] * 0.5 * CM, s[1] * CM, sides, 0, True, CENTER)      # along Unreal's Z = the plan's Y
        axis = str(node.get('axis', 'y'))
        if axis == 'x':
            MOVE.transform_mesh(m, unreal.Transform(unreal.Vector(0, 0, 0), unreal.Rotator(roll=0.0, pitch=90.0, yaw=0.0), unreal.Vector(1, 1, 1)))
        elif axis == 'z':
            MOVE.transform_mesh(m, unreal.Transform(unreal.Vector(0, 0, 0), unreal.Rotator(roll=90.0, pitch=0.0, yaw=0.0), unreal.Vector(1, 1, 1)))
        elif axis != 'y':
            raise SolidError('cyl axis is x, y or z.')
        return _place(m, node)
    if 'prism' in node:
        pts = [[float(p[0]), float(p[1])] for p in node['prism']]
        deep = float(node.get('depth', 0.0))
        if len(pts) < 3 or deep <= 0.0:
            raise SolidError('prism needs at least three outline points and a depth above zero.')
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))
        if area < 0.0:
            pts.reverse()
        m = unreal.DynamicMesh()
        PRIM.append_simple_extrude_polygon(m, options, here, [unreal.Vector2D(p[0] * CM, p[1] * CM) for p in pts], deep * CM, 0, True, BASE)
        if m.get_triangle_count() == 0:
            raise SolidError('prism outline makes no solid (does it cross itself?).')
        MOVE.translate_mesh(m, unreal.Vector(0, 0, -deep * CM * 0.5))
        MOVE.transform_mesh(m, unreal.Transform(unreal.Vector(0, 0, 0), _stand_up(), unreal.Vector(1, 1, 1)))
        return _place(m, node)
    if 'op' in node:
        op = str(node['op'])
        if op not in OPS:
            raise SolidError('op is union, difference or intersection.')
        of = node.get('of') or []
        if not of:
            raise SolidError("op needs a list 'of' nodes.")
        acc = _node(of[0], depth + 1)
        for other in of[1:]:
            BOOL.apply_mesh_boolean(acc, unreal.Transform(), _node(other, depth + 1), unreal.Transform(), OPS[op], unreal.GeometryScriptMeshBooleanOptions())
        return acc
    raise SolidError('A solid node has box, cyl, prism or op.')


def build(tree):
    """(DynamicMesh in Unreal space, {triangles, volume_m3, area_m2, bounds_min, bounds_max}). Hard edges where faces
    meet at more than 40 degrees, UVs laid flat along each face's main axis in metres, a second (empty) UV set."""
    mesh = _node(tree)
    if mesh.get_triangle_count() == 0:
        raise SolidError('Nothing is left of the shape.')
    split = unreal.GeometryScriptSplitNormalsOptions()
    split.split_by_opening_angle = True
    split.opening_angle_deg = 40.0
    unreal.GeometryScript_Normals.compute_split_normals(mesh, split, unreal.GeometryScriptCalculateNormalsOptions())
    uv = unreal.GeometryScript_UVs
    uv.set_num_uv_sets(mesh, 2)
    uv.set_mesh_u_vs_from_box_projection(mesh, 0, unreal.Transform(unreal.Vector(0, 0, 0), unreal.Rotator(), unreal.Vector(CM, CM, CM)),
                                         unreal.GeometryScriptMeshSelection(), 2)
    query = unreal.GeometryScript_MeshQueries
    area, volume = query.get_mesh_volume_area(mesh)
    box = query.get_mesh_bounding_box(mesh)
    lo, hi = box.min, box.max
    return mesh, {'triangles': mesh.get_triangle_count(), 'volume_m3': volume / CM ** 3, 'area_m2': area / CM ** 2,
                  'bounds_min': [lo.x / CM, lo.z / CM, lo.y / CM], 'bounds_max': [hi.x / CM, hi.z / CM, hi.y / CM]}

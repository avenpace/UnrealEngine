# Clawku fork (UE 5.9): direct mesh construction for agents. Not part of Epic's pinned toolset copy.

import json

import unreal

import toolset_registry

# Unreal units are centimetres; UVs made here are in metres, so one unit of UV is one metre on every part.
_CM_PER_UV = 100.0


@unreal.uclass()
class MeshBuildTools(unreal.ToolsetDefinition):
    """Direct mesh construction for DynamicMesh components: raw vertex, normal, UV and triangle
    buffers, measured boxes with chamfered edges and UVs in real metres, what a mesh measures,
    saving it as a StaticMesh asset, and drawing that asset many times with per-instance numbers
    for its material. Use when an agent needs exact control of topology, normals and UVs
    instead of stock primitives."""

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def append_buffers(
        component: unreal.DynamicMeshComponent,
        vertices: list[unreal.Vector],
        triangles: list[int],
        normals: list[unreal.Vector],
        uv0: list[unreal.Vector2D],
        uv1: list[unreal.Vector2D],
        colors: list[unreal.LinearColor],
    ) -> int:
        """Appends triangles given as raw buffers to the component's mesh. Returns the number of triangles added.

        Args:
            component: Target DynamicMeshComponent.
            vertices: Vertex positions in the mesh's local space, in Unreal units.
            triangles: Three vertex numbers per triangle, as one flat list. A triangle's front is the side
                from which its vertices run clockwise (seen in Unreal's left-handed space).
            normals: One normal per vertex, or an empty list to leave normals to be recomputed.
            uv0: One UV per vertex for channel 0, or an empty list.
            uv1: One UV per vertex for channel 1, or an empty list.
            colors: One colour per vertex, or an empty list.
        """
        count = len(vertices)
        if count < 3:
            raise ValueError('vertices needs at least three positions')
        if len(triangles) == 0 or len(triangles) % 3 != 0:
            raise ValueError('triangles needs three vertex numbers per triangle')
        for name, values in (('normals', normals), ('uv0', uv0), ('uv1', uv1), ('colors', colors)):
            if len(values) not in (0, count):
                raise ValueError(f'{name} needs one value per vertex ({count}) or none, got {len(values)}')
        for index in triangles:
            if index < 0 or index >= count:
                raise ValueError(f'triangle index {index} is outside the {count} vertices')
        buffers = unreal.GeometryScriptSimpleMeshBuffers()
        buffers.vertices = list(vertices)
        buffers.triangles = [unreal.IntVector(triangles[i], triangles[i + 1], triangles[i + 2]) for i in range(0, len(triangles), 3)]
        if normals:
            buffers.normals = list(normals)
        if uv0:
            buffers.uv0 = list(uv0)
        if uv1:
            buffers.uv1 = list(uv1)
        if colors:
            buffers.vertex_colors = list(colors)
        mesh = component.get_dynamic_mesh()
        unreal.GeometryScript_MeshEdits.append_buffers_to_mesh(mesh, buffers)
        if not normals:
            unreal.GeometryScript_Normals.recompute_normals(mesh, unreal.GeometryScriptCalculateNormalsOptions())
        return len(triangles) // 3

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def append_beveled_box(
        component: unreal.DynamicMeshComponent,
        transform: unreal.Transform,
        dimensions: unreal.Vector,
        bevel: float,
    ) -> int:
        """Appends a box centred on the transform, with every edge and corner chamfered by `bevel`, hard face normals,
        and UVs in real metres laid flat on each face. Returns the number of triangles added (12 plain, 44 chamfered).

        Args:
            component: Target DynamicMeshComponent.
            transform: The box's transform in the mesh's local space (the box is centred on it).
            dimensions: Box size along x, y, z in Unreal units.
            bevel: Width of the chamfer in Unreal units; 0 for plain edges. At most 0.3 of the smallest side.
        """
        size = (float(dimensions.x), float(dimensions.y), float(dimensions.z))
        if min(size) <= 0.0:
            raise ValueError('dimensions must be positive')
        if bevel < 0.0 or bevel > 0.3 * min(size):
            raise ValueError('bevel must be between 0 and 0.3 of the smallest side')
        positions, normals, uvs, indices = MeshBuildTools._box_buffers(size, float(bevel))
        math = unreal.MathLibrary
        return MeshBuildTools.append_buffers(
            component,
            [math.transform_location(transform, unreal.Vector(*p)) for p in positions],
            indices,
            [math.transform_direction(transform, unreal.Vector(*n)) for n in normals],
            [unreal.Vector2D(u, v) for u, v in uvs], [], [])

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.READ)
    @staticmethod
    def measure_mesh(component: unreal.DynamicMeshComponent) -> str:
        """Reports what the component's mesh measures, as JSON: vertices, triangles, bounds in Unreal units,
        whether it has normals, and the extent of UV channel 0.

        Args:
            component: The DynamicMeshComponent to measure.
        """
        mesh = component.get_dynamic_mesh()
        queries = unreal.GeometryScript_MeshQueries
        box = queries.get_mesh_bounding_box(mesh)
        out = {
            'vertices': queries.get_vertex_count(mesh),
            'triangles': queries.get_num_triangle_i_ds(mesh),
            'bounds_min': [box.min.x, box.min.y, box.min.z],
            'bounds_max': [box.max.x, box.max.y, box.max.z],
            'has_normals': bool(queries.get_has_triangle_normals(mesh)),
        }
        uv_box, valid, _empty = queries.get_uv_set_bounding_box(mesh, 0)
        if valid:
            out['uv0_min'] = [uv_box.min.x, uv_box.min.y]
            out['uv0_max'] = [uv_box.max.x, uv_box.max.y]
        return json.dumps(out)

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def save_as_static_mesh(
        component: unreal.DynamicMeshComponent,
        asset_path: str,
        enable_collision: bool,
        enable_nanite: bool,
    ) -> unreal.StaticMesh:
        """Saves the component's mesh as a new StaticMesh asset, keeping its normals and computing tangents from its UVs.

        Args:
            component: The DynamicMeshComponent whose mesh is saved.
            asset_path: Content path and name of the new asset, for example /Game/Clawku/Procgen/SM_Part.
            enable_collision: Give the asset simple collision.
            enable_nanite: Build the asset for Nanite.
        """
        if not asset_path.startswith('/Game/'):
            raise ValueError('asset_path must start with /Game/')
        if unreal.EditorAssetLibrary.does_asset_exist(asset_path):
            raise ValueError(f'{asset_path} already exists')
        options = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
        options.enable_recompute_normals = False
        options.enable_recompute_tangents = True
        options.enable_collision = enable_collision
        options.enable_nanite = enable_nanite
        asset, outcome = unreal.GeometryScript_NewAssetUtils.create_new_static_mesh_asset_from_mesh(
            component.get_dynamic_mesh(), asset_path, options)
        if outcome != unreal.GeometryScriptOutcomePins.SUCCESS or asset is None:
            raise RuntimeError(f'could not create {asset_path}')
        unreal.EditorAssetLibrary.save_asset(asset_path)
        return asset

    @toolset_registry.tool_call(mode=unreal.ToolAccessMode.WRITE)
    @staticmethod
    def spawn_instances(
        mesh: unreal.StaticMesh,
        transforms: list[unreal.Transform],
        custom_data: list[float],
        floats_per_instance: int,
        material: unreal.MaterialInterface,
        label: str,
    ) -> unreal.Actor:
        """Spawns one actor that draws the mesh once per transform in a single instanced component, with a row of
        numbers per instance that its material reads through PerInstanceCustomData.

        Args:
            mesh: The StaticMesh to draw.
            transforms: One world transform per instance.
            custom_data: floats_per_instance numbers per instance, as one flat list (empty for none).
            floats_per_instance: How many numbers each instance carries (0 for none).
            material: Material for every instance, or None to keep the mesh's own.
            label: The actor's label in the level.
        """
        if not transforms:
            raise ValueError('transforms needs at least one instance')
        if floats_per_instance < 0 or len(custom_data) != floats_per_instance * len(transforms):
            raise ValueError('custom_data needs floats_per_instance numbers for every instance')
        actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        actor = actors.spawn_actor_from_class(unreal.Actor.static_class(), unreal.Vector())
        subobjects = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
        root = subobjects.k2_gather_subobject_data_for_instance(actor)[0]
        params = unreal.AddNewSubobjectParams(parent_handle=root, new_class=unreal.InstancedStaticMeshComponent.static_class())
        handle, reason = subobjects.add_new_subobject(params)
        library = unreal.SubobjectDataBlueprintFunctionLibrary
        component = library.get_object(library.get_data(handle))
        if component is None:
            actors.destroy_actor(actor)
            raise RuntimeError(f'could not add the instanced component: {reason}')
        component.set_static_mesh(mesh)
        if material is not None:
            component.set_material(0, material)
        component.set_num_custom_data_floats(floats_per_instance)
        component.add_instances(list(transforms), False, True)
        for i in range(len(transforms)):
            for k in range(floats_per_instance):
                component.set_custom_data_value(i, k, float(custom_data[i * floats_per_instance + k]), False)
        if label:
            actor.set_actor_label(label)
        return actor

    @staticmethod
    def _box_buffers(size: tuple, bevel: float) -> tuple:
        """Positions, normals, UVs (metres) and flat triangle indices of a plain or chamfered box centred on the origin."""
        half = [s * 0.5 for s in size]
        positions, normals, uvs, indices = [], [], [], []

        def tri(points, face_normals):
            out = [sum(n[i] for n in face_normals) for i in range(3)]
            axis = max(range(3), key=lambda i: abs(out[i]))
            ua, wa = (axis + 1) % 3, (axis + 2) % 3
            a, b, c = points
            cross = [(b[(i + 1) % 3] - a[(i + 1) % 3]) * (c[(i + 2) % 3] - a[(i + 2) % 3])
                     - (b[(i + 2) % 3] - a[(i + 2) % 3]) * (c[(i + 1) % 3] - a[(i + 1) % 3]) for i in range(3)]
            facing = sum(cross[i] * out[i] for i in range(3))
            # DynamicMesh takes a triangle's geometric normal against (b - a) x (c - a): keep that side facing in.
            order = (0, 1, 2) if facing < 0.0 else (0, 2, 1)
            base = len(positions)
            for k in order:
                positions.append(tuple(points[k]))
                normals.append(tuple(face_normals[k]))
                uvs.append(((points[k][ua] + half[ua]) / _CM_PER_UV, (points[k][wa] + half[wa]) / _CM_PER_UV))
            indices.extend((base, base + 1, base + 2))

        def quad(points, face_normals):
            tri([points[0], points[1], points[2]], [face_normals[0], face_normals[1], face_normals[2]])
            tri([points[0], points[2], points[3]], [face_normals[0], face_normals[2], face_normals[3]])

        def unit(axis, sign):
            v = [0.0, 0.0, 0.0]
            v[axis] = float(sign)
            return v

        def corner(signs, face):
            p = [signs[i] * (half[i] - bevel) for i in range(3)]
            p[face] = signs[face] * half[face]
            return p

        ring = ((-1, -1), (1, -1), (1, 1), (-1, 1))
        if bevel > 0.0:
            for sx in (-1, 1):
                for sy in (-1, 1):
                    for sz in (-1, 1):
                        s = (sx, sy, sz)
                        tri([corner(s, 0), corner(s, 1), corner(s, 2)], [unit(0, sx), unit(1, sy), unit(2, sz)])
        for axis in range(3):
            u, w = (axis + 1) % 3, (axis + 2) % 3
            for sign in (-1, 1):
                points = []
                for ku, kw in ring:
                    s = [0, 0, 0]
                    s[axis], s[u], s[w] = sign, ku, kw
                    points.append(corner(s, axis))
                quad(points, [unit(axis, sign)] * 4)
            if bevel > 0.0:
                for su in (-1, 1):
                    for sw in (-1, 1):
                        s0, s1 = [0, 0, 0], [0, 0, 0]
                        s0[axis], s0[u], s0[w] = -1, su, sw
                        s1[axis], s1[u], s1[w] = 1, su, sw
                        quad([corner(s0, u), corner(s1, u), corner(s1, w), corner(s0, w)],
                             [unit(u, su), unit(u, su), unit(w, sw), unit(w, sw)])
        return positions, normals, uvs, indices

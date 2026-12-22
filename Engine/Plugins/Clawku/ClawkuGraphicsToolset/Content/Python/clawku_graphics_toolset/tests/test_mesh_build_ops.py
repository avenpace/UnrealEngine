# Clawku fork (UE 5.9): tests for the direct mesh construction tools.

import json

import unreal

from toolset_registry.tests.toolset_testcase import ToolCallTestCase
from contextlib import contextmanager

from clawku_graphics_toolset.mesh_build_ops import MeshBuildTools


@contextmanager
def create_dynamic_mesh_actor():
    """An empty DynamicMeshActor at the origin, destroyed on exit."""
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actor = actors.spawn_actor_from_class(unreal.DynamicMeshActor.static_class(), unreal.Vector())
    try:
        yield actor
    finally:
        actors.destroy_actor(actor)


class MeshBuildToolsTestCase(ToolCallTestCase):
    """The tools build exactly what they are given: counts, bounds, outward faces, metre UVs, instances."""

    def _component(self, actor: unreal.DynamicMeshActor) -> unreal.DynamicMeshComponent:
        return actor.get_component_by_class(unreal.DynamicMeshComponent)

    def test_append_buffers_adds_the_given_triangles(self) -> None:
        with create_dynamic_mesh_actor() as actor:
            component = self._component(actor)
            added = MeshBuildTools.append_buffers(
                component,
                [unreal.Vector(0, 0, 0), unreal.Vector(100, 0, 0), unreal.Vector(100, 100, 0), unreal.Vector(0, 100, 0)],
                [0, 2, 1, 0, 3, 2], [unreal.Vector(0, 0, 1)] * 4,
                [unreal.Vector2D(0, 0), unreal.Vector2D(1, 0), unreal.Vector2D(1, 1), unreal.Vector2D(0, 1)], [], [])
            measured = json.loads(MeshBuildTools.measure_mesh(component))
            self.assertEqual(added, 2)
            self.assertEqual(measured['triangles'], 2)
            self.assertEqual(measured['uv0_max'], [1.0, 1.0])

    def test_append_buffers_refuses_bad_input(self) -> None:
        with create_dynamic_mesh_actor() as actor:
            component = self._component(actor)
            triangle = [unreal.Vector(0, 0, 0), unreal.Vector(100, 0, 0), unreal.Vector(0, 100, 0)]
            with self.assertRaises((ValueError, RuntimeError)):    # the registry reports a refused call as RuntimeError
                MeshBuildTools.append_buffers(component, triangle, [0, 1, 5], [], [], [], [])
            with self.assertRaises((ValueError, RuntimeError)):    # the registry reports a refused call as RuntimeError
                MeshBuildTools.append_buffers(component, triangle, [0, 1, 2], [unreal.Vector(0, 0, 1)], [], [], [])

    def test_beveled_box_faces_outward_with_metre_uvs(self) -> None:
        with create_dynamic_mesh_actor() as actor:
            component = self._component(actor)
            self.assertEqual(MeshBuildTools.append_beveled_box(component, unreal.Transform(), unreal.Vector(200, 100, 50), 5.0), 44)
            mesh = component.get_dynamic_mesh()
            queries = unreal.GeometryScript_MeshQueries
            for triangle in range(queries.get_num_triangle_i_ds(mesh)):
                normal = [v for v in queries.get_triangle_face_normal(mesh, triangle) if isinstance(v, unreal.Vector)][0]
                a, b, c = [v for v in queries.get_triangle_positions(mesh, triangle) if isinstance(v, unreal.Vector)][-3:]
                centre = unreal.Vector((a.x + b.x + c.x) / 3, (a.y + b.y + c.y) / 3, (a.z + b.z + c.z) / 3)
                self.assertGreater(normal.x * centre.x + normal.y * centre.y + normal.z * centre.z, 0.0)
            measured = json.loads(MeshBuildTools.measure_mesh(component))
            self.assertEqual(measured['bounds_max'], [100.0, 50.0, 25.0])
            self.assertEqual(measured['uv0_max'], [2.0, 2.0])

    def test_plain_box_has_twelve_triangles(self) -> None:
        with create_dynamic_mesh_actor() as actor:
            self.assertEqual(MeshBuildTools.append_beveled_box(self._component(actor), unreal.Transform(), unreal.Vector(100, 100, 100), 0.0), 12)

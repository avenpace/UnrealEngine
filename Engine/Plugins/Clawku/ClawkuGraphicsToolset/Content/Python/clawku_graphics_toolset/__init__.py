# Clawku fork (UE 5.9): graphics construction tools for agents.

from toolset_registry.registration import Registration
from clawku_graphics_toolset import mesh_build_ops, scene_build_ops

_registration = Registration([
    mesh_build_ops.MeshBuildTools,
    scene_build_ops.SceneBuildTools,
])

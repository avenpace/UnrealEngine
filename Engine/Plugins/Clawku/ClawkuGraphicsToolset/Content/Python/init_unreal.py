"""Editor-startup script: registers the Clawku graphics toolset classes and their tests."""

from clawku_graphics_toolset import _registration

_registration.register()

# Imported here, not at the top, so an ImportError cannot undo the registrations above.
from _unittest_runner.unittest_runner_bridge import register_test_runner  # noqa: E402
register_test_runner('clawku_graphics_toolset.tests', 'AIAssistant.Toolsets.ClawkuGraphicsToolset')

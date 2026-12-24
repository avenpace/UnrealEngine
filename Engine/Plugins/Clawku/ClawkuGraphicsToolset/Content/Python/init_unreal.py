"""Editor-startup script: registers the Clawku graphics toolset classes and their tests."""

from clawku_graphics_toolset import _registration

_registration.register()

# Imported here, not at the top, so an ImportError cannot undo the registrations above.
from _unittest_runner.unittest_runner_bridge import register_test_runner  # noqa: E402
register_test_runner('clawku_graphics_toolset.tests', 'AIAssistant.Toolsets.ClawkuGraphicsToolset')


# A Clawku live session in a full (ticking) editor: started by Studio's bridge with these three variables, it serves
# Studio's commands while the engine keeps running, which is what playing a level to measure it needs. Without the
# variables (every other editor, every commandlet) nothing happens here.
def _clawku_live_boot():
    import os

    port, server = os.environ.get('CLAWKU_LIVE_PORT'), os.environ.get('CLAWKU_LIVE_SERVER')
    if not (port and server and os.path.isfile(server) and os.environ.get('CLAWKU_LIVE_TICKING') == '1'):
        return
    import sys
    if getattr(sys, '_clawku_live_started', False):      # a project plugin's own hook already started it
        return
    sys._clawku_live_started = True
    try:
        with open(server, 'r') as fh:                    # a fixed file of Studio's bridge, never generated
            exec(compile(fh.read(), server, 'exec'), {'__name__': 'clawku_live_server', '__file__': server})
    except Exception as e:  # noqa: BLE001 - the editor must still come up
        import unreal
        unreal.log_warning(f'Clawku live session did not start: {e}')


_clawku_live_boot()

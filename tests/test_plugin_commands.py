"""Plugin commands are explicit, optional and share the application's operation slot."""

import threading
import pytest

from test_runtime_host import make_host
from ucagent.runtime.control.commands import Argument, CommandSpec, register_plugin_commands
from ucagent.runtime.control.controller import ControlError
from ucagent.runtime.operations import OperationFailure
from ucagent.core.plugins import Plugin, LoadedPlugin, PluginError, validate_plugin, plugin_summary


def example_commands(controller, callback=lambda context: None):
    """Contribute a test command using the same operation slot as model work."""
    def submit(argv):
        """Start a plugin operation through the bound controller."""
        return controller._operation_owner().submit("example_check", callback, model=True)

    return (CommandSpec("example_check", "Run an example checker.", owner="example",
                        arguments=(Argument("argv", "words", (), rest=True),), handler=submit, model=True),)


def test_plugin_absence_registration_and_collision(tmp_path):
    """An unloaded workflow exposes no domain command; aliases cannot overwrite core names."""
    host, runtime = make_host(tmp_path)
    assert "example_check" not in host.registry.complete("")
    plugin = validate_plugin(Plugin("wave", "1.0.0", "Test commands", tmp_path,
                                    command_factories=(example_commands,)), check_dependencies=False)
    loaded = LoadedPlugin(plugin, "test", "test")
    register_plugin_commands(host.registry, [loaded])
    assert host.registry.resolve("example_check").handler is not None
    assert plugin_summary(loaded)["command_factories"] == ["example_commands"]
    with pytest.raises(PluginError, match="conflict"):
        register_plugin_commands(host.registry, [loaded])


def test_plugin_uses_shared_slot_and_records_validation_failure(tmp_path):
    """Domain failures remain failed operations and block competing model actions."""
    host, runtime = make_host(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def check(context):
        """Hold validation until a competing request has observed its model reservation."""
        entered.set()
        assert release.wait(3)
        raise OperationFailure("validation_failed", "Evidence stale", {"result": {"error": "Evidence stale"}})

    host.registry.register(example_commands(host.controller, check)[0])
    operation = host.registry.execute("example_check", runtime.session).data
    try:
        assert entered.wait(2)
        with pytest.raises(ControlError, match="still active"):
            host.registry.execute("nr", runtime.session)
    finally:
        release.set()
    result = host.operations.wait(operation["id"], 2)
    assert result["state"] == "failed"
    assert result["result"]["result"]["error"] == "Evidence stale"
    assert host.operations.close(2)["closed"]

"""Read a packaged workflow layer in isolation for contract assertions."""

from ucagent.util.config_references import ConfigFileRender


def read_workflow(path):
    """Expand references with the framework renderer, without local task overrides."""
    renderer = ConfigFileRender()
    return renderer.resolve(renderer.prepare(path, renderer.read(path)))

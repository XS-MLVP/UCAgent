"""RCA v1 — native investigation and counterfactual RTL verification."""
from importlib.util import find_spec

__version__ = "1.0.0"

# Entry points and python -m use the bundled application's own declared root.
if find_spec("toffee_ut") is None:
    from ucagent.core.plugins import load_plugin

    load_plugin("toffee-ut")

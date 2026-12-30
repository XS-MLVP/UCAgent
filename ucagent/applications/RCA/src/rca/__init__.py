"""RCA v1 — native investigation and counterfactual RTL verification."""
from importlib.util import find_spec

from ._distribution import __version__ as __version__

# Entry points and python -m use the bundled application's own declared root.
if find_spec("toffee_ut") is None:
    from ucagent.core.plugins import load_plugin

    load_plugin("toffee-ut")

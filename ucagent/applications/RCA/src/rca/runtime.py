"""Read the resolved configuration for this application and metadata from retired workflows."""

import json
from pathlib import Path


def receipt_context(task):
    """A retired plugin archive provides observations only. Never load its historical Python paths."""
    path = Path(task) / ".ucagent/runtime_config.json"
    if path.absolute() != path.resolve(strict=True):
        raise ValueError("Linked runtime snapshot")
    original = json.loads(path.read_bytes())
    owner = original["launch_context"]["workflow_ref"].partition(":")[0]
    if owner in {"rca-inquiry", "rca-native"}:
        return {
            key: original[key]
            for key in ("launch_context", "DUT", "OUT", "runtime_options")
            if key in original
        }
    if owner != "rca":
        raise ValueError("Unexpected workflow owner")
    from ucagent import load_runtime_config

    checked = load_runtime_config(str(task))
    if checked != original:
        raise ValueError("Runtime changed during evidence collection")
    return checked

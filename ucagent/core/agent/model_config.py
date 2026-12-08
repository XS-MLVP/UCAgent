"""Environment isolation for external model clients."""

import os


def model_subprocess_environment():
    """Give external clients resolved connection settings, without scope selectors."""
    env = os.environ.copy()
    for layer in ("SINGLE", "GLOBAL", "SUPER", "SUB"):
        for field in ("MODEL_NAME", "API_BASE", "API_KEY"):
            env.pop(f"{layer}_{field}", None)
    return env

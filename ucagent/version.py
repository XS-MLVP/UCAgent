# -*- coding: utf-8 -*-
"""Version information for UCAgent."""

from pathlib import Path

_project_root = Path(__file__).resolve().parents[1]
# Editable installs and local builds can generate _version.py in the checkout.
SOURCE_TREE_RUNTIME = (
    (_project_root / "ucagent.py").is_file() and (_project_root / "pyproject.toml").is_file()
)

try:
    from ._version import __version__
except ImportError:
    __version__ = "2.0.0+source.code"

__author__ = "XS-MLVP"
__email__ = "unitychip@bosc.ac.cn"
__description__ = "UnityChip Verification Agent - AI-powered hardware verification tool"

banner = f"""
\u001b[34m   __  __   ______    ___                           __ \u001b[0m
\u001b[34m  / / / /  / ____/   /   |   ____ _  ___    ____   / /_\u001b[0m
\u001b[34m / / / /  / /       / /| |  / __ `/ / _ \\  / __ \\ / __/\u001b[0m
\u001b[34m/ /_/ /  / /___    / ___ | / /_/ / /  __/ / / / // /_ \u001b[0m
\u001b[34m\\____/   \\____/   /_/  |_| \\__, /  \\___/ /_/ /_/ \\__/\u001b[0m
\u001b[34m                          /____/                       \u001b[0m \u001b[36mv{__version__}\u001b[0m
"""

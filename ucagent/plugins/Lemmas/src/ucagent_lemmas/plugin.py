"""Register the built-in Lemmas capability plugin (kind='plugin', workflows=()) for UCAgent."""

from pathlib import Path

import ucagent
from ucagent import Plugin

from . import __version__
from .tools import create_tools


def get_plugin() -> Plugin:
    """Build the descriptor shared by manifest discovery and the installed entry point."""
    root = Path(__file__).resolve().parent
    bundled = Path(ucagent.__file__).resolve().parent / "plugins/Lemmas/src/ucagent_lemmas"
    host_requirement = ">=2.8.0,<4.0.0"
    if not ucagent.SOURCE_TREE_RUNTIME and root == bundled:
        host_requirement = f"=={ucagent.__version__}"
    return Plugin(
        name="lemmas",
        version=__version__,
        root=root,
        requires_ucagent=host_requirement,
        python_requirements=("PyYAML>=6,<7", "pydantic>=2.7,<3"),
        description="Built-in Tier 0 universal RTL constraint lemmas and external lemma/spec package bridge",
        workflows=(),
        tool_factories=(create_tools,),
        skill_entry_point_groups=("ucagent.skill_packages",),
        runtime_config_keys=(
            "runtime_options.lemma_packs",
            "runtime_options.lemma_pack_paths",
            "runtime_options.lemma_layers",
            "runtime_options.lemma_auto_hint",
        ),
    )

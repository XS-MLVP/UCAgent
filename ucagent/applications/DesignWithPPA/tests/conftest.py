# -*- coding: utf-8 -*-
"""Load the source application and supply a real batch persistence fixture."""

import sys
from pathlib import Path

import pytest

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = str(_PLUGIN_ROOT.parents[2])
_PLUGIN_SRC = str(_PLUGIN_ROOT / "src")
for _entry in (_REPO_ROOT, _PLUGIN_SRC):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)


@pytest.fixture
def bind_batch_checker():
    """Attach isolated DesignWithPPA checks to the real progress owner."""
    from ucagent import VerifyAgent

    agents = []

    def bind(checker, *, data=None):
        """Restore stage metadata before binding a checker, as production does."""
        workspace = Path(checker.workspace)
        config = workspace / "batch-test-config.yaml"
        config.write_text("applications: []\n")
        stage_name = checker.get_stage().name
        agent = VerifyAgent(str(workspace), "DUT", None, config_file=str(config),
            no_embed_tools=True, no_history=False, cfg_override={
                "applications": [], "common.agent.backend.key_name": "langchain", "common.agent.langfuse.enable": False,
                "skill.use_skill": False, "runtime_options.agent_mode": "single",
                "output": "out", "template": None, "write_dirs": ["out", "tests"], "un_write_dirs": [],
                "stage": [{"name": stage_name, "desc": "Check batch", "task": []}],
                "vmanager.llm_suggestion.check_fail_refinement.enable": False,
                "vmanager.llm_suggestion.check_pass_refinement.enable": False,
            })
        agents.append(agent)
        manager = agent.stage_manager
        stage = manager.get_current_stage()
        stage.checker = [checker]
        stage.check_size = 1
        stage.check_info = [None]
        checker.set_stage(stage)
        if data is not None:
            manager.data.update(data)
        checker.set_stage_manager(manager)
        return manager

    yield bind
    for agent in reversed(agents):
        agent._startup_cleanup.close()

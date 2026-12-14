# -*- coding: utf-8 -*-
"""Make the repository and plugin packages importable under bare pytest runs.

Bare ``pytest`` does not place the repository root or the plugin ``src`` root
on ``sys.path``, while this plugin's test modules import ``ucagent`` and
``unit_test`` directly. Apply the same path setup the self-bootstrapping
test files use so every collected module imports uniformly.
"""

import sys
from pathlib import Path

import pytest

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = str(_PLUGIN_ROOT.parents[2])
_PLUGIN_SRC = str(_PLUGIN_ROOT / "src")

for _entry in (_REPO_ROOT, _PLUGIN_SRC):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from ucagent.util.config import Config, _merge_config_file


@pytest.fixture(autouse=True)
def waveform_signing_keys(tmp_path, monkeypatch):
    """Keep test keys outside the workspace and the developer's profile."""
    directory = tmp_path.parent / (tmp_path.name + "-signing")
    monkeypatch.setattr("unit_test.waveform._RECEIPT_KEY_DIRECTORY", directory / "receipts")
    monkeypatch.setattr("ucagent.util.waveform_viewer._METADATA_KEY_DIRECTORY", directory / "viewer")
    return directory / "receipts"


@pytest.fixture
def load_workflow():
    """Load one UnitTest workflow layer with references resolved."""
    def load(filename="unittest.yaml"):
        config = Config()
        path = _PLUGIN_ROOT / "src" / "unit_test" / "workflows" / filename
        return _merge_config_file(config, path, []).as_dict()

    return load


@pytest.fixture
def bind_batch_checker():
    """Attach isolated Checker tests to the real workflow progress owner."""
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
                "applications": [], "common.agent.backend.key_name": "blank", "common.agent.langfuse.enable": False,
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

"""Verify framework preparation and runtime output use the same selected Formal files."""
from pathlib import Path

import pytest
from ucagent import VerifyAgent
from ucagent.core.plugins import load_plugin
from ucagent.util.config import load_runtime_config
from formal.skills.lib.formal_paths import FormalPaths


@pytest.mark.parametrize("output", [None, "reports/formal"])
@pytest.mark.parametrize("skills", [False, True])
def test_task_template_and_checker_output(tmp_path, monkeypatch, output, skills):
    """Check CLI-equivalent defaults, explicit outputs, optional skills and independent paths."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("OUT", "unrelated")
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "Block"
    source.mkdir()
    (source / "README.md").write_text("Invert the input.")
    (source / "Block.sv").write_text("module Block(input x, output y); assign y=~x; endmodule")
    plugin = load_plugin(str(Path(__file__).resolve().parents[1]))
    agent = VerifyAgent(workspace=str(tmp_path), dut_name="Block", output=output,
        plugins=[plugin], applications=["formal:formal"],
        cfg_override=[{"common.agent.backend.key_name": "langchain"}, {"skill.use_skill": skills},
                      {"common.agent.langfuse.enable": False}],
        no_embed_tools=True, no_history=True)
    try:
        expected = output or "formal_test"
        assert load_runtime_config(str(tmp_path))["OUT"] == expected
        paths = FormalPaths(workspace=str(tmp_path))
        assert Path(paths.records_yaml) == tmp_path / expected / ".formal_records.yaml"
        assert Path(paths.records_yaml).is_file()
        stage = agent.stage_manager.get_current_stage()
        assert set(stage.reference_files) == {"Block/README.md", "Block/Block.sv"}
        assert stage.checker[0].paths.records_yaml == paths.records_yaml
    finally:
        from ucagent.runtime.host import RuntimeHost
        host = RuntimeHost(agent)
        host.start()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"

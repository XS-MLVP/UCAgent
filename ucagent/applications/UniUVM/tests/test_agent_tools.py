"""Check the boundary between reusable Agent definitions and testbench instances."""

from types import SimpleNamespace

import yaml

from uniuvm.plugin import get_plugin


def test_instances_share_agent_and_flat_sequence(tmp_path):
    project = tmp_path / "uvm_project"
    manager = SimpleNamespace(
        workspace=str(tmp_path),
        agent=SimpleNamespace(output_dir=project.name),
        cfg=SimpleNamespace(write_dirs=[project.name], un_write_dirs=[]),
    )
    tools = {tool.__name__: tool for tool in get_plugin().manager_tools}

    def run(name, **kwargs):
        tool = tools[name]().bind(manager)
        assert tool.name == name
        return tool._run(**tool.args_schema.model_validate(kwargs).model_dump())

    assert "testbench.yaml" in run("InitUvmTestbench", project_name="router")
    spec = ".uniuvm/agents/channel_agent/agent.yaml"
    assert spec in run("InitUvmAgent", agent_name="channel")
    for instance in ("ch0_input", "ch1_input"):
        result = run("SetUvmTestbenchAgent", action="add", instance=instance, spec=spec)
        assert result.startswith("Updated:"), result
    instances = yaml.safe_load((project / "testbench.yaml").read_text())["env"]["agents"]
    assert set(instances) == {"ch0_input", "ch1_input"}
    assert {entry["spec"] for entry in instances.values()} == {spec}
    result = run("AddUvmAgentSequence", spec=spec, operation="send_beat")
    assert "Registered sequences.send_beat" in result, result
    definition = project / spec
    sequences = yaml.safe_load(definition.read_text())["sequences"]
    assert (definition.parent / sequences["send_beat"]).is_file()
    assert list(project.glob(".uniuvm/agents/*/agent.yaml")) == [definition]

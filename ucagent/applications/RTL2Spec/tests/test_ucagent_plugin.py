"""Focused tests for the RTL2Spec UCAgent plugin descriptor."""

from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import tomllib
from types import SimpleNamespace

import pytest

from rtl2spec.plugin import get_plugin
from rtl2spec.checkers import RTL2SpecArtifactsChecker
from rtl2spec.tools import RTL2SpecCommand, RTL2SpecCommandArgs, create_tools
from ucagent.core.plugins import (
    LoadedPlugin,
    collect_plugin_resources,
    create_plugin_checker_registry,
    create_plugin_tools,
    resolve_workflow_ref,
    validate_workflow_dependencies,
    validate_plugin,
)
from ucagent import (
    Plugin,
    PluginContext,
    PluginError,
    PluginWorkflow,
)
import ucagent
from ucagent import VerifyAgent, load_runtime_config, to_mcp_tool
from ucagent.util.file_policy import is_file_writeable
from ucagent.util.functions import get_tools_from_cfg


@pytest.fixture
def runtime_snapshot(tmp_path):
    """Give factory calls the same resolved launch identity as real agent startup."""
    path = tmp_path / ".ucagent/runtime_config.json"
    path.parent.mkdir()
    path.write_text(json.dumps({
        "schema_version": 1, "DUT": "Sbuffer", "OUT": "outputs",
        "ucagent_python_path": str(Path(ucagent.__file__).resolve().parents[1]),
        "runtime_options": {},
        "launch_context": {"config_file": None, "plugin_selectors": [],
                           "applications": ["rtl2spec:xiangshan-design-document"],
                           "workflow_ref": "rtl2spec:xiangshan-design-document", "workflow_config_file": None},
    }))
    return path


def test_plugin_descriptor_validates() -> None:
    """The plugin exposes an in-repository workflow and all declared resources."""
    plugin = validate_plugin(get_plugin(), check_dependencies=False)
    assert plugin.name == "rtl2spec"
    assert plugin.workflows[0].name == "xiangshan-design-document"
    assert plugin.workflows[0].config_file.is_file()
    assert all(path.exists() for path in plugin.workflows[0].guide_doc_paths)
    assert plugin.workflows[0].template_dir is None
    assert plugin.workflows[1].name == "generic-design-document"
    assert plugin.workflows[1].config_file.is_file()
    assert all(path.exists() for path in plugin.workflows[1].guide_doc_paths)
    assert len(plugin.workflows) == 5
    analysis = resolve_workflow_ref([LoadedPlugin(plugin, plugin.name, "test")],
                                       "rtl2spec:xiangshan-fmagent-analysis")[1]
    assert analysis.config_file.name == "xiangshan_fmagent_analysis.yaml"
    assert analysis.guide_doc_paths == plugin.workflows[0].guide_doc_paths
    assert analysis.skill_paths == plugin.workflows[0].skill_paths
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    manifest = tomllib.loads((root / "ucagent-plugin.toml").read_text())
    assert (root / manifest["python_path"] / "rtl2spec/plugin.py").is_file()
    assert plugin.version == project["version"]
    assert plugin.name == manifest["name"]
    assert project["entry-points"]["ucagent.plugins"][plugin.name] == manifest["entry"]
    assert f"UCAgent{plugin.requires_ucagent}" in project["dependencies"]
    assert set(plugin.python_requirements) <= set(project["dependencies"])
    assert set((root / "requirements.txt").read_text().splitlines()) == set(project["dependencies"])


def test_command_rejects_shell_like_arguments(tmp_path: Path) -> None:
    """The command tool rejects invalid identifiers before starting any command."""
    tool = RTL2SpecCommand(workspace=str(tmp_path))
    result = tool._run("preflight", "Sbuffer;touch-pwned")
    assert result["ok"] is False
    assert result["error_code"] == "INVALID_ARGUMENTS"
    assert not (tmp_path / "pwned").exists()


@pytest.mark.parametrize(
    "version,compatible",
    [("1.9.9", False), ("2.0.0.dev14", False), ("2.0.0", True), ("2.4.4", True),
     ("2.4.5", False), ("26.9.2.dev14", False), ("3.0.0", False)],
)
def test_ucagent_compatibility_matches_verified_baseline(monkeypatch, version, compatible):
    """Enforce both the minimum version and the workflow configuration boundary."""
    # The gate protects installed hosts; the repository source tree is exempt.
    monkeypatch.setattr("ucagent.core.plugins.SOURCE_TREE_RUNTIME", False)
    monkeypatch.setattr("ucagent.core.plugins.__version__", version)
    if compatible:
        validate_plugin(get_plugin(), check_dependencies=False)
    else:
        with pytest.raises(PluginError, match="requires UCAgent"):
            validate_plugin(get_plugin(), check_dependencies=False)


def test_source_tree_runtime_is_exempt_from_version_gate(monkeypatch):
    """A source-tree checkout is the newest code by definition: its fallback
    version string never rejects a plugin that declares requires_ucagent."""
    monkeypatch.setattr("ucagent.core.plugins.SOURCE_TREE_RUNTIME", True)
    monkeypatch.setattr("ucagent.core.plugins.__version__", "2.0.0+source.code")
    validate_plugin(get_plugin(), check_dependencies=False)


def test_command_has_mcp_convertible_pydantic_schema(tmp_path: Path) -> None:
    """The plugin tool exposes the BaseModel schema required by MCP conversion."""
    mcp_tool = to_mcp_tool(RTL2SpecCommand(workspace=str(tmp_path)))
    schema = mcp_tool.parameters
    assert set(schema["properties"]) == {
        "action", "module", "config", "related_modules", "related_files", "knowledge_id", "operation"
    }
    assert {"knowledge", "instantiate", "generic_instantiate"} <= set(schema["properties"]["action"]["enum"])
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("dependency", ["markdown-it-py", "pyslang", "PyYAML"])
def test_parser_dependency_is_declared_and_diagnosed(monkeypatch, dependency):
    """Missing parser metadata yields the same actionable dependency gate as installed plugins."""
    import importlib.metadata

    real_version = importlib.metadata.version

    def installed_version(name):
        """Simulate only the parser distribution being unavailable."""
        if name == dependency:
            raise importlib.metadata.PackageNotFoundError(name)
        return real_version(name)

    monkeypatch.setattr(importlib.metadata, "version", installed_version)
    with pytest.raises(PluginError, match=f"requires Python package {dependency}"):
        validate_plugin(get_plugin(), check_dependencies=True)


@pytest.mark.parametrize(
    "command,label",
    [("bash", "Bash"), ("git", "Git"), ("curl", "Curl"), ("make", "GNU Make")],
)
def test_missing_host_command_fails_at_activation(monkeypatch, command, label):
    """Diagnose each missing host prerequisite before the workflow starts."""
    real_which = shutil.which

    def available(name):
        """Hide only the command under test without changing the actual environment."""
        return None if name == command else real_which(name)

    monkeypatch.setattr("ucagent.core.plugins.shutil.which", available)
    with pytest.raises(PluginError, match=f"requires command {label}: {command}"):
        validate_workflow_dependencies(
            "rtl2spec", get_plugin().workflows[0]
        )


def test_factory_preserves_resolved_workspace_policy(tmp_path, runtime_snapshot):
    """The registered tool factory must enforce the policy supplied by UCAgent."""
    context = PluginContext(
        workspace=tmp_path,
        output_dir="outputs",
        write_dirs=("outputs",),
        un_write_dirs=(".cache",),
        cfg=None,
        plugin_root=get_plugin().root,
    )
    (tool,) = create_tools(context)
    assert tool.workspace == str(tmp_path)
    assert tool.output_dir == context.output_dir
    assert tool.write_dirs == list(context.write_dirs)
    assert tool.un_write_dirs == list(context.un_write_dirs)
    assert tool._run("preflight", "Sbuffer")["error_code"] == "WRITE_POLICY_DENIED"


def test_factory_enforces_wildcard_no_write_policy(tmp_path, runtime_snapshot):
    """Wildcard no-write entries deny the plugin write footprint like literals."""
    context = PluginContext(
        workspace=tmp_path,
        output_dir="outputs/Sbuffer",
        write_dirs=("outputs/Sbuffer",),
        un_write_dirs=(".cach*",),
        cfg=None,
        plugin_root=get_plugin().root,
    )
    (tool,) = create_tools(context)
    assert tool._run("preflight", "Sbuffer")["error_code"] == "WRITE_POLICY_DENIED"


def test_factory_enforces_wildcard_protected_children(tmp_path, runtime_snapshot):
    """A wildcard entry below a write target still blocks that target."""
    context = PluginContext(
        workspace=tmp_path,
        output_dir="outputs/Sbuffer",
        write_dirs=(".cache", "outputs/Sbuffer"),
        un_write_dirs=(".cache/tmp_*",),
        cfg=None,
        plugin_root=get_plugin().root,
    )
    (tool,) = create_tools(context)
    result = tool._run("preflight", "Sbuffer")
    assert result["error_code"] == "WRITE_POLICY_DENIED"
    assert result["artifact"] == ".cache"
    assert "protected path" in result["error"]


@pytest.mark.parametrize(
    "protected",
    [
        "out*/evidence/manifest.json",
        "out?uts/evidence/manifest.json",
        "out[ps]uts/evidence/manifest.json",
        "**/evidence/manifest.json",
    ],
)
def test_generic_evidence_respects_wildcards_in_parent_directories(tmp_path, protected):
    """A directory action must not create a protected descendant matched by a glob."""
    source = tmp_path / "inputs/Block/top.sv"
    source.parent.mkdir(parents=True)
    source.write_text("module Block(input wire a, output wire y); assign y = a; endmodule\n")
    tool = RTL2SpecCommand(
        workspace=str(tmp_path), write_dirs=["outputs"], un_write_dirs=[protected]
    )
    assert not is_file_writeable(
        "outputs/evidence/manifest.json", tool.un_write_dirs, tool.write_dirs
    )[0]
    result = tool._run("generic_evidence", "Block", config="Generic")
    assert result.get("error_code") == "WRITE_POLICY_DENIED", result
    assert not (tmp_path / "outputs").exists()


def test_wildcard_protection_covers_resolved_write_targets(tmp_path):
    """A writable symlink cannot hide a glob-protected child of its resolved target."""
    cache = tmp_path / "outputs/cache"
    cache.mkdir(parents=True)
    (tmp_path / ".cache").symlink_to(cache, target_is_directory=True)
    tool = RTL2SpecCommand(
        workspace=str(tmp_path),
        write_dirs=[".cache", "outputs"],
        un_write_dirs=["out*/cache/protected.json"],
    )
    result = tool._run("preflight", "Sbuffer")
    assert result.get("error_code") == "WRITE_POLICY_DENIED", result
    assert result["artifact"] == ".cache"
    assert not list(cache.iterdir())


@pytest.mark.parametrize("failure", ["exit", "empty", "timeout"])
def test_broken_command_version_fails_at_activation(monkeypatch, failure):
    """An executable without a working version probe is rejected before use."""
    real_run = subprocess.run

    def probe(args, **kwargs):
        """Break only the Git version probe, preserving other command checks."""
        if Path(args[0]).name == "git" and args[1:] == ["--version"]:
            if failure == "timeout":
                raise subprocess.TimeoutExpired(args, 10)
            return subprocess.CompletedProcess(args, 1 if failure == "exit" else 0, "", "")
        return real_run(args, **kwargs)

    monkeypatch.setattr("ucagent.core.plugins.subprocess.run", probe)
    with pytest.raises(PluginError, match="(query Git version|working Git version command)"):
        validate_workflow_dependencies("rtl2spec", get_plugin().workflows[0])


@pytest.mark.parametrize(
    "policy,expected",
    [
        ({"selected_tools": ["RTL2SpecCommand"]}, ["RTL2SpecCommand"]),
        ({"selected_tools": ["ReadTextFile"]}, []),
        ({"ignore_tools": ["RTL2Spec*"]}, []),
        ({"selected_tools": ["RTL2SpecCommand"], "ignore_tools": ["RTL2Spec*"]}, []),
    ],
)
def test_registered_tool_obeys_agent_and_mcp_filters(tmp_path, runtime_snapshot, policy, expected):
    """The factory's tool respects selection and ignore precedence before MCP export."""
    plugin = get_plugin()
    loaded = LoadedPlugin(plugin, plugin.name, "test")
    context = PluginContext(tmp_path, "outputs", ("outputs",), (), None, plugin.root)
    tools = get_tools_from_cfg(create_plugin_tools([loaded], context), policy)
    assert [tool.name for tool in tools] == expected
    assert [to_mcp_tool(tool).name for tool in tools] == expected


@pytest.mark.parametrize("workflow", get_plugin().workflows, ids=lambda workflow: workflow.name)
def test_stage_worker_receives_rtl_command_only_for_stage_work(tmp_path, monkeypatch, workflow, runtime_snapshot):
    """Exercise actual role filtering, plugin creation and split-task restrictions."""
    from ucagent.core.multi_agent.super_agent.contracts import Role, role_backend_config
    from ucagent.core.multi_agent.super_agent.worker import WorkerSession
    from ucagent.util.config import get_config

    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = get_config(workflow_config_file=str(workflow.config_file))
    role = Role.model_validate(cfg.multi.sub.roles.worker.as_dict())
    plugin = get_plugin()
    object.__setattr__(cfg, '_plugin_config_sections', plugin.config_sections)
    snapshot = json.loads(runtime_snapshot.read_text())
    selector = f'rtl2spec:{workflow.name}'
    snapshot['launch_context'].update(workflow_ref=selector, applications=[selector])
    runtime_snapshot.write_text(json.dumps(snapshot))
    parent = SimpleNamespace(test_tools=[], multi_agent_business_names=set(cfg.tools.selected_tools),
                             plugins=[LoadedPlugin(plugin, plugin.name, "test")], managed_artifacts={},
                             output_dir=str(tmp_path / "outputs"), dut_name="Block")
    record = SimpleNamespace(role=role, split=False, lease=SimpleNamespace(steps=[]))
    worker = SimpleNamespace(parent=parent, record=record, cfg=role_backend_config(cfg, role),
                             workspace=str(tmp_path), isolated=False,
                             stage_manager=SimpleNamespace(stages=[], new_tools=lambda: []),
                             file_access_policy=lambda: {"write_dirs": ["outputs"], "un_write_dirs": ["inputs"]})
    tools = {tool.name: tool for tool in WorkerSession.build_tools(worker)}
    assert isinstance(tools["RTL2SpecCommand"].delegate, RTL2SpecCommand)
    assert (tools["RTL2SpecCommand"].delegate.analysis is not None) == (workflow.name == 'xiangshan-fmagent-analysis')
    assert {"Check", "ReadTextFile", "EditTextFile"} <= tools.keys()
    record.split = True
    assert "RTL2SpecCommand" not in {tool.name for tool in WorkerSession.build_tools(worker)}


def test_rtl2spec_can_contribute_tools_to_another_application(tmp_path, monkeypatch):
    """Assemble the ordinary RTL2Spec tool under another application's workflow."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    plugin = get_plugin()
    caller_root = tmp_path / "caller"
    caller_root.mkdir()
    workflow = caller_root / "plan.yaml"
    workflow.write_text("output: outputs\nmission:\n  name: plan\nstage:\n  - name: plan\n    desc: Plan tests\n"
                        "    task: [Read the verification plan]\n")
    caller = Plugin(name="caller", version="1.0", description="Test planner", root=caller_root,
                    workflows=(PluginWorkflow("plan", workflow),))
    applications = ["caller:plan", "rtl2spec"]
    agent = VerifyAgent(
        workspace=str(tmp_path / "work"), dut_name="Sbuffer", output="outputs",
        applications=applications, plugins=[LoadedPlugin(caller, caller.name, "test"), LoadedPlugin(plugin, plugin.name, "test")],
        no_history=True, no_embed_tools=True,
        cfg_override=[{"common.agent.backend.key_name": "blank"}, {"common.agent.langfuse.enable": False},
                      {"skill.use_skill": False}],
    )
    launch = load_runtime_config(str(tmp_path / "work"))["launch_context"]
    assert launch["applications"] == applications
    assert launch["workflow_ref"] == "caller:plan"
    assert agent.stage_manager.stage_index == 0
    tool = next(tool for tool in agent.test_tools if tool.name == "RTL2SpecCommand")
    assert tool.args_schema is RTL2SpecCommandArgs
    assert tool.analysis is None and not tool.probe_fmagent_analysis


@pytest.mark.parametrize("selector,applications", [
    (None, ["caller:plan", "rtl2spec"]),
    ("rtl2spec:unknown", ["rtl2spec:unknown"]),
    ("formal:formal", ["rtl2spec:xiangshan-design-document"]),
    ("formal:formal", ["caller:plan", "rtl2spec"]),
])
def test_factory_requires_known_workflow_ref(tmp_path, runtime_snapshot, selector, applications):
    """Reject missing or unknown launch identity before choosing a tool schema."""
    snapshot = json.loads(runtime_snapshot.read_text())
    snapshot['launch_context'].update(workflow_ref=selector, applications=applications)
    runtime_snapshot.write_text(json.dumps(snapshot))
    context = PluginContext(tmp_path, "outputs", ("outputs",), (), None, get_plugin().root)
    with pytest.raises(ValueError, match=r"launch_context\.workflow_ref"):
        create_tools(context)


def test_factory_requires_runtime_snapshot(tmp_path):
    """Keep the public runtime loader's actionable missing-file diagnostic."""
    context = PluginContext(tmp_path, "outputs", ("outputs",), (), None, get_plugin().root)
    with pytest.raises(FileNotFoundError, match="Start UCAgent"):
        create_tools(context)


def test_checker_registration_rejects_conflicts_without_global_mutation(monkeypatch):
    """Short names resolve locally and reject both plugin and core collisions."""
    import ucagent.core.checkers as core_checkers

    plugin = get_plugin()
    loaded = LoadedPlugin(plugin, plugin.name, "test")
    name = "RTL2SpecArtifactsChecker"
    assert not hasattr(core_checkers, name)
    assert create_plugin_checker_registry([loaded]) == {
        checker.__name__: checker for checker in plugin.checkers
    }
    assert not hasattr(core_checkers, name)
    other = LoadedPlugin(replace(plugin, name="another-plugin"), "another-plugin", "test")
    with pytest.raises(PluginError, match="Duplicate plugin Checker name"):
        create_plugin_checker_registry([loaded, other])
    monkeypatch.setattr(core_checkers, name, RTL2SpecArtifactsChecker, raising=False)
    with pytest.raises(PluginError, match="conflicts with a core Checker"):
        create_plugin_checker_registry([loaded])


def test_workflow_resources_are_opt_in():
    """Using plugin tools or checkers alone must not activate the document workflow."""
    plugin = validate_plugin(get_plugin(), check_dependencies=False)
    loaded = LoadedPlugin(plugin, plugin.name, "test")
    assert collect_plugin_resources([loaded], None) == ([], [])
    selected = resolve_workflow_ref([loaded], f"{plugin.name}:xiangshan-design-document")
    docs, skills = collect_plugin_resources([loaded], selected)
    assert docs == list(plugin.workflows[0].guide_doc_paths)
    assert skills == [(plugin.name, plugin.root / "skills")]
    assert create_plugin_checker_registry([loaded])["RTL2SpecArtifactsChecker"] is RTL2SpecArtifactsChecker

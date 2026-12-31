"""Focused tests for the RTL2Spec UCAgent plugin descriptor."""

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import tomllib
from types import SimpleNamespace

import pytest

import rtl2spec
from rtl2spec.plugin import get_plugin
from rtl2spec.checkers import RTL2SpecArtifactsChecker
from rtl2spec.tools import RTL2SpecAnalysisCommandArgs, RTL2SpecCommand, RTL2SpecCommandArgs, create_tools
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
    PluginContext,
    PluginError,
)
from ucagent import to_mcp_tool
from ucagent.util.file_policy import is_file_writeable
from ucagent.util.functions import get_tools_from_cfg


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


def test_public_capability_inventory():
    """Detect lost public capabilities even if their documentation disappears too."""
    plugin = get_plugin()
    assert set(rtl2spec.__all__) == {'generate_documents', 'revise_documents', 'publish_revision'}
    assert {workflow.name for workflow in plugin.workflows} == {
        'generic-design-document', 'generic-design-document-fmagent', 'xiangshan-design-document',
        'xiangshan-design-document-fmagent', 'xiangshan-fmagent-analysis',
    }
    assert {checker.__name__ for checker in plugin.checkers} == {
        'RTL2SpecArtifactsChecker', 'RTL2SpecGenericArtifactsChecker', 'RTL2SpecFMAgentPrepareChecker',
        'RTL2SpecFMAgentExportChecker', 'RTL2SpecFMAgentAnalysisChecker', 'RTL2SpecModelChecker',
        'RTL2SpecInitialSpecChecker',
    }
    common = {'preflight', 'evidence', 'related_sources', 'ports', 'model_init', 'model_render', 'scaffold',
              'instantiate', 'metadata', 'validate', 'review', 'lint', 'finalize'}
    actions = common | {f'generic_{name}' for name in common} | {'knowledge'}
    assert set(RTL2SpecCommandArgs.model_json_schema()['properties']['action']['enum']) == actions
    assert set(RTL2SpecAnalysisCommandArgs.model_json_schema()['properties']['action']['enum']) == actions | {'fill_ports'}


def test_api_reference_covers_registered_interfaces() -> None:
    """Keep the reference aligned with every workflow, checker and tool operation."""
    plugin = get_plugin()
    root = Path(__file__).resolve().parents[1]
    assert "(docs/api.md)" in (root / "README.md").read_text(encoding="utf-8")
    reference = (root / "docs/api.md").read_text(encoding="utf-8")
    properties = RTL2SpecAnalysisCommandArgs.model_json_schema()["properties"]
    names = ["RTL2SpecCommand", *properties, *properties["action"]["enum"]]
    names.extend(f"{plugin.name}:{workflow.name}" for workflow in plugin.workflows)
    names.extend(checker.__name__ for checker in plugin.checkers)
    for name in names:
        assert f"`{name}`" in reference, name
    for name in rtl2spec.__all__:
        assert callable(getattr(rtl2spec, name)) and f"`{name}()`" in reference, name
    assert "\ufffd" not in reference


def test_command_rejects_shell_like_arguments(tmp_path: Path) -> None:
    """The command tool rejects invalid identifiers before starting any command."""
    tool = RTL2SpecCommand(workspace=str(tmp_path))
    result = tool._run("preflight", "Sbuffer;touch-pwned")
    assert result["ok"] is False
    assert result["error_code"] == "INVALID_ARGUMENTS"
    assert not (tmp_path / "pwned").exists()


@pytest.mark.parametrize(
    "version,compatible",
    [("1.9.9", False), ("2.0.0.dev14", False), ("2.0.0", False), ("2.4.4", False),
     ("2.4.5", False), ("2.5.0", False), ("2.6.0", True), ("26.9.2.dev14", False), ("3.0.0", True), ("4.0.0", False)],
)
def test_ucagent_compatibility_matches_verified_baseline(monkeypatch, version, compatible):
    """Reject unverified old cores while allowing the declared tested baseline."""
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
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("dependency", ["markdown-it-py", "pyslang"])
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


@pytest.fixture
def workflow_snapshot(monkeypatch):
    selector = "rtl2spec:xiangshan-design-document"
    monkeypatch.setattr("rtl2spec.tools.load_runtime_config", lambda workspace: {"launch_context": {"workflow_ref": selector}})


def test_factory_preserves_resolved_workspace_policy(tmp_path, workflow_snapshot):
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


def test_factory_enforces_wildcard_no_write_policy(tmp_path, workflow_snapshot):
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


def test_factory_enforces_wildcard_protected_children(tmp_path, workflow_snapshot):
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
def test_registered_tool_obeys_agent_and_mcp_filters(tmp_path, policy, expected, workflow_snapshot):
    """The factory's tool respects selection and ignore precedence before MCP export."""
    plugin = get_plugin()
    loaded = LoadedPlugin(plugin, plugin.name, "test")
    context = PluginContext(tmp_path, "outputs", ("outputs",), (), None, plugin.root)
    tools = get_tools_from_cfg(create_plugin_tools([loaded], context), policy)
    assert [tool.name for tool in tools] == expected
    assert [to_mcp_tool(tool).name for tool in tools] == expected


@pytest.mark.parametrize("workflow", get_plugin().workflows, ids=lambda workflow: workflow.name)
def test_stage_worker_receives_rtl_command_only_for_stage_work(tmp_path, monkeypatch, workflow):
    """Exercise actual profile filtering, plugin creation and split-task restrictions."""
    from ucagent.core.agent.settings import resolve_agent_config
    from ucagent.core.multi_agent.super_agent.contracts import SubProfile, profile_backend_config
    from ucagent.core.multi_agent.super_agent.sub import SubSession
    from ucagent.util.config import get_config

    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = get_config(workflow_config_file=str(workflow.config_file), config_cwd=tmp_path)
    plugin = get_plugin()
    object.__setattr__(cfg, "_plugin_config_sections", plugin.config_sections)
    monkeypatch.setattr("rtl2spec.tools.load_runtime_config", lambda workspace: {
        "launch_context": {"workflow_ref": f"rtl2spec:{workflow.name}"}
    })
    resolve_agent_config(cfg, scope="single")
    profile = SubProfile.model_validate(cfg.multi.sub.profiles.default.as_dict())
    assert {"RTL2SpecCommand", "ReadDVSpec"} <= set(profile.allowed_tools)
    parent = SimpleNamespace(test_tools=[], multi_agent_business_names=set(cfg.tools.selected_tools),
                             plugins=[LoadedPlugin(plugin, plugin.name, "test")], managed_artifacts={},
                             output_dir=str(tmp_path / "outputs"), dut_name="Block")
    record = SimpleNamespace(profile=profile, split=False, lease=SimpleNamespace(steps=[]))
    worker = SimpleNamespace(parent=parent, record=record, cfg=profile_backend_config(cfg, profile),
                             workspace=str(tmp_path), isolated=False,
                             stage_manager=SimpleNamespace(stages=[], new_tools=lambda: []),
                             file_access_policy=lambda: {"write_dirs": ["outputs"], "un_write_dirs": ["inputs"]})
    tools = {tool.name: tool for tool in SubSession.build_tools(worker)}
    assert isinstance(tools["RTL2SpecCommand"].delegate, RTL2SpecCommand)
    assert {"Check", "ReadTextFile", "EditTextFile"} <= tools.keys()
    record.split = True
    assert "RTL2SpecCommand" not in {tool.name for tool in SubSession.build_tools(worker)}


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

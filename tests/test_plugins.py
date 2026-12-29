"""Focused tests for UCAgent plugin discovery, validation, and tool creation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import importlib
import json
import subprocess
import sys
from dataclasses import replace
from unittest import mock

import pytest
from ucagent import PluginLaunchHooks
from ucagent.runtime.host import RuntimeHost

from toffee_ut.simulation.process import pytest_environment
from ucagent import ManagerTool
from ucagent.core.plugins import (
    CommandRequirement,
    GuideDocCopyPolicy,
    PluginGuideDocCopyPolicy,
    LoadedPlugin,
    Plugin,
    PluginContext,
    PluginError,
    PluginWorkflow,
    available_plugin_names,
    collect_plugin_resources,
    configured_plugin_search_paths,
    create_plugin_checker_registry,
    create_plugin_tools,
    load_plugin,
    load_plugins,
    plugin_summary,
    resolve_guide_doc_copy_policy,
    resolve_plugin_guide_doc_copy_policy,
    resolve_workflow_ref,
    resolve_workflow_template_context,
    validate_plugin,
    validate_workflow_dependencies,
)
import ucagent.core.plugins as plugin_module
from ucagent.core.checkers.base import Checker
from ucagent.launcher.entry import run
from ucagent.util.config import discovery_overrides
from ucagent.core.stage.vstage import parse_vstage
from ucagent.core.tools.uctool import UCTool, to_mcp_tool
from ucagent.util.file_policy import is_file_writeable as _is_file_writeable
from ucagent.util.config import Config
from ucagent import VerifyAgent


def _close_agent(agent):
    """Close test-owned resources through the same lifecycle owner as the application."""
    host = RuntimeHost(agent)
    host.start()
    host.request_shutdown()
    assert host.wait(3)["instance"] == "closed"


@pytest.fixture(autouse=True)
def _clear_temporary_plugin_modules() -> None:
    """Keep local plugin import identity isolated across temporary projects."""

    for module_name in list(sys.modules):
        if module_name.partition(".")[0] in {"sample_plugin", "sample_app", "broken_extension"}:
            del sys.modules[module_name]
    yield
    for module_name in list(sys.modules):
        if module_name.partition(".")[0] in {"sample_plugin", "sample_app", "broken_extension"}:
            del sys.modules[module_name]


class _TestTool(UCTool):
    """Provide a minimal UCTool instance for factory contract tests."""

    name: str = "TestPluginTool"
    description: str = "Return a deterministic plugin test result."

    def _run(self) -> str:
        """Return the deterministic test result."""

        return "ok"


class PluginCheckerSample(Checker):
    """Provide a minimal Checker contribution for registry and stage tests."""

    def __init__(self, cfg) -> None:
        """Initialize the Checker with its resolved UCAgent configuration."""

        super().__init__()
        self.cfg = cfg

    def do_check(self, is_complete: bool = False, **kwargs):
        """Accept the stage so tests can prove plugin Checker construction."""

        return True, {"plugin_checker": True, "is_complete": is_complete}


def _write_local_plugin(
    project: Path,
    *,
    plugin_name: str = "sample-plugin",
    package_name: str = "sample_plugin",
) -> Path:
    """Create one importable local plugin project with the canonical manifest."""

    package = project / "src" / package_name
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text(
        '"""Temporary plugin package."""\n', encoding="utf-8"
    )
    (package / "provider.py").write_text(
        "\n".join(
            [
                '"""Temporary plugin provider."""',
                "from pathlib import Path",
                "from ucagent.core.plugins import Plugin, PluginContext",
                "from ucagent.core.tools.uctool import UCTool",
                "",
                "class LocalTool(UCTool):",
                '    """Minimal local plugin tool."""',
                '    name: str = "LocalPluginTool"',
                '    description: str = "Return a local plugin result."',
                "    def _run(self) -> str:",
                '        """Return a deterministic result."""',
                '        return "local"',
                "",
                "def create_tools(context: PluginContext):",
                '    """Create tools with the supplied runtime context."""',
                "    return [LocalTool()]",
                "",
                "def get_plugin() -> Plugin:",
                '    """Return this temporary plugin descriptor."""',
                "    root = Path(__file__).resolve().parent",
                "    return Plugin(",
                f'        name="{plugin_name}",',
                '        version="1.2.3",',
                '        description="Temporary plugin.",',
                "        root=root,",
                "        tool_factories=(create_tools,),",
                "    )",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    manifest = project / "ucagent-plugin.toml"
    manifest.write_text(
        "\n".join(
            [
                "schema_version = 1",
                f'name = "{plugin_name}"',
                f'entry = "{package_name}.provider:get_plugin"',
                'python_path = "src"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return manifest


def _write_local_app(project: Path) -> Path:
    """Add a workflow to the representative local extension descriptor."""
    _write_local_plugin(project, plugin_name="sample-app", package_name="sample_app")
    provider = project / "src/sample_app/provider.py"
    provider.write_text(provider.read_text().replace(
        "Plugin, PluginContext", "Plugin, PluginContext, PluginWorkflow"
    ).replace(
        "tool_factories=(create_tools,),",
        'workflows=(PluginWorkflow("analyze", root / "analyze.yaml"),),',
    ))
    workflow = provider.with_name("analyze.yaml")
    workflow.write_text("stage: []\n")
    return workflow


def _context(workspace: Path, dut_name: str = "") -> PluginContext:
    """Build a minimal resolved plugin context for tool factory tests."""

    return PluginContext(
        workspace=workspace,
        output_dir="output",
        write_dirs=("output",),
        un_write_dirs=("rtl",),
        cfg=SimpleNamespace(),
        plugin_root=workspace,
        dut_name=dut_name,
    )


def test_local_project_and_collection_search_load_the_same_plugin(tmp_path: Path) -> None:
    """A project path and configured parent search path must resolve one plugin ID."""

    project = tmp_path / "DesignPlugin"
    _write_local_plugin(project)

    direct = load_plugin(str(project), check_dependencies=False)
    searched = load_plugin(
        "sample-plugin",
        search_paths=[tmp_path],
        check_dependencies=False,
    )

    assert direct.plugin.name == searched.plugin.name == "sample-plugin"
    assert searched.source == str(project / "ucagent-plugin.toml")
    assert direct.python_import_root == (project / "src").resolve()
    assert searched.python_import_root == (project / "src").resolve()
    assert "sample-plugin" in available_plugin_names([tmp_path])


class _ImportProbe(ManagerTool):
    """Use registered import roots to load a plugin in a child process."""

    name: str = "ImportProbe"
    description: str = "Check a selected plugin's import root."
    paths: list[str] = []

    def bind(self, manager):
        """Receive the roots for the selected plugin from StageManager."""
        self.paths = list(manager.test_python_import_roots)
        return self

    def _run(self):
        """Print the exact path the child resolved."""
        return subprocess.check_output([sys.executable, "-P", "-c",
            "import sample_plugin; print(sample_plugin.__file__)"],
            env=pytest_environment(self.paths), text=True).strip()


@pytest.mark.parametrize('name_to_register', ['Status', 'Check', 'ReadTextFile', 'ImportProbe'])
def test_declared_manager_tool_must_be_unique_in_task(tmp_path, name_to_register):
    """Reject collisions with stage tools, file tools and repeated YAML declarations."""
    class ConflictingTool(_ImportProbe):
        """Bind a valid manager tool under the name being tested."""

        name: str = name_to_register

    plugin = Plugin('probe', '1.0', 'Manager probe', tmp_path, manager_tools=(ConflictingTool,))
    declared = [name_to_register] * (2 if name_to_register == 'ImportProbe' else 1)
    with pytest.raises(ValueError, match=f'Manager tool names conflict.*{name_to_register}'):
        VerifyAgent(workspace=str(tmp_path), dut_name='empty', output='output', config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
                    cfg_override=[{'common.agent.backend.key_name': 'langchain'}, {'manager_tools': declared}],
                    no_embed_tools=True, no_history=True, plugins=[LoadedPlugin(plugin, 'probe', 'test')])


def test_local_plugin_import_root_is_available_to_test_subprocesses(
    tmp_path: Path,
) -> None:
    """A managed tool can import public helpers from an activated source plugin."""

    project = tmp_path / "DesignPlugin"
    _write_local_plugin(project)
    loaded = load_plugin(str(project), check_dependencies=False)
    # The workflow layer opts in to this provider's manager tool.
    loaded = replace(
        loaded,
        plugin=replace(
            loaded.plugin,
            manager_tools=(_ImportProbe,),
        ),
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="empty",
        output="output",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"guide_doc.enable": False},
            {"common.agent.langfuse.enable": False},
            {"manager_tools": ["ImportProbe"]},
        ],
        no_embed_tools=True,
        no_history=True,
        plugins=[loaded],
    )
    try:
        [tool] = agent.stage_manager.plugin_manager_tools
        assert isinstance(tool, _ImportProbe)
        assert Path(tool._run()) == project / "src/sample_plugin/__init__.py"
    finally:
        _close_agent(agent)


def test_plugin_import_root_is_available_to_stage_checker_pytest(
    tmp_path: Path,
) -> None:
    """Checker-managed pytest must receive the same trusted plugin import root."""

    class ImportPathChecker(Checker):
        """Model a checker's runner with a private import root."""

        def __init__(self, *, cfg):
            """Expose the optional runner path contract to the stage."""
            super().__init__()
            self.run_test = SimpleNamespace(extra_python_paths=[])
            self.run_test.set_extra_python_paths = self.set_paths

        def set_paths(self, paths):
            """Record the stage's combined path list."""
            self.run_test.extra_python_paths = paths

        def do_check(self, **kwargs):
            """The test only observes runner configuration."""
            return True, ""

    cfg = Config(
        {
            "skill": {"enabled": False},
            "hist_ignore_pattern": [],
            "stage": [
                {
                    "name": "test-gate",
                    "desc": "Run tests.",
                    "task": [],
                    "checker": [
                        {
                            "name": "tests",
                            "clss": "ImportPathChecker",
                        }
                    ],
                }
            ],
        }
    )
    cfg._temp_cfg = {"OUT": "output", "DUT": "dut"}
    stage = parse_vstage(
        cfg,
        cfg.stage,
        str(tmp_path),
        None,
        checker_registry={"ImportPathChecker": ImportPathChecker},
    )[0]
    private_root = str(tmp_path / "private-python-dut")
    plugin_root = str(tmp_path / "plugin" / "src")
    stage.checker[0].run_test.set_extra_python_paths([private_root])
    manager = SimpleNamespace(test_python_import_roots=[plugin_root])

    stage.set_stage_manager(manager)

    assert stage.checker[0].run_test.extra_python_paths == [
        plugin_root,
        private_root,
    ]


def test_configured_search_paths_require_a_list_of_existing_directories(
    tmp_path: Path,
) -> None:
    """The resolved config contract must reject malformed or absent search roots."""

    valid = SimpleNamespace(get_value=lambda key, default: [str(tmp_path)])
    assert configured_plugin_search_paths(valid) == (tmp_path.resolve(),)

    malformed = SimpleNamespace(get_value=lambda key, default: str(tmp_path))
    with pytest.raises(PluginError, match="must be a list"):
        configured_plugin_search_paths(malformed)

    missing = SimpleNamespace(
        get_value=lambda key, default: [str(tmp_path / "missing")]
    )
    with pytest.raises(PluginError, match="was not found"):
        configured_plugin_search_paths(missing)


def test_manifest_schema_and_identity_are_exact(tmp_path: Path) -> None:
    """Local loading must reject unknown fields and provider identity mismatches."""

    project = tmp_path / "plugin"
    manifest = _write_local_plugin(project)
    manifest.write_text(
        manifest.read_text(encoding="utf-8") + 'unknown = "value"\n',
        encoding="utf-8",
    )
    with pytest.raises(PluginError, match="must contain only"):
        load_plugin(str(project), check_dependencies=False)

    manifest = _write_local_plugin(project, plugin_name="manifest-name")
    provider = project / "src" / "sample_plugin" / "provider.py"
    provider.write_text(
        provider.read_text(encoding="utf-8").replace(
            'name="manifest-name"', 'name="provider-name"'
        ),
        encoding="utf-8",
    )
    sys.modules.pop("sample_plugin.provider", None)
    importlib.invalidate_caches()
    with pytest.raises(PluginError, match="does not match"):
        load_plugin(str(project), check_dependencies=False)


def test_validation_rejects_escaped_resources_and_missing_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plugin resources and declared runtime prerequisites must be validated."""

    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    escaped = Plugin(
        name="escaped-plugin",
        version="1.0.0",
        description="Escaped resource test.",
        root=root,
        assets=(outside,),
    )
    with pytest.raises(PluginError, match="inside plugin root"):
        validate_plugin(escaped, check_dependencies=False)

    missing_package = Plugin(
        name="missing-package",
        version="1.0.0",
        description="Missing package test.",
        root=root,
        python_requirements=("definitely-not-a-real-package-ucagent>=1",),
    )
    with pytest.raises(PluginError, match="requires Python package"):
        validate_plugin(missing_package)

    missing_command = Plugin(
        name="missing-command",
        version="1.0.0",
        description="Missing command test.",
        root=root,
        command_requirements=(
            CommandRequirement("missing", ("ucagent-command-that-does-not-exist",)),
        ),
    )
    monkeypatch.setattr("ucagent.core.plugins.shutil.which", lambda executable: None)
    with pytest.raises(PluginError, match="requires command"):
        validate_plugin(missing_command)


def test_workflow_resolution_is_qualified_and_unambiguous(tmp_path: Path) -> None:
    """Workflow selectors must resolve by plugin ID or reject an ambiguous short name."""

    config = tmp_path / "workflow.yaml"
    config.write_text("template: \"\"\n", encoding="utf-8")
    loaded = []
    for name in ("plugin-a", "plugin-b"):
        root = tmp_path / name
        root.mkdir()
        local_config = root / "workflow.yaml"
        local_config.write_text("template: \"\"\n", encoding="utf-8")
        plugin = validate_plugin(
            Plugin(
                name=name,
                version="1.0.0",
                description=f"{name} workflow.",
                root=root,
                workflows=(PluginWorkflow("analyze", local_config),),
            ),
            check_dependencies=False,
        )
        loaded.append(LoadedPlugin(plugin, name, name))

    selected, workflow = resolve_workflow_ref(loaded, "plugin-a:analyze")
    assert selected.plugin.name == "plugin-a"
    assert workflow.name == "analyze"
    with pytest.raises(PluginError, match="ambiguous"):
        resolve_workflow_ref(loaded, "analyze")


def test_workflow_dependencies_are_checked_only_after_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Tool-only activation must not require a workflow-only command."""

    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")
    plugin = Plugin(
        name="selective-dependencies",
        version="1.0.0",
        description="Workflow-only dependency test.",
        root=tmp_path,
        workflows=(
            PluginWorkflow(
                "build",
                config,
                command_requirements=(
                    CommandRequirement("Picker", ("picker",)),
                ),
            ),
        ),
        command_requirements=(CommandRequirement("Yosys", ("yosys",)),),
    )
    monkeypatch.setattr(
        "ucagent.core.plugins.shutil.which",
        lambda executable: executable if executable == "yosys" else None,
    )
    validated = validate_plugin(plugin)
    with pytest.raises(PluginError, match="Picker"):
        validate_workflow_dependencies(validated.name, validated.workflows[0])


def test_workflow_dependency_probes_version_and_subcommand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Selected workflows must prove declared version and subcommand probes."""

    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")
    workflow = PluginWorkflow(
        "build",
        config,
        command_requirements=(
            CommandRequirement(
                "Picker",
                ("picker",),
                version_args=("--version",),
                required_subcommands=("export",),
            ),
        ),
    )
    monkeypatch.setattr("ucagent.core.plugins.shutil.which", lambda executable: "/bin/picker")
    calls = []

    def fake_run(command, **kwargs):
        """Return bounded successful probe output and record exact arguments."""

        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="picker 1.0", stderr="")

    monkeypatch.setattr("ucagent.core.plugins.subprocess.run", fake_run)
    validate_workflow_dependencies("sample", workflow)
    assert calls == [
        ["/bin/picker", "--version"],
        ["/bin/picker", "export", "--help"],
    ]


def test_workflow_template_target_rejects_static_escape(tmp_path: Path) -> None:
    """A workflow template destination may not be absolute or contain parent traversal."""

    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")
    template = tmp_path / "template"
    template.mkdir()
    plugin = Plugin(
        "escaped-target",
        "1.0.0",
        "Escaped template target.",
        tmp_path,
        workflows=(
            PluginWorkflow(
                "build",
                config,
                template_dir=template,
                template_target="../outside",
            ),
        ),
    )
    with pytest.raises(PluginError, match="workspace-relative"):
        validate_plugin(plugin, check_dependencies=False)


def test_workflow_template_context_factory_is_validated(tmp_path: Path) -> None:
    """Workflow template hooks must be callable and return safe finite mappings."""

    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")
    plugin = Plugin(
        "template-hook",
        "1.0.0",
        "Invalid template hook.",
        tmp_path,
        workflows=(
            PluginWorkflow(
                "build",
                config,
                template_context_factory="not-callable",  # type: ignore[arg-type]
            ),
        ),
    )
    with pytest.raises(PluginError, match="template_context_factory must be callable"):
        validate_plugin(plugin, check_dependencies=False)

    with pytest.raises(PluginError, match="must not replace core values"):
        resolve_workflow_template_context(
            lambda cfg, context: {"DUT": "replacement"},
            Config(),
            {"DUT": "dut", "OUT": "output"},
        )
    with pytest.raises(PluginError, match="finite JSON"):
        resolve_workflow_template_context(
            lambda cfg, context: {"VALUE": float("nan")},
            Config(),
            {"DUT": "dut", "OUT": "output"},
        )


def test_installed_and_local_plugin_id_conflict_lists_both_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed/local duplicate ID must fail without importing either candidate."""

    project = tmp_path / "DesignPlugin"
    manifest = _write_local_plugin(project)

    class FakeEntryPoint:
        """Expose installed metadata without needing a real distribution."""

        name = "sample-plugin"
        value = "installed_sample.provider:get_plugin"
        dist = SimpleNamespace(name="installed-sample-distribution")

    monkeypatch.setattr(plugin_module, "_entry_points", lambda: [FakeEntryPoint()])
    with pytest.raises(PluginError) as exc_info:
        load_plugin("sample-plugin", search_paths=[tmp_path], check_dependencies=False)
    message = str(exc_info.value)
    assert "installed-sample-distribution" in message
    assert str(manifest) in message


def test_each_plugin_capability_is_independently_optional(tmp_path: Path) -> None:
    """Tool, Checker, Doc, Skill, and workflow contributions must not depend on peers."""

    doc_root = tmp_path / "docs"
    doc_root.mkdir()
    (doc_root / "plugin.md").write_text("# Plugin\n", encoding="utf-8")
    skill_root = tmp_path / "skills"
    skill_dir = skill_root / "sample-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\n"
        "name: sample-skill\n"
        "description: Optional sample guidance.\n"
        "---\n\n"
        "# Sample Skill\n",
        encoding="utf-8",
    )
    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")

    descriptors = {
        "empty": Plugin("empty", "1.0.0", "Metadata only.", tmp_path),
        "tool": Plugin(
            "tool", "1.0.0", "Tool only.", tmp_path, tool_factories=(lambda ctx: _TestTool(),)
        ),
        "checker": Plugin(
            "checker",
            "1.0.0",
            "Checker only.",
            tmp_path,
            checkers=(PluginCheckerSample,),
        ),
        "doc": Plugin(
            "doc", "1.0.0", "Doc only.", tmp_path, guide_doc_paths=(doc_root,)
        ),
        "skill": Plugin(
            "skill", "1.0.0", "Skill only.", tmp_path, skill_paths=(skill_root,)
        ),
        "workflow": Plugin(
            "workflow",
            "1.0.0",
            "Workflow only.",
            tmp_path,
            workflows=(PluginWorkflow("sample", config),),
        ),
    }

    validated = {
        name: validate_plugin(plugin, check_dependencies=False)
        for name, plugin in descriptors.items()
    }

    assert validated["empty"].tool_factories == ()
    assert validated["checker"].checkers == (PluginCheckerSample,)
    assert validated["doc"].guide_doc_paths == (doc_root,)
    assert validated["skill"].skill_paths == (skill_root,)
    assert [item.name for item in validated["workflow"].workflows] == ["sample"]


def test_plugin_checker_short_name_is_resolved_without_global_injection(
    tmp_path: Path,
) -> None:
    """An active plugin Checker must be usable by short name in any stage config."""

    plugin = validate_plugin(
        Plugin(
            "checker-plugin",
            "1.0.0",
            "Checker contribution.",
            tmp_path,
            checkers=(PluginCheckerSample,),
        ),
        check_dependencies=False,
    )
    loaded = LoadedPlugin(plugin, "checker-plugin", "test")
    registry = create_plugin_checker_registry([loaded])
    cfg = Config(
        {
            "skill": {"enabled": False},
            "hist_ignore_pattern": [],
            "stage": [
                {
                    "name": "plugin-check",
                    "desc": "Run the plugin Checker.",
                    "task": [],
                    "checker": [
                        {
                            "name": "plugin_checker",
                            "clss": "PluginCheckerSample",
                            "args": {},
                            "extra_args": {},
                        }
                    ],
                }
            ],
        }
    )
    cfg._temp_cfg = {"OUT": "output"}

    stage = parse_vstage(
        cfg,
        cfg.stage,
        str(tmp_path),
        None,
        checker_registry=registry,
    )[0]

    assert isinstance(stage.checker[0], PluginCheckerSample)
    assert not hasattr(importlib.import_module("ucagent.core.checkers"), "PluginCheckerSample")
    assert stage._do_check(is_complete=True)[0] is True


def test_plugin_checker_validation_and_cross_plugin_conflicts_are_rejected(
    tmp_path: Path,
) -> None:
    """Checker contributions must be subclasses with globally unique active short names."""

    invalid = Plugin(
        "invalid-checker",
        "1.0.0",
        "Invalid Checker.",
        tmp_path,
        checkers=(object,),
    )
    with pytest.raises(PluginError, match="Checker subclasses"):
        validate_plugin(invalid, check_dependencies=False)

    loaded = []
    for plugin_name in ("checker-a", "checker-b"):
        plugin = validate_plugin(
            Plugin(
                plugin_name,
                "1.0.0",
                "Conflicting Checker.",
                tmp_path,
                checkers=(PluginCheckerSample,),
            ),
            check_dependencies=False,
        )
        loaded.append(LoadedPlugin(plugin, plugin_name, "test"))
    with pytest.raises(PluginError, match="Duplicate plugin Checker name"):
        create_plugin_checker_registry(loaded)

    from ucagent.core.checkers import HumanChecker

    core_conflict = Plugin(
        "core-conflict",
        "1.0.0",
        "Core conflict.",
        tmp_path,
        checkers=(HumanChecker,),
    )
    with pytest.raises(PluginError, match="core Checker"):
        validate_plugin(core_conflict, check_dependencies=False)


def test_plugin_and_selected_workflow_resources_are_merged_and_deduplicated(
    tmp_path: Path,
) -> None:
    """Plugin-level resources must remain active with optional workflow resources appended."""

    doc_root = tmp_path / "docs"
    doc_root.mkdir()
    (doc_root / "plugin.md").write_text("Plugin doc.\n", encoding="utf-8")
    workflow_doc = tmp_path / "workflow-doc.md"
    workflow_doc.write_text("Workflow doc.\n", encoding="utf-8")
    skill_root = tmp_path / "skills"
    skill_dir = skill_root / "sample-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: sample-skill\ndescription: Sample guidance.\n---\n",
        encoding="utf-8",
    )
    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")
    plugin = validate_plugin(
        Plugin(
            "resource-plugin",
            "1.0.0",
            "Independent resources.",
            tmp_path,
            guide_doc_paths=(doc_root,),
            skill_paths=(skill_root,),
            workflows=(
                PluginWorkflow(
                    "sample",
                    config,
                    guide_doc_paths=(doc_root, workflow_doc),
                    skill_paths=(skill_root,),
                ),
            ),
        ),
        check_dependencies=False,
    )
    loaded = LoadedPlugin(plugin, "resource-plugin", "test")

    docs, skills = collect_plugin_resources(
        [loaded], (loaded, plugin.workflows[0])
    )

    assert docs == [doc_root, workflow_doc]
    assert skills == [("resource-plugin", skill_root)]
    summary = plugin_summary(loaded)
    assert summary["checkers"] == []
    assert summary["guide_docs"] == ["docs"]
    assert summary["skills"] == ["skills"]


def test_guide_doc_copy_policy_validates_actions_and_relative_paths() -> None:
    """Workflow YAML may select exact core guide_doc composition actions."""

    cfg = Config(
        {
            "guide_doc": {
                "core_copy_policy": {
                    "default_action": "ignore",
                    "retain": ["setup.md"],
                    "override": ["api.md"],
                    "ignore": ["nested/unused.md"],
                }
            }
        }
    )
    policy = resolve_guide_doc_copy_policy(cfg)

    assert policy == GuideDocCopyPolicy(
        default_action="ignore",
        retain=("setup.md",),
        override=("api.md",),
        ignore=("nested/unused.md",),
    )
    assert policy.action_for("setup.md") == "retain"
    assert policy.action_for("api.md") == "override"
    assert policy.action_for("analysis.md") == "ignore"

    for invalid in (
        {
            "default_action": "replace",
            "retain": [],
            "override": [],
            "ignore": [],
        },
        {
            "default_action": "retain",
            "retain": ["../outside.md"],
            "override": [],
            "ignore": [],
        },
        {
            "default_action": "retain",
            "retain": ["same.md"],
            "override": ["same.md"],
            "ignore": [],
        },
        {
            "default_action": "retain",
            "retain": ["./setup.md"],
            "override": [],
            "ignore": [],
        },
        {
            "default_action": "retain",
            "retain": ["setup.md", "setup.md"],
            "override": [],
            "ignore": [],
        },
    ):
        with pytest.raises(PluginError):
            resolve_guide_doc_copy_policy(
                Config({"guide_doc": {"core_copy_policy": invalid}})
            )


def test_plugin_guide_doc_copy_policy_selects_contributed_documents() -> None:
    """Workflow config may retain or ignore exact plugin guide_doc paths."""

    cfg = Config(
        {
            "guide_doc": {
                "plugin_copy_policy": {
                    "default_action": "ignore",
                    "retain": ["coding_standard_chisel.md", "shared/api.md"],
                    "ignore": ["coding_standard_verilog.md"],
                }
            }
        }
    )

    policy = resolve_plugin_guide_doc_copy_policy(cfg)

    assert policy == PluginGuideDocCopyPolicy(
        default_action="ignore",
        retain=("coding_standard_chisel.md", "shared/api.md"),
        ignore=("coding_standard_verilog.md",),
    )
    assert policy.action_for("coding_standard_chisel.md") == "retain"
    assert policy.action_for("new.md") == "ignore"

    for invalid in (
        {"default_action": "override", "retain": [], "ignore": []},
        {"default_action": "retain", "retain": ["../outside.md"], "ignore": []},
        {"default_action": "retain", "retain": ["same.md"], "ignore": ["same.md"]},
        {"default_action": "retain", "retain": [], "ignore": []},
    ):
        invalid = dict(invalid)
        if invalid == {"default_action": "retain", "retain": [], "ignore": []}:
            invalid["extra"] = []
        with pytest.raises(PluginError):
            resolve_plugin_guide_doc_copy_policy(
                Config({"guide_doc": {"plugin_copy_policy": invalid}})
            )


def test_plugin_skill_roots_require_valid_skill_contracts(tmp_path: Path) -> None:
    """Plugin validation must reject absent or malformed Skill contracts before runtime."""

    empty_root = tmp_path / "empty-skills"
    empty_root.mkdir()
    with pytest.raises(PluginError, match="at least one SKILL.md"):
        validate_plugin(
            Plugin(
                "empty-skill",
                "1.0.0",
                "Empty Skill root.",
                tmp_path,
                skill_paths=(empty_root,),
            ),
            check_dependencies=False,
        )

    malformed_root = tmp_path / "malformed-skills"
    malformed_skill = malformed_root / "sample-skill"
    malformed_skill.mkdir(parents=True)
    (malformed_skill / "SKILL.md").write_text(
        "---\nname: wrong-name\ndescription: Sample.\n---\n",
        encoding="utf-8",
    )
    with pytest.raises(PluginError, match="matching its directory"):
        validate_plugin(
            Plugin(
                "malformed-skill",
                "1.0.0",
                "Malformed Skill.",
                tmp_path,
                skill_paths=(malformed_root,),
            ),
            check_dependencies=False,
        )


def test_workflow_skills_are_scoped_to_declared_distribution_files(tmp_path, monkeypatch):
    """Only a selected, enabled workflow may load files owned by its dependency."""
    config = tmp_path / 'workflow.yaml'
    config.write_text('template: ""\n')
    with pytest.raises(PluginError, match='top-level package'):
        PluginWorkflow('demo', config, skill_packages={'demo-lib': '../outside'})
    workflow = PluginWorkflow('demo', config, skill_packages={'demo-lib': 'demo'})
    base = Plugin('demo', '1.0', 'Example.', tmp_path, workflows=(workflow,))
    with pytest.raises(PluginError, match='declared dependency'):
        validate_plugin(base, check_dependencies=False)
    plugin = validate_plugin(replace(base, python_requirements=('Demo_Lib>=1',)), check_dependencies=False)
    loaded = LoadedPlugin(plugin, 'demo', 'test')
    selected = (loaded, plugin.workflows[0])
    site = tmp_path / 'site'
    entry = site / 'demo/skills/sample/SKILL.md'
    entry.parent.mkdir(parents=True)
    entry.write_text('---\nname: sample\ndescription: Example.\n---\n')
    dist = SimpleNamespace(files=[], locate_file=site.joinpath)
    lookup = mock.Mock(return_value=dist)
    monkeypatch.setattr(plugin_module.metadata, 'distribution', lookup)
    assert collect_plugin_resources([loaded]) == ([], [])
    assert collect_plugin_resources([loaded], selected, include_package_skills=False) == ([], [])
    lookup.assert_not_called()
    assert collect_plugin_resources([loaded], selected) == ([], [])
    dist.files.append(entry.relative_to(site))
    assert collect_plugin_resources([loaded], selected) == ([], [('demo', entry.parent.parent)])
    extra = entry.with_name('extra.md')
    extra.write_text('unowned')
    with pytest.raises(PluginError, match='Unexpected resource'):
        collect_plugin_resources([loaded], selected)
    extra.unlink()
    extra.symlink_to(config)
    dist.files.append(extra.relative_to(site))
    with pytest.raises(PluginError, match='Unexpected resource'):
        collect_plugin_resources([loaded], selected)
    lookup.side_effect = plugin_module.metadata.PackageNotFoundError('demo-lib')
    assert collect_plugin_resources([loaded], selected) == ([], [])


def test_skill_entry_groups_preserve_existing_positional_plugin_arguments(tmp_path):
    """New opt-in fields must not silently capture plugin snapshots or workflow adoption rules."""
    plugin = Plugin('demo', '1.0', 'Example.', tmp_path, (), (), '', (), (), (), 1, (), (), (),
                    ('runtime_options.demo',))
    workflow = PluginWorkflow('demo', tmp_path / 'demo.yaml', (), None, (), (), (), None, None,
                              (), None, None, '', {}, {}, {}, ('ut',))
    assert plugin.runtime_config_keys == ('runtime_options.demo',)
    assert workflow.in_place_for == ('ut',)
    assert plugin.skill_entry_point_groups == workflow.skill_entry_point_groups == ()


def test_workflow_optional_entry_point_skills(tmp_path, monkeypatch):
    """Workflows opting into skill_entry_point_groups load non-symlink skill roots safely."""
    config = tmp_path / 'workflow.yaml'
    config.write_text('template: ""\n')
    with pytest.raises(PluginError, match='skill_entry_point_groups'):
        PluginWorkflow('demo', config, skill_entry_point_groups=('bad-group!',))
    workflow = PluginWorkflow('demo', config, skill_entry_point_groups=('ucagent.skill_packages',))
    plugin = validate_plugin(Plugin('demo', '1.0', 'Example.', tmp_path, workflows=(workflow,)), check_dependencies=False)
    loaded = LoadedPlugin(plugin, 'demo', 'test')
    selected = (loaded, plugin.workflows[0])

    skills_root = tmp_path / 'ext_pkg/skills'
    skill_md = skills_root / 'uca-lemma-soc/SKILL.md'
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text('---\nname: uca-lemma-soc\ndescription: Lemma pack skill.\n---\n', encoding='utf-8')

    class FakeSkillEP:
        name = 'uca-lemma-soc'
        group = 'ucagent.skill_packages'

        def load(self):
            return lambda: skills_root

    monkeypatch.setattr(
        plugin_module.metadata,
        'entry_points',
        lambda group=None: [FakeSkillEP()] if group == 'ucagent.skill_packages' else [],
    )
    assert collect_plugin_resources([loaded], selected, include_package_skills=False) == ([], [])
    assert collect_plugin_resources([loaded], selected) == ([], [('demo', skills_root)])

    bad_link = skill_md.with_name('link.md')
    bad_link.symlink_to(config)
    with pytest.raises(PluginError, match='Unexpected symlink'):
        collect_plugin_resources([loaded], selected)


def test_plugin_skill_roots_cannot_overwrite_the_same_runtime_target(
    tmp_path: Path,
) -> None:
    """Plugin and workflow Skill roots must not silently overwrite one target Skill."""

    roots = []
    for root_name in ("base-skills", "workflow-skills"):
        skill_root = tmp_path / root_name
        skill = skill_root / "sample-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: sample-skill\ndescription: Sample guidance.\n---\n",
            encoding="utf-8",
        )
        roots.append(skill_root)
    config = tmp_path / "workflow.yaml"
    config.write_text('template: ""\n', encoding="utf-8")
    plugin = validate_plugin(
        Plugin(
            "skill-conflict",
            "1.0.0",
            "Conflicting Skill roots.",
            tmp_path,
            skill_paths=(roots[0],),
            workflows=(
                PluginWorkflow("sample", config, skill_paths=(roots[1],)),
            ),
        ),
        check_dependencies=False,
    )
    loaded = LoadedPlugin(plugin, "skill-conflict", "test")

    with pytest.raises(PluginError, match="Skill target conflicts"):
        collect_plugin_resources([loaded], (loaded, plugin.workflows[0]))


def test_tool_factories_receive_plugin_root_and_enforce_unique_uctools(
    tmp_path: Path,
) -> None:
    """Tool creation must bind each root and reject invalid or duplicate results."""

    roots = [tmp_path / "one", tmp_path / "two"]
    for root in roots:
        root.mkdir()
    observed_roots = []

    def factory(context: PluginContext) -> _TestTool:
        """Record the plugin-specific root and return a valid tool."""

        observed_roots.append(context.plugin_root)
        return _TestTool()

    first = LoadedPlugin(
        Plugin("first", "1.0.0", "First plugin.", roots[0], (factory,)),
        "first",
        "first",
    )
    tools = create_plugin_tools([first], _context(tmp_path))
    assert [tool.name for tool in tools] == ["TestPluginTool"]
    assert observed_roots == [roots[0]]

    invalid = LoadedPlugin(
        Plugin("invalid", "1.0.0", "Invalid plugin.", roots[1], (lambda ctx: object(),)),
        "invalid",
        "invalid",
    )
    with pytest.raises(PluginError, match="UCTool"):
        create_plugin_tools([invalid], _context(tmp_path))

    second = LoadedPlugin(
        Plugin("second", "1.0.0", "Second plugin.", roots[1], (factory,)),
        "second",
        "second",
    )
    with pytest.raises(PluginError, match="Duplicate plugin tool name"):
        create_plugin_tools([first, second], _context(tmp_path))


def test_tool_factories_receive_resolved_dut_name(tmp_path: Path) -> None:
    """Tool creation must forward the resolved DUT name to every factory."""

    observed = []

    def factory(context: PluginContext) -> _TestTool:
        """Record the per-plugin DUT name and return a valid tool."""

        observed.append(context.dut_name)
        return _TestTool()

    root = tmp_path / "plugin"
    root.mkdir()
    loaded = LoadedPlugin(
        Plugin("dut", "1.0.0", "DUT plugin.", root, (factory,)),
        "dut",
        "dut",
    )
    tools = create_plugin_tools([loaded], _context(tmp_path, dut_name="Adder"))
    assert [tool.name for tool in tools] == ["TestPluginTool"]
    assert observed == ["Adder"]


def test_duplicate_plugin_selection_is_rejected(tmp_path: Path) -> None:
    """Selecting the same plugin through a path and configured ID must fail clearly."""

    project = tmp_path / "plugin"
    _write_local_plugin(project)
    with pytest.raises(PluginError, match="selected more than once"):
        load_plugins(
            [str(project), "sample-plugin"],
            search_paths=[tmp_path],
            check_dependencies=False,
        )


def test_installed_entry_point_is_discovered_and_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An installed distribution entry point must load directly by stable plugin ID."""

    root = tmp_path / "installed"
    root.mkdir()
    descriptor = Plugin(
        name="installed-plugin",
        version="1.0.0",
        description="Installed entry point plugin.",
        root=root,
    )

    class FakeEntryPoint:
        """Model the importlib metadata surface consumed by the loader."""

        name = "installed-plugin"
        value = "installed_plugin.provider:get_plugin"
        dist = SimpleNamespace(name="ucagent-installed-plugin")

        @staticmethod
        def load():
            """Return the installed plugin provider."""

            return lambda: descriptor

    monkeypatch.setattr(plugin_module, "_entry_points", lambda: [FakeEntryPoint()])

    assert available_plugin_names() == ["installed-plugin"]
    loaded = load_plugin("installed-plugin", check_dependencies=False)
    assert loaded.plugin.name == "installed-plugin"
    assert loaded.source == "ucagent-installed-plugin"


def test_cli_discovers_plugin_id_from_configured_collection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The layered config search path must drive CLI listing and validation by ID."""

    collection = tmp_path / "plugins"
    project = collection / "DesignPlugin"
    _write_local_plugin(project)
    provider = project / "src/sample_plugin/provider.py"
    provider.write_text(provider.read_text().replace(
        '"Temporary plugin."', repr("Plugin overview\n\t" + "x" * 100),
    ) + '\nprint("Provider imported")\n')
    config = tmp_path / "config.yaml"
    config.write_text(
        "plugin:\n"
        "  search_paths:\n"
        f'    - "{collection}"\n',
        encoding="utf-8",
    )

    app_project = collection / "SampleApp"
    _write_local_app(app_project)
    broken = collection / "Broken"
    _write_local_plugin(broken, plugin_name="broken-extension", package_name="broken_extension")
    (broken / "src/broken_extension/provider.py").unlink()

    run(["plugins", "--config", str(config)])
    listed = capsys.readouterr()
    extensions = {name: (kind, description) for name, kind, description in (
        line.split("\t") for line in listed.out.splitlines()
    )}
    assert extensions["sample-app"] == ("application", "Temporary plugin.")
    assert extensions["sample-plugin"] == ("plugin", "Plugin overview " + "x" * 61 + "...")
    assert "Provider imported" in listed.err
    assert "Cannot inspect 'broken-extension'" in listed.err

    run(["apps", "--config", str(config)])
    applications = capsys.readouterr().out.splitlines()
    assert "sample-app\tapplication\tTemporary plugin." in applications
    assert all(line.split("\t")[1] == "application" for line in applications)

    from ucagent.interfaces.cli.arguments import get_args

    args = get_args(["run", "--app", "sample-app:analyze", "--root", str(tmp_path), "DUT", "--config", str(config)])
    assert args.applications == ["sample-app:analyze"]
    args = get_args(["run", "--app", "sample-app", "--root", str(tmp_path), "DUT", "--config", str(config)])
    assert args.applications == ["sample-app"]
    args = get_args(["run", "--root", "sample-plugin", "DUT", "--config", str(config)])
    assert args.applications is None and args.workspace == "sample-plugin"

    with mock.patch(
        "sys.argv",
        [
            "ucagent", "plugin", "validate", "sample-plugin", "--config", str(config),
        ],
    ):
        run()
    output = capsys.readouterr().out
    json_start = output.rfind("[\n  {")
    assert json_start >= 0
    payload = json.loads(output[json_start:])
    assert payload[0]["name"] == "sample-plugin"
    assert payload[0]["kind"] == "plugin"
    assert payload[0]["default_workflow"] is None
    assert payload[0]["launch_hooks"] == []


@pytest.fixture
def launch_extensions(tmp_path, monkeypatch):
    """Load both kinds from configured local projects and attach test callbacks."""
    collection = tmp_path / "extensions"
    workflow = _write_local_app(collection / "Application")
    _write_local_plugin(collection / "Plugin")
    config = tmp_path / "config.yaml"
    config.write_text(f'plugin:\n  search_paths:\n    - "{collection}"\n')

    def set_hooks(module, **callbacks):
        """Set callbacks that the provider will return on its next load."""
        provider = importlib.import_module(module + ".provider")
        descriptor = provider.get_plugin()
        monkeypatch.setattr(provider, "get_plugin", lambda: replace(
            descriptor, launch_hooks=PluginLaunchHooks(**callbacks), config_sections=("probe",),
        ))

    for name in ("sample-app", "sample-plugin"):
        load_plugin(name, search_paths=[collection], check_dependencies=False)
    return config, workflow, set_hooks


def test_extension_help_runs_only_on_request(launch_extensions, capsys):
    """Help callbacks run only for their selected extension and on demand."""
    config, _, set_hooks = launch_extensions
    app_help = mock.Mock(return_value="Application help with a literal 100% value.")
    plugin_help = mock.Mock(return_value="Plugin-specific help.")
    startup = mock.Mock()
    set_hooks("sample_app", cli_help=app_help, before_launch=startup)
    set_hooks("sample_plugin", cli_help=plugin_help, before_launch=startup)

    run(["plugins", "--config", str(config)])
    app_help.assert_not_called()
    plugin_help.assert_not_called()
    capsys.readouterr()

    with pytest.raises(SystemExit) as exc:
        run(["run", "--app", "sample-app", "--config", str(config), "--help"])
    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert "usage: ucagent run" in output
    assert "Application help with a literal 100% value." in output
    app_help.assert_called_once_with()
    plugin_help.assert_not_called()

    assert run(["plugin", "show", "sample-plugin", "--config", str(config)]) is True
    assert "sample-plugin (plugin)\nTemporary plugin.\n\nPlugin-specific help." in capsys.readouterr().out
    plugin_help.assert_called_once_with()
    startup.assert_not_called()


@pytest.mark.parametrize("exit_code", [None, 0, 7])
def test_launch_hook_receives_resolved_config_and_controls_startup(
    launch_extensions, tmp_path, monkeypatch, exit_code, local_worker,
):
    """Check merged values, activation order, and the CLI's exit contract."""
    from ucagent.launcher.entry import main

    config, workflow, set_hooks = launch_extensions
    workflow.write_text(
        'stage: []\nprobe:\n  mode: workflow\n  label: "$(UCAGENT_TEST_HOOK_LABEL: default)"\n'
        '  location: "{WORKSPACE}/{OUT}"\n'
    )
    config.write_text(config.read_text() + "probe:\n  mode: config\n")
    workspace = tmp_path / "workspace"
    (workspace / "Adder").mkdir(parents=True)
    (workspace / ".ucagent").mkdir()
    (workspace / ".ucagent/setting.yaml").write_text("probe:\n  mode: workspace\n")
    monkeypatch.setenv("UCAGENT_TEST_HOOK_LABEL", "from-env")
    observed = []

    def inspect(context):
        """Check the resolved launch context supplied to the plugin."""
        observed.append("plugin")
        expected_workspace = workspace / "task-1@Adder@sample-app@analyze"
        assert context.workspace == expected_workspace.resolve()
        assert context.dut_name == "Adder"
        assert context.plugin_root.name == "sample_plugin"
        assert context.workflow == "sample-app:analyze"
        assert context.cfg.get_value("probe.mode") == "override"
        assert context.cfg.get_value("probe.label") == "from-env"
        assert context.cfg.get_value("probe.location") == str(expected_workspace.resolve() / "reports")

    def start(context):
        """Determine whether the application takes over this launch."""
        observed.append("application")
        assert context.plugin_root == workflow.parent.resolve()
        assert context.output_dir == "reports"
        return exit_code

    help_hook = mock.Mock()
    set_hooks("sample_plugin", before_launch=inspect)
    set_hooks("sample_app", before_launch=start, cli_help=help_hook)
    argv = [
        "run", "--app", "sample-app", str(workspace / "Adder"), "--root", str(workspace), "--dut", "Adder", "--config", str(config), "--plugin", "sample-plugin",
        "--backend", "langchain", "--output", "reports", "--override", "probe.mode=override",
    ]
    with mock.patch("ucagent.core.agent.execution.VerifyAgent", side_effect=RuntimeError("Agent reached")) as factory:
        if exit_code is None:
            with pytest.raises(RuntimeError, match="Agent reached"):
                run(argv)
            factory.assert_called_once()
        else:
            monkeypatch.setattr(sys, "argv", ["ucagent", *argv])
            with pytest.raises(SystemExit) as exc:
                main()
            assert exc.value.code == exit_code
            factory.assert_not_called()
    assert observed == ["plugin", "application"]
    help_hook.assert_not_called()


@pytest.mark.parametrize("outcome, managed", [(0, False), (True, False), (RuntimeError("hook exception"), False), (0, True)])
def test_launch_hook_releases_task_lease(launch_extensions, tmp_path, outcome, managed):
    """A stopped or failed launch releases its workspace and skips later hooks."""
    from ucagent.launcher.launch import run_application
    from ucagent.launcher.plan import LaunchRequest

    config, _, set_hooks = launch_extensions
    workspaces = []

    def hook(context):
        """Confirm the task workspace exists before stopping startup."""
        assert (context.workspace / ".ucagent/workspace.json").is_file()
        workspaces.append(context.workspace)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    application_hook = mock.Mock()
    set_hooks("sample_plugin", before_launch=hook)
    set_hooks("sample_app", before_launch=application_hook)
    overrides = {"common.agent.backend.key_name": "langchain"}
    if managed:
        overrides.update({"runtime_options.agent_mode": "multi", "agent_run.agent_role": "super",
                          "multi.sub.agent.backend.key_name": "langchain", "agent_run.task_id": "verify", "agent_run.result_path": str(tmp_path / "result.json")})
    request = LaunchRequest(
        task_options={"workspace": None, "dut_name": "Adder", "config_file": str(config),
                      "cfg_override": overrides},
        applications=["sample-app"], plugin_selectors=("sample-plugin",),
        temporary_prefix="ucagent-hook-test-", create_dut=True,
    )
    if managed:
        with pytest.raises(ValueError, match="Internal Super requires its allocated task directory"):
            run_application(request)
        assert not (tmp_path / "result.json").exists()
        assert not workspaces
    else:
        from dataclasses import replace
        from master_workspace_fixture import allocated_launch
        from ucagent.util.persistence import DirectoryLease
        from contextlib import closing
        source = tmp_path / "Adder"
        source.mkdir()
        request = allocated_launch(replace(request, task_options={**request.task_options, "workspace": str(tmp_path / "root")},
                                           source=str(source), temporary_prefix=None))
        if outcome is True:
            with pytest.raises(PluginError, match="must return None or an exit code"):
                run_application(request)
        elif isinstance(outcome, Exception):
            with pytest.raises(PluginError, match="sample-plugin.*before_launch hook failed") as exc:
                run_application(request)
            assert exc.value.__cause__ is outcome
        else:
            assert run_application(request) == outcome
        assert workspaces == [Path(request.task_options["workspace"])]
        with closing(DirectoryLease(workspaces[0] / ".ucagent/controller.lock")):
            assert (workspaces[0] / ".ucagent/workspace.json").is_file()
    application_hook.assert_not_called()


def test_config_emulation_skips_launch_hook(launch_extensions):
    """Config emulation reaches the normal Agent checks with launch hooks idle."""
    config, _, set_hooks = launch_extensions
    startup = mock.Mock()
    set_hooks("sample_app", before_launch=startup)
    with mock.patch("ucagent.core.agent.execution.VerifyAgent", side_effect=RuntimeError("Agent reached")) as factory:
        with pytest.raises(RuntimeError, match="Agent reached"):
            run(["config", "test", str(config), "--override", 'applications=["sample-app:analyze"]', "--override", "single.agent.backend.key_name=langchain"])
    assert [item.plugin.name for item in factory.call_args.kwargs["plugins"]] == ["dvspec", "sample-app"]
    startup.assert_not_called()


@pytest.mark.parametrize("default", ["missing", "sample:review", "", 1, []])
def test_plugin_rejects_invalid_default_workflow(tmp_path, default):
    """Only an unqualified name declared by the application is accepted."""
    config = tmp_path / "review.yaml"
    config.write_text("stage: []\n")
    plugin = Plugin("sample", "1.0", "Sample application.", tmp_path,
                    workflows=(PluginWorkflow("review", config),), default_workflow=default)
    with pytest.raises(PluginError, match="default_workflow must name one of its own workflows"):
        validate_plugin(plugin, check_dependencies=False)
    with pytest.raises(PluginError, match="declared workflows: \\[\\]"):
        validate_plugin(replace(plugin, workflows=(), default_workflow="review"), check_dependencies=False)


@pytest.mark.parametrize("declared, selector, expected", [
    ("review", [], "review"),
    ("review", ["--app", "sample-app:analyze"], "analyze"),
    (None, [], "sample-app"),
])
def test_application_default_workflow_in_launch_and_preparation(tmp_path, monkeypatch, declared, selector, expected, local_worker):
    """Use the same workflow for CLI startup and workspace preparation."""
    project = tmp_path / "application"
    config = _write_local_app(project)
    load_plugin(str(project), check_dependencies=False)
    provider = importlib.import_module("sample_app.provider")
    original = provider.get_plugin()

    def prepare(context):
        """Write the selected workflow's distinct fixture identity."""
        (context.workspace / "workflow.txt").write_text(expected)

    config.with_name("review.yaml").write_text("stage: []\n")
    config.with_name("entry.yaml").write_text("stage: []\n")
    # A preparation hook on only the expected workflow makes a wrong selection observable.
    workflows = tuple(
        PluginWorkflow(name, path, prepare_workspace=prepare if name == expected else None)
        for name, path in (("analyze", config), ("sample-app", config.with_name("entry.yaml")),
                           ("review", config.with_name("review.yaml")))
    )
    descriptor = replace(original, workflows=workflows, default_workflow=declared)
    monkeypatch.setattr(provider, "get_plugin", lambda: descriptor)

    loaded = load_plugin(str(project), check_dependencies=False)
    assert plugin_summary(loaded)["default_workflow"] == (declared or "sample-app")
    assert replace(loaded.plugin, workflows=workflows[::2], default_workflow=None).default_workflow_name == "analyze"

    source = tmp_path / "source"
    source.mkdir()
    workspace = tmp_path / "prepared"
    monkeypatch.setattr("ucagent.core.plugins.installed_plugin_names", lambda: ["sample-app"])
    original_load = load_plugin
    monkeypatch.setattr("ucagent.core.plugins.load_plugin", lambda name, **kw: original_load(str(project) if name == "sample-app" else name, **kw))
    chosen = "sample-app" + (":" + selector[1].split(":")[-1] if selector else "")
    from ucagent.runtime.task_workspaces import prepare_new_task
    from ucagent.core.plugins import resolve_application_selection
    _, (_, selected) = resolve_application_selection([chosen])
    workspace = prepare_new_task(workspace_root=workspace, source=source, workflow=selected, dut="Adder",
                                 workflow_ref=f"sample-app:{selected.name}")
    assert (workspace / "workflow.txt").read_text() == expected
    (workspace / "Adder").mkdir()
    with mock.patch("ucagent.core.agent.execution.VerifyAgent", side_effect=RuntimeError("Agent reached")) as factory:
        with pytest.raises(RuntimeError, match="Agent reached"):
            run(["resume", "--path", str(workspace), "--app", chosen, "--dut", "Adder", "--backend", "langchain"])
    assert factory.call_args.kwargs["applications"] == [f"sample-app:{expected}"]


def test_plugin_discovery_uses_only_search_path_overrides() -> None:
    """Workflow-owned CLI values must wait until the workflow config is loaded."""

    overrides = [
        {"design_with_ppa.rtl.language": "chisel"},
        {"plugin.search_paths": ["/plugins"]},
        {"plugin.search_paths[0]": "/other-plugins"},
        {"common.agent.backend.key_name": "opencode"},
    ]

    assert discovery_overrides(overrides) == [
        {"plugin.search_paths": ["/plugins"]},
        {"plugin.search_paths[0]": "/other-plugins"},
    ]


@pytest.mark.usefixtures("cli_runtime")
def test_workflow_ref_keeps_declared_skills_optional_when_disabled(
    tmp_path: Path,
) -> None:
    """A plugin workflow must start with ``--no-skills`` and retain its non-Skill path."""

    project = tmp_path / "WorkflowPlugin"
    _write_local_plugin(project)
    plugin_root = project / "src" / "sample_plugin"
    workflow_config = plugin_root / "workflow.yaml"
    workflow_config.write_text(
        'template: ""\nworkflow_only:\n  value: default\n', encoding="utf-8"
    )
    skills = plugin_root / "skills" / "sample-skill"
    skills.mkdir(parents=True)
    (skills / "SKILL.md").write_text(
        "---\n"
        "name: sample-skill\n"
        "description: Optional workflow guidance.\n"
        "---\n\n"
        "# Sample Skill\n",
        encoding="utf-8",
    )
    provider = project / "src" / "sample_plugin" / "provider.py"
    content = provider.read_text(encoding="utf-8")
    content = content.replace(
        "from ucagent.core.plugins import Plugin, PluginContext",
        "from ucagent.core.plugins import Plugin, PluginContext, PluginWorkflow",
    ).replace(
        "        tool_factories=(create_tools,),",
        "        tool_factories=(create_tools,),\n"
        "        config_sections=('workflow_only',),\n"
        "        workflows=(PluginWorkflow(\n"
        '            name="analyze",\n'
        '            config_file=root / "workflow.yaml",\n'
        '            skill_paths=(root / "skills",),\n'
        "        ),),",
    )
    provider.write_text(content, encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "dut").mkdir()

    with mock.patch(
        "sys.argv",
        [
            "ucagent", "run", str(workspace), "--root", str(tmp_path / "tasks"), "--dut", "dut",
            "--override",
            "plugin.search_paths=" + json.dumps([str(project)]),
            "--app",
            "sample-plugin:analyze",
            "--no-skills",
            "--override",
            "workflow_only.value=selected",
        ],
    ), mock.patch("ucagent.core.agent.execution.VerifyAgent") as verify_agent:
        run()

    kwargs = verify_agent.call_args.kwargs
    assert kwargs["config_file"] is None
    assert kwargs["workflow_config_file"] == str(workflow_config)
    assert kwargs["applications"] == ["sample-plugin:analyze"]
    assert kwargs["cfg_override"] == [
        {"plugin.search_paths": [str(project)]},
        {"workflow_only.value": "selected"},
        {"skill.enabled": False},
    ]
    assert kwargs["plugin_skill_paths"] == [
        ("sample-plugin", str(plugin_root / "skills"))
    ]


@pytest.mark.usefixtures("cli_runtime")
def test_cli_activates_plugin_level_docs_and_skills_without_a_workflow(
    tmp_path: Path,
) -> None:
    """Top-level Doc and Skill contributions must activate without selecting a workflow."""

    project = tmp_path / "ResourcePlugin"
    _write_local_plugin(project)
    plugin_root = project / "src" / "sample_plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir()
    (docs / "sample.md").write_text("# Sample Plugin\n", encoding="utf-8")
    skills = plugin_root / "skills"
    skill = skills / "sample-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\n"
        "name: sample-skill\n"
        "description: Optional plugin guidance.\n"
        "---\n\n"
        "# Sample Skill\n",
        encoding="utf-8",
    )
    provider = plugin_root / "provider.py"
    provider.write_text(
        provider.read_text(encoding="utf-8").replace(
            "        tool_factories=(create_tools,),",
            "        tool_factories=(create_tools,),\n"
            "        guide_doc_paths=(root / 'guide_doc',),\n"
            "        skill_paths=(root / 'skills',),",
        ),
        encoding="utf-8",
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = tmp_path / "task.yaml"
    config.write_text("applications: []\nstage: []\n")

    with mock.patch(
        "sys.argv",
        [
            "ucagent", "run", str(workspace), "--root", str(tmp_path / "tasks"), "--dut", "dut",
            "--plugin", str(project), "--config", str(config),
            "--override",
            "applications=[]",
            "--no-skills",
        ],
    ), mock.patch("ucagent.core.agent.execution.VerifyAgent") as verify_agent:
        run()

    kwargs = verify_agent.call_args.kwargs
    # The default workflow pointer auto-activates its owning plugin, so the
    # explicit plugin's contributions are asserted by membership.
    assert str(docs) in kwargs["plugin_guide_doc_paths"]
    assert ("sample-plugin", str(skills)) in kwargs["plugin_skill_paths"]
    assert kwargs["cfg_override"] == [{"applications": []}, {"skill.enabled": False}]


def test_verify_agent_direct_plugin_activation_copies_docs_and_optional_skills(
    tmp_path: Path,
) -> None:
    """Direct API callers must receive plugin-level resources without CLI preprocessing."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir(parents=True)
    (docs / "plugin-api.md").write_text("# Plugin API\n", encoding="utf-8")
    skills = plugin_root / "skills"
    skill = skills / "sample-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\n"
        "name: sample-skill\n"
        "description: Optional direct API guidance.\n"
        "---\n\n"
        "# Sample Skill\n",
        encoding="utf-8",
    )
    plugin = validate_plugin(
        Plugin(
            "resource-plugin",
            "1.0.0",
            "Direct API resources.",
            plugin_root,
            guide_doc_paths=(docs,),
            skill_paths=(skills,),
        ),
        check_dependencies=False,
    )
    loaded = LoadedPlugin(plugin, "resource-plugin", "test")

    def create_agent(workspace: Path, use_skill: bool) -> VerifyAgent:
        """Create a model-free agent with the selected Skill state."""

        workspace.mkdir(exist_ok=True)
        return VerifyAgent(
            workspace=str(workspace),
            dut_name="empty",
            output="output",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"guide_doc.enable": True},
                {"skill.enabled": use_skill},
                {"common.agent.langfuse.enable": False},
                {"vmanager.llm_suggestion.check_fail_refinement.enable": False},
                {"vmanager.llm_suggestion.check_pass_refinement.enable": False},
            ],
            no_embed_tools=True,
            no_history=True,
            plugins=[loaded],
        )

    disabled_workspace = tmp_path / "disabled"
    disabled_agent = create_agent(disabled_workspace, False)
    try:
        assert (disabled_workspace / "guide_doc" / "plugin-api.md").is_file()
        assert not (
            disabled_workspace
            / ".ucagent"
            / "skills"
            / "ext"
            / "resource-plugin"
        ).exists()
    finally:
        _close_agent(disabled_agent)

    (docs / "plugin-api.md").write_text(
        "# Updated Plugin API\n", encoding="utf-8"
    )
    refreshed_agent = create_agent(disabled_workspace, False)
    try:
        assert (
            disabled_workspace / "guide_doc" / "plugin-api.md"
        ).read_text(encoding="utf-8") == "# Updated Plugin API\n"
    finally:
        _close_agent(refreshed_agent)

    enabled_workspace = tmp_path / "enabled"
    enabled_agent = create_agent(enabled_workspace, True)
    try:
        assert (
            enabled_workspace
            / ".ucagent"
            / "skills"
            / "ext"
            / "resource-plugin"
            / "sample-skill"
            / "SKILL.md"
        ).is_file()
    finally:
        _close_agent(enabled_agent)


def test_verify_agent_refreshes_plugin_docs_after_interrupted_run(
    tmp_path: Path,
) -> None:
    """Startup must recover guide_doc permissions left by an unclean exit."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir(parents=True)
    plugin_doc = docs / "plugin-api.md"
    plugin_doc.write_text("# First Plugin API\n", encoding="utf-8")
    plugin = validate_plugin(
        Plugin(
            "restart-doc-plugin",
            "1.0.0",
            "Restart-safe runtime documents.",
            plugin_root,
            guide_doc_paths=(docs,),
        ),
        check_dependencies=False,
    )
    loaded = LoadedPlugin(plugin, "restart-doc-plugin", "test")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def create_agent() -> VerifyAgent:
        """Create one model-free agent over the shared restart workspace."""

        return VerifyAgent(
            workspace=str(workspace),
            dut_name="empty",
            output="output",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"guide_doc.enable": True},
                {"skill.enabled": False},
                {"common.agent.langfuse.enable": False},
                {"vmanager.llm_suggestion.check_fail_refinement.enable": False},
                {"vmanager.llm_suggestion.check_pass_refinement.enable": False},
            ],
            no_embed_tools=True,
            no_history=True,
            plugins=[loaded],
        )

    first_agent = create_agent()
    second_agent = None
    try:
        runtime_doc = workspace / "guide_doc" / "plugin-api.md"
        runtime_doc.chmod(0o444)
        (workspace / "guide_doc").chmod(0o555)
        plugin_doc.write_text("# Updated Plugin API\n", encoding="utf-8")

        second_agent = create_agent()

        assert runtime_doc.read_text(encoding="utf-8") == "# Updated Plugin API\n"
    finally:
        if second_agent is not None:
            _close_agent(second_agent)
        _close_agent(first_agent)


def test_verify_agent_rejects_plugin_doc_conflicting_with_base_runtime_doc(
    tmp_path: Path,
) -> None:
    """Plugin document refresh must not permit overriding a core guide_doc."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir(parents=True)
    (docs / "api.md").write_text(
        "# Conflicting API Contract\n", encoding="utf-8"
    )
    plugin = validate_plugin(
        Plugin(
            "doc-conflict-plugin",
            "1.0.0",
            "Conflicting Doc contribution.",
            plugin_root,
            guide_doc_paths=(docs,),
        ),
        check_dependencies=False,
    )
    # The core language defaults ship no documents anymore; supply the base
    # runtime document through the caller-provided guide_doc_path.
    core_docs = tmp_path / "core_docs"
    core_docs.mkdir()
    (core_docs / "api.md").write_text(
        "# Core API Contract\n", encoding="utf-8"
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(ValueError, match="base runtime document"):
        VerifyAgent(
            workspace=str(workspace),
            dut_name="empty",
            output="output",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            guide_doc_path=[str(core_docs)],
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"guide_doc.enable": True},
            ],
            no_embed_tools=True,
            no_history=True,
            plugins=[LoadedPlugin(plugin, "doc-conflict-plugin", "test")],
        )


def test_verify_agent_composes_core_and_plugin_guide_docs_by_policy(
    tmp_path: Path,
) -> None:
    """A workflow policy must retain, override, and omit exact core documents."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir(parents=True)
    replacement = "\n# Plugin API Contract\n"
    (docs / "api.md").write_text(replacement, encoding="utf-8")
    (docs / "plugin_only.md").write_text(
        "\n# Plugin Only\n", encoding="utf-8"
    )
    plugin = validate_plugin(
        Plugin(
            "doc-policy-plugin",
            "1.0.0",
            "Guide document composition.",
            plugin_root,
            guide_doc_paths=(docs,),
        ),
        check_dependencies=False,
    )
    # The core language defaults ship no documents anymore; supply the base
    # runtime documents through the caller-provided guide_doc_path.
    core_docs = tmp_path / "core_docs"
    core_docs.mkdir()
    (core_docs / "api.md").write_text(
        "# Core API Contract\n", encoding="utf-8"
    )
    (core_docs / "analysis.md").write_text(
        "# Core Bug Analysis\n", encoding="utf-8"
    )
    (core_docs / "setup.md").write_text(
        "# Core Fixture\n", encoding="utf-8"
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="empty",
        output="output",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        guide_doc_path=[str(core_docs)],
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"guide_doc.enable": True},
            {
                "guide_doc.core_copy_policy.override": [
                    "api.md"
                ]
            },
            {"guide_doc.core_copy_policy.ignore": ["analysis.md"]},
            {"common.agent.langfuse.enable": False},
        ],
        no_embed_tools=True,
        no_history=True,
        plugins=[LoadedPlugin(plugin, "doc-policy-plugin", "test")],
    )
    try:
        runtime_docs = workspace / "guide_doc"
        assert (runtime_docs / "api.md").read_text(
            encoding="utf-8"
        ) == replacement
        assert not (runtime_docs / "analysis.md").exists()
        assert (runtime_docs / "setup.md").is_file()
        assert (runtime_docs / "plugin_only.md").is_file()
    finally:
        _close_agent(agent)


def test_verify_agent_filters_plugin_guide_docs_after_template_resolution(
    tmp_path: Path,
) -> None:
    """A workflow may expose only the guide_doc selected by resolved config."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir(parents=True)
    (docs / "coding_standard_verilog.md").write_text(
        "\n# Verilog\n", encoding="utf-8"
    )
    (docs / "coding_standard_chisel.md").write_text(
        "\n# Chisel\n", encoding="utf-8"
    )
    plugin = validate_plugin(
        Plugin(
            "filtered-doc-plugin",
            "1.0.0",
            "Selected runtime guide documents.",
            plugin_root,
            guide_doc_paths=(docs,),
        ),
        check_dependencies=False,
    )
    workspace = tmp_path / "workspace"
    runtime_docs = workspace / "guide_doc"
    runtime_docs.mkdir(parents=True)
    (runtime_docs / "coding_standard_verilog.md").write_text(
        "stale\n", encoding="utf-8"
    )
    # The core language defaults ship no documents anymore; supply the base
    # runtime document through the caller-provided guide_doc_path.
    core_docs = tmp_path / "core_docs"
    core_docs.mkdir()
    (core_docs / "setup.md").write_text(
        "# Core Fixture\n", encoding="utf-8"
    )
    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="empty",
        output="output",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        guide_doc_path=[str(core_docs)],
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"guide_doc.enable": True},
            {
                "guide_doc.plugin_copy_policy": {
                    "default_action": "ignore",
                    "retain": ["coding_standard_chisel.md"],
                    "ignore": ["coding_standard_verilog.md"],
                }
            },
            {"common.agent.langfuse.enable": False},
        ],
        no_embed_tools=True,
        no_history=True,
        plugins=[LoadedPlugin(plugin, "filtered-doc-plugin", "test")],
    )
    try:
        assert (runtime_docs / "coding_standard_chisel.md").is_file()
        assert not (runtime_docs / "coding_standard_verilog.md").exists()
        assert (runtime_docs / "setup.md").is_file()
    finally:
        _close_agent(agent)


def test_verify_agent_rejects_plugin_doc_symlink_parent(
    tmp_path: Path,
) -> None:
    """A nested plugin document must not follow a workspace symlink."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc" / "nested"
    docs.mkdir(parents=True)
    (docs / "plugin.md").write_text("\n# Plugin\n", encoding="utf-8")
    plugin = validate_plugin(
        Plugin(
            "nested-doc-plugin",
            "1.0.0",
            "Nested Guide document contribution.",
            plugin_root,
            guide_doc_paths=(plugin_root / "guide_doc",),
        ),
        check_dependencies=False,
    )
    workspace = tmp_path / "workspace"
    runtime_docs = workspace / "guide_doc"
    runtime_docs.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (runtime_docs / "nested").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="must not contain symbolic links"):
        VerifyAgent(
            workspace=str(workspace),
            dut_name="empty",
            output="output",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"guide_doc.enable": True},
                {"common.agent.langfuse.enable": False},
            ],
            no_embed_tools=True,
            no_history=True,
            plugins=[LoadedPlugin(plugin, "nested-doc-plugin", "test")],
        )
    assert not (outside / "plugin.md").exists()


def test_verify_agent_rejects_doc_contribution_when_runtime_docs_are_disabled(
    tmp_path: Path,
) -> None:
    """Doc-only plugins must fail clearly in modes that disable runtime guide_doc."""

    plugin_root = tmp_path / "plugin"
    docs = plugin_root / "guide_doc"
    docs.mkdir(parents=True)
    (docs / "plugin.md").write_text("# Plugin\n", encoding="utf-8")
    plugin = validate_plugin(
        Plugin(
            "doc-plugin",
            "1.0.0",
            "Doc contribution.",
            plugin_root,
            guide_doc_paths=(docs,),
        ),
        check_dependencies=False,
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    with pytest.raises(ValueError, match="guide_doc.enable"):
        VerifyAgent(
            workspace=str(workspace),
            dut_name="empty",
            output="output",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[{"common.agent.backend.key_name": "langchain"}],
            no_embed_tools=True,
            no_history=True,
            plugins=[LoadedPlugin(plugin, "doc-plugin", "test")],
        )


def test_verify_agent_allows_protected_template_file_inside_render_target(
    tmp_path: Path,
) -> None:
    """One template-rendered file may protect itself inside the render target."""

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template_root = tmp_path / "templates"
    template = template_root / "managed"
    template.mkdir(parents=True)
    (template / "generated.txt").write_text("generated\n", encoding="utf-8")
    (template / "locked.py").write_text("managed = True\n", encoding="utf-8")

    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="dut",
        output="out",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"template": "managed"},
            {"un_write_dirs": ["out/locked.py"]},
        ],
        template_dir=str(template_root),
        template_target="{OUT}",
        no_embed_tools=True,
        no_history=True,
    )
    assert (workspace / "out" / "generated.txt").read_text(
        encoding="utf-8"
    ) == "generated\n"
    locked = workspace / "out" / "locked.py"
    assert locked.read_text(encoding="utf-8") == "managed = True\n"
    assert not (locked.stat().st_mode & 0o200), "rendered file must be read-only"
    ok, reason = _is_file_writeable(
        "out/locked.py", un_write_dirs=["out/locked.py"]
    )
    assert ok is False, reason
    del agent


def test_verify_agent_rejects_protected_directory_inside_render_target(
    tmp_path: Path,
) -> None:
    """Directory-level read-only protection inside a render target stays invalid."""

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template_root = tmp_path / "templates"
    template = template_root / "blocked"
    template.mkdir(parents=True)
    (template / "generated.txt").write_text("generated\n", encoding="utf-8")

    with pytest.raises(ValueError, match="read-only path"):
        VerifyAgent(
            workspace=str(workspace),
            dut_name="dut",
            output="out",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"template": "blocked"},
                {"un_write_dirs": ["out/ro_dir"]},
            ],
            template_dir=str(template_root),
            template_target="{OUT}",
            no_embed_tools=True,
            no_history=True,
        )


def test_verify_agent_rejects_template_target_overlapping_read_only_input(
    tmp_path: Path,
) -> None:
    """Workflow templates must never render into or above the read-only DUT tree."""

    workspace = tmp_path / "workspace"
    dut = workspace / "dut"
    dut.mkdir(parents=True)
    readme = dut / "README.md"
    readme.write_text("immutable input\n", encoding="utf-8")
    template_root = tmp_path / "templates"
    template = template_root / "blocked"
    template.mkdir(parents=True)
    (template / "generated.txt").write_text("generated\n", encoding="utf-8")

    with pytest.raises(ValueError, match="read-only path"):
        VerifyAgent(
            workspace=str(workspace),
            dut_name="dut",
            output="dut",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"template": "blocked"},
                {"un_write_dirs": ["dut"]},
            ],
            template_dir=str(template_root),
            template_target="{OUT}",
            no_embed_tools=True,
            no_history=True,
        )
    assert readme.read_text(encoding="utf-8") == "immutable input\n"
    assert not (dut / "generated.txt").exists()


def test_verify_agent_rejects_wildcard_read_only_pattern_overlapping_render_target(
    tmp_path: Path,
) -> None:
    """Wildcard no-write entries that can cover the render target stay invalid."""

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template_root = tmp_path / "templates"
    template = template_root / "blocked"
    template.mkdir(parents=True)
    (template / "generated.txt").write_text("generated\n", encoding="utf-8")

    with pytest.raises(ValueError, match="read-only path"):
        VerifyAgent(
            workspace=str(workspace),
            dut_name="dut",
            output="out",
            config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
            cfg_override=[
                {"common.agent.backend.key_name": "langchain"},
                {"template": "blocked"},
                {"un_write_dirs": ["out/*.py"]},
            ],
            template_dir=str(template_root),
            template_target="{OUT}",
            no_embed_tools=True,
            no_history=True,
        )


def test_verify_agent_accepts_wildcard_read_only_pattern_away_from_render_target(
    tmp_path: Path,
) -> None:
    """Wildcard no-write entries outside the render target keep the render working."""

    workspace = tmp_path / "workspace"
    dut = workspace / "dut"
    dut.mkdir(parents=True)
    (dut / "top.v").write_text("module top();\n", encoding="utf-8")
    template_root = tmp_path / "templates"
    template = template_root / "managed"
    template.mkdir(parents=True)
    (template / "generated.txt").write_text("generated\n", encoding="utf-8")

    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="dut",
        output="out",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"template": "managed"},
            {"un_write_dirs": ["dut/*.v"]},
        ],
        template_dir=str(template_root),
        template_target="{OUT}",
        no_embed_tools=True,
        no_history=True,
    )
    assert (workspace / "out" / "generated.txt").read_text(
        encoding="utf-8"
    ) == "generated\n"
    top = dut / "top.v"
    assert not (top.stat().st_mode & 0o200), "matched source file must be read-only"
    ok, reason = _is_file_writeable("dut/top.v", un_write_dirs=["dut/*.v"])
    assert ok is False, reason
    del agent


def test_verify_agent_write_dirs_carve_out_protected_tree(tmp_path: Path) -> None:
    """Deeper write_dirs entries keep carved paths writable inside a no-write tree."""

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    dut = workspace / "dut"
    dut.mkdir()
    (dut / "spec.md").write_text("spec\n", encoding="utf-8")
    (dut / "top.v").write_text("module top();\n", encoding="utf-8")
    db = dut / "dut.db"
    db.mkdir()
    (db / "state.log").write_text("log\n", encoding="utf-8")
    template_root = tmp_path / "templates"
    template = template_root / "managed"
    template.mkdir(parents=True)
    (template / "generated.txt").write_text("generated\n", encoding="utf-8")

    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="dut",
        output="out",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"template": "managed"},
            {"un_write_dirs": ["dut"]},
            {"write_dirs": ["out", "dut/*.md", "dut/dut.db"]},
        ],
        template_dir=str(template_root),
        template_target="{OUT}",
        no_embed_tools=True,
        no_history=True,
    )

    assert (dut / "spec.md").stat().st_mode & 0o200, "carved md file must stay writable"
    assert (db / "state.log").stat().st_mode & 0o200, "carved subtree must stay writable"
    assert not (dut / "top.v").stat().st_mode & 0o200, "sibling must be read-only"
    ok, reason = _is_file_writeable(
        "dut/spec.md",
        un_write_dirs=["dut"],
        write_dirs=["out", "dut/*.md", "dut/dut.db"],
    )
    assert ok is True, reason
    ok, reason = _is_file_writeable(
        "dut/top.v",
        un_write_dirs=["dut"],
        write_dirs=["out", "dut/*.md", "dut/dut.db"],
    )
    assert ok is False, reason
    del agent


def test_verify_agent_renders_resolved_template_override_values(
    tmp_path: Path,
) -> None:
    """Workflow template variables must control both paths and file content."""

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template_root = tmp_path / "templates"
    template = template_root / "language"
    template.mkdir(parents=True)
    (template / "{{SOURCE_FILE}}").write_text(
        "language={{SOURCE_LANGUAGE}} dut={{DUT}}\n", encoding="utf-8"
    )

    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="VectorUnit",
        output="generated",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"template": "language"},
            {"template_overwrite.SOURCE_FILE": "{DUT}.scala"},
            {"template_overwrite.SOURCE_LANGUAGE": "chisel"},
        ],
        template_dir=str(template_root),
        template_target="{OUT}",
        no_embed_tools=True,
        no_history=True,
    )
    try:
        assert (workspace / "generated" / "VectorUnit.scala").read_text(
            encoding="utf-8"
        ) == "language=chisel dut=VectorUnit\n"
    finally:
        _close_agent(agent)


def test_verify_agent_renders_dynamic_workflow_template_context(
    tmp_path: Path,
) -> None:
    """A selected workflow may derive template values from the final resolved config."""

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template_root = tmp_path / "templates"
    template = template_root / "language"
    template.mkdir(parents=True)
    (template / "{{SOURCE_FILE}}").write_text(
        "{{SOURCE_BODY}}", encoding="utf-8"
    )
    workflow_config = tmp_path / "workflow.yaml"
    workflow_config.write_text(
        "runtime_options:\n  source_language: chisel\n", encoding="utf-8"
    )

    def template_context(cfg, base_context):
        """Select a source scaffold from the final language option."""

        language = cfg.get_value("runtime_options.source_language")
        return {
            "SOURCE_FILE": f"{base_context['DUT']}.scala",
            "SOURCE_BODY": f"language={language}\n",
        }

    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="VectorUnit",
        output="generated",
        config_file=str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        cfg_override=[
            {"common.agent.backend.key_name": "langchain"},
            {"template": "language"},
        ],
        workflow_config_file=str(workflow_config),
        template_dir=str(template_root),
        template_target="{OUT}",
        template_context_factory=template_context,
        no_embed_tools=True,
        no_history=True,
    )
    try:
        assert (workspace / "generated" / "VectorUnit.scala").read_text(
            encoding="utf-8"
        ) == "language=chisel\n"
    finally:
        _close_agent(agent)


def test_design_with_ppa_local_plugin_creates_mcp_compatible_tool(tmp_path: Path) -> None:
    """The shipped DesignWithPPA project must load, locate assets, and convert to MCP."""

    repository = Path(__file__).resolve().parent.parent
    project = repository / "ucagent" / "applications" / "DesignWithPPA"
    # Resource discovery and MCP schemas do not execute the external PPA tools.
    loaded = load_plugin(str(project), check_dependencies=False)
    tools = create_plugin_tools([loaded], _context(tmp_path))

    assert loaded.plugin.name == "design-with-ppa"
    assert plugin_summary(loaded)["tool_factories"] == 1
    assert [tool.name for tool in tools] == ["AnalyzePPA", "RunDesignConsistency", "InspectDesignWaveform"]
    assert tools[0].analysis_identity()["pdk"]["files"]["liberty"][0]["path"] == (
        "bundled:asap7sc7p5t_28_RVT_TT_nldm_merged.lib"
    )
    parameters = to_mcp_tool(tools[0]).parameters
    rtl_schema = parameters["properties"]["rtl_files"]
    assert rtl_schema["anyOf"][0] == {"items": {"type": "string"}, "type": "array"}
    waveform_schema = parameters["properties"]["waveform_files"]
    assert waveform_schema["anyOf"][0] == {"items": {"type": "string"}, "type": "array"}
    consistency_parameters = to_mcp_tool(tools[1]).parameters
    assert consistency_parameters["properties"]["test_dir"]["default"] == "{OUT}/tests"
    assert consistency_parameters["properties"]["test_glob"]["default"] == "{OUT}/tests/test_{DUT}_*.py"
    assert to_mcp_tool(tools[2]).parameters["required"] == ["waveform"]

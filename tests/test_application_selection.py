"""Application composition chooses one workflow without depending on argument order."""
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin, Plugin, PluginError, PluginWorkflow, resolve_application_selection
from ucagent.interfaces.cli.arguments import get_args


@pytest.fixture
def applications(tmp_path, monkeypatch):
    """Provide two apps with colliding workflow names and distinct private resources."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    result = []
    for name in ("alpha", "beta"):
        root = tmp_path / name
        root.mkdir()
        common = root / "common"
        common.mkdir()
        private = root / "private"
        private.mkdir()
        config = root / "run.yaml"
        config.write_text(yaml.safe_dump({"output": name, "stage": [], "mission": {"name": name}}))
        descriptor = Plugin(name=name, version="1.0", description=name, root=root,
                            guide_doc_paths=(common,), default_workflow="run",
                            workflows=(PluginWorkflow("run", config, guide_doc_paths=(private,)),))
        result.append(LoadedPlugin(descriptor, name, "test"))
    return result


@pytest.mark.parametrize("selectors, expected", [
    (["alpha"], "alpha"), (["alpha:run"], "alpha"),
    (["alpha:run", "beta"], "alpha"), (["beta", "alpha:run"], "alpha"),
    (["alpha", "beta:run"], "beta"), ([], None),
])
def test_one_workflow_independent_of_order(applications, selectors, expected):
    """Only an explicit selector chooses an owner when several applications are loaded."""
    loaded, selected = resolve_application_selection(selectors, applications)
    assert [item.plugin.name for item in loaded] == [value.split(":")[0] for value in selectors]
    assert (selected[0].plugin.name if selected else None) == expected
    if selected:
        assert selected[1].name == "run"


@pytest.mark.parametrize("selectors, message", [
    (["alpha", "beta"], "exactly one explicit"),
    (["alpha:run", "beta:run"], "Only one application"),
    (["alpha:"], "Invalid application selector"),
    (["alpha:run:extra"], "Invalid application selector"),
    (["alpha", "alpha:run"], "more than once"),
    (["alpha:missing"], "not found"),
    ([None], "non-empty strings"),
    ("alpha", "must be a list"),
])
def test_invalid_selection_is_actionable(applications, selectors, message):
    """Reject ambiguous, duplicate, empty and unknown workflow requests."""
    with pytest.raises(PluginError, match=message):
        resolve_application_selection(selectors, applications)


def test_plugin_cannot_be_selected_as_application(applications):
    """Extension kind is enforced instead of silently choosing a framework default."""
    plugin = replace(applications[0], plugin=replace(applications[0].plugin, workflows=(), default_workflow=None))
    with pytest.raises(PluginError, match="load it with --plugin"):
        resolve_application_selection(["alpha"], [plugin])


@pytest.mark.parametrize("selectors", [["alpha:run", "beta"], ["beta", "alpha:run"]])
def test_additional_app_does_not_activate_workflow(applications, tmp_path, selectors):
    """Additional application docs load, while its private resources and configuration do not."""
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump({"applications": ["beta"]}))
    prepared = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(config),
                                          plugins=applications, applications=selectors)
    assert prepared.workflow_ref == "alpha:run"
    assert prepared.output == "alpha"
    assert prepared.cfg.mission.name == "alpha"
    assert set(prepared.guide_doc_paths) == {str(tmp_path / "alpha/common"), str(tmp_path / "alpha/private"),
                                            str(tmp_path / "beta/common")}
    assert prepared.cfg.applications == selectors


def test_configuration_and_framework_only_selection(applications, tmp_path):
    """Configuration selectors work without CLI and an explicit empty list suppresses defaults."""
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump({"applications": ["beta", "alpha:run"]}))
    prepared = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(config), plugins=applications)
    assert prepared.workflow_ref == "alpha:run"
    empty = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(config), applications=[])
    assert empty.workflow_ref is None
    assert empty.workflow_config_file is None
    assert empty.plugins == ()


def test_prefix_and_explicit_option_normalize_equally():
    """The prefix carries no extra selection priority over the ordinary option."""
    prefix = get_args(["toffee-ut:ut", "workspace", "DUT", "--application", "formal"])
    explicit = get_args(["workspace", "DUT", "--application", "toffee-ut:ut", "--application", "formal"])
    assert prefix.applications == explicit.applications == ["toffee-ut:ut", "formal"]


def test_default_plugin_selection_is_independent_of_workflow(tmp_path, monkeypatch):
    """An application gets DVSpec by default; explicit plugin choices always win."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    default = resolve_task_configuration(tmp_path, "DUT")
    disabled = resolve_task_configuration(tmp_path, "DUT", cfg_override={"plugin.selectors": []})
    assert default.workflow_ref == disabled.workflow_ref == "toffee-ut:ut"
    assert [item.plugin.name for item in default.plugins] == ["dvspec", "toffee-ut"]
    assert [item.plugin.name for item in disabled.plugins] == ["toffee-ut"]
    assert default.guide_doc_paths == disabled.guide_doc_paths
    assert not resolve_task_configuration(tmp_path, "DUT", applications=[]).plugins
    explicit = resolve_task_configuration(tmp_path, "DUT", applications=[], cfg_override={"plugin.selectors": ["dvspec"]})
    assert [item.plugin.name for item in explicit.plugins] == ["dvspec"]


def test_removed_workflow_flag_is_rejected():
    """A second external workflow-selection interface is not retained."""
    with pytest.raises(SystemExit):
        get_args(["workspace", "DUT", "--workflow", "ut"])


@pytest.mark.parametrize("selected, expected", [(None, ["extension"]), ([], [])])
def test_plugin_config_can_be_replaced_explicitly(applications, tmp_path, monkeypatch, selected, expected):
    """Configured ordinary plugins load unless the caller replaces their selector list."""
    extension = replace(applications[1], plugin=replace(applications[1].plugin, name="extension",
                        workflows=(), default_workflow=None), selector="extension")
    monkeypatch.setattr("ucagent.core.agent.configuration.load_plugins",
                        lambda selectors, **kwargs: [extension for name in selectors if name == "extension"])
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump({"applications": ["alpha"], "plugin": {"selectors": ["extension"]}}))
    prepared = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(config),
        plugins=[applications[0]], plugin_selectors=selected)
    assert [item.plugin.name for item in prepared.plugins if item.plugin.kind == "plugin"] == expected
    assert prepared.cfg.get_value("plugin.selectors") == expected
    assert prepared.workflow_ref == "alpha:run"


def test_application_cannot_be_loaded_with_plugin_flag(tmp_path):
    """The ordinary extension interface must not activate application capabilities."""
    with pytest.raises(ValueError, match="is an application"):
        resolve_task_configuration(str(tmp_path), "DUT", applications=[], plugin_selectors=["toffee-ut"])


@pytest.mark.parametrize("arguments", [
    ["--application", "formal", "--application", "toffee-ut:ut"],
    ["formal", "--application", "toffee-ut:ut"],
    ["toffee-ut:ut", "--application", "formal"],
])
def test_explicit_application_help_uses_selected_provider(monkeypatch, capsys, arguments):
    """Help follows the selected workflow owner even when it is not first."""
    monkeypatch.setattr("ucagent.interfaces.cli.arguments.plugin_help_text", lambda app: f"HELP FOR {app.name}")
    with pytest.raises(SystemExit) as exit_info:
        get_args([*arguments, "--help"])
    assert exit_info.value.code == 0
    assert "HELP FOR toffee-ut" in capsys.readouterr().out


def test_global_preserves_initial_application_composition(applications, tmp_path):
    """Global keeps all initial extensions for its child while loading no business assets itself."""
    extension = replace(applications[1], plugin=replace(applications[1].plugin, name="extension",
                        workflows=(), default_workflow=None), selector="extension")
    prepared = resolve_task_configuration(str(tmp_path), "DUT", cfg_override={"runtime_options.agent_mode": "multi"},
        plugins=[*applications, extension], applications=["beta", "alpha:run"])
    assert prepared.initial_workflow == "alpha:run"
    assert prepared.initial_applications == ("beta", "alpha:run")
    assert prepared.initial_plugins[0] == "extension"
    assert Path(prepared.initial_plugins[1]).parts[-2:] == ("DVSpec", "ucagent-plugin.toml")
    assert prepared.plugins == ()
    assert prepared.workflow_ref is None
    assert prepared.guide_doc_paths == ()


@pytest.mark.parametrize("applications", [["toffee-ut"], ["formal", "toffee-ut:ut"]])
def test_global_configured_startup_requires_dut(tmp_path, applications):
    """Configuration-based startup has the same DUT requirement as explicit CLI selection."""
    from ucagent.interfaces.cli.options import parse_launch_options
    config = tmp_path / "launch.yaml"
    config.write_text(yaml.safe_dump({"applications": applications}))
    with pytest.raises(ValueError, match="requires a DUT"):
        parse_launch_options(get_args([str(tmp_path), "--config", str(config), "--agent-mode", "multi"]))
    request = parse_launch_options(get_args([str(tmp_path), "DUT", "--config", str(config), "--agent-mode", "multi",
                                            "--loop-msg", "Verify reset"]))
    assert request["initial_instruction"] == "Verify reset"


def test_preparation_rejects_removed_app_flag():
    """The removed --app spelling must not survive as an argparse abbreviation."""
    with pytest.raises(SystemExit):
        get_args(["prepare-workspace", "--app", "toffee-ut", "--source", "/source",
                  "--workspace", "/target", "--dut", "DUT"])


def test_retired_application_is_unavailable(tmp_path):
    """Historical UnitTest documentation cannot be selected as an application."""
    with pytest.raises(PluginError, match="unittest"):
        resolve_task_configuration(str(tmp_path), "DUT", applications=["unittest"])


@pytest.mark.parametrize("reference", [False, True])
def test_business_digest_honors_explicit_application(tmp_path, monkeypatch, reference):
    """Fingerprinting must use the same CLI-selected application as actual task startup."""
    from ucagent.core.multi_agent.global_agent.business import business_configuration_digest
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = tmp_path / "launch.yaml"
    mission = "$(ref: fragment.yaml::name)" if reference else "Review"
    config.write_text(yaml.safe_dump({"applications": ["toffee-ut:adopt"], "mission": {"name": mission}}))
    (tmp_path / "fragment.yaml").write_text("name: Review\n")
    prepared = resolve_task_configuration(str(tmp_path), "DUT", config_file=str(config),
        cfg_override={"runtime_options.agent_mode": "multi"}, applications=["toffee-ut:ut"])
    entry = prepared.global_catalog.resolve(prepared.initial_workflow)
    kwargs = dict(dut_name="DUT", template_context_factory=entry.workflow.template_context_factory,
        config_applications=prepared.global_catalog.plugins.values(), applications=prepared.initial_applications)
    before = business_configuration_digest(str(config), {}, str(tmp_path), entry.workflow.config_file, **kwargs)
    config.write_text(yaml.safe_dump({"applications": ["toffee-ut:ut"], "mission": {"name": mission}}))
    after = business_configuration_digest(str(config), {}, str(tmp_path), entry.workflow.config_file, **kwargs)
    assert before == after


def test_global_relative_plugin_source_reaches_child(tmp_path, monkeypatch):
    """Initial ordinary extensions keep their provider after changing to a task workspace."""
    from test_plugins import _write_local_plugin
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    _write_local_plugin(tmp_path / "extensions/review", plugin_name="review-ext", package_name="review_extension")
    prepared = resolve_task_configuration(str(tmp_path), "DUT",
        cfg_override={"runtime_options.agent_mode": "multi"}, applications=["toffee-ut:ut"],
        plugin_selectors=["./extensions/review"])
    child = tmp_path / "child"
    child.mkdir()
    monkeypatch.chdir(child)
    child_prepared = resolve_task_configuration(str(child), "DUT",
        applications=prepared.initial_applications, plugin_selectors=prepared.initial_plugins)
    assert any(item.plugin.name == "review-ext" for item in child_prepared.plugins)


@pytest.mark.parametrize("sources", ['[]', '{', '{"alpha": ""}'])
def test_application_source_transport_rejects_malformed_mapping(monkeypatch, sources):
    """An invalid parent source map fails explicitly rather than falling back to discovery."""
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
    monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, sources)
    with pytest.raises(PluginError, match="[Aa]pplication source"):
        resolve_application_selection(["alpha"])


def test_application_source_transport_does_not_activate_other_providers(monkeypatch):
    """Configuration-only providers stay inactive, and a mismatched selected ID is rejected."""
    import json
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
    monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, json.dumps({"formal": "missing-provider"}))
    loaded, selected = resolve_application_selection(["toffee-ut:ut"], check_dependencies=False)
    assert [item.plugin.name for item in loaded] == ["toffee-ut"]
    assert selected[0] is loaded[0]
    monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, json.dumps({"toffee-ut": "formal"}))
    with pytest.raises(PluginError, match="declares"):
        resolve_application_selection(["toffee-ut:ut"], check_dependencies=False)



def test_pinned_installed_application_ignores_child_local_collision(tmp_path, monkeypatch):
    """A parent-selected installed provider cannot be replaced by child-local discovery."""
    import json
    from types import SimpleNamespace
    from test_plugins import _write_local_app
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV

    local = tmp_path / "local"
    _write_local_app(local)
    workflow = tmp_path / "installed.yaml"
    workflow.write_text("stage: []\n")
    descriptor = Plugin("sample-app", "1.0", "Installed provider", tmp_path,
                        workflows=(PluginWorkflow("analyze", workflow),))
    entry = SimpleNamespace(name="sample-app", value="installed.provider:get_plugin", load=lambda: descriptor)
    monkeypatch.setattr("ucagent.core.plugins._entry_points", lambda: [entry])
    monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, json.dumps({"sample-app": "sample-app"}))
    loaded, selected = resolve_application_selection(["sample-app:analyze"], search_paths=[local], check_dependencies=False)
    assert loaded[0].source == "installed.provider:get_plugin"
    assert loaded[0].python_import_root is None
    assert selected[1].config_file == workflow

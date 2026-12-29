"""Verify YAML references through both the configuration loader and the launcher."""

from master_workspace_fixture import yaml_worker_args
import json

import pytest

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin, Plugin, PluginWorkflow
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.util.config import get_config
from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV, ConfigFileRender, ConfigReferenceError
from ucagent.interfaces.cli.actions import get_interaction_messages


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Prevent user and checkout configuration from affecting the test examples."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)


def test_reference_rendering_precedes_descent_and_layering(tmp_path, monkeypatch):
    """Render typed values, nested references, keys, and includes within each invocation."""
    monkeypatch.setenv("EXAMPLE_ENABLED", "true")
    (tmp_path / "parts").mkdir()
    (tmp_path / "values.yaml").write_text('value: "{DATA}"\n')
    (tmp_path / "parts/Mux.yaml").write_text("""
include: base.yaml
groups:
  group_{DUT}:
    - name: "build_{DUT}"
      desc: build
      task:
        - payload: "$(ref: ../values.yaml::value, DATA='{PORTS}')"
          cc: "{CC}"
          label: "{LABEL}"
          previous: "{PREVIOUS}"
    - name: "review_{DUT}"
      desc: review
      task: []
      output_files: ["{OUT}/{DUT}.md"]
""")
    # Environment booleans remain ordinary YAML scalars.
    (tmp_path / "parts/base.yaml").write_text('flags:\n  enabled: $(EXAMPLE_ENABLED: false)\n')
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("""
output: report
runtime_options:
  labels:
    "task_{DUT}": "{DUT}"
  flag: '$(ref: ./parts/Mux.yaml::flags.enabled)'
stage:
  - '$(expand: ./parts/{DUT}.yaml::groups.group_{DUT}, DUT=Mux, CC=123, LABEL="fast,debug=1", PREVIOUS={DUT}, PORTS=[clk, rst])'
  - '$(ref: ./parts/Mux.yaml::groups.group_{DUT}[0], DUT=Mux, CC="123", PORTS=[data])'
""")
    settings = tmp_path / "config.yaml"
    settings.write_text('stage[1].output_files[0]: "{OUT}/override.md"\n')
    (tmp_path / "Adder").mkdir()
    args = get_args([*yaml_worker_args(tmp_path, "Adder"), "--config", str(settings), "--output", "results",
                     "--override", "workflow_config_file=" + str(workflow), "--override", "stage[2].task[0].cc=7"])
    prepared, _, _ = prepare_launch(LaunchRequest(**parse_launch_options(args)))
    first, second, third = prepared.cfg.stage
    assert [first.name, second.name, third.name] == ["build_Mux", "review_Mux", "build_Mux"]
    first, third = first.task[0], third.task[0]
    assert first.cc == 123
    assert first.payload == ["clk", "rst"]
    assert first.label == "fast,debug=1"
    assert first.previous == "Adder"
    assert second.output_files[0] == "results/override.md"
    assert third.cc == 7 and third.payload == ["data"]
    assert prepared.cfg.runtime_options.flag is True and prepared.dut_name == "Adder"
    assert prepared.cfg.runtime_options.labels.as_dict() == {"task_{DUT}": "Adder"}


@pytest.mark.parametrize("provider_source", ["environment", "catalog"])
def test_cross_application_reference_uses_factory_and_does_not_activate_provider(tmp_path, monkeypatch, provider_source):
    """Read an installed-style or pinned application resource with the consumer's context."""
    assets = tmp_path / "assets"
    assets.mkdir()
    resource = assets / "resource.yaml"
    resource.write_text('groups:\n  common: [{name: "{DUT}", desc: "{CUSTOM}", task: ["example"]}]\n')
    consumer = tmp_path / "workflow.yaml"
    consumer.write_text('stage:\n  - "$(expand: shared:{RESOURCE}.yaml::groups.common)"\nworkflow_value: configured\n')
    config = tmp_path / "config.yaml"
    config.write_text("runtime_options:\n  agent_mode: multi\n")

    def context_factory(cfg, values):
        """Compute a file selector and field from the consumer's resolved settings."""
        return {"RESOURCE": "resource", "CUSTOM": f"{values['DUT']} {cfg.workflow_value}"}

    provider = LoadedPlugin(
        Plugin("shared", "1.0", "Shared workflow.", assets, workflows=(PluginWorkflow("shared", resource),),
               config_sections=("workflow_value",)),
        "/absolute/pinned/application", "test",
    )
    monkeypatch.setenv(CONFIG_APPLICATION_SOURCES_ENV, json.dumps({"shared": provider.selector}))
    calls = []

    def load(selector, **kwargs):
        """Record the path used to discover the reference provider."""
        calls.append((selector, kwargs["check_dependencies"]))
        return provider

    monkeypatch.setattr("ucagent.core.agent.configuration.load_plugin", load)
    prepared = resolve_task_configuration(tmp_path, "Adder", config_file=config,
                                          workflow_config_file=str(consumer), template_context_factory=context_factory,
                                          config_applications=(provider,) if provider_source == "catalog" else ())
    assert calls == ([(provider.selector, False)] if provider_source == "environment" else [])
    assert prepared.plugins == ()
    assert prepared.cfg.stage[0].name == "Adder"
    assert prepared.cfg.stage[0].desc == "Adder configured"


def test_application_reference_finds_bundled_workflow_data(tmp_path):
    """Use the real application discovery and package-relative path contract."""
    consumer = tmp_path / "workflow.yaml"
    consumer.write_text('stage:\n  - "$(ref: toffee-ut:workflows/ut.yaml::stage[0])"\n')
    prepared = resolve_task_configuration(tmp_path, "Adder", workflow_config_file=str(consumer))
    assert prepared.plugins == ()
    assert len(prepared.cfg.stage) == 1
    assert prepared.cfg.stage[0].name


def test_reference_to_a_reference_defers_until_factory_context(tmp_path):
    """Defer lookups through nested directives and factory-rendered mapping keys."""
    consumer = tmp_path / "workflow.yaml"
    consumer.write_text("""
stage:
  - name: "$(ref: fragments.yaml::entry.name)"
    desc: prepared
    task: []
mission:
  prompt:
    tips:
      always: "$(ref: fragments.yaml::entry.tips)"
""")
    (tmp_path / "fragments.yaml").write_text("""
entry: "$(ref: {RESOURCE}.yaml::slots.ready)"
""")
    (tmp_path / "nested.yaml").write_text("""
slots:
  "{SLOT}":
    name: prepared
    tips: [factory_tip]
""")
    prepared = resolve_task_configuration(
        tmp_path, "Adder", workflow_config_file=str(consumer),
        template_context_factory=lambda _cfg, _values: {"RESOURCE": "nested", "SLOT": "ready"},
    )
    assert [item.name for item in prepared.cfg.stage] == ["prepared"]
    assert prepared.cfg.mission.prompt.tips.always[-1] == "factory_tip"


def test_output_reference_is_available_to_stage_render_and_workflow_factory(tmp_path):
    """Resolve the output path before looking up a fragment that uses OUT."""
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("""
output: "$(ref: paths.yaml::output)"
stage:
  - "$(ref: {OUT}.yaml::entry)"
runtime_options:
  summary: "{SUMMARY}"
""")
    (tmp_path / "paths.yaml").write_text('output: "{DUT}_reports"\n')
    (tmp_path / "Adder_reports.yaml").write_text("entry: {name: inspection, desc: inspect, task: []}\n")
    prepared = resolve_task_configuration(
        tmp_path, "Adder", workflow_config_file=str(workflow),
        template_context_factory=lambda cfg, values: {"SUMMARY": f"{cfg.stage[0].name} in {values['OUT']}"},
    )
    assert prepared.output == "Adder_reports"
    assert prepared.cfg.runtime_options.summary == "inspection in Adder_reports"


def test_hook_message_can_reference_static_local_data(tmp_path):
    """Load a hook prompt independently of task-only stage references."""
    config = tmp_path / "config.yaml"
    config.write_text("""
applications: []
hooks:
  example: "$(ref: prompts.yaml::continue)"
stage:
  - "$(expand: {DUT}.yaml::stage)"
""")
    (tmp_path / "prompts.yaml").write_text("continue: Resume the workflow.\n")
    assert get_interaction_messages("example", config) == (True, "Resume the workflow.", None)


def test_reference_search_prefers_declaring_directory_and_respects_explicit_relative_paths(tmp_path):
    """Resolve bare names through the existing config search after checking neighbors."""
    local = tmp_path / "local"
    local.mkdir()
    (tmp_path / "shared.yaml").write_text("value: startup\n")
    nearby = local / "shared.yaml"
    nearby.write_text("value: nearby\n")
    source = local / "config.yaml"
    source.write_text('value: "$(ref: shared.yaml::value)"\n')
    assert get_config(source).value == "nearby"
    nearby.unlink()
    with pytest.raises(ConfigReferenceError, match="was not found"):
        get_config(source)
    source.write_text('value: "$(ref: ./shared.yaml::value)"\n')
    with pytest.raises(ConfigReferenceError, match="was not found"):
        get_config(source)


def test_references_preserve_literal_override_markers(tmp_path):
    """A referenced string stays YAML data even at an existing or indexed setting."""
    workflow = tmp_path / "workflow.yaml"
    workflow.write_text("value: existing\nitems: [[existing]]\nsettings: {label: existing}\n")
    (tmp_path / "fragment.yaml").write_text('value: "@delete"\nsettings: {label: "@@label"}\nitem: "+item"\n')
    config = tmp_path / "config.yaml"
    config.write_text("""
value: "$(ref: fragment.yaml::value)"
items[0]: "$(ref: fragment.yaml::item)"
settings: "$(ref: fragment.yaml::settings)"
""")
    cfg = get_config(config, workflow_config_file=workflow)
    assert cfg.value == "@delete"
    assert cfg.items == ["+item"]
    assert cfg.settings.label == "@@label"


@pytest.mark.parametrize("directive, message", [
    ("$(expand: frag.yaml::scalar)", "must be a list"),
    ("$(ref: ./missing.yaml::scalar)", "was not found"),
    ("$(ref: frag.yaml::items[4])", "out of range"),
    ("$(ref: frag.yaml::missing)", "does not exist"),
    ("$(ref: frag.yaml::scalar, X=1, X=2)", "Duplicate template parameter"),
    ("$(ref: frag.yaml::scalar, X=[1, 2)", "Unclosed"),
    ("$(ref: frag.yaml::scalar, X=!!python/object:ignored {})", "Invalid YAML"),
    ("$(ref: {UNKNOWN}.yaml::scalar)", "Unresolved template variable"),
    ("$(ref: frag.yaml::cycle)", "reference cycle"),
    ("$(ref: fragment_cycle.yaml::value)", "include cycle"),
])
def test_invalid_reference_identifies_origin(tmp_path, directive, message):
    """Fail before a partially assembled stage list reaches runtime."""
    source = tmp_path / "config.yaml"
    source.write_text(f"stage:\n  - '{directive}'\n")
    (tmp_path / "frag.yaml").write_text("scalar: 1\nitems: [1]\ncycle: '$(ref: frag.yaml::cycle)'\n")
    (tmp_path / "fragment_cycle.yaml").write_text("include: fragment_cycle.yaml\nvalue: true\n")
    with pytest.raises(ConfigReferenceError, match=message) as failure:
        get_config(source)
    assert f"{source} at stage[0]" in str(failure.value)


def test_reference_cycle_through_an_include_keeps_each_origin(tmp_path):
    """Report the actual include origin for an indirect reference cycle."""
    source = tmp_path / "config.yaml"
    source.write_text("entry: '$(ref: fragments.yaml::entry)'\n")
    (tmp_path / "fragments.yaml").write_text("include: inner/data.yaml\n")
    inner = tmp_path / "inner"
    inner.mkdir()
    data = inner / "data.yaml"
    data.write_text("entry: '$(ref: ../fragments.yaml::entry)'\n")
    with pytest.raises(ConfigReferenceError, match="reference cycle") as failure:
        get_config(source)
    assert f"{source} at entry" in str(failure.value)
    assert f"{data} at entry" in str(failure.value)


def test_expansion_preserves_inner_lists_and_plain_reference_types(tmp_path):
    """Keep nested lists, nulls, and booleans as YAML data after the splice."""
    (tmp_path / "fragments.yaml").write_text("values: [[1, 2], null, false]\nempty: []\n")
    source = tmp_path / "config.yaml"
    source.write_text("""
collected:
  - "$(ref: fragments.yaml::values)"
  - "$(expand: fragments.yaml::empty)"
  - "$(expand: fragments.yaml::values)"
""")
    assert get_config(source).collected == [[[1, 2], None, False], [1, 2], None, False]


def test_expansion_requires_a_list_position(tmp_path):
    """Report the declaring position and target when expand is used as a mapping value."""
    source = tmp_path / "config.yaml"
    source.write_text('stage: "$(expand: fragments.yaml::stages)"\n')
    with pytest.raises(ConfigReferenceError, match="at stage: fragments.yaml::stages: expand requires a list item"):
        get_config(source)


def test_cross_application_paths_are_contained(tmp_path):
    """Apply the package boundary to nested references and symbolic links."""
    app = tmp_path / "app"
    app.mkdir()
    (tmp_path / "outside.yaml").write_text("value: true\n")
    (app / "link.yaml").symlink_to(tmp_path / "outside.yaml")
    (app / "nested.yaml").write_text("value: '$(ref: ../outside.yaml::value)'\n")
    source = tmp_path / "config.yaml"
    for name in ("../outside.yaml", "link.yaml", "nested.yaml"):
        source.write_text(f"enabled: '$(ref: shared:{name}::value)'\n")
        with pytest.raises(ConfigReferenceError, match="stay within application root"):
            get_config(source, renderer=ConfigFileRender(application_root=lambda _: app))


def test_self_reference_can_read_a_different_key_and_repeated_lists_are_independent(tmp_path):
    """Use the same source file multiple times without sharing rendered mutable values."""
    source = tmp_path / "config.yaml"
    source.write_text("""
data:
  enabled: "{FLAG}"
  whitespace: "{NOT_A_CONFIG_VARIABLE}"
groups:
  - '$(ref: config.yaml::data, FLAG=true)'
  - '$(ref: config.yaml::data, FLAG=false)'
""")
    result = get_config(source)
    assert result.groups[0].enabled is True
    assert result.groups[1].enabled is False
    assert result.groups[1].whitespace == "{NOT_A_CONFIG_VARIABLE}"


def test_only_selected_or_referenced_providers_declare_task_sections(tmp_path, monkeypatch):
    """Catalog discovery cannot expand unrelated task schemas or retain per-task references."""
    from ucagent.core.task.catalog import CatalogEntry
    from ucagent.runtime.management.settings import resolve_child_settings

    workflow_file = tmp_path / "flow.yaml"
    workflow_file.write_text("output: work\n")
    workflow = PluginWorkflow("flow", workflow_file)
    owner = LoadedPlugin(Plugin("owner", "1", "Owner", tmp_path, workflows=(workflow,)), "owner", "test")
    provider = LoadedPlugin(Plugin("shared", "1", "Provider", tmp_path, workflows=(workflow,),
                                   config_sections=("shared_data",)), "shared", "test")
    entry = CatalogEntry("owner:flow", owner, workflow)
    config = tmp_path / "input.yaml"
    config.write_text("shared_data: unused\n")
    req = dict(agent_role="single", config=str(config), applications=[entry.ref], dut_name="DUT")
    with pytest.raises(ValueError, match="shared_data"):
        resolve_child_settings(tmp_path, {"owner": owner, "shared": provider}, entry, req, {})
    with pytest.raises(ValueError, match="shared_data"):
        resolve_task_configuration(tmp_path, "DUT", config_file=config, applications=[entry.ref],
                                   plugin_selectors=(), plugins=[owner], config_applications=[provider])
    catalog = {"owner": owner}
    (tmp_path / "fragment.yaml").write_text("value: selected\n")
    config.write_text('shared_data: "$(ref: shared:fragment.yaml::value)"\n')
    monkeypatch.setattr("ucagent.core.agent.configuration.load_plugin", lambda *args, **kwargs: provider)
    _, settings = resolve_child_settings(tmp_path, catalog, entry, req, {})
    assert settings.shared_data == "selected" and catalog == {"owner": owner}
    prepared = resolve_task_configuration(tmp_path, "DUT", config_file=config, applications=[entry.ref],
                                          plugin_selectors=(), plugins=[owner], config_applications=[provider])
    assert prepared.cfg.shared_data == "selected" and prepared.plugins == (owner,)

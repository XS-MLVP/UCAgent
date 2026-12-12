"""Check executable documentation contracts without building a site or calling models."""

import ast
import importlib
from pathlib import Path
import re
import shlex
import shutil
import subprocess

import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.util.config import load_yaml_with_env_vars


ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "docs/content"
STARTUP_PAGES = (
    "01_start/01_modes_overview",
    "01_start/02_normal_mode",
    "01_start/03_mcp_mode",
    "02_usage/03_option",
)


@pytest.mark.parametrize("locale", ("", ".en"))
def test_documented_toffeeut_workflow_matches_configuration(locale):
    """Keep the ToffeeUT startup path and the migration documentation accurate."""
    assert load_yaml_with_env_vars(str(ROOT / "ucagent/core/locales/zh.yaml"))["applications"] == ["toffee-ut"]
    selector = "ucagent/applications/ToffeeUT/src/toffee_ut/workflows/ut.yaml"
    options = (CONTENT / f"02_usage/03_option{locale}.md").read_text(encoding="utf-8")
    assert "ucagent/applications/UnitTest/README.md" in options
    assert "ucagent unittest" not in options and "unittest:unittest" not in options
    toffeeut = load_yaml_with_env_vars(str(ROOT / selector))
    assert len(toffeeut["stage"]) == 21 and toffeeut["output"] == "ut_project"
    assert toffeeut["runtime_options"]["ut_line_coverage"] is None
    architecture = (CONTENT / f"01_start/05_architecture{locale}.md").read_text(encoding="utf-8")
    assert f"`{toffeeut['output']}`" in architecture and "ucagent toffee-ut" in architecture
    text = (CONTENT / f"03_develop/03_workflow{locale}.md").read_text(encoding="utf-8")
    assert "ucagent toffee-ut" in text
    assert "runtime_options.ut_line_coverage" in text
    assert "NEED_REF_MODEL=true" not in text


@pytest.mark.parametrize("locale", ("", ".en"))
def test_global_quickstart_waits_for_input_without_restricting_the_catalog(locale):
    """The quickstart uses the normal workflow catalog and waits for a user request."""
    source = (CONTENT / f"02_usage/13_global_agent{locale}.md").read_text(encoding="utf-8")
    startup = re.search(r"```bash\n(ucagent .*?)\n```", source, re.DOTALL)
    assert startup, "Missing the Global startup command"
    args = get_args(shlex.split(startup[1].replace("\\\n", " "))[1:])
    assert args.agent_mode == "multi" and args.backend == "opencode" and args.tui
    assert args.workspace is None and args.dut is None and args.applications is None
    assert args.log
    assert not args.loop and not args.loop_msg
    assert not args.override and not args.plugin


@pytest.mark.parametrize("page", STARTUP_PAGES)
@pytest.mark.parametrize("locale", ("", ".en"))
def test_startup_mcp_examples_select_toffeeut_with_file_tools(page, locale):
    """Parse the copyable commands and check that the business tools stay enabled."""
    source = (CONTENT / f"{page}{locale}.md").read_text()
    checked = 0
    for block in re.findall(r"```bash\n(.*?)```", source, re.DOTALL):
        for line in block.replace("\\\n", " ").splitlines():
            tokens = shlex.split(line, comments=True)
            if not tokens or tokens[0] != "ucagent":
                continue
            if not {"--mcp-server", "--mcp-server-no-file-tools"}.intersection(tokens):
                continue
            args = get_args(tokens[1:])
            assert args.applications in (["toffee-ut"], ["toffee-ut:ut"])
            assert args.mcp_server and not args.mcp_server_no_file_tools
            checked += 1
    assert checked, f"No MCP startup example checked in {page}{locale}"


@pytest.mark.skipif(shutil.which("make") is None, reason="GNU Make is required for dry runs")
@pytest.mark.parametrize(("target", "variables", "loop", "backend"), (
    ("test_Adder", ("BACKEND=",), True, None),
    ("test_multi_Adder", ("BACKEND=",), True, None),
    ("test_with_master_Adder", ("BACKEND=",), True, None),
    ("test_Adder", ("BACKEND=codex", "LOOP=", "ARGS=--mcp-server-port -1"), False, "codex"),
))
def test_documented_make_targets_keep_mcp_and_startup_options(target, variables, loop, backend):
    """Check the real Make recipes and CLI parser without preparing workspaces."""
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", target, "CMD=ucagent", "MASTER_IP=127.0.0.1", *variables],
        cwd=ROOT, capture_output=True, text=True, check=True, timeout=20,
    )
    assert "-m ucagent prepare-workspace" in result.stdout
    commands = [shlex.split(line) for line in result.stdout.splitlines() if line.startswith("ucagent ")]
    assert len(commands) == 1, result.stdout
    args = get_args(commands[0][1:])
    assert args.dut == "Adder" and args.tui and args.human and args.stream_output
    assert args.mcp_server and not args.mcp_server_no_file_tools
    assert bool(args.loop) is loop and args.backend == backend
    assert args.applications == ["toffee-ut:ut"]
    if backend is None:
        settings = load_yaml_with_env_vars(str(ROOT / "ucagent/setting.yaml"))
        assert settings["common"]["agent"]["backend"]["key_name"] == "opencode"
    else:
        assert args.mcp_server_port == -1
    if target == "test_multi_Adder":
        assert args.agent_mode == "multi"
    if target == "test_with_master_Adder":
        assert args.master == [["127.0.0.1"]] and args.export_cmd_api == ""


@pytest.mark.parametrize("source", sorted(
    path for path in (CONTENT / "03_develop").glob("*.md") if not path.name.endswith(".en.md")
), ids=lambda path: path.stem)
def test_developer_translations_preserve_inline_api_identifiers(source):
    """Translations keep literal class/tool names in both directions, not just flags."""
    original = source.read_text()
    translated = source.with_suffix(".en.md").read_text()
    pattern = r"`([A-Z][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)`"
    original_names = set(re.findall(pattern, original))
    translated_names = set(re.findall(pattern, translated))
    missing = {name for name in original_names
               if not re.search(rf"(?<![\w.]){re.escape(name)}(?![\w.])", translated)}
    extra = {name for name in translated_names
             if not re.search(rf"(?<![\w.]){re.escape(name)}(?![\w.])", original)}
    assert not missing, f"Missing English identifiers: {missing}"
    assert not extra, f"Extra English identifiers: {extra}"


@pytest.mark.parametrize("page", ("05_customize", "07_checkers"))
@pytest.mark.parametrize("locale", ("", ".en"))
def test_documented_framework_imports_exist(page, locale):
    """Resolve framework imports from complete examples without executing their bodies."""
    source = (CONTENT / f"03_develop/{page}{locale}.md").read_text()
    checked = 0
    for block in re.findall(r"(?:```|~~~)python\n(.*?)(?:```|~~~)", source, re.DOTALL):
        for node in ast.walk(ast.parse(block)):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            if node.module != "ucagent" and not node.module.startswith("ucagent."):
                continue
            module = importlib.import_module(node.module)
            for alias in node.names:
                assert hasattr(module, alias.name), f"{page}{locale}: {node.module}.{alias.name}"
                checked += 1
    assert checked


@pytest.mark.parametrize("page", ("03_workflow", "07_checkers"))
@pytest.mark.parametrize("locale", ("", ".en"))
def test_documented_batch_engine_uses_the_public_class(page, locale):
    """The shared helper remains importable and is not replaced by a translated name."""
    from ucagent import BatchTask
    from ucagent.core.checkers.base import BatchTask as CoreBatchTask

    source = (CONTENT / f"03_develop/{page}{locale}.md").read_text()
    assert BatchTask is CoreBatchTask
    assert "`BatchTask`" in source
    assert set(re.findall(r"`([A-Za-z_]*BatchTask)`", source)) == {BatchTask.__name__}


@pytest.mark.parametrize("locale", ("", ".en"))
def test_multi_examples_validate_current_profiles_and_task_references(locale):
    """Copyable Multi configuration and delegation examples use the executable public contract."""
    import json
    import yaml
    from ucagent.core.agent.settings import merge_settings, validate_scopes
    from ucagent.core.multi_agent.super_agent.contracts import TaskPlan
    from ucagent.util.config import Config

    source = (CONTENT / f"02_usage/11_multi_agent{locale}.md").read_text()
    defaults = load_yaml_with_env_vars(str(ROOT / "ucagent/setting.yaml"))
    examples = [load_yaml_with_env_vars(str(ROOT / "docs/examples/multi-agent.yaml"))]
    examples.extend(yaml.safe_load(block) for block in re.findall(r"```yaml\n(.*?)```", source, re.DOTALL)
                    if "agent_mode: multi" in block)
    for example in examples:
        cfg = Config(merge_settings(defaults, example))
        validate_scopes(cfg)
        assert cfg.get_value("multi.sub.profiles") is not None
    plans = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", source, re.DOTALL)
             if '"plan_id"' in block]
    assert plans
    for document in plans:
        plan = TaskPlan.model_validate(document)
        assert plan.tasks[0].task_ref == "work"
        assert plan.tasks[0].profile == "analyst"


@pytest.mark.parametrize("locale", ("", ".en"))
def test_workflow_chaining_example_uses_current_super_input_contract(locale):
    """The documented input mapping pins an accepted task execution using the public schema."""
    import json
    from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest

    source = (CONTENT / f"02_usage/12_workflow_handoff{locale}.md").read_text()
    example = re.search(r"```json\n(.*?)```", source, re.DOTALL)
    assert example
    request = SuperRequest.model_validate(json.loads(example[1]))
    assert set(request.inputs) == {"inputs/payload.json"}
    reference = request.inputs["inputs/payload.json"]
    assert reference.task_id and reference.client_id and reference.path == "result_a/payload.json"

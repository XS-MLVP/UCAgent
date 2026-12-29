"""Check executable documentation contracts without building a site or calling models."""

import ast
import importlib
from pathlib import Path
import re
import shlex
import shutil
import subprocess

import pytest
import yaml

from ucagent.core.plugins import load_plugin
from ucagent.interfaces.cli.arguments import get_args
from ucagent.util.config import load_yaml_with_env_vars


ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "docs/content"


def test_documented_shell_commands_parse_with_the_public_cli(tmp_path, monkeypatch):
    """Catch invalid commands in guides and example READMEs without running their workloads."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    pages = [*ROOT.glob("README*.md"), *CONTENT.rglob("*.md"), *ROOT.glob("examples/*/README.md"),
             ROOT / "ucagent/SKILL.md", *ROOT.glob("examples/**/USAGE.md"),
             *ROOT.glob("ucagent/applications/*/README.md"), *ROOT.glob("ucagent/applications/*/docs/*.md"),
             *ROOT.glob("ucagent/plugins/*/README.md")]
    invocation = re.compile(r"\s*(?:\$ )?(?:\w+=\S+\s+)*(?:ucagent|\S+/ucagent|python3? (?:-m ucagent|\S*ucagent\.py)) (.+)")
    commands = set()
    for page in pages:
        source = page.read_text(encoding="utf-8")
        for block in re.findall(r"```(?:bash|sh|shell|console)\n(.*?)```", source, re.DOTALL):
            for line in block.replace("\\\n", " ").splitlines():
                match = invocation.fullmatch(line)
                if not match:
                    continue
                argv = shlex.split(match[1], comments=True)
                try:
                    args = get_args(argv)
                except SystemExit as exit:
                    assert exit.code == 0 and {"--help", "-h", "--version"}.intersection(argv), (page, line)
                else:
                    commands.add(args.subcommand)
    assert {"run", "plan", "master", "global", "config", "apps"} <= commands


@pytest.mark.parametrize("locale", ("", ".en"))
def test_documented_toffeeut_workflow_matches_configuration(locale):
    """Check the documented ToffeeUT defaults against the workflow."""
    assert load_yaml_with_env_vars(str(ROOT / "ucagent/setting.yaml"))["applications"] == ["toffee-ut"]
    selector = "ucagent/applications/ToffeeUT/src/toffee_ut/workflows/ut.yaml"
    toffeeut = load_yaml_with_env_vars(str(ROOT / selector))
    assert len(toffeeut["stage"]) == 21 and toffeeut["output"] == "ut_project"
    assert toffeeut["runtime_options"]["ut_line_coverage"] is None
    single = (CONTENT / f"01_start/02_normal_mode{locale}.md").read_text(encoding="utf-8")
    assert "ucagent plan Adder --app toffee-ut:ut" in single
    assert "ucagent run Adder --app toffee-ut --single" in single
    assert f"`workspace/task-1@Adder@toffee-ut@ut/{toffeeut['output']}/docs/Report.md`" in single
    reference = (CONTENT / f"04_case/toffee_ut/options{locale}.md").read_text(encoding="utf-8")
    stages = reference.split("{#ut-stages}", 1)[1]
    assert re.findall(r"^\| `([a-z_]+)` \|", stages, re.MULTILINE) == [s["name"] for s in toffeeut["stage"]]
    assert "runtime_options.ut_line_coverage" in reference
    assert yaml.safe_load(next(block for block in re.findall(r"```yaml\n(.*?)```", reference, re.S)
                               if "target_configs:" in block))["management"]["target_configs"]["toffee-ut:ut"] == "/abs/ut-followup.yaml"


@pytest.mark.parametrize("locale", ("", ".en"))
def test_toffeeut_guides_launch_the_workflows_offered_in_the_overview(locale):
    """Follow the application's workflow links and parse their actual launch examples."""
    app = load_plugin("toffee-ut", check_dependencies=False).plugin
    guides = CONTENT / "04_case/toffee_ut"
    overview = (guides / f"overview{locale}.md").read_text(encoding="utf-8")
    for workflow in app.workflows:
        assert f"]({workflow.name}.md)" in overview
        page = (guides / f"{workflow.name}{locale}.md").read_text(encoding="utf-8")
        commands = re.findall(r"^(?:python -m )?ucagent (.+)$", page.replace("\\\n", " "), re.MULTILINE)
        launches = [get_args(shlex.split(line)) for line in commands if "--single" in line or "--multi" in line]
        for launch in launches:
            if workflow.in_place_for:
                assert launch.task_path and launch.source is None
        selections = [launch.applications for launch in launches]
        assert selections, workflow.name
        for selection in selections:
            if selection == [app.name]:
                assert workflow.name == app.default_workflow_name
            else:
                assert selection == [f"{app.name}:{workflow.name}"]


@pytest.mark.parametrize("locale", ("", ".en"))
def test_global_quickstart_waits_for_input_without_restricting_the_catalog(locale):
    """The quickstart uses the normal workflow catalog and waits for a user request."""
    source = (CONTENT / f"02_usage/13_global_agent{locale}.md").read_text(encoding="utf-8")
    startup = re.search(r"```bash\n(ucagent .*?)\n```", source, re.DOTALL)
    assert startup, "Missing the Global startup command"
    args = get_args(shlex.split(startup[1].replace("\\\n", " "))[1:])
    assert args.global_session and args.agent_mode is None and args.backend == "opencode" and args.ui == "tui"
    assert args.workspace == "workspace" and args.dut is None and args.applications is None
    assert args.log
    assert not args.loop and not args.loop_msg
    assert not args.override and not args.plugin


@pytest.mark.parametrize(("page", "backends"), (
    ("01_start/01_modes_overview", {"opencode"}),
    ("01_start/02_normal_mode", {"opencode"}),
    ("01_start/03_mcp_mode", {"opencode", "codex"}),
    ("02_usage/03_option", {None}),
))
@pytest.mark.parametrize("locale", ("", ".en"))
def test_startup_mcp_examples_select_toffeeut_with_file_tools(page, backends, locale, tmp_path, monkeypatch):
    """Managed OpenCode uses private MCP; manual clients need a listener and file tools."""
    # Example paths are relative. Never resolve them against a developer's actual workspaces.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    source = (CONTENT / f"{page}{locale}.md").read_text()
    checked = set()
    for block in re.findall(r"```bash\n(.*?)```", source, re.DOTALL):
        for line in block.replace("\\\n", " ").splitlines():
            tokens = shlex.split(line, comments=True)
            if not tokens or tokens[0] != "ucagent":
                continue
            if "--backend" not in tokens and "--mcp" not in tokens:
                continue
            args = get_args(tokens[1:])
            if not (args.mcp in ("full", "restricted") or
                    (args.backend == "opencode" and not args.global_session)):
                continue
            assert args.applications in (["toffee-ut"], ["toffee-ut:ut"])
            assert args.mcp == (None if args.backend == "opencode" else "full")
            if args.mcp:
                assert not args.loop
            checked.add(args.backend)
    assert checked == backends


@pytest.mark.skipif(shutil.which("make") is None, reason="GNU Make is required for dry runs")
@pytest.mark.parametrize(("target", "variables", "loop", "backend"), (
    ("test_Adder", ("BACKEND=",), True, None),
    ("test_multi_Adder", ("BACKEND=", 'PREPARE_OPTIONS={"fixture":"abc"}'), True, None),
    ("test_with_master_Adder", ("BACKEND=", "MASTER_IP=127.0.0.1"), True, None),
    ("test_Adder", ("BACKEND=codex", "LOOP=", "ARGS=--mcp-port -1"), False, "codex"),
))
def test_documented_make_targets_keep_mcp_and_startup_options(target, variables, loop, backend):
    """Check the real Make recipes and CLI parser without preparing workspaces."""
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", target, "CMD=ucagent", *variables],
        cwd=ROOT, capture_output=True, text=True, check=True, timeout=20,
    )
    assert result.stdout.count(" run ") == 1
    launch = result.stdout.split("&& ", 1)[-1].strip()
    commands = shlex.split(launch)
    assert commands and commands[0] == "ucagent", result.stdout
    args = get_args(commands[1:])
    assert args.dut == "Adder" and args.ui == "tui" and args.stream_output
    assert args.mcp == "full"
    assert bool(args.loop) is loop and args.backend == backend
    assert args.applications == ["toffee-ut:ut"]
    if backend is None:
        settings = load_yaml_with_env_vars(str(ROOT / "ucagent/setting.yaml"))
        assert settings["common"]["agent"]["backend"]["key_name"] == "opencode"
    else:
        assert args.mcp_server_port == -1
    if target == "test_multi_Adder":
        assert args.agent_mode == "multi" and args.max_parallel_subs == 2
        assert args.prepare_options == {"fixture": "abc"}
        assert (ROOT / args.workspace).resolve() == ROOT / "workspace"
        assert (ROOT / args.source).resolve() == ROOT / "examples/Adder"
    if target == "test_with_master_Adder":
        assert args.master == [["127.0.0.1"]] and args.cmd_api is True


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


@pytest.mark.parametrize(("locale", "headings"), (
    ("", ("项目概述", "功能说明")),
    (".en", ("Project Overview", "Function Description")),
))
def test_documented_checker_stage_enforces_section_order(tmp_path, monkeypatch, locale, headings):
    """Exercise the guide's YAML through stage assembly, including a plausible wrong report."""
    from ucagent import VerifyAgent
    from ucagent.runtime.host import RuntimeHost

    page = (CONTENT / f"03_develop/03_workflow{locale}.md").read_text(encoding="utf-8")
    block, = (s for s in re.findall(r"```yaml\n(.*?)```", page, re.DOTALL)
              if "my_checkers.RequiredSectionsChecker" in s)
    config = tmp_path / "workflow.yaml"
    config.write_text(block, encoding="utf-8")
    example = ROOT / "examples/MiniWorkflow"
    monkeypatch.syspath_prepend(str(example))
    shutil.copytree(example / "Calculator", tmp_path / "Calculator")
    report = tmp_path / "output/Calculator_documentation.md"
    report.parent.mkdir()
    agent = VerifyAgent(str(tmp_path), "Calculator", None, config_file=str(config), no_embed_tools=True,
                        cfg_override=[{"common.agent.backend.key_name": "langchain"},
                                      {"common.agent.langfuse.enable": False}])
    host = RuntimeHost(agent)
    host.start()
    try:
        agent.get_tool_by_name("ReadTextFile").invoke({"path": "Calculator/README.md"})
        first, second = (f"\n## {title}\n\nCalculator\n" for title in headings)
        report.write_text(second + first, encoding="utf-8")
        failure = agent.stage_manager.check(0)["failure_summary"]
        assert failure["error_code"] == "REQUIRED_SECTIONS_INVALID"
        report.write_text(first + second, encoding="utf-8")
        assert agent.stage_manager.check(0)["check_pass"]
    finally:
        host.request_shutdown()
        assert host.wait(3)["instance"] == "closed"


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


@pytest.mark.parametrize("locale", ("", ".en"))
def test_multi_examples_validate_current_profiles_and_task_references(locale):
    """Copyable Multi configuration and delegation examples use the executable public contract."""
    import json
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
    from ucagent.core.orchestration.session_contracts import OrchestrationRequest

    source = (CONTENT / f"02_usage/12_workflow_handoff{locale}.md").read_text()
    example = re.search(r"```json\n(.*?)```", source, re.DOTALL)
    assert example
    request = OrchestrationRequest.model_validate(json.loads(example[1]))
    assert set(request.inputs) == {"inputs/payload.json"}
    reference = request.inputs["inputs/payload.json"]
    assert reference.task_id and reference.client_id and reference.path == "result_a/payload.json"


@pytest.mark.parametrize("locale", ["", ".en"])
@pytest.mark.parametrize("page", [
    "01_start/01_modes_overview", "01_start/02_normal_mode", "01_start/03_mcp_mode",
    "01_start/05_architecture", "02_usage/01_direct", "02_usage/03_option",
    "02_usage/04_tui", "02_usage/07_web_master", "02_usage/10_runtime_control",
])
def test_adder_quickstarts_use_source_inputs(page, locale, tmp_path, monkeypatch):
    """Parse both languages from an empty project before any numbered workspace exists."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    doc = (CONTENT / f"{page}{locale}.md").read_text().replace("\\\n", " ")
    launches = []
    for command in re.findall(r"^ucagent (.+)$", doc, re.MULTILINE):
        tokens = shlex.split(command, comments=True)
        if "Adder" not in tokens or tokens[0] in {"global", "attach"}:
            continue
        args = get_args(tokens)
        assert args.dut == "Adder" and args.source == "Adder"
        assert args.workspace == "workspace"
        assert args.applications in (["toffee-ut"], ["toffee-ut:ut"])
        launches.append(args)
    assert launches
    if page.endswith("01_modes_overview"):
        assert {args.agent_mode for args in launches} == {"single", "multi"}
    if page.endswith("02_normal_mode"):
        assert [bool(args.preview) for args in launches] == [True, False]
    if page.endswith("04_tui"):
        assert launches[0].ui == "tui" and not launches[0].loop
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("locale", ["", ".en"])
def test_reference_examples_and_embedding_choices(locale, tmp_path, monkeypatch):
    """Parse complete command lines and the inline embedding examples in both guides."""
    monkeypatch.chdir(tmp_path)
    reference = (CONTENT / f"02_usage/03_option{locale}.md").read_text()
    commands = re.findall(r"^ucagent (.+)$", reference, re.MULTILINE)
    parsed = [get_args(shlex.split(line)) for line in commands]
    assert {"plan", "run", "global", "master", "tasks", "attach", "resume", "config"} <= {
        args.subcommand for args in parsed}
    assert any(args.subcommand == "global" and args.once and args.loop_msg for args in parsed)
    assert any(args.subcommand == "resume" and args.preview for args in parsed)
    for page in ("02_usage/01_direct", "02_usage/05_faq", "03_develop/06_tool_list"):
        text = (CONTENT / f"{page}{locale}.md").read_text()
        snippets = re.findall(r"`([^`\n]*--embed-tools [^`\n]+)`", text)
        modes = {get_args(["run", "Example", *shlex.split(snippet)]).embed_tools for snippet in snippets}
        assert "on" in modes, page
        if page.endswith("05_faq"):
            assert modes == {"auto", "on", "off"}
    assert not (tmp_path / "workspace").exists()

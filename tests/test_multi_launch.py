"""Public multi startup and real Global/Super/Sub process integration."""
from pathlib import Path
import json
import subprocess
import sqlite3
import sys
import uuid
import pytest
import yaml

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.core.agent.mode import agent_role
from ucagent.core.agent.settings import child_launch_config
from ucagent.util.config import LAUNCH_CONFIG
from ucagent.core.multi_agent.super_agent.contracts import load_settings
from ucagent.core.orchestration.session_contracts import load_global_settings
from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity

ROOT = Path(__file__).resolve().parents[1]


def stored_records(path, collection):
    """Inspect committed public records after a real process exits, without restoring secrets."""
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
        return {key: json.loads(data) for key, data in connection.execute(
            "SELECT key,data FROM records WHERE collection=? ORDER BY key", (collection,))}


def request(tmp_path, *flags, config=None, orchestrate=True):
    """Use isolated explicit configuration without changing operator settings."""
    file = tmp_path / "launch.yaml"
    file.write_text(yaml.safe_dump(config or {'common': {'agent': {'backend': {'key_name': 'langchain'}}}}))
    words = ["global", "--root", str(tmp_path), "--ui", "tui"] if orchestrate else ["run", "DUT", "--root", str(tmp_path)]
    if flags and not flags[0].startswith("-"):
        words.extend(["--start" if orchestrate else "--dut", flags[0]])
        flags = flags[1:]
    return LaunchRequest(**parse_launch_options(get_args([*words, *flags, "--config", str(file)])))


@pytest.mark.parametrize("source", ["cli", "config", "workspace"])
def test_explicit_global_has_no_business_resources(tmp_path, source):
    """Mode selection from any layer keeps an explicit Global isolated."""
    config = {'common': {'agent': {'backend': {'key_name': 'langchain'}}}, 'stage': [{'name': 'must-not-run'}]}
    flags = ["--override", "runtime_options.agent_mode=multi"] if source == "cli" else []
    if source == "config": config["runtime_options"] = {"agent_mode": "multi"}
    if source == "workspace":
        (tmp_path / ".ucagent").mkdir()
        (tmp_path / ".ucagent/setting.yaml").write_text("runtime_options: {agent_mode: multi}\n")
    launch = request(tmp_path, *flags, config=config)
    prepared, plan, _ = prepare_launch(launch)
    assert agent_role(prepared.cfg) == "global"
    assert plan.interface == "tui" and not plan.default_model and not plan.model_requested
    assert prepared.initial_workflow is None and not prepared.plugins
    assert prepared.cfg.get_value("stage") == [] and prepared.template_dir is None
    assert "toffee-ut:ut" in prepared.global_catalog.entries
    assert load_global_settings(prepared.cfg).policy.allowed_workflows == []


@pytest.mark.parametrize("continuation", [False, True])
def test_exact_task_keeps_constraints_and_separate_child_role(tmp_path, continuation):
    """Preserve explicit task constraints while launching a non-recursive Super."""
    example = yaml.safe_load((ROOT / "docs/examples/multi-agent.yaml").read_text())
    launch = request(tmp_path, "Adder",
                     "--app", "toffee-ut:ut", "--max-subs", "3",
                     "--message", "Keep exact instruction", "--output", "verification",
                     "--override", "multi.super.delegation.limits.sub_tool_calls=17", "--no-skills",
                     config=example)
    prepared, plan, _ = prepare_launch(launch)
    assert prepared.initial_workflow == "toffee-ut:ut"
    assert prepared.dut_name == "mission" and launch.task_options["dut_name"] == "Adder"
    assert launch.initial_instruction == "Keep exact instruction"
    assert not any(c.startswith(("chat ", "loop")) for c in plan.commands)
    settings = load_global_settings(prepared.cfg)
    assert settings.launch.profiles["standard"].super.agent.backend["key_name"] == "codex"
    assert settings.launch.profiles["standard"].super.delegation.max_parallel_subs == 2
    assert launch.initial_options["max_parallel_subs"] == 3
    assert plan.backend == "opencode"
    assert prepared.output == "mission" and "mcp" not in plan.services
    server = MasterApiServer(workspace=str(tmp_path), cfg=prepared.cfg)
    task_id, child = allocate_task_workspace(tmp_path, "Adder", "toffee-ut:ut")
    child.mkdir()
    write_workspace_identity(child, "super", "Adder", task_id=task_id, workflow="toffee-ut:ut", prepared=True)
    ws = {"workspace_id": task_id, "task_id": task_id}
    from ucagent.core.task.profiles import initial_profile
    profile = initial_profile(settings.launch.profiles["standard"], launch.initial_options)
    req = {"agent_role": "super", "task_id": ws["task_id"], "workspace_id": ws["workspace_id"], "client_id": "test-client",
           "profile": profile.model_dump(exclude_unset=True), "workflow": prepared.initial_workflow,
           "execution_config": child_launch_config(prepared.cfg, "multi"),
           "applications": ["toffee-ut:ut"], "application_sources": [str(ROOT / "ucagent/applications/ToffeeUT")], "dut_name": "Adder",
           "config": str(tmp_path / "launch.yaml"), "instruction": launch.initial_instruction}
    if continuation:
        req["execution_config"]["overrides"].append({"multi.super.execution.loop": False})
    req = server._managed_launch_request(req)
    argv, _ = server._build_ucagent_command(req, {"workspace_dir": str(child), "dut_name": "Adder"},
                                          {"host": "127.0.0.1", "port": 8765, "password": "test-cmd"})
    assert argv[2:4] == ["run", str(child)]
    server.stop()
    assert "--internal-super" in argv and not {"--multi", "--single"}.intersection(argv)
    assert argv.count("--app") == 1
    assert argv[argv.index("--app") + 1] == "toffee-ut:ut"
    token = LAUNCH_CONFIG.set(req["launch_config"])
    try:
        args = get_args(argv[2:])
        args.workspace, args.source = args.source, None  # The worker grant binds this prepared directory.
        child_launch = LaunchRequest(**parse_launch_options(args))
        child_prepared, child_plan, _ = prepare_launch(child_launch)
    finally:
        LAUNCH_CONFIG.reset(token)
    assert agent_role(child_prepared.cfg) == "super" and child_prepared.initial_workflow is None
    assert child_prepared.workflow_ref == "toffee-ut:ut" and child_prepared.dut_name == "Adder"
    assert child_prepared.output == "verification"
    assert child_prepared.cfg.get_value("multi.super.delegation.max_parallel_subs") == 3
    assert child_plan.backend == "codex"
    assert load_settings(child_prepared.cfg, child).profiles["default"].backend == "langchain"
    assert child_prepared.cfg.get_value("multi.super.delegation.limits.sub_tool_calls") == 17
    assert child_prepared.cfg.get_value("skill.enabled") is False
    assert child_plan.interface == "none"
    assert ("loop 'Keep exact instruction'" in child_plan.commands) is not continuation
    if continuation:
        assert not child_plan.default_model and not child_plan.model_requested


@pytest.mark.parametrize("configured", ["off", "on", "auto"])
def test_explicit_profile_backend_and_sub_limit(tmp_path, configured):
    """One initial task must not mutate the stored profiles or session backend."""
    launch = request(tmp_path, "DUT", "--multi", "--backend", "codex", "--max-subs", "4", "--embed-tools", "off",
        config={"management": {"profiles": {"special": {"super": {"agent": {"backend": {"key_name": "langchain"}},
                                                                 "execution": {"embed_tools": configured}}}}}})
    prepared, _, _ = prepare_launch(launch)
    profiles = load_global_settings(prepared.cfg).launch.profiles
    assert prepared.cfg.agent.backend.key_name == "codex"
    assert "key_name" not in profiles["standard"].super.agent.backend
    assert profiles["special"].super.agent.backend["key_name"] == "langchain"
    assert profiles["special"].super.execution.embed_tools == configured
    assert launch.initial_options == {"max_parallel_subs": 4}
    assert all("max_parallel_subs" not in p.super.delegation.model_fields_set for p in profiles.values())


@pytest.mark.parametrize("flags,error", [

    (["DUT", "--single", "--max-subs", "2"], "multi-agent execution"),
    (["DUT", "--multi", "--max-subs", "129"], "1..128"),
    (["DUT", "--internal-super"], "agent_run.task_id"),
])
def test_invalid_launch_fails_before_execution(tmp_path, flags, error):
    """Reject incomplete or conflicting launch requests before starting agents."""
    with pytest.raises(ValueError, match=error): request(tmp_path, *flags, orchestrate="--internal-super" not in flags)


def test_global_is_not_a_public_mode():
    """Expose only single and multi as public modes."""
    with pytest.raises(SystemExit): get_args(["run", "DUT", "--single", "--multi"])


@pytest.mark.parametrize("allowed", ["toffee-ut:ut", ["toffee-ut:adopt"]])
def test_startup_workflow_obeys_catalog_policy(tmp_path, allowed):
    """Reject malformed policy and exact startup tasks outside the allowed catalog."""
    launch = request(tmp_path, "Adder", "--multi", "--app", "toffee-ut:ut",
                     config={'management': {'catalog': {'allowed_workflows': allowed}}})
    with pytest.raises(ValueError, match="management.catalog.allowed_workflows"):
        prepare_launch(launch)


@pytest.fixture
def process_fixture(tmp_path):
    """Create a temporary workflow with a real artifact Checker and an offline CLI backend."""
    plugin = tmp_path / "plugin"
    module = "multi_launch_" + uuid.uuid4().hex
    package = plugin / "src" / module
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('''
from pathlib import Path
from ucagent.core.plugins import Plugin, PluginWorkflow
from ucagent.core.checkers.base import Checker
from ucagent.core.workspace.preparation import PreparationOptions
class FixturePreparation(PreparationOptions):
    marker: str = ""
def prepare(ctx):
    ctx.copy(ctx.source, ctx.workspace)
    if ctx.options.marker:
        (ctx.workspace / "prepared.txt").write_text(ctx.options.marker)
class EvidenceChecker(Checker):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
    def do_check(self, **kwargs):
        """Require the actual delegated evidence file."""
        path = Path(self.workspace) / "out/result.txt"
        return (path.is_file() and path.read_text() == "evidence"), "Write evidence to out/result.txt"
def get_plugin():
    root = Path(__file__).parent
    return Plugin(name="multi-evidence", version="1.0", description="Startup evidence", root=root,
        config_sections=("evidence",),
        checkers=(EvidenceChecker,), workflows=(PluginWorkflow(name="verify", config_file=root / "workflow.yaml",
        source_categories={"main_verilog": "Main RTL", "rtl_extra": "Extra RTL",
                           "requirement": "Verification Needs", "spec": "Spec"},
        required_source_categories=("main_verilog", "requirement"),
        purpose="Verify launch evidence", prepare_workspace=prepare, preparation_schema=FixturePreparation, outputs={"out/result.txt": "Checked evidence"}),))
''')
    (plugin / "ucagent-plugin.toml").write_text(f'schema_version = 1\nname = "multi-evidence"\nentry = "{module}:get_plugin"\npython_path = "src"\n')
    (package / "workflow.yaml").write_text(yaml.safe_dump({
        "output": "out", "write_dirs": ["out"], "un_write_dirs": [], "template": None,
        "skill": {"enabled": False}, "manager_tools": [],
        "stage": [{"name": "evidence", "desc": "Produce evidence", "task": ["Write out/result.txt, journal, Check, submit"],
                   "output_files": ["out/result.txt"], "checker": [{"name": "evidence", "clss": "EvidenceChecker", "args": {}}]}]}))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "DUT.v").write_text("module DUT; endmodule")
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump({'common': {'agent': {'backend': {'key_name': 'fixture_multi', 'fixture_multi': {'clss': 'ucagent.core.backends.cmdline.UCAgentCmdLineBackend', 'args': {'argv': [sys.executable, str(ROOT / 'tests/helpers/session_cli.py'), '--dialect-simple'], 'resume_args': ['--resume-id', '{{ session_id }}'], 'output': {'format': 'jsonl', 'events': [{'match': {'event': 'start'}, 'session': 'conversation'}, {'match': {'event': 'message'}, 'text': 'body.text'}, {'match': {'event': 'done'}, 'done': True}]}}}}, 'langfuse': {'enable': False}}}, 'vmanager': {'llm_suggestion': {'check_fail_refinement': {'enable': False}, 'check_pass_refinement': {'enable': False}}}}))
    return workspace, plugin, config


@pytest.mark.parametrize("direct", [True, False])
def test_global_once_leaves_admitted_work_with_master(process_fixture, direct):
    """A submission or a single planning turn may finish before its worker."""
    import time
    root, plugin, config = process_fixture
    args = [sys.executable, "-m", "ucagent", "global", "--root", str(root), "--once",
            "--config", str(config), "--embed-tools", "off",
            "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]),
            "--override", 'management.catalog.allowed_workflows=["multi-evidence:verify"]']
    args.extend(["--start", str(root), "--dut", "DUT", "--app", "multi-evidence:verify"]
                if direct else ["--message", "Verify DUT using the evidence workflow"])
    result = subprocess.run(args, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=50)
    assert result.returncode == 0, result.stdout[-1000:] + result.stderr[-500:]
    client = MasterTaskClient.discover(root)
    assert client
    try:
        [task] = client.tasks()
        assert task["workflow"] == "multi-evidence:verify"
        deadline = time.monotonic() + 60
        # Master finalizes a reported receipt after observing the worker exit.
        while task.get("evidence_status") not in {"accepted", "rejected", "missing"}:
            assert time.monotonic() < deadline, (task["process_status"], task.get("evidence_status"))
            time.sleep(.2)
            task = client.task(task["task_id"])
        assert task["process_status"] == "stopped"
        assert task["evidence_status"] == "accepted", task.get("error")
    finally:
        client.local("stop")


@pytest.mark.parametrize("direct,max_parallel_subs,logged", [(False, 2, False), (True, 2, False), (True, 1, False), (True, 2, True)])
def test_real_cli_global_super_sub_completion(process_fixture, direct, max_parallel_subs, logged):
    """Use real processes, MCP, delegation, Checker receipts and final Global delivery."""
    workspace, plugin, config = process_fixture
    command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace), "--start", str(workspace), "--dut", "DUT", "--multi",
        "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--config", str(config), "--override", 'management.catalog.allowed_workflows=["multi-evidence:verify"]', "--exit-on-completion", "--embed-tools", "off"]
    command += ["--app", "multi-evidence:verify"] if direct else ["--message", "Verify DUT using the evidence workflow"]
    if logged:
        command += ["--name", "DUT-UT", "--log-file", str(workspace / "logs/system.log"),
                    "--msg-file", str(workspace / "messages/chat.log")]
    if direct:
        command.extend(["--max-subs", str(max_parallel_subs)])
    else:
        del command[command.index("--start"):command.index("--multi")+1]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-12000:] + result.stderr[-6000:]
    session = workspace / "global/.ucagent/session.json"
    state = json.loads(session.read_text())
    assert len(stored_records(session.with_name("session.sqlite3"), "references")) == 1
    rows = stored_records(workspace / ".ucagent/master_db/management.sqlite3", "tasks")
    run = next(iter(rows.values()))
    assert run["agent_role"] == "super" and run["task_outcome"] == "succeeded" and run["workflow"] == "multi-evidence:verify"
    from ucagent.interfaces.server.workspace_client import WorkspaceClient
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
    archive = WorkspaceClient(workspace)
    parent = SuperAgentView(archive, run["task_id"])
    saved = parent.snapshot()
    assert saved["readonly"] and saved["client_id"] == run["client_id"]
    selected = SubAgentView(parent, saved["children"][0]["sub_id"])
    assert selected.snapshot()["readonly"] and selected.events_since(0, view="message")["available"]
    child = Path(run["workspace_dir"])
    assert child == workspace / ("task-1@DUT@multi-evidence@verify" + ("@DUT-UT" if logged else ""))
    assert saved["display_name"] == child.name
    assert run["task_id"] == "task-1"
    assert json.loads((child / ".ucagent/workspace.json").read_text())["task_id"] == run["task_id"]
    assert (child / "out/result.txt").read_text() == "evidence"
    assert len(list(child.glob(".ucagent/sessions/**/invocations.jsonl"))) == 2
    accepted = workspace / ".ucagent/master_db/task_history" / run["task_id"] / run["client_id"] / "accepted"
    assert (accepted / "out/result.txt").read_text() == "evidence"
    inbox = json.loads(session.with_name("inbox.json").read_text())
    assert inbox and all(item["state"] == "delivered" for item in inbox)
    assert not list(workspace.rglob("events.jsonl*"))
    assert not list(workspace.rglob("stdout.log")) and not list(workspace.rglob("stderr.log"))
    if logged:
        files = run["output_logs"]
        assert Path(files["messages"]).is_relative_to(child / "log")
        assert Path(files["system"]).is_file() and Path(files["messages"]).is_file()
        assert "client" not in Path(files["messages"]).name
        assert len(list(Path(files["messages"]).parent.glob("sub/*/attempt-*/chat.log"))) >= 1
        assert (workspace / "logs/system.log").is_file()
        assert (workspace / "messages/chat.log").is_file()
    else:
        assert run["output_logs"] == {}


def test_global_without_positionals_separates_project_and_session(tmp_path, monkeypatch):
    """An idle Global needs no DUT and keeps runtime files outside business inputs."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text('common:\n  agent:\n    backend:\n      key_name: langchain\n')
    (tmp_path / "workspace/.ucagent").mkdir(parents=True)
    (tmp_path / "workspace/.ucagent/setting.yaml").write_text('management:\n  max_parallel_supers: 3\n')
    request = LaunchRequest(**parse_launch_options(get_args(["global", "--ui", "tui"])))
    prepared, plan, options = prepare_launch(request)
    assert prepared.launch_root == str(tmp_path / "workspace")
    assert Path(prepared.workspace) == tmp_path / "workspace/global"
    assert Path(prepared.workspace).name == "global" and prepared.workspace != prepared.launch_root
    assert options["workspace"] == prepared.workspace
    assert prepared.cfg.get_value("management.max_parallel_supers") == 3
    assert prepared.initial_workflow is None and not plan.model_requested
    assert not (tmp_path / "mission").exists()


def test_global_discovers_toffeeut_and_explicit_workflow_alternatives_without_activation(tmp_path):
    """The default Global catalog keeps alternative workflows without loading business tools."""
    launch = request(tmp_path)
    prepared, _, _ = prepare_launch(launch)
    assert {"toffee-ut:ut", "toffee-ut:adopt", "formal:formal"} <= prepared.global_catalog.entries.keys()
    assert not prepared.plugins and not prepared.guide_doc_paths and not prepared.skill_paths
    assert prepared.cfg.get_value("stage") == []


def test_broken_discovered_plugin_does_not_block_other_workflows(tmp_path):
    """A malformed local declaration is visible as unavailable while healthy workflows remain usable."""
    broken = tmp_path / "plugins/broken"
    broken.mkdir(parents=True)
    (broken / "ucagent-plugin.toml").write_text("invalid = true\n")
    launch = request(tmp_path, config={"plugin": {"search_paths": [str(broken.parent)]}})
    prepared, _, _ = prepare_launch(launch)
    assert "toffee-ut:ut" in prepared.global_catalog.entries
    assert any("broken" in row["plugin"] for row in prepared.global_catalog.errors)


def test_whitelist_is_explicit_policy_not_a_discovery_default(tmp_path):
    """Operators can restrict a general catalog to Formal without activating it on Global."""
    launch = request(tmp_path, config={'global': {'policy': {'allowed_workflows': ['formal:formal']}}})
    prepared, _, _ = prepare_launch(launch)
    assert set(prepared.global_catalog.entries) == {"formal:formal"}
    assert not prepared.plugins


def test_real_process_session_switches_workflow_and_dut(process_fixture):
    """Keep Global alive across three real Super/Sub/MCP/Checker executions."""
    workspace, plugin, config = process_fixture
    module = next((plugin / "src").iterdir()) / "__init__.py"
    text = module.read_text()
    text = text.replace('purpose="Verify launch evidence", prepare_workspace=prepare, preparation_schema=FixturePreparation, outputs={"out/result.txt": "Checked evidence"}),))',
        'purpose="Verify launch evidence", prepare_workspace=prepare, preparation_schema=FixturePreparation, outputs={"out/result.txt": "Checked evidence"}), '
        'PluginWorkflow(name="review", config_file=root / "workflow.yaml", purpose="Review evidence", '
        'outputs={"out/result.txt": "Reviewed evidence"})))')
    module.write_text(text)
    other = workspace / "examples/ALU"
    other.mkdir(parents=True)
    (other / "ALU.v").write_text("module ALU; endmodule")
    cfg = yaml.safe_load(config.read_text())
    cfg["common"]["agent"]["backend"]["fixture_multi"]["args"]["argv"].append("--sequence-fixture")
    cfg["management"] = {"catalog": {"allowed_workflows": ["multi-evidence:verify", "multi-evidence:review"]}}
    config.write_text(yaml.safe_dump(cfg))
    command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace),
        "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--config", str(config),
        "--message", "Verify DUT, review the same DUT, then verify ALU", "--exit-on-completion"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, result.stdout[-12000:] + result.stderr[-6000:]
    session = workspace / "global/.ucagent/session.json"
    state = json.loads(session.read_text())
    agents = list(stored_records(workspace / ".ucagent/master_db/management.sqlite3", "tasks").values())
    assert [(row["dut_name"], row["workflow"].split(":")[1]) for row in agents] == [
        ("DUT", "verify"), ("DUT", "review"), ("ALU", "verify")]
    assert all(row["task_outcome"] == "succeeded" for row in agents)
    assert agents[0]["source_workspace"] == agents[1]["source_workspace"]
    assert agents[2]["source_workspace"] == str(other)
    assert len({row["workspace_dir"] for row in agents}) == 3
    assert state["session_id"] == "global"


def test_real_process_pause_recovery_keeps_super_alive(process_fixture):
    """Real MCP/Sub failure, live Super transport, preflight and final accepted receipt."""
    import time
    from ucagent.interfaces.server.api_client import ApiClient, RequestError
    from ucagent.launcher.master import WebPublication
    from ucagent.interfaces.server.workspace_client import WorkspaceClient
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView
    workspace, plugin, config = process_fixture
    cfg = yaml.safe_load(config.read_text())
    cfg["common"]["agent"]["backend"]["fixture_multi"]["args"]["argv"].append("--pause-fixture")
    config.write_text(yaml.safe_dump(cfg))
    workflow = next((plugin / "src").iterdir()) / "workflow.yaml"
    data = yaml.safe_load(workflow.read_text())
    data["stage"][0]["reference_files"] = ["operator-ready.txt"]
    workflow.write_text(yaml.safe_dump(data))
    command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace), "--start", str(workspace), "--dut", "DUT", "--multi",
               "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--app", "multi-evidence:verify", "--config", str(config),
               "--exit-on-completion"]
    log = workspace.parent / "process-test.log"
    with log.open("w") as output:
        process = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 50
            run = None
            while time.monotonic() < deadline:
                sessions = list(workspace.glob("global/.ucagent/session.json"))
                if sessions:
                    client = MasterTaskClient.discover(workspace)
                    rows = list(client.tasks()) if client else []
                    run = next(iter(rows), None)
                    if run and run.get("cmd_api", {}).get("status") == "running":
                        run.update(client.cmd(run["task_id"], "runtime/status")["data"])
                        run["status"] = "waiting_human" if run.get("execution") == "waiting_human" else "running"
                    if run and run.get("status") == "waiting_human":
                        break
                assert process.poll() is None, log.read_text()[-10000:]
                time.sleep(.05)
            assert run and run.get("status") == "waiting_human", log.read_text()[-10000:]
            project = WorkspaceClient(workspace)
            view = SuperAgentView(project, run["task_id"])
            mount = f"/task/{run['task_id']}/execution/{run['client_id']}/cmd/"
            web = WebPublication(client, host="127.0.0.1", port=0, sock="", password="fixture-web")
            assert web.start()[0]
            try:
                operator = ApiClient(web.url(), web.password)
                tasks = operator.request("GET", "/api/tasks")["tasks"]
                assert {row["agent_role"] for row in tasks} == {"super"}
                assert operator.request("GET", mount + "api/runtime/status")["data"]["client_id"] == run["client_id"]
                with pytest.raises(RequestError, match="409"):
                    operator.request("GET", mount.replace(run["client_id"], "stale") + "api/files")
            finally:
                assert web.stop()[0]
            # Global serves session data, while each Super owns its workflow and Sub dashboards.
            for path in ("/", "/complete/"):
                with pytest.raises(ValueError, match="404"):
                    project.transport.request("GET", path)
            with pytest.raises(RequestError, match="409"):
                project.transport.request("GET", f"/api/local-actors/{run['client_id']}/child/1/")
            with pytest.raises(RequestError, match="409"):
                project.request("session/actor", task_id=run["task_id"], client_id="stale")
            assert project.initial_snapshot(run["task_id"])["client_id"] == run["client_id"]
            snapshot = view.snapshot()
            issue = snapshot["recovery"]["issue"]
            assert issue["kind"] == "environment"
            pid = run["pid"]
            with pytest.raises(ValueError, match="Prerequisites"):
                view.recover(snapshot, {"issue_id": issue["id"], "action": "resume"})
            assert process.poll() is None
            (Path(run["workspace_dir"]) / "operator-ready.txt").write_text("Input supplied")
            view.recover(snapshot, {"issue_id": issue["id"], "action": "resume"})
            assert process.wait(timeout=50) == 0, log.read_text()[-10000:]
            state = json.loads(sessions[0].read_text())
            finished = next(iter(stored_records(workspace / ".ucagent/master_db/management.sqlite3", "tasks").values()))
            assert finished["task_outcome"] == "succeeded" and finished["pid"] == pid
            assert finished["client_id"] == run["client_id"]
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=15)


def test_real_reopen_named_super_reuses_accepted_task(process_fixture):
    """A second Global process reopens the same session and delivers existing evidence without rerunning it."""
    workspace, plugin, config = process_fixture
    command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace), "--start", str(workspace), "--dut", "DUT", "--multi",
               "--app", "multi-evidence:verify", "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--config", str(config),
               "--name", "Adder", "--exit-on-completion"]
    first = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert first.returncode == 0, first.stdout[-4000:] + first.stderr[-2000:]
    task_path = workspace / ".ucagent/master_db/management.sqlite3"
    original = stored_records(task_path, "tasks")
    assert (workspace / "task-1@DUT@multi-evidence@verify@Adder/out/result.txt").is_file()
    assert original["task-1"]["task_name"] == "Adder"
    original_client = next(iter(original.values()))["client_id"]
    second = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=40)
    assert second.returncode == 0, second.stdout[-4000:] + second.stderr[-2000:]
    reopened = stored_records(task_path, "tasks")
    assert list(reopened) == ["task-1"]
    assert reopened["task-1"]["client_id"] == original_client
    assert reopened["task-1"]["workspace_dir"] == original["task-1"]["workspace_dir"]
    assert reopened["task-1"]["evidence_status"] == "accepted"


@pytest.mark.parametrize("repair_before_restart", [False, True])
def test_real_process_relaunch_preserves_completed_stage_and_pending_decision(process_fixture, repair_before_restart):
    """Stop and reopen Global/Super, then finish only the remaining stage in the same workspace."""
    import time
    workspace, plugin, config = process_fixture
    package = next((plugin / "src").iterdir())
    module = package / "__init__.py"
    text = module.read_text().replace("def __init__(self, cfg):", 'def __init__(self, cfg, target="out/result.txt"):')
    text = text.replace("self.cfg = cfg", "self.cfg = cfg\n        self.target = target")
    text = text.replace('Path(self.workspace) / "out/result.txt"', 'Path(self.workspace) / self.target')
    text = text.replace('outputs={"out/result.txt": "Checked evidence"}',
                        'outputs={"out/result.txt": "First evidence", "out/final.txt": "Final evidence"}')
    module.write_text(text)
    workflow = package / "workflow.yaml"
    data = yaml.safe_load(workflow.read_text())
    data["stage"].append({"name": "final", "desc": "Produce final evidence", "task": ["Write out/final.txt and submit checked evidence"],
        "reference_files": ["operator-ready.txt"],
        "output_files": ["out/final.txt"], "checker": [{"name": "final", "clss": "EvidenceChecker",
        "args": {"target": "out/final.txt"}}]})
    workflow.write_text(yaml.safe_dump(data))
    cfg = yaml.safe_load(config.read_text())
    cfg["common"]["agent"]["backend"]["fixture_multi"]["args"]["argv"].append("--restart-fixture")
    config.write_text(yaml.safe_dump(cfg))
    command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace), "--start", str(workspace), "--dut", "DUT", "--multi",
        "--app", "multi-evidence:verify", "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--config", str(config), "--exit-on-completion"]
    previous, timestamp, accepted_file = None, None, None
    for invocation in range(2):
        if invocation == 1 and repair_before_restart:
            (accepted_file.parent.parent / "operator-ready.txt").write_text("provided")
        log = workspace.parent / f"restart-{invocation}.log"
        with log.open("w") as output:
            process = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
            try:
                if invocation == 1 and repair_before_restart:
                    # Starting the original task now follows relaunch through recovery itself.
                    assert process.wait(timeout=60) == 0, log.read_text()[-10000:]
                    tasks = stored_records(workspace / ".ucagent/master_db/management.sqlite3", "tasks")
                    assert len(tasks) == 1
                    resumed = tasks[previous["task_id"]]
                    assert resumed["evidence_status"] == "accepted"
                    assert resumed["workspace_id"] == previous["workspace_id"]
                    assert resumed["workspace_dir"] == previous["workspace_dir"]
                    assert resumed["client_id"] != previous["client_id"]
                    assert accepted_file.stat().st_mtime_ns == timestamp
                    assert (accepted_file.parent / "final.txt").read_text() == "evidence"
                    continue
                deadline = time.monotonic() + 60
                while True:
                    assert process.poll() is None, log.read_text()[-10000:]
                    assert time.monotonic() < deadline, log.read_text()[-10000:]
                    client = MasterTaskClient.discover(workspace)
                    rows = list(client.tasks()) if client else []
                    row = rows[0] if rows else {}
                    if (row.get("cmd_api", {}).get("status") == "running" and
                            (previous is None or row.get("client_id") != previous["client_id"])):
                        state = client.cmd(row["task_id"], "runtime/status")["data"]
                        issue = state.get("recovery", {}).get("issue")
                        if issue and state["execution"] == "waiting_human":
                            break
                    time.sleep(.05)
                assert state["stage_index"] == 1
                assert issue["kind"] == "environment", issue
                if invocation == 0:
                    previous = row
                    previous["issue_id"] = issue["id"]
                    accepted_file = Path(row["workspace_dir"]) / "out/result.txt"
                    timestamp = accepted_file.stat().st_mtime_ns
                    process.terminate()
                    process.wait(timeout=20)
                    # Closing the orchestration session preserves its worker. End this run explicitly.
                    assert client.task(row["task_id"])["client_id"] == row["client_id"]
                    assert client.task(row["task_id"])["process_status"] == "running"
                    client.stop_task(row["task_id"], expected_client_id=row["client_id"])
                    while client.task(row["task_id"])["process_status"] not in {"stopped", "failed"}:
                        assert time.monotonic() < deadline
                        time.sleep(.1)
                else:
                    assert row["task_id"] == previous["task_id"] and row["workspace_id"] == previous["workspace_id"]
                    assert row["workspace_dir"] == previous["workspace_dir"]
                    assert issue["id"] == previous["issue_id"]
                    assert accepted_file.stat().st_mtime_ns == timestamp
                    ready = accepted_file.parent.parent / "operator-ready.txt"
                    ready.write_text("provided")
                    client.command(row["task_id"], "workflow_recover " + __import__("shlex").quote(json.dumps({"issue_id": issue["id"]})))
                    assert process.wait(timeout=60) == 0, log.read_text()[-10000:]
                    tasks = stored_records(workspace / ".ucagent/master_db/management.sqlite3", "tasks")
                    assert len(tasks) == 1 and tasks[row["task_id"]]["evidence_status"] == "accepted"
                    assert accepted_file.stat().st_mtime_ns == timestamp
                    assert (accepted_file.parent / "final.txt").read_text() == "evidence"
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=20)


def test_real_global_reuses_running_web_master(process_fixture):
    """Global uses the existing manager's allocator and leaves its service running on exit."""
    from ucagent.util.config import get_config
    workspace, plugin, config = process_fixture
    server = MasterApiServer(workspace=str(workspace), cfg=get_config(str(config), workspace=str(workspace)),
                             host="127.0.0.1", port=0, sock="", password="shared-test", access_key="shared-report")
    assert server.start()[0]
    try:
        client = MasterTaskClient.discover(workspace)
        original_url = client.url
        command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace), "--start", str(workspace), "--dut", "DUT", "--multi",
            "--app", "multi-evidence:verify", "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--config", str(config), "--exit-on-completion"]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stdout[-8000:] + result.stderr[-2000:]
        assert server.is_ready and MasterTaskClient.discover(workspace).url == original_url
        task = next(client.tasks())
        assert task["task_id"] == "task-1" and task["evidence_status"] == "accepted"
        old_client = task["client_id"]
        old_artifact = workspace / ".ucagent/master_db/task_history" / task["task_id"] / old_client / "accepted/out/result.txt"
        reopened = client.request("POST", "/api/relaunch", body={"task_id": task["task_id"],
            "expected_client_id": old_client, "submission_key": "additional-verification", "request_id": "additional-verification",
            "instruction": "Recheck the accepted evidence", "force_stage_index": 0})["task"]
        assert reopened["workspace_id"] == task["workspace_id"] and reopened["client_id"] != old_client
        import time
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            final = client.task(task["task_id"])
            if final.get("evidence_status") in {"accepted", "rejected", "missing"}:
                break
            time.sleep(.1)
        assert final["evidence_status"] == "accepted", final
        assert old_artifact.read_text() == "evidence"
        assert len(client.request("GET", f"/api/task/{task['task_id']}/history")["history"]) == 2
    finally:
        for task in list(server._tasks.values()):
            if task.get("process_status") not in {"stopped", "failed"}:
                server._terminate_task(task)
        server.stop()


def test_real_concurrent_supers_use_distinct_ports_and_output_workspaces(process_fixture, monkeypatch):
    """Two delayed real processes must both bind, verify and publish accepted evidence."""
    import time
    from ucagent.util.config import get_config
    workspace, plugin, config = process_fixture
    server = MasterApiServer(workspace=str(workspace), cfg=get_config(str(config), workspace=str(workspace)),
                             host="127.0.0.1", port=0, sock="", password="parallel-test", access_key="parallel-report")
    original = server._start_task_process
    def delayed_start(task, env):
        """Hold both processes before socket binding to reproduce the allocation race."""
        task["resolved_command"] = [sys.executable, "-c",
            "import os,sys,time; time.sleep(2); os.execvp(sys.argv[1], sys.argv[1:])", *task["resolved_command"]]
        return original(task, env)
    monkeypatch.setattr(server, "_start_task_process", delayed_start)
    assert server.start()[0]
    try:
        client = MasterTaskClient.discover(workspace)
        request = {'workflow': 'multi-evidence:verify', 'applications': ['multi-evidence:verify'], 'application_sources': [str(plugin)], 'config': str(config), 'source_workspace': str(workspace), 'dut_name': 'DUT', 'instruction': 'Verify evidence', "agent_role": 'super', 'profile': {'super': {'agent': {'backend': {'key_name': 'fixture_multi', 'fixture_multi': {'args': {}}}}, 'delegation': {'max_parallel_subs': 1}}}, 'owner_session_id': str(workspace / 'global/.ucagent'), 'execution_policy': {'max_parallel_supers': 2, 'max_runs_per_request': 3}, 'use_zip_workspace': False}
        for i in range(2):
            client.request("POST", "/api/tasks", body={**request, "submission_key": f"parallel-{i}", "request_id": f"request-{i}"})
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            tasks = list(client.tasks())
            if all(task.get("evidence_status") in {"accepted", "rejected", "missing"} for task in tasks):
                break
            time.sleep(.1)
        assert len(tasks) == 2
        assert all(task.get("evidence_status") == "accepted" for task in tasks), [
            {key: task.get(key) for key in ("task_id", "process_status", "error", "exit_code")} for task in tasks]
        tasks = [client.task(row["task_id"]) for row in tasks]
        for service in ("cmd_api", "web_console"):
            assert len({task[service]["port"] for task in tasks}) == 2
            assert all(task[service]["port"] > 0 for task in tasks)
        for task in tasks:
            assert Path(task["workspace_dir"]) == workspace / f"{task['task_id']}@DUT@multi-evidence@verify"
            assert (Path(task["workspace_dir"]) / "out/result.txt").read_text() == "evidence"
    finally:
        for task in list(server._tasks.values()):
            if task.get("process_status") not in {"stopped", "failed"}:
                server._terminate_task(task)
        server.stop()


def test_real_child_config_inherits_private_execution_settings(process_fixture):
    """Separate task files preserve inheritance, targeted overrides and private process transport."""
    workspace, plugin, config = process_fixture
    marker = "fixture-private-cross-process-credential"
    child_config = config.with_name("child.yaml")
    child_config.write_text(yaml.safe_dump({"common": {"agent": {"cmd_timeout": 71}},
        "services": {"master": {"display_snapshot_interval": 7}},
        "multi": {"super": {"agent": {"cmd_timeout": 53}}, "sub": {"agent": {"cmd_timeout": 99}}}}))
    values = yaml.safe_load(config.read_text())
    values["management"] = {"target_configs": {"multi-evidence:verify": str(child_config)}}
    values["multi"] = {
        "super": {"agent": {"cmd_timeout": 43, "connection": {"api_key": marker}}}}
    config.write_text(yaml.safe_dump(values))
    provider = next((plugin / "src").glob("*/__init__.py"))
    content = provider.read_text().replace('        path = Path(self.workspace)',
        '        from ucagent.core.agent.settings import resolve_agent_config\n'
        '        assert self.cfg.services.master.display_snapshot_interval == 7\n'
        '        assert self.cfg.agent.cmd_timeout == 53\n'
        f'        assert self.cfg.agent.openai.openai_api_key == {marker!r}\n'
        '        assert resolve_agent_config(self.cfg, "sub").agent.cmd_timeout == 17\n'
        '        path = Path(self.workspace)')
    provider.write_text(content)
    command = [sys.executable, str(ROOT / "ucagent.py"), "global", "--root", str(workspace), "--start", str(workspace), "--dut", "DUT", "--multi",
        "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)]), "--config", str(config), "--app", "multi-evidence:verify",
        "--override", "multi.sub.agent.cmd_timeout=17", "--exit-on-completion", "--embed-tools", "off"]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert marker not in result.stdout + result.stderr
    assert result.returncode == 0, result.stdout[-12000:] + result.stderr[-6000:]
    database = workspace / ".ucagent/master_db"
    tasks = stored_records(database / "management.sqlite3", "tasks")
    task = next(iter(tasks.values()))
    assert task["task_outcome"] == "succeeded" and task["evidence_status"] == "accepted"
    assert "cli_args_structured" not in task
    assert marker in (database / "private_launch" / (task["launch_material"] + ".json")).read_text()
    for path in workspace.rglob("*"):
        if path.is_file() and path.suffix in {".json", ".jsonl", ".log"} and "private_launch" not in path.parts:
            assert marker not in path.read_text(errors="replace"), str(path)


@pytest.mark.parametrize("pause_first", [False, True])
def test_real_stop_running_sub_preserves_final_presentation(process_fixture, pause_first, monkeypatch):
    """Real HTTP stop drains a live MCP sub and preserves its complete page after process exit."""
    import time
    from ucagent.util.config import get_config
    from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView
    from types import SimpleNamespace
    workspace, plugin, config = process_fixture
    cfg = yaml.safe_load(config.read_text())
    cfg['common']['agent']['backend']['fixture_multi']['args']['argv'].append('--stop-fixture')
    config.write_text(yaml.safe_dump(cfg))
    server = MasterApiServer(workspace=str(workspace), cfg=get_config(str(config), workspace=str(workspace)),
                             host='127.0.0.1', port=0, sock='', password='stop-test', access_key='stop-report')
    assert server.start()[0]
    sessions = None
    try:
        client = MasterTaskClient.discover(workspace)
        request = {'workflow': 'multi-evidence:verify', 'applications': ['multi-evidence:verify'],
            'application_sources': [str(plugin)], 'config': str(config), 'source_workspace': str(workspace),
            'dut_name': 'DUT', 'instruction': 'Verify evidence', "agent_role": 'super',
            'profile': {'super': {'agent': {'backend': {'key_name': 'fixture_multi'}}}},
            'owner_session_id': str(workspace / 'global/.ucagent'),
            'execution_policy': {'max_parallel_supers': 1, 'max_runs_per_request': 3},
            'use_zip_workspace': False, 'request_id': 'stop-request', 'submission_key': 'stop-submission'}
        task = client.submit(request)
        deadline = time.monotonic() + 50
        child = None
        state = {}
        while time.monotonic() < deadline:
            row = client.task(task['task_id'])
            assert row["client_id"] == task["client_id"]
            assert row["process_status"] not in {"failed", "stopped"}, row.get("error")
            if row["process_status"] == "running" and row.get("cmd_api", {}).get("status") == "running":
                # The saved display is a checkpoint. Only live CMD can establish
                # that both calls have settled in the current execution.
                state = client.cmd(task["task_id"], "runtime/status", params={
                    "details": "false", "expected_client_id": task["client_id"]})["data"]
                assert (state["task_id"], state["client_id"]) == (task["task_id"], task["client_id"])
                child = next((item for item in state["children"]
                              if item["client_id"] == task["client_id"] and item["status"] == "running"
                              and item["statistics"].get("Tool Calls", 0) >= 2
                              and item["tools"] and not any(tool["is_hot"] for tool in item["tools"])), None)
                if child:
                    break
            time.sleep(.1)
        assert child is not None, (row["process_status"], row.get("error"), state.get("children", []))
        from ucagent.runtime.views.tasks import TaskViews
        provider = TaskViews(client)
        parent = SuperAgentView(provider, task['task_id'])
        live = parent.snapshot()
        matching = [item for item in live['children'] if item['sub_id'] == child['sub_id']]
        assert len(matching) == 1, matching
        assert matching[0]['sub_attempt'] == child['sub_attempt']
        assert matching[0]['client_id'] == task['client_id']
        assert matching[0]['status'] == 'running' and not matching[0].get('historical')
        selected = SubAgentView(parent, child['sub_id'], client_id=task['client_id']).initial_snapshot()
        assert selected['connected'] and not selected['historical'] and not selected['readonly']
        params = {"actor": child["sub_id"], "attempt": child["sub_attempt"], "expected_client_id": task["client_id"]}
        def sub_request(path, **options):
            """Exercise the actual CMD workspace binding without a browser-supplied path."""
            return client.cmd(task["task_id"], path, params=params, **options)
        assert sub_request("runtime/status")["data"]["workspace_mode"] in {"shared", "isolated"}
        assert sub_request("mission")["data"]["readonly"]
        mount = f"/task/{task['task_id']}/execution/{task['client_id']}/cmd/api/local-actors/{task['client_id']}/{child['sub_id']}/"
        live = mount + str(child["sub_attempt"]) + "/api/"
        assert client.request("GET", live + "runtime/status")["data"]["sub_id"] == child["sub_id"]
        assert client.request("GET", live + "mission")["data"]["readonly"]
        with pytest.raises(ValueError, match="409"):
            client.request("GET", mount + str(child["sub_attempt"] + 1) + "/api/runtime/status")
        # The fixture waits after its second tool call. Compare two settled snapshots
        # so the one-second live activity indicator cannot expire between requests.
        assert not any(tool["is_hot"] for tool in selected["tools"])
        assert sub_request("tools")["data"] == selected["tools"]
        assert sub_request("file/new", method="POST", body={"path": "operator.txt", "content": "sample"})["status"] == "ok"
        assert client.cmd(task["task_id"], "file", params={**params, "path": "operator.txt"})["content"] == "sample"
        with pytest.raises(ValueError, match="403"):
            sub_request("cmd", method="POST", body={"cmd": "stop"})
        with pytest.raises(ValueError, match="409"):
            client.cmd(task["task_id"], "files", params={**params, "attempt": child["sub_attempt"] + 1})
        guidance = client.guide(task['task_id'], 'Preserve the current verification artifacts.', expected_client_id=task['client_id'])
        operation = client.operation(task['task_id'], guidance['operation_id'])
        assert operation['state'] == 'succeeded'
        assert operation['result']['state'] == 'queued'
        assert operation['id'] != operation['result']['id']
        if pause_first:
            original_pid = row['pid']
            paused = client.pause_task(task['task_id'], expected_client_id=task['client_id'])
            assert paused['execution'] in {'pausing', 'paused'}
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                paused = client.status(task['task_id'])
                if paused['execution'] == 'paused':
                    break
                time.sleep(.1)
            assert paused['status'] == paused['execution'] == 'paused', paused
            assert paused['process_status'] == 'running' and paused['pid'] == original_pid
            assert paused['client_id'] == task['client_id']
            summary = next(item for item in client.tasks() if item['task_id'] == task['task_id'])
            deadline = time.monotonic() + 10
            while summary['status'] != 'paused' and time.monotonic() < deadline:
                time.sleep(.1)
                summary = next(item for item in client.tasks() if item['task_id'] == task['task_id'])
            assert summary['status'] == 'paused', summary
            assert client.task(task['task_id'])['execution'] == 'paused'
            issue = paused['recovery']['issue']
            assert issue['kind'] == 'operator'
            response = client.recover(task['task_id'], {'issue_id': issue['id'], 'action': 'resume'}, expected_client_id=task['client_id'])
            assert response['status'] == 'accepted'
            deadline = time.monotonic() + 20
            resumed_child = None
            while time.monotonic() < deadline:
                resumed = client.status(task['task_id'])
                resumed_child = next((item for item in resumed['children']
                                      if item['status'] == 'running'), None)
                if resumed['execution'] == 'running' and resumed_child:
                    break
                time.sleep(.1)
            assert resumed['execution'] == resumed['status'] == 'running' and resumed_child, resumed
            assert resumed['client_id'] == task['client_id'] and resumed['pid'] == original_pid
        sessions = None
        shutdown_calls = []
        closing_started = time.monotonic()
        if pause_first:
            from ucagent.core.orchestration.session_contracts import GlobalSettings
            from ucagent.runtime.global_session.sessions import GlobalSession
            service = SimpleNamespace(settings=GlobalSettings(launch={"profiles": {"standard": {}}}, management={}), catalog=None, delivery=None)
            sessions = GlobalSession(workspace, settings=service.settings, catalog=service.catalog, client=client)
            request_method = client.request
            def observed(method, path, **kwargs):
                """Count real shutdown requests while retaining the production HTTP transport."""
                shutdown_calls.append((method, path, kwargs.get('params', {})))
                return request_method(method, path, **kwargs)
            monkeypatch.setattr(client, 'request', observed)
            assert sessions.close()['closed']
            assert not any(path.endswith('/stop') for _, path, _ in shutdown_calls)
            assert client.task(task['task_id'])['process_status'] == 'running'
            response = client.stop_task(task['task_id'], expected_client_id=task['client_id'])
            assert response['process_status'] == 'stopping'
        else:
            response = client.stop_task(task['task_id'], expected_client_id=task['client_id'])
            assert response['process_status'] == 'stopping'
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            closed = sessions.close()['closed'] if sessions else True
            ended = client.task(task['task_id'])
            # Master finalizes the workflow outcome separately from process exit and display history.
            if (closed and ended['process_status'] in {'stopped', 'failed'}
                    and ended.get('history_complete') and ended.get('task_outcome')):
                break
            time.sleep(.1)
        assert ended['process_status'] == 'stopped', ended
        if sessions:
            assert closed
            assert sum(path.endswith('/stop') for _, path, _ in shutdown_calls) == 1
            queries = [params for _, path, params in shutdown_calls if path == '/api/tasks']
            assert all(isinstance(params['status'], list) for params in queries)
            assert len(queries) <= int((time.monotonic() - closing_started) / .5) + 2
        assert ended.get('task_outcome') == 'cancelled' and ended['exit_code'] != -15, ended
        assert ended['history_complete'] and ended['display_snapshot']['final']
        assert parent.snapshot()['readonly']
        final = SubAgentView(parent, child['sub_id'], client_id=task['client_id']).initial_snapshot()
        assert final['readonly'] and final['final'] and not final.get('partial')
        assert final['status'] == 'cancelled'
        archive = client.events_page(task["task_id"], client_id=task["client_id"], live=False,
            view="message", after=0, generation=None, sub_id=child["sub_id"], sub_attempt=child["sub_attempt"])
        assert archive["available"] and archive["data"]
        assert all(event["sub_id"] == child["sub_id"] and event["sub_attempt"] == child["sub_attempt"]
                   for event in archive["data"])
        assert final['mission']['stages'] and not any(s['time_running'] for s in final['mission']['stages'])
        assert final['backend'] == child['backend']
        assert final['statistics']['Tool Calls'] >= child['statistics']['Tool Calls']
        assert any(tool['name'] == 'EditTextFile' and tool['call_count'] == 1 for tool in final['tools'])
        assert any(item['path'] == 'out/result.txt' for item in final['changed_files'])
        tree = client.request('GET', f"/api/task/{task['task_id']}/children")['children']
        assert tree[0]['status'] == final['status']
    finally:
        if sessions:
            sessions.close()
        for row in list(server._tasks.values()):
            if row.get('process_status') not in {'stopped', 'failed'}:
                server._terminate_task(row)
        server.stop()


def test_global_collects_resolved_super_question_after_offline_completion(process_fixture, monkeypatch):
    """Resolve a real Super wait without Global, then deliver both facts on the next launch."""
    import time
    from ucagent.runtime.views.tasks import TaskViews

    root, plugin, config = process_fixture
    monkeypatch.setenv("HOME", str(root.parent))
    settings = yaml.safe_load(config.read_text())
    settings["common"]["agent"]["backend"]["fixture_multi"]["args"]["argv"].append("--pause-fixture")
    config.write_text(yaml.safe_dump(settings))
    workflow = next(plugin.glob("src/*/workflow.yaml"))
    definition = yaml.safe_load(workflow.read_text())
    definition["stage"][0]["reference_files"] = ["operator-ready.txt"]
    workflow.write_text(yaml.safe_dump(definition))
    command = [sys.executable, "-m", "ucagent", "global", "--root", str(root), "--config", str(config),
               "--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)])]
    submitted = subprocess.run([*command, "--once", "--start", str(root), "--dut", "DUT",
                                "--app", "multi-evidence:verify", "--multi"], cwd=ROOT,
                               capture_output=True, text=True, timeout=45)
    assert submitted.returncode == 0, submitted.stderr[-1000:]
    client = MasterTaskClient.discover(root)
    [task] = client.tasks()
    try:
        deadline = time.monotonic() + 60
        while True:
            current = client.status(task["task_id"])
            issue = (current.get("recovery") or {}).get("issue")
            if issue and current["execution"] == "waiting_human":
                break
            assert time.monotonic() < deadline, current["status"]
            time.sleep(.2)
        assert issue["kind"] == "environment"
        (Path(task["workspace_dir"]) / "operator-ready.txt").write_text("Ready")
        TaskViews(client).recover(current, {"issue_id": issue["id"], "action": "resume"})
        deadline = time.monotonic() + 60
        while client.task(task["task_id"]).get("evidence_status") != "accepted":
            assert time.monotonic() < deadline
            time.sleep(.2)
        session = root / "global/.ucagent"
        notices = client.notices(0, str(session))["items"]
        assert [(n["event"], n["source_id"]) for n in notices if n["source_id"] == issue["id"]] == [
            ("requested", issue["id"]), ("resolved", issue["id"])]
        assert {n["event"] for n in notices} >= {"exited", "verification"}
        reopened = subprocess.run([*command, "--no-loop", "--exit-on-completion"], cwd=ROOT,
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=55)
        assert reopened.returncode == 0, reopened.stdout[-1250:] + reopened.stderr[-500:]
        inbox = json.loads((session / "inbox.json").read_text())
        updates = [item for item in inbox if (item["event_id"] or "").startswith("notice:")]
        assert all(item["state"] == "delivered" for item in updates)
        assert [json.loads(item["text"].split("\n", 1)[1])["event"] for item in updates] == ["requested", "resolved"]
        assert [row["client_id"] for row in client.tasks()] == [task["client_id"]]
    finally:
        if client.task(task["task_id"])["process_status"] not in {"stopped", "failed"}:
            client.stop_task(task["task_id"], expected_client_id=task["client_id"])
        else:
            client.local("stop")

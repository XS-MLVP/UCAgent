"""Real admission, execution, attach, archive and mixed-mode orchestration with an offline backend."""
from pathlib import Path
import os
from urllib.parse import urlsplit
import json
import subprocess
import sys
import time

import pytest
import yaml

from test_multi_launch import ROOT, process_fixture
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.views.saved_task import SavedTaskViews
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView, SubAgentView


@pytest.fixture
def offline_project(process_fixture, monkeypatch):
    workspace, plugin, config = process_fixture
    monkeypatch.setenv("HOME", str(workspace.parent))
    cfg = yaml.safe_load(config.read_text())
    cfg["common"]["agent"]["backend"]["fixture_multi"]["args"]["argv"].append("--solo-fixture")
    config.write_text(yaml.safe_dump(cfg))
    try:
        yield workspace, plugin, config
    finally:
        client = MasterTaskClient.discover(workspace)
        if client:
            for row in client.tasks():
                if row["process_status"] not in {"failed", "stopped"}:
                    client.stop_task(row["task_id"], expected_client_id=row["client_id"])
            deadline = time.monotonic() + 15
            while True:
                try:
                    client.local("stop")
                    break
                except ValueError:
                    assert time.monotonic() < deadline
                    time.sleep(.2)


def command(root, plugin, config, mode, *, orchestrated=False, resume=None):
    entry = (["global", "--root", str(root), "--start", str(root)] if orchestrated
             else ["resume", "--path", str(resume)] if resume else ["run", str(root), "--root", str(root)])
    return [sys.executable, str(ROOT / "ucagent.py"), *entry, "--dut", "DUT", "--config", str(config), "--app", "multi-evidence:verify",
        "--override", "plugin.search_paths=" + json.dumps([str(plugin.parent)]),
        "--" + mode, "--exit-on-completion", "--loop", "--embed-tools", "off",
        *(["--from-stage", "0"] if resume and mode == "multi" else []),
        *(["--override", "management.catalog.application_selectors=" + json.dumps([str(plugin)])] if orchestrated else [])]


def invoke(args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout[-1000:] + result.stderr[-1500:]
    return result


@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("orchestrated", [False, True])
def test_one_workflow_one_execution_and_verified_result(offline_project, mode, orchestrated):
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, mode, orchestrated=orchestrated))
    client = MasterTaskClient.discover(root)
    [task] = list(client.tasks())
    assert task["task_id"] == "task-1" and task["agent_mode"] == mode
    assert bool(task.get("owner_session_id")) == orchestrated == (root / "global").is_dir()
    assert (task["task_outcome"], task["evidence_status"]) == ("succeeded", "accepted")
    key = task["client_id"]
    assert (root / ".ucagent/master_db/task_history/task-1" / key / "accepted/out/result.txt").read_text() == "evidence"
    page = SuperAgentView(SavedTaskViews(root, "task-1", key), "task-1")
    saved = page.snapshot()
    assert saved["client_id"] == key and saved["readonly"]
    assert page.events_since(0)["available"]
    if mode == "multi":
        sub = SubAgentView(page, saved["children"][0]["sub_id"])
        assert sub.snapshot()["readonly"] and sub.events_since(0)["available"]
    with pytest.raises(ValueError, match="unavailable"):
        SavedTaskViews(root, "task-1", "missing")


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_make_cleanup_uses_the_live_master_and_clears_all_task_views(offline_project, mode):
    """A real Make cleanup removes exactly the admitted execution and its evidence."""
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, mode))
    client = MasterTaskClient.discover(root)
    [task] = list(client.tasks())
    original = Path(task["workspace_dir"])
    assert original.is_dir() and task["evidence_status"] == "accepted"
    assert task["actions"]["delete"] and client.history(task["task_id"])["history"]
    selector = task["task_id"] if mode == "single" else original.name
    invoke(["make", "clean_" + selector, "PYTHON=" + sys.executable, "WORKSPACE=" + str(root)])
    assert not original.exists() and not list(client.tasks())
    assert not client.history(task["task_id"])["history"]
    assert not (root / ".ucagent/master_db/task_history" / task["task_id"]).exists()
    assert config.exists() and plugin.exists()


def test_resume_completed_single_reports_new_receipt_without_another_turn(offline_project):
    """Restoring an accepted Single must connect to Master before automatic shutdown."""
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, "single"))
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    path = Path(first["workspace_dir"])
    info = path / ".ucagent/ucagent_info.json"
    ended = json.loads(info.read_text())["time_end"]
    assert ended is not None and first["evidence_status"] == "accepted"
    calls = {p: p.read_bytes() for p in path.glob(".ucagent/sessions/**/invocations.jsonl")}
    assert calls
    invoke(command(root, plugin, config, "single", resume=path))
    [last] = list(client.tasks())
    assert last["task_id"] == first["task_id"] and last["client_id"] != first["client_id"]
    assert (last["task_outcome"], last["evidence_status"]) == ("succeeded", "accepted")
    assert json.loads(info.read_text())["time_end"] == ended
    assert {p: p.read_bytes() for p in path.glob(".ucagent/sessions/**/invocations.jsonl")} == calls


def wait_for_evidence(client, task_id, *, client_id=None, timeout=60):
    """Process exit can precede Master validating the execution's reported evidence."""
    deadline = time.monotonic() + timeout
    while True:
        task = client.task(task_id)
        if client_id is not None:
            assert task["client_id"] == client_id
        if (task["process_status"] in {"failed", "stopped"} and
                task.get("evidence_status") in {"accepted", "rejected", "missing"}):
            return task
        assert time.monotonic() < deadline, (task["process_status"], task.get("evidence_status"), task.get("error"))
        time.sleep(.2)


def test_single_resume_by_task_id(offline_project):
    """The shell must reuse the saved task identity and backend without a directory argument."""
    root, plugin, config = offline_project
    cfg = yaml.safe_load(config.read_text())
    cfg["management"] = {"task_defaults": {"logging": {"enabled": True}}}
    config.write_text(yaml.safe_dump(cfg))
    invoke(command(root, plugin, config, "single"))
    client = MasterTaskClient.discover(root)
    [original] = list(client.tasks())
    assert (Path(original["workspace_dir"]) / "log/ucagent-log.log").is_file()
    resume = [sys.executable, str(ROOT / "ucagent.py"), "resume", original["task_id"], "--root", str(root)]
    preview = json.loads(invoke([*resume, "--preview"]).stdout)
    assert preview["agent_mode"] == "single" and preview["backend"] == "fixture_multi"
    assert client.task(original["task_id"])["client_id"] == original["client_id"]
    result = json.loads(invoke([*resume, "--exit-on-completion", "--loop"]).stdout)
    assert result["task_id"] == original["task_id"] and result["client_id"] != original["client_id"]
    current = wait_for_evidence(client, result["task_id"], client_id=result["client_id"], timeout=40)
    assert (current["task_outcome"], current["evidence_status"]) == ("succeeded", "accepted")
    assert (Path(original["workspace_dir"]) / "log/ucagent-log.log").is_file()


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_launch_resume_uses_original_number(offline_project, mode):
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, mode))
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    assert first["task_outcome"] == "succeeded" and first["evidence_status"] == "accepted"
    invoke(command(root, plugin, config, mode, resume=Path(first["workspace_dir"])))
    [final] = list(client.tasks())
    assert final["task_id"] == first["task_id"] and final["client_id"] != first["client_id"]
    assert final["agent_mode"] == mode and final["evidence_status"] == "accepted"
    assert client.history(first["task_id"], client_id=first["client_id"])["task"]["task_outcome"] == "succeeded"


@pytest.mark.parametrize(("evidence", "outcome", "expected"), [
    ("accepted", "succeeded", 0), ("rejected", "failed", 1), ("missing", "unknown", 1),
])
def test_foreground_waits_for_acceptance_and_drains_output(evidence, outcome, expected, capsys):
    """The worker may exit before the Master publishes acceptance or the final event."""
    from types import SimpleNamespace
    from ucagent.launcher.submission import follow
    base = dict(task_id="task-1", workspace_dir="/project/task-1", client_id="run", receipt_required=True)
    stopped = dict(base, process_status="stopped", exit_code=0)
    states = iter([stopped, dict(stopped, evidence_status=evidence, task_outcome=outcome)])

    class Client:
        def task(self, task_id):
            assert task_id == "task-1"
            return next(states)

        def events_page(self, task_id, *, client_id, live, after, generation, **kwargs):
            assert task_id == "task-1" and client_id == "run"
            assert generation == ("source" if after else None)
            events = ["in progress\n", "finished\n"][:1 if live else 2]
            return {"cursor": len(events), "generation": "source", "has_more": False,
                    "data": [{"text": item} for item in events[after:]]}

    running = dict(base, process_status="running", cmd_api={"status": "running"})
    assert follow(Client(), running, SimpleNamespace(interface="none", completion_nonce=None)) == expected
    assert capsys.readouterr().out == "in progress\nfinished\n"


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_cold_cli_preview_is_json_without_allocating_or_starting_a_master(offline_project, mode):
    source, plugin, config = offline_project
    root = source.parent / "new-project"
    args = command(source, plugin, config, mode)
    args[2] = "plan"
    args[args.index("--root") + 1] = str(root)
    result = invoke([*args, "--output", "preview-output"])
    preview = json.loads(result.stdout)
    assert preview["agent_mode"] == mode and preview["output"] == "preview-output"
    assert preview["source_count"] and preview["source_workspace"] == str(source)
    assert not root.exists()
    assert "task_environment" not in preview and "client_launch" not in preview


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_resume_inherits_prepared_config_when_cli_omits_it(offline_project, mode):
    """Resume reuses the configuration recorded for the first execution."""
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, mode))
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    args = command(root, plugin, config, mode, resume=Path(first["workspace_dir"]))
    del args[args.index("--config"):args.index("--config") + 2]
    invoke([*args, "--backend", "fixture_multi"])
    [final] = list(client.tasks())
    assert final["task_id"] == first["task_id"] and final["evidence_status"] == "accepted"


def test_in_place_auxiliary_cannot_replace_the_primary_workflow_or_receipt(offline_project):
    root, plugin, config = offline_project
    entry = next(plugin.glob("src/*/__init__.py"))
    entry.write_text(entry.read_text().replace("def get_plugin():", """
from ucagent.core.plugins import PluginLaunchHooks
def inspect(ctx):
    if ctx.workflow == "multi-evidence:inspect":
        (ctx.workspace / "inspection.txt").write_text("inspected")
        return 0
def get_plugin():""").replace("checkers=(EvidenceChecker,), workflows=(",
        'launch_hooks=PluginLaunchHooks(before_launch=inspect), checkers=(EvidenceChecker,), workflows=('
        'PluginWorkflow(name="inspect", config_file=root / "workflow.yaml", in_place_for=("verify",), '
        'purpose="Inspect a prepared verification"),'))
    invoke(command(root, plugin, config, "single"))
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    path = Path(first["workspace_dir"])
    args = command(root, plugin, config, "single", resume=path)
    args[args.index("multi-evidence:verify")] = "multi-evidence:inspect"
    invoke(args)
    [inspection] = list(client.tasks())
    assert (path / "inspection.txt").read_text() == "inspected"
    assert inspection["task_id"] == first["task_id"] and inspection["workflow"] == "multi-evidence:verify"
    assert inspection.get("evidence_status") != "accepted" and not inspection.get("receipt_required")
    invoke(command(root, plugin, config, "single", resume=path))
    [final] = list(client.tasks())
    assert final["task_id"] == first["task_id"] and final["evidence_status"] == "accepted"
    assert len({row["client_id"] for row in (first, inspection, final)}) == 3


def test_direct_cli_explicit_command_port_is_ready_and_authenticated(offline_project, tmp_path):
    """The detached worker owns the requested listener and exposes no credentials in its summary."""
    import requests
    import socket
    root, plugin, config = offline_project
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    args = command(root, plugin, config, "single")
    args.remove("--loop")
    args.remove("--exit-on-completion")
    (tmp_path / "cmd.key").write_text("fixture-password")
    args += ["--backend", "langchain", "--cmd-api", "--cmd-listen", f"127.0.0.1:{port}",
             "--cmd-password-file", str(tmp_path / "cmd.key")]
    output = tmp_path / "script.log"
    with output.open("w") as stream, subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=stream, stderr=stream) as process:
        try:
            deadline = time.monotonic() + 35
            while f"cmd_api http://127.0.0.1:{port}" not in output.read_text():
                assert process.poll() is None and time.monotonic() < deadline, output.read_text()[-600:]
                time.sleep(.15)
            url = f"http://127.0.0.1:{port}/api/runtime/status"
            assert requests.get(url, timeout=3).status_code in {401, 403}
            assert requests.get(url, auth=("", "fixture-password"), timeout=3).ok
            client = MasterTaskClient.discover(root)
            [task] = list(client.tasks())
            assert task["cmd_api"]["port"] == port
            assert "fixture-password" not in json.dumps(task) and "fixture-password" not in output.read_text()
            client.stop_task(task["task_id"], expected_client_id=task["client_id"])
            assert process.wait(timeout=20) != 0
        finally:
            if process.poll() is None:
                process.terminate()


def test_console_detach_then_cli_continue_keeps_one_execution(offline_project):
    """Leaving the CLI must preserve the worker for pause, loop and final acceptance."""
    root, plugin, config = offline_project
    args = command(root, plugin, config, "single")
    args.remove("--loop")
    args.remove("--exit-on-completion")
    args.extend(["--ui", "console", "--no-exit-on-completion"])
    detached = subprocess.run(args, cwd=ROOT, input="q\n", capture_output=True, text=True, timeout=45)
    assert detached.returncode == 0, detached.stdout[-800:] + detached.stderr[-800:]
    client = MasterTaskClient.discover(root)
    [task] = list(client.tasks())
    assert task["process_status"] == "running"
    task_id, key = task["task_id"], task["client_id"]
    params = {"expected_client_id": key, "details": "false"}
    cli = [sys.executable, str(ROOT / "ucagent.py")]
    invoke([*cli, "pause", task_id, "--root", str(root)])
    paused = client.cmd(task_id, "runtime/status", params=params)["data"]
    assert paused["execution"] == "paused"
    invoke([*cli, "continue", task_id, "--root", str(root)])
    deadline = time.monotonic() + 35
    while True:
        state = client.cmd(task_id, "runtime/status", params=params)["data"]
        if state.get("awaiting_finalization"):
            break
        assert time.monotonic() < deadline, state
        time.sleep(.2)
    assert state["client_id"] == key and state["task_outcome"] == "completed"
    invoke([*cli, "stop", task_id, "--root", str(root)])
    deadline = time.monotonic() + 25
    while True:
        [final] = list(client.tasks())
        if final["evidence_status"] == "accepted":
            break
        assert time.monotonic() < deadline, final
        time.sleep(.2)
    assert (final["task_id"], final["client_id"], final["process_status"]) == (task_id, key, "stopped")


@pytest.mark.parametrize("control", ["web", "console"])
def test_interactive_workflow_finishes_through_stop(offline_project, tmp_path, control):
    """Exit leaves a retained execution reviewable until the operator requests verification."""
    root, plugin, config = offline_project
    args = command(root, plugin, config, "single")
    args.remove("--exit-on-completion")
    args += ["--no-exit-on-completion", "--cmd-api", "--cmd-listen", "127.0.0.1:0"]
    output = tmp_path / "retained.log"
    if control == "console":
        args += ["--ui", "console"]
    stdin = subprocess.PIPE if control == "console" else subprocess.DEVNULL
    with output.open("w") as stream, subprocess.Popen(args, cwd=ROOT, stdin=stdin,
            stdout=stream, stderr=stream) as process:
        try:
            deadline = time.monotonic() + 45
            while "cmd_api http://" not in output.read_text():
                assert process.poll() is None and time.monotonic() < deadline, output.read_text()[-800:]
                time.sleep(.15)
            client = MasterTaskClient.discover(root)
            [task] = list(client.tasks())
            key = task["client_id"]
            params = {"expected_client_id": key}
            while True:
                state = client.cmd(task["task_id"], "runtime/status", params={**params, "details": "false"})["data"]
                if state.get("awaiting_finalization"):
                    break
                assert process.poll() is None and time.monotonic() < deadline, (state, output.read_text()[-800:])
                time.sleep(.2)
            assert state["client_id"] == key and state["task_outcome"] == "completed"
            assert client.task(task["task_id"]).get("evidence_status") != "accepted"
            if control == "console":
                process.stdin.write(b"stop\n")
                process.stdin.flush()
            else:
                client.cmd(task["task_id"], "cmd", method="POST", params=params,
                           body={"cmd": "stop", "session_id": "finish-test", "confirmed": True})
            assert process.wait(timeout=20) == 0, output.read_text()[-800:]
            if control == "console":
                log = output.read_text()
                assert log.count("task-1 is stopped.") == 1 and log.endswith("Verification passed.\n"), log[-800:]
            final = client.task(task["task_id"])
            assert (final["client_id"], final["evidence_status"]) == (key, "accepted")
            assert not final.get("awaiting_finalization")
        finally:
            if process.poll() is None:
                process.terminate()


def web_inputs(root, plugin, config):
    """Set up the same external DUT and workflow for public API and browser launches."""
    configs = root.parent / "configs"
    configs.mkdir()
    selected = configs / "task.yaml"
    selected.write_bytes(config.read_bytes())
    source = root.parent / "inputs"
    source.mkdir()
    (source / "DUT.v").write_text("module DUT; endmodule")
    (source / "README.md").write_text("Verify DUT")
    (root / ".ucagent").mkdir(exist_ok=True)
    (root / ".ucagent/setting.yaml").write_text(yaml.safe_dump({'management': {'file_browser_roots': [str(source), str(configs)], 'web': {'services': {'web_console': {'enabled': False}}}, 'task_defaults': {'single': {'execution': {'embed_tools': 'off'}}}, 'catalog': {'application_selectors': [str(plugin)], 'allowed_workflows': ['multi-evidence:verify']}}, 'deployment': {'default_env': []}}))
    return selected


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
@pytest.mark.parametrize("mode", ["single", "multi"])
def test_browser_launch_named_and_resume_once(offline_project, mode):
    """Use an actual browser, public listener and worker, including a second, stale tab."""
    from runtime_requirements import launch_browser
    from ucagent.launcher.master import WebPublication, ensure_master
    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    root, plugin, config = offline_project
    config = web_inputs(root, plugin, config)
    client = ensure_master(root)
    web = WebPublication(client, host="127.0.0.1", port=0, sock="", password="fixture-web")
    assert web.start()[0]

    try:
        with playwright_api.sync_playwright() as playwright:
            browser = launch_browser(playwright, "chromium", executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
            try:
                context = browser.new_context(http_credentials={"username": "operator", "password": web.password})
                context.set_default_timeout(10000)
                writes = []
                context.on("request", lambda r: writes.append(r) if r.method == "POST" and urlsplit(r.url).path in {
                    "/api/launch/start", "/api/relaunch", "/api/tasks"} else None)
                page = context.new_page()
                page.goto(web.url() + "/launch/")
                page.locator("#workflow").select_option("multi-evidence:verify")
                if mode == "multi":
                    page.locator("#agent-mode-multi").check()
                page.locator("#source-root").select_option(label="inputs")
                page.locator('[data-file-path="DUT.v"]').wait_for()
                page.locator("#select-all-files").click()
                for name, tag in (("DUT.v", "main_verilog"), ("README.md", "requirement")):
                    page.locator(f'[data-file-category="{name}"]').select_option(tag)
                page.locator("#dut-name").fill("DUT")
                page.locator("#config").fill(str(config))
                page.locator("#task-name").fill("browser")
                preview_errors = []
                page.on("response", lambda r: preview_errors.append(r.status)
                        if "/api/launch/preview" in r.url and not r.ok else None)
                try:
                    expect(page.locator("#launch")).to_be_enabled(timeout=10000)
                except AssertionError as error:
                    raise AssertionError(page.locator("#launch-readiness").inner_text()) from error
                page.locator("#service-options summary").click()
                terminal = page.locator('[data-launch-key="web_terminal"]')
                terminal.select_option("true")
                expect(page.locator("#launch-address-web_terminal")).to_be_visible()
                terminal.select_option("false")
                expect(page.locator("#launch-address-web_terminal")).to_be_hidden()
                expect(page.locator("#launch")).to_be_enabled()
                if mode == "single":
                    # The offline Single must run unattended, including after a restart.
                    page.locator("#agent-options summary").click()
                    for key in ("loop", "exit_on_completion"):
                        choice = page.locator(f'[data-launch-key="{key}"]')
                        expect(choice.locator("option").first).to_have_text("Off")
                        choice.select_option("true")
                    expect(page.locator("#launch")).to_be_enabled()
                assert not writes and not list(client.tasks())
                page.locator("#launch").click()
                expect(page.locator("#submitted-id")).to_have_text("task-1")
                expect(page.locator("#launch-draft")).to_be_hidden()
                progress = page.locator("#task-status")
                initial = wait_for_evidence(client, "task-1")
                assert not initial["terminal_api"]["enabled"]
                expect(page.locator("#task-receipt")).to_contain_text(initial["client_id"])
                expect(progress).to_contain_text("Verified", timeout=15000)
                assert len(writes) == 1
                assert initial["task_outcome"] == "succeeded" and initial["evidence_status"] == "accepted"
                expect(page.locator("#launch")).to_be_disabled()
                assert not preview_errors and initial["workspace_dir"].endswith("@browser")
                page.reload()
                expect(page.locator("#submitted-id")).to_have_text("task-1")
                expect(page.locator("#submitted-inputs")).to_contain_text("DUT.v")
                expect(page.locator("#submitted-inputs")).to_contain_text("README.md")
                expect(page.locator("#open-task")).to_have_attribute(
                    "href", "/task/?task_id=task-1&expected_client_id=" + initial["client_id"])
                assert len(writes) == 1
                page.locator("#open-task").click()
                initial_receipt = page.url
                page.get_by_role("link", name="Resume task in Launch").click()
                expect(page.locator("#existing-submit")).to_be_enabled()
                page.reload()
                expect(page.locator("#existing-summary")).to_contain_text(initial["client_id"])
                other = context.new_page()
                other.goto(page.url)
                expect(other.locator("#existing-submit")).to_be_enabled()
                assert len(writes) == 1 and client.task("task-1")["client_id"] == initial["client_id"]
                if mode == "multi":
                    for tab in (page, other):
                        tab.locator("#resume-stage").fill("0")
                        tab.once("dialog", lambda dialog: dialog.accept())
                    page.locator("#resume-advanced summary").click()
                    page.locator('[data-option="max_subs"]').fill("2")
                    page.locator("#resume-preview").click()
                    expect(page.locator("#existing-result")).to_contain_text("max_subs = 2")
                    assert len(writes) == 1
                page.locator("#existing-submit").click()
                expect(page.locator("#existing-result a")).to_be_visible()
                assert len(writes) == 2
                body = writes[-1].post_data_json
                changes = {"force_stage_index": 0, "max_subs": 2} if mode == "multi" else {}
                assert set(body) == {"task_id", "workspace_id", "expected_client_id", "submission_key", *changes}
                assert changes.items() <= body.items()
                assert body["expected_client_id"] == initial["client_id"]
                other.locator("#existing-submit").click()
                expect(other.locator("#existing-result")).to_contain_text("Review current task")
                expect(other.locator("#existing-submit")).to_be_disabled()
                other.reload()
                expect(other.locator("#existing-result")).to_contain_text("Execution changed")
                assert len(writes) == 3
                finished = wait_for_evidence(client, "task-1")
                assert finished["client_id"] != initial["client_id"]
                assert finished["evidence_status"] == "accepted", (finished.get("error"), finished.get("launch_error"))
                assert finished["task_outcome"] == "succeeded" and finished["agent_mode"] == mode
                assert not (root / "global").exists() and len(list(client.tasks())) == 1
                expect(page.locator("#existing-result")).to_contain_text(finished["client_id"])
                page.locator("#existing-result a").click()
                expect(page.locator("#task-detail")).to_contain_text(finished["client_id"])
                page.goto(web.url() + "/launch/")
                expect(page.locator("#task-receipt")).to_contain_text(initial["client_id"])
                progress = page.locator("#launch-progress")
                expect(progress).to_contain_text(finished["client_id"])
                expect(progress).to_contain_text("Earlier execution", timeout=15000)
                expect(progress.locator("[data-rows] > div").filter(has_text=finished["client_id"])).to_contain_text("Verified")
                assert len(writes) == 3
                assert client.history("task-1", client_id=initial["client_id"])["task"]["task_outcome"] == "succeeded"
                other.goto(initial_receipt)
                prior = other.get_by_role("link", name="View the requested execution")
                expect(prior).to_have_attribute("href", "/task/history/?task=task-1&client=" + initial["client_id"])
                expect(other.get_by_role("link", name="Resume task in Launch")).to_have_count(0)
                assert len(writes) == 3

                # Both pages must delete the actual task, including the preceding execution.
                dashboard = mode == "single"
                page.goto(web.url() + ("/" if dashboard else "/task/"))
                page.locator("#show-task-controls" if dashboard else "#show-delete-controls").check()
                delete = page.locator('button[data-action="delete"][data-task="task-1"]').first
                expect(delete).to_have_attribute("data-client", finished["client_id"])
                page.once("dialog", lambda dialog: dialog.dismiss())
                delete.click()
                task_dir = Path(finished["workspace_dir"])
                assert task_dir.is_dir() and client.task("task-1")["client_id"] == finished["client_id"]
                page.once("dialog", lambda dialog: dialog.accept())
                with page.expect_response(lambda r: r.request.method == "DELETE") as deleted:
                    delete.click()
                assert deleted.value.ok, deleted.value.text()
                expect(delete).to_have_count(0)
                assert not task_dir.exists() and not list(client.tasks())
                assert not client.history("task-1")["history"]
                page.goto(web.url() + ("/task/" if dashboard else "/"))
                other_list = page.locator("#task-rows" if dashboard else "#agents-tbody")
                expect(other_list).to_contain_text("No managed tasks")
                assert (root.parent / "inputs/DUT.v").is_file()
            finally:
                browser.close()
    finally:
        web.stop()


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_web_launch_completes_after_closing_its_listener(offline_project, mode):
    """A Web form can start either executor without Global or a permanently open Web port."""
    from ucagent.launcher.master import ensure_master

    root, plugin, config = offline_project
    config = web_inputs(root, plugin, config)
    run_web_workflow(ensure_master(root), root, config, mode)


def run_web_workflow(client, root, config, mode):
    """Confirm one Launch form, then verify the task after the public listener closes."""
    import requests
    from ucagent.launcher.master import WebPublication
    from ucagent.interfaces.server.api_client import ApiClient

    web = WebPublication(client, host="127.0.0.1", port=0, sock="", password="fixture-web")
    assert web.start()[0]
    try:
        transport = ApiClient(web.url(), web.password)
        roots = transport.request("GET", "/api/launch/file-roots")["roots"]
        form = {"source_root": next(item["id"] for item in roots if item["name"] == "inputs"),
                "source_path": "", "agent_mode": mode, "dut_name": "DUT",
                "workflow": "multi-evidence:verify", "config": str(config),
                "source_files": '["DUT.v","README.md"]',
                "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}',
                "launch_options": '{"loop":true,"embed_tools":"off","exit_on_completion":true}'}
        response = requests.post(web.url() + "/api/launch/start", data=form, auth=("", web.password), timeout=15)
        assert response.ok, response.text
        admitted = response.json()["task"]
    finally:
        assert web.stop()[0]
    task = wait_for_evidence(client, admitted["task_id"], client_id=admitted["client_id"])
    assert task["submission_source"] == "web" and task["agent_mode"] == mode
    assert not task.get("owner_session_id") and not (root / "global").exists()
    assert task.get("evidence_status") == "accepted", (task.get("error"), task.get("launch_error"))
    assert task["task_outcome"] == "succeeded"
    if mode == "multi":
        assert SuperAgentView(SavedTaskViews(root, task["task_id"]), task["task_id"]).snapshot()["children"]


def test_six_workflows_share_one_master_and_preserve_their_identities(offline_project):
    """Interleave all entrypoints with the same DUT, configuration, owner process and archive."""
    from ucagent.util.workspace_identity import read_workspace_identity

    root, plugin, config = offline_project
    config = web_inputs(root, plugin, config)
    entry = next(plugin.glob("src/*/__init__.py"))
    entry.write_text(entry.read_text().replace('        path = Path(self.workspace) / "out/result.txt"', """
        import sys, threading
        assert not any(key.startswith(("ucagent.core.orchestration.service", "ucagent.core.tools.global_agent",
                                       "ucagent.runtime.global_session")) for key in sys.modules)
        assert not any("global" in thread.name.lower() for thread in threading.enumerate())
        assert self.cfg.get_value("agent.backend.key_name") == "fixture_multi"
        assert self.cfg.get_value("output") == "out" and self.cfg.get_value("skill.enabled") is False
        path = Path(self.workspace) / "out/result.txt" """))
    generation = None
    clients = set()
    for index, (source, mode) in enumerate((
            ("cli", "single"), ("web", "multi"), ("cli", "multi"), ("web", "single"),
            ("global", "single"), ("global", "multi")), 1):
        if source == "web":
            run_web_workflow(MasterTaskClient.discover(root), root, config, mode)
        else:
            args = command(root, plugin, config, mode, orchestrated=source == "global")
            args[args.index("--start" if source == "global" else "run") + 1] = str(root.parent / "inputs")
            invoke(args)
        client = MasterTaskClient.discover(root)
        generation = generation or client.generation
        assert client.generation == generation and len(list(client.tasks())) == index
        task = client.task(f"task-{index}")
        assert task["submission_source"] == source and task["agent_mode"] == mode
        assert task["agent_role"] == ("single" if mode == "single" else "super")
        assert bool(task.get("owner_session_id")) == bool(task.get("request_id")) == (source == "global")
        assert (root / "global").exists() == (source == "global")
        assert task["client_id"] not in clients
        clients.add(task["client_id"])
        identity = read_workspace_identity(task["workspace_dir"])
        assert identity["agent_mode"] == mode and identity["task_id"] == task["task_id"] and identity["prepared"]
        assert task["task_outcome"] == "succeeded" and task["evidence_status"] == "accepted"
        archive = root / ".ucagent/master_db/task_history" / task["task_id"] / task["client_id"]
        assert (archive / "accepted/out/result.txt").read_text() == "evidence"
    assert read_workspace_identity(root)["kind"] == "global"


@pytest.mark.parametrize("boundary", ["prepared", "dispatch", "report", "archived"])
def test_master_crash_reopens_the_same_execution_without_replaying_work(offline_project, boundary):
    """Crash only the isolated owner, before it can flush its next lifecycle transition."""
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.master import ensure_master
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.submission import _local_request
    root, plugin, config = offline_project
    args = get_args(command(root, plugin, config, "single")[2:])
    _, payload, _, _ = _local_request(LaunchRequest(**parse_launch_options(args)), args)
    script = """
import os, sys
from ucagent.launcher.master import LocalMaster
host = LocalMaster(sys.argv[1], 60)
manager = host.server.management
boundary = sys.argv[2]
def crash(*args, **kwargs):
    os._exit(74)
if boundary == 'prepared':
    manager._publish_preparation = crash
elif boundary == 'dispatch':
    host.server._start_task_process = crash
elif boundary == 'report':
    report = manager.evidence.report
    def interrupt(*args, **kwargs):
        report(*args, **kwargs)
        crash()
    manager.evidence.report = interrupt
elif boundary == 'archived':
    finalize = manager.evidence.finalize
    def interrupt(*args, **kwargs):
        result = finalize(*args, **kwargs)
        if result['evidence_status'] == 'accepted':
            crash()
        return result
    manager.evidence.finalize = interrupt
host.run()
"""
    with (root.parent / "master.log").open("w") as log, subprocess.Popen(
            [sys.executable, "-c", script, str(root), boundary], cwd=ROOT, stdout=log, stderr=log) as owner:
        try:
            deadline = time.monotonic() + 25
            while (client := MasterTaskClient.discover(root)) is None:
                assert owner.poll() is None and time.monotonic() < deadline
                time.sleep(.1)
            admitted = client.local("submit", payload)
            assert owner.wait(timeout=45) == 74
        finally:
            if owner.poll() is None:
                owner.terminate()
    restored = ensure_master(root)
    assert restored.generation != client.generation
    replay = restored.local("submit", payload)
    assert replay["client_id"] == admitted["client_id"]
    deadline = time.monotonic() + 25
    while True:
        [task] = list(restored.tasks())
        assert task["client_id"] == admitted["client_id"]
        if task["process_status"] in {"stopped", "failed"} and (boundary == "dispatch"
                or task.get("evidence_status") in {"rejected", "accepted", "missing"}):
            break
        assert time.monotonic() < deadline, (task["process_status"], task.get("evidence_status"))
        time.sleep(.2)
    if boundary in {"prepared", "archived"}:
        assert task["task_outcome"] == "succeeded" and task["evidence_status"] == "accepted"
    elif boundary == "dispatch":
        assert task["process_status"] == "failed" and "claimed" in task["error"]
        assert task.get("evidence_status") != "accepted"
    else:
        assert task["evidence_status"] == "rejected" and task["task_outcome"] != "succeeded"
    assert len(list(root.glob("task-*@*"))) == 1


@pytest.mark.parametrize("terminal", ["web-terminal", "web-console"])
def test_browser_terminal_input_controls_the_admitted_execution(offline_project, tmp_path, terminal):
    """Run a real WebSocket terminal against one managed worker without desktop dependencies."""
    import asyncio
    import base64
    import socket
    import aiohttp

    root, plugin, config = offline_project
    args = command(root, plugin, config, "single")
    args.remove("--loop")
    args.remove("--exit-on-completion")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (tmp_path / "terminal.key").write_text("fixture-terminal")
    args += ["--backend", "langchain", "--ui"]
    args += (["console", "--web-terminal", "--terminal-listen", f"127.0.0.1:{port}", "--terminal-password-file"]
             if terminal == "web-terminal" else ["web", "--web-listen", f"127.0.0.1:{port}", "--web-password-file"])
    args.append(str(tmp_path / "terminal.key"))
    output = tmp_path / "terminal.log"
    with output.open("w") as stream, subprocess.Popen(args, cwd=ROOT, stdin=subprocess.PIPE,
            stdout=stream, stderr=stream, text=True, start_new_session=True) as process:
        try:
            deadline = time.monotonic() + 40
            while True:
                client = MasterTaskClient.discover(root)
                tasks = list(client.tasks()) if client else []
                if tasks and tasks[0].get("cmd_api", {}).get("status") == "running":
                    break
                assert process.poll() is None and time.monotonic() < deadline, output.read_text()[-800:]
                time.sleep(.15)
            [task] = tasks

            async def verify_terminal():
                auth = base64.b64encode(b":fixture-terminal").decode()
                async with aiohttp.ClientSession(headers={"Authorization": f"Basic {auth}"}) as http:
                    async with http.ws_connect(f"http://127.0.0.1:{port}/ws") as ws:
                        async def wait_for_output(expected):
                            text = ""
                            try:
                                async with asyncio.timeout(18):
                                    while expected not in text:
                                        msg = await ws.receive()
                                        assert msg.type in (aiohttp.WSMsgType.BINARY, aiohttp.WSMsgType.TEXT), text[-500:]
                                        text += msg.data.decode(errors="replace") if isinstance(msg.data, bytes) else msg.data
                            except TimeoutError:
                                pytest.fail(f"Missing {expected}: {text[-500:]!r}")

                        await wait_for_output("(UnityChip)")
                        await ws.send_str("shell sleep 30\r")
                        await wait_for_output("] shell: ")
                        await ws.send_str("\x03")
                        await wait_for_output("shell sleep 30: cancelled")
                        await ws.send_str("shell printf 'WEB_''TERMINAL_OK\\n'\r")
                        await wait_for_output("WEB_TERMINAL_OK")

            asyncio.run(verify_terminal())
            assert client.task(task["task_id"])["client_id"] == task["client_id"]
            assert client.task(task["task_id"])["process_status"] == "running"
            client.stop_task(task["task_id"], expected_client_id=task["client_id"])
            process.wait(timeout=25)
        finally:
            if process.poll() is None:
                process.terminate()


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_minimal_resume_and_conflicting_intent(offline_project, mode):
    """A numbered workspace owns selection even when the user supplies no flags."""
    root, plugin, config = offline_project
    invoke(command(root, plugin, config, mode))
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    path = Path(first["workspace_dir"])
    minimal = [sys.executable, str(ROOT / "ucagent.py"), "resume", "--path", str(path), "--dut", "DUT"]
    if mode == "multi":
        minimal += ["--from-stage", "0"]
    preview = json.loads(invoke([*minimal[:2], "plan", *minimal[3:], "--no-loop", "--mcp", "full",
                                 "--override", "runtime_options.agent_model_enabled=False"]).stdout)
    assert preview["task_id"] == first["task_id"] and preview["agent_mode"] == mode
    assert preview["agent_model_enabled"] is False
    assert "client_launch" not in preview and "task_environment" not in preview
    opposite = "single" if mode == "multi" else "multi"
    for extra in (["--" + opposite], ["--override", "runtime_options.agent_mode=" + opposite],
                  ["--loop", "--override", "runtime_options.agent_model_enabled=False"]):
        result = subprocess.run([*minimal, *extra], cwd=ROOT, capture_output=True, text=True, timeout=30)
        assert result.returncode != 0
        if "--loop" in extra:
            assert "agent_model_enabled" in result.stdout + result.stderr
        [unchanged] = list(client.tasks())
        assert unchanged["client_id"] == first["client_id"] and unchanged["evidence_status"] == "accepted"
    options = ["--no-loop", "--loop-msg", "hello", "--backend", "fixture_multi", "--embed-tools", "off",
               "--exit-on-completion"]
    if mode == "multi":
        options.extend(["--max-subs", "2"])
    inspection = [*minimal[:2], "plan", *minimal[3:]]
    implicit = json.loads(invoke([*inspection, *options]).stdout)
    explicit = json.loads(invoke([*inspection, "--" + mode, *options]).stdout)
    assert implicit["agent_mode"] == explicit["agent_mode"] == mode
    assert implicit["backend"] == explicit["backend"] == "fixture_multi"
    invoke([*minimal, "--exit-on-completion", "--loop"])
    [last] = list(client.tasks())
    assert last["task_id"] == first["task_id"] and last["client_id"] != first["client_id"]
    assert last["agent_mode"] == mode and last["evidence_status"] == "accepted"

    client.local("stop")
    deadline = time.monotonic() + 15
    while MasterTaskClient.discover(root):
        assert time.monotonic() < deadline
        time.sleep(.2)
    # Closing the HTTP listener precedes SQLite's last checkpoint. Take the
    # baseline only once the previous writer has actually released the store.
    import fcntl
    with (root / ".ucagent/master_db/writer.lock").open("rb") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                assert time.monotonic() < deadline
                time.sleep(.05)
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}
    cold = json.loads(invoke([*minimal[:2], "plan", *minimal[3:], "--no-loop", "--mcp", "full",
                              "--override", "runtime_options.agent_model_enabled=False"]).stdout)
    assert cold == preview and not MasterTaskClient.discover(root)
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_preflight_rejects_unsafe_or_unexecutable_new_tasks(offline_project, mode):
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.submission import preview_cli
    source, plugin, config = offline_project
    root = source.parent / "preflight"
    args = command(source, plugin, config, mode)[2:]
    args[0] = "plan"
    args[args.index("--root") + 1] = str(root)
    disabled = ["--override", "runtime_options.agent_model_enabled=False"]
    for extra, reason in [
        (["--from-stage", "1"], "force_stage_index"), (disabled, "loop startup"),
        (["--no-loop", *disabled], "one-shot"),
        (["--no-loop", "--ui", "console", "--icmd", "chat test", *disabled], "startup command"),
    ]:
        words = [*args, *extra]
        if "--no-loop" in extra:
            words.remove("--loop")
        cli = get_args(words)
        with pytest.raises(ValueError, match=reason):
            preview_cli(LaunchRequest(**parse_launch_options(cli)), cli)
        assert not root.exists()


@pytest.mark.parametrize("explicit", [False, True])
def test_resume_environment_follows_yaml_references(offline_project, monkeypatch, explicit):
    """The submitter supplies values, including empty and absent values, through the real YAML graph."""
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.submission import _local_request
    from ucagent.runtime.management.command import launch_environment
    from ucagent.runtime.management.settings import resolve_child_settings
    from ucagent.core.plugins import load_plugin
    from ucagent.core.task.catalog import CatalogEntry
    from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity

    root, plugin, config = offline_project
    ref = "multi-evidence:verify"
    task_id, path = allocate_task_workspace(root, "DUT", ref)
    source = str(plugin / "ucagent-plugin.toml")
    write_workspace_identity(path, "single", "DUT", prepared=True, task_id=task_id, workflow=ref,
                             launch={"config": str(config), "applications": [ref], "application_sources": [source]})
    with config.open("a") as stream:
        stream.write('include: included.yaml\noutput: "$(TEST_OUTPUT: default)"\n'
                     'init_cmds: ["$(expand: commands.yaml::values)"]\n')
    config.with_name("included.yaml").write_text('template_overwrite:\n  VALUE: "$(ref: values.yaml::name)"\n'
                                                 '  EMPTY: "$(TEST_EMPTY: fallback)"\n')
    config.with_name("values.yaml").write_text('name: "$(TEST_REFERENCE: fallback)"\n')
    config.with_name("commands.yaml").write_text('values: ["$(TEST_COMMAND: help)", "$(TEST_ABSENT: status)"]\n')
    caller = {"TEST_OUTPUT": "caller", "TEST_REFERENCE": "nested", "TEST_EMPTY": "", "TEST_COMMAND": "pwd"}
    for key, value in caller.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("TEST_ABSENT", raising=False)
    monkeypatch.setenv("UNRELATED_CALLER_VALUE", "fixture-private")
    cli = get_args(["resume", "--path", str(path), "--dut", "DUT", "--ui", "console", *(["--config", str(config)] if explicit else [])])
    _, payload, identity, _ = _local_request(LaunchRequest(**parse_launch_options(cli)), cli)
    assert "UNRELATED_CALLER_VALUE" not in payload["task_environment"]
    assert "TEST_ABSENT" in payload["task_environment"] and payload["task_environment"]["TEST_ABSENT"] is None
    master_defaults = {name: "master" for name in [*caller, "TEST_ABSENT"]}
    env = launch_environment(payload, master_defaults)
    assert {key: env[key] for key in caller} == caller and "TEST_ABSENT" not in env
    owner = load_plugin(source)
    entry = CatalogEntry(ref, owner, owner.plugin.workflows[0])
    req = {**identity["launch"], **payload, "agent_role": "single", "workflow": ref, "dut_name": "DUT"}
    _, settings = resolve_child_settings(path, {owner.plugin.name: owner}, entry, req, env)
    assert settings.output == "caller"
    assert settings.template_overwrite.VALUE == "nested" and settings.template_overwrite.EMPTY == ""
    assert settings.init_cmds == ["pwd", "status"]


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_task_tui_round_trip_and_attach_keep_execution(offline_project, mode):
    """A real PTY can return twice to the same live session and reopen the same worker."""
    import pty
    import select

    root, plugin, config = offline_project
    args = command(root, plugin, config, mode)
    args.remove("--loop")
    args.remove("--exit-on-completion")
    args += ["--ui", "tui", "--no-exit-on-completion"]

    def interact(argv, *, repeat=False):
        """Wait for alternate-screen teardown before entering Console commands."""
        master, slave = pty.openpty()
        proc = subprocess.Popen(argv, cwd=ROOT, stdin=slave, stdout=slave, stderr=slave,
                                env={**os.environ, "TERM": "xterm-256color"})
        os.close(slave)
        received = bytearray()
        position = 0

        def until(marker):
            """Capture only new terminal data and include a bounded diagnostic on failure."""
            nonlocal position
            deadline = time.monotonic() + 45
            while received.find(marker, position) < 0:
                assert proc.poll() is None and time.monotonic() < deadline, received[-3500:]
                if select.select([master], [], [], .1)[0]:
                    received.extend(os.read(master, 65536))
            position = received.index(marker, position) + len(marker)

        try:
            for _ in range(2 if repeat else 1):
                if _:
                    os.write(master, b"tui\n")
                until(b"\x1b[?1049h")
                until(b"Close TUI")
                if mode == "multi":
                    until(b"Super")
                time.sleep(.3)
                os.write(master, b"q\r")
                until(b"\x1b[?1049l")
                until(b"(UnityChip) ")
            os.write(master, b"q\n")
            until(b"Reattach with ucagent attach task-1 --root")
            assert proc.wait(8) == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)
            os.close(master)

    interact(args, repeat=True)
    client = MasterTaskClient.discover(root)
    [task] = list(client.tasks())
    assert task["process_status"] == "running"
    interact([sys.executable, "-m", "ucagent", "attach", "--path", task["workspace_dir"]])
    [same] = list(client.tasks())
    assert same["process_status"] == "running"
    assert (same["client_id"], same["pid"]) == (task["client_id"], task["pid"])


@pytest.mark.parametrize("already_stopped", [True, False])
def test_fast_stop_during_console_attach_is_not_acceptance(already_stopped, monkeypatch):
    """Losing a terminal open to a confirmed stop never retries the open or invents acceptance."""
    from types import SimpleNamespace
    from ucagent.launcher.submission import follow
    from ucagent.runtime.task_contracts import TaskUnavailable

    stopped = dict(task_id="task-1", workspace_dir="/project/task-1", client_id="run",
                   process_status="stopped", exit_code=0, receipt_required=True,
                   evidence_status="rejected", task_outcome="cancelled")
    opened = []
    class Client:
        def task(self, task_id):
            return stopped

        def cmd(self, *args, **kwargs):
            opened.append(kwargs["body"]["action"])
            raise TaskUnavailable("closed")

    monkeypatch.setattr(time, "sleep", lambda _: None)
    running = dict(stopped, process_status="running", cmd_api={"status": "running"})
    request = SimpleNamespace(interface="console", completion_nonce=None)
    assert follow(Client(), stopped if already_stopped else running, request) == 0
    assert opened == ([] if already_stopped else ["open"])
    assert stopped["evidence_status"] == "rejected"
    stopped["task_outcome"] = "failed"
    assert follow(Client(), stopped, request) == 1


def _add_skipped_extra_stage(plugin: Path) -> None:
    """Extend the offline multi-evidence workflow with a default-skipped stage 1."""
    entry = next(plugin.glob("src/*/__init__.py"))
    entry.write_text(entry.read_text().replace(
        'return (path.is_file() and path.read_text() == "evidence"), "Write evidence to out/result.txt"',
        'return (path.is_file() and path.read_text() == "evidence"), "Write evidence to out/result.txt"\n'
        'class ExtraValidationChecker(Checker):\n'
        '    def __init__(self, cfg):\n'
        '        super().__init__()\n'
        '        self.cfg = cfg\n'
        '    def do_check(self, is_complete=False, **kwargs):\n'
        '        """Record each completion check with the active execution client_id."""\n'
        '        path = Path(self.workspace) / "out/result.txt"\n'
        '        ok = path.is_file() and path.read_text() == "evidence"\n'
        '        if ok and is_complete:\n'
        '            log = Path(self.workspace) / "out/extra_validation_runs.log"\n'
        '            client_id = str(self.cfg.get_value("agent_run.client_id", ""))\n'
        '            with log.open("a", encoding="utf-8") as fh:\n'
        '                fh.write(client_id + "\\n")\n'
        '        return ok, "Confirm out/result.txt for extra_validation"',
    ).replace(
        "checkers=(EvidenceChecker,),",
        "checkers=(EvidenceChecker, ExtraValidationChecker),",
    ))
    workflow_file = next(plugin.glob("src/*/workflow.yaml"))
    wf = yaml.safe_load(workflow_file.read_text())
    wf["stage"].append({
        "name": "extra_validation",
        "desc": "Run optional extra validation",
        "skip": True,
        "task": ["Verify out/result.txt, journal, Check, submit"],
        "output_files": ["out/result.txt"],
        "checker": [{"name": "extra_validation", "clss": "ExtraValidationChecker", "args": {}}],
    })
    workflow_file.write_text(yaml.safe_dump(wf))


@pytest.mark.parametrize("from_stage", [1, 0])
def test_super_resume_preserves_unskipped_stage_selection(offline_project, from_stage):
    """Rewinding a completed Super must preserve --unskip 1 and actually rerun stage 1."""
    root, plugin, config = offline_project
    _add_skipped_extra_stage(plugin)

    invoke([*command(root, plugin, config, "multi"), "--unskip", "1"])
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    assert first["task_id"] == "task-1"
    assert (first["task_outcome"], first["evidence_status"]) == ("succeeded", "accepted")
    first_receipt = json.loads(
        (root / ".ucagent/master_db/task_history/task-1" / first["client_id"] / "accepted/receipt.json").read_text()
    )
    assert [(s["index"], s["completed"], s["skipped"]) for s in first_receipt["stages"]] == [
        (0, True, False), (1, True, False),
    ]
    runs_log = Path(first["workspace_dir"]) / "out/extra_validation_runs.log"
    assert first["client_id"] in runs_log.read_text().splitlines()

    resume_cmd = [
        sys.executable, str(ROOT / "ucagent.py"), "resume", "task-1",
        "--root", str(root), "--from-stage", str(from_stage),
    ]
    preview = json.loads(invoke([*resume_cmd, "--preview"]).stdout)
    assert preview["force_stage_index"] == from_stage

    resumed = json.loads(invoke([*resume_cmd, "--exit-on-completion", "--loop"]).stdout)
    assert resumed["task_id"] == "task-1" and resumed["client_id"] != first["client_id"]
    second = wait_for_evidence(client, "task-1", client_id=resumed["client_id"], timeout=90)
    assert (second["task_outcome"], second["evidence_status"]) == ("succeeded", "accepted")
    second_receipt = json.loads(
        (root / ".ucagent/master_db/task_history/task-1" / second["client_id"] / "accepted/receipt.json").read_text()
    )
    assert [(s["index"], s["completed"], s["skipped"]) for s in second_receipt["stages"]] == [
        (0, True, False), (1, True, False),
    ]
    recorded_clients = runs_log.read_text().splitlines()
    assert second["client_id"] in recorded_clients, (
        f"extra_validation did not actually rerun on resume from stage {from_stage}: {recorded_clients}"
    )


def test_super_resume_rejects_unrunnable_skipped_stage(offline_project):
    """Selecting a stage whose effective skip state is true must fail explicitly."""
    root, plugin, config = offline_project
    _add_skipped_extra_stage(plugin)

    invoke(command(root, plugin, config, "multi"))
    client = MasterTaskClient.discover(root)
    [first] = list(client.tasks())
    assert (first["task_outcome"], first["evidence_status"]) == ("succeeded", "accepted")
    first_receipt = json.loads(
        (root / ".ucagent/master_db/task_history/task-1" / first["client_id"] / "accepted/receipt.json").read_text()
    )
    assert [(s["index"], s["completed"], s["skipped"]) for s in first_receipt["stages"]] == [
        (0, True, False), (1, False, True),
    ]

    for extra in (["--preview"], ["--exit-on-completion", "--loop"]):
        result = subprocess.run(
            [sys.executable, str(ROOT / "ucagent.py"), "resume", "task-1",
             "--root", str(root), "--from-stage", "1", *extra],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        assert result.returncode != 0, result.stdout + result.stderr
    assert client.task("task-1")["client_id"] == first["client_id"]

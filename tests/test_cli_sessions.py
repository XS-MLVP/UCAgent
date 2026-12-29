"""Managed CLI adapter tests with real subprocesses and authenticated MCP transport."""

import json
from pathlib import Path
import sys
import time

import pytest

from test_multi_agent import make_agent, stage
from ucagent.interfaces.server.sub_mcp import sub_endpoint


def wait_for_cli(service, plan_id=None, *, idle_timeout=20, timeout=60):
    """Bound both scheduler silence and total time across real CLI process launches."""
    start = progress = time.monotonic()
    last_event = None
    while True:
        now = time.monotonic()
        # Read only the last published event. A stuck scheduler may hold its
        # condition lock, so don't request a full status while joining its thread.
        events = service._events[-1:]
        if events and events[0] is not last_event:
            last_event = events[0]
            progress = now
        remaining = min(start + timeout, progress + idle_timeout) - now
        if remaining <= 0:
            event = last_event or {}
            pytest.fail(f"CLI did not finish after {now - start:.1f}s (idle {now - progress:.1f}s), "
                        f"workflow={service.workflow_state}, plan={plan_id}, "
                        f"last event={event.get('event')}, stage={event.get('stage_index')}, "
                        f"sub={event.get('sub_id')}, final={event.get('final')}")
        interval = min(remaining, 0.5)
        if plan_id is None:
            service.workflow_thread.join(interval)
            if not service.workflow_thread.is_alive():
                return
        else:
            result = service.wait(plan_id, interval)
            if result["plans"][plan_id]["state"] != "running":
                return result


@pytest.mark.parametrize("progress, expected", [(False, 2), (True, 5)])
def test_cli_wait_bounds_stalls_and_continuous_activity(monkeypatch, progress, expected):
    """Both a stalled last turn and an endless stream of events must fail the test."""
    from types import SimpleNamespace

    now = 0
    service = SimpleNamespace(workflow_state="running", _events=[])

    def join(interval):
        nonlocal now
        now += interval
        if progress:
            service._events.append({"event": "tool_evidence"})

    service.workflow_thread = SimpleNamespace(join=join, is_alive=lambda: True)
    monkeypatch.setattr(sys.modules[__name__], "time", SimpleNamespace(monotonic=lambda: now))
    with pytest.raises(pytest.fail.Exception, match="CLI did not finish"):
        wait_for_cli(service, idle_timeout=2, timeout=5)
    assert now == expected


@pytest.mark.parametrize("managed", [False, True])
def test_codex_mcp_validation_disables_all_inherited_servers(tmp_path, monkeypatch, managed):
    """The installed CLI accepts isolated tools with multiple inherited MCP transports."""
    import shutil
    from types import SimpleNamespace
    from ucagent.core.backends import get_backend
    from ucagent.util.config import Config, load_yaml_with_env_vars

    if shutil.which("codex") is None:
        pytest.skip("Codex CLI is not installed")
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text('''
[mcp_servers.first]
command = "unused-mcp-server"
[mcp_servers."second.with.dot"]
url = "http://127.0.0.1:1/mcp"
[mcp_servers.third]
command = "another-unused-mcp-server"
enabled = false
''')
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    owner = SimpleNamespace(workspace=str(tmp_path), is_break=lambda: False, test_tools=[],
                            execution_session=SimpleNamespace(directory=tmp_path / "session") if managed else None)
    cfg = Config(load_yaml_with_env_vars(Path(__file__).parents[1] / "ucagent/setting.yaml"))
    cfg.set_value("common.agent.backend.key_name", "codex")
    backend = get_backend(owner, cfg)
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:12345/mcp", "token": ""}
    try:
        env = backend.prepare()
        argv = backend._render_argv(backend.argv, backend._context())
        servers = backend._capture(argv + ["mcp", "list", "--json"], env)
        assert {server["name"]: server["enabled"] for server in servers} == {
            "first": False, "second.with.dot": False, "third": False,
            "ucagent_" + backend.session_key[:12]: True}
        assert not backend.prompt_file.exists()
    finally:
        backend.exit()


@pytest.mark.parametrize("existing", [False, True])
def test_codex_setup_override_installs_home_config(tmp_path, monkeypatch, existing):
    """Exercise the Master-compatible CLI override with an isolated native Codex home."""
    import shutil
    from ucagent.interfaces.cli.arguments import get_override_dict

    if shutil.which("codex") is None:
        pytest.skip("Codex CLI is not installed")
    codex_home = tmp_path / "codex home"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    home_config = codex_home / "config.toml"
    initial = '# operator configuration\nmodel = "existing-model"\n'
    if existing:
        codex_home.mkdir()
        home_config.write_text(initial)
    overrides = get_override_dict("common.agent.backend.key_name=codex,common.agent.backend.codex.args.cfg_bash_enable=True")
    agent = make_agent(tmp_path, multi=False, config_overrides=overrides)
    try:
        agent.require_backend()
        if existing:
            assert home_config.read_text() == initial
        else:
            import tomllib
            assert tomllib.loads(home_config.read_text()) == {"approval_policy": "never"}
            assert home_config.stat().st_mode & 0o777 == 0o600
        agent.backend.endpoint = {"url": "http://127.0.0.1:12345/mcp", "token": "test-mcp-token"}
        assert agent.backend.prepare() is not None
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("enabled", [False, True])
def test_sub_backend_startup_script_runs_once_when_used(tmp_path, enabled):
    """Two Codex profiles under an OpenCode Super share startup work."""
    log = tmp_path / "startup-runs"
    agent = make_agent(tmp_path, config_overrides={
        "common.agent.backend.key_name": "opencode",
        "common.agent.backend.codex.args.cfg_bash_enable": enabled,
        "common.agent.backend.codex.args.startup_bash_cmd": ["echo codex >> {CWD}/startup-runs"],
    }, profiles={'default': {'agent': {'backend': {'key_name': 'codex'}}, 'system': 'Work'}, 'reviewer': {'agent': {'backend': {'key_name': 'codex'}}, 'system': 'Review'}})
    try:
        assert not agent.multi_agent.records and not log.exists()
        from ucagent.core.multi_agent.super_agent.contracts import profile_backend_config
        for profile in agent.multi_agent.settings.profiles.values():
            agent.backend_startup.run(agent.workspace, profile_backend_config(agent.cfg, profile))
        if enabled:
            assert log.read_text().splitlines() == ["codex"]
        else:
            assert not log.exists()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("backend_name", ["claude", "codex", "copilot", "kilo", "opencode", "qwen", "client_a"])
def test_managed_cli_super_and_subtree_resume_without_langchain(tmp_path, monkeypatch, backend_name):
    """One factory controls Super/Sub; ordinary child replies preserve the sub session."""
    import ucagent.core.backends.langchain.agent as langchain

    def forbidden(*args, **kwargs):
        """Fail if CLI execution tries to construct a LangChain model."""
        pytest.fail("CLI mode tried to construct a LangChain model")

    monkeypatch.setattr(langchain, "get_chat_model", forbidden)
    import ucagent.core.agent.session as sessions
    factory = sessions.get_backend
    created = []

    def record_backend(owner, cfg):
        """Record actual factory-created instances without replacing their execution."""
        backend = factory(owner, cfg)
        created.append(backend)
        return backend

    monkeypatch.setattr(sessions, "get_backend", record_backend)
    helper = Path(__file__).parent / "helpers" / "session_cli.py"
    launcher = tmp_path / "fixture-cli"
    launcher.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(helper)!r}, run_name='__main__')\n")
    launcher.chmod(0o700)
    overrides = {"common.agent.backend.key_name": backend_name, f"common.agent.backend.{backend_name}.args.executable": str(launcher)}
    if backend_name == "client_a":
        overrides.pop("common.agent.backend.client_a.args.executable")
        overrides["common.agent.backend.client_a"] = {
            "clss": "ucagent.core.backends.cmdline.UCAgentCmdLineBackend",
            "args": {"argv": [str(launcher), "--dialect-simple"],
                     "resume_args": ["--resume-id", "{{ session_id }}"],
                     "output": {"format": "jsonl", "events": [
                         {"match": {"event": "start"}, "session": "conversation"},
                         {"match": {"event": "message"}, "text": "body.text"},
                         {"match": {"event": "done"}, "done": True}]}}}
    if backend_name == "codex":
        overrides["common.agent.backend.codex.args.cfg_bash_enable"] = True
        overrides["common.agent.backend.codex.args.startup_bash_cmd"] = ["echo startup >> {CWD}/startup-runs"]
    agent = make_agent(tmp_path, stages=[stage("root", stage=[
        stage("first", output_files=["out/first.txt"]), stage("second", output_files=["out/second.txt"])]),
        stage("next", output_files=["out/next.txt"])], config_overrides=overrides)
    agent.multi_agent.endpoint_factory = sub_endpoint
    try:
        agent.multi_agent.start_workflow()
        wait_for_cli(agent.multi_agent)
        assert agent.multi_agent.workflow_state == "completed", agent.multi_agent.status()
        history = agent.multi_agent.sub_history_page()
        records = history["subs"]
        assert not history["has_more"]
        assert len(records) == 2 and all(r["sub_attempt"] == 1 for r in records)
        assert len({r["sub_id"] for r in records}) == 2
        assert all(r["state"] == "verified" for r in records)
        assert len(created) == 3 and created[0] is agent.backend
        created = created[1:]
        calls = [json.loads(line) for line in (created[0].vagent.session_dir / "invocations.jsonl").read_text().splitlines()]
        assert len(calls) == 2 and [call["resumed"] for call in calls] == [False, True]
        assert calls[0]["session_id"] == calls[1]["session_id"]
        assert calls[0]["pid"] != calls[1]["pid"]
        assert len({agent.backend.cli_session_id, *(backend.cli_session_id for backend in created)}) == 3
        assert all(backend.vagent.closed for backend in created)
        assert agent.get_tool_by_name("SubAgentTool").call_count == 2
        assert agent.backend._call_count == 3
        assert agent.backend.get_statistics()["model_rounds"] is None
        assert all((tmp_path / f"out/{name}.txt").exists() for name in ("first", "second", "next"))
        if backend_name == "codex":
            assert (tmp_path / "startup-runs").read_text().splitlines() == ["startup"]
    finally:
        agent.set_break(True)
        agent._startup_cleanup.close()


@pytest.mark.parametrize("backend_name", ["codex", "opencode"])
def test_managed_cli_keeps_all_batches_in_one_sub_session(tmp_path, backend_name):
    """Real CLI subprocess/MCP resumes retain batch ownership after a rejected early result."""
    from test_multi_agent_submission import batch_stage

    helper = Path(__file__).parent / "helpers" / "session_cli.py"
    executable = tmp_path / "batch-cli"
    executable.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv.insert(1, '--batch-fixture')\n"
                          f"runpy.run_path({str(helper)!r}, run_name='__main__')\n")
    executable.chmod(0o700)
    agent = make_agent(tmp_path, stages=[batch_stage()], config_overrides={
        "common.agent.backend.key_name": backend_name, f"common.agent.backend.{backend_name}.args.executable": str(executable)})
    subs = []

    def run(sub):
        """Observe identity while preserving the production backend and endpoint lifecycle."""
        subs.append(sub)
        sub.run_backend()

    agent.multi_agent.runner_factory = run
    agent.multi_agent.endpoint_factory = sub_endpoint
    try:
        agent.multi_agent.submit({"plan_id": "batches", "tasks": [{"task_ref": "work", "instruction": "Complete all batches"}]})
        result = wait_for_cli(agent.multi_agent, "batches")
        assert result["plans"]["batches"]["state"] == "completed", result
        assert len(subs) == result["metrics"]["sub_attempt_starts"] == 1
        assert subs[0].record.sub_attempt == 1 and subs[0].closed
        calls = [json.loads(line) for line in (subs[0].session_dir / "invocations.jsonl").read_text().splitlines()]
        assert [entry["resumed"] for entry in calls] == [False, True]
        assert calls[0]["session_id"] == calls[1]["session_id"]
        assert calls[0]["pid"] != calls[1]["pid"]
        assert not any(event["event"] == "task_retry_suppressed" for event in result["events"])
    finally:
        agent._startup_cleanup.close()


def test_cli_events_do_not_leak_raw_structures_or_switch_identity(tmp_path):
    """Render only message text and reject an unexpected session after resume."""
    from types import SimpleNamespace
    from uuid import uuid4
    from ucagent.core.backends import get_backend
    from ucagent.util.config import Config, load_yaml_with_env_vars
    messages = []
    owner = SimpleNamespace(workspace=str(tmp_path), message_echo=messages.append)
    cfg = Config(load_yaml_with_env_vars(Path(__file__).parents[1] / "ucagent/setting.yaml"))
    cfg.set_value("common.agent.backend.key_name", "codex")
    backend = get_backend(owner, cfg)
    backend.init()
    try:
        backend.process_output(json.dumps({"type": "item.completed", "item": {
            "type": "agent_message", "text": "answer", "metadata": {"private": "omit"}}}))
        backend.process_output('{"type":"unknown","secret":"omit"}')
        assert messages == ["answer"]
        backend.process_output(json.dumps({"type": "thread.started", "thread_id": str(uuid4())}))
        with pytest.raises(RuntimeError, match="different session"):
            backend.process_output(json.dumps({"type": "thread.started", "thread_id": str(uuid4())}))
    finally:
        backend.exit()


@pytest.mark.parametrize("backend,sub_backend", [
    ("langchain", "langchain"), ("opencode", "opencode"), ("opencode", "langchain"),
    ("langchain", "opencode"),
])
def test_backends_share_dependency_validation_and_capacity(tmp_path, monkeypatch, backend, sub_backend):
    """Actual backend instances execute A/B then C through the same bounded scheduler."""
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langchain_core.outputs import ChatGeneration, ChatResult
    import re
    import ucagent.core.backends.langchain.agent as langchain

    class FileModel(BaseChatModel):
        """Represent file production through real model and managed tool boundaries."""

        @property
        def _llm_type(self):
            """Identify the offline model without network configuration."""
            return "offline-file-sub"

        def bind_tools(self, tools, **kwargs):
            """Retain task boundaries supplied by the production backend."""
            assert not {"Complete", "Check", "SubAgentTool"} & {tool.name for tool in tools}
            return self

        def get_num_tokens_from_messages(self, messages, tools=None):
            """Avoid optional tokenizer downloads in this scheduling test."""
            return 20

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            """Write the requested file, then submit after its real tool response."""
            written = any(isinstance(msg, ToolMessage) and msg.name == "EditTextFile" for msg in messages)
            text = next(msg.content for msg in messages if isinstance(msg, HumanMessage))
            path = re.search(r"out/[abc]\.txt", text).group()
            message = AIMessage(content="", tool_calls=[{
                "name": "SubmitTaskResult" if written else "EditTextFile", "id": "submit" if written else "write",
                "args": {"summary": "Produced evidence"} if written else {"path": path, "content": "evidence"}}])
            return ChatResult(generations=[ChatGeneration(message=message)])

    def model_factory(*args, **kwargs):
        """Fail a CLI fallback; allocate a fresh scripted model for LangChain sessions."""
        assert sub_backend == "langchain"
        return FileModel()

    monkeypatch.setattr(langchain, "get_chat_model", model_factory)
    monkeypatch.setattr(langchain, "negotiate_openai_api_mode", lambda *a, **kw: None)
    helper = Path(__file__).parent / "helpers" / "session_cli.py"
    executable = tmp_path / "fixture-cli"
    executable.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(helper)!r}, run_name='__main__')\n")
    executable.chmod(0o700)
    agent = make_agent(tmp_path, max_parallel_subs=2, stages=[stage("files", output_files=[f"out/{n}.txt" for n in "abc"])],
                       profiles={'default': {'agent': {'backend': {'key_name': sub_backend}}, 'system': 'Produce checked evidence'}},
                       config_overrides={"common.agent.backend.key_name": backend, "common.agent.backend.opencode.args.executable": str(executable)})
    agent.multi_agent.endpoint_factory = sub_endpoint
    try:
        agent.multi_agent.submit({"plan_id": "dag", "scope": "task", "tasks": [
            {"task_ref": name, "instruction": f"Write out/{name}.txt", "outputs": [f"out/{name}.txt"],
             "depends_on": ["a", "b"] if name == "c" else [],
             "inputs": ["out/a.txt", "out/b.txt"] if name == "c" else []} for name in "abc"]})
        result = wait_for_cli(agent.multi_agent, "dag")
        assert result["plans"]["dag"]["state"] == "completed", result
        active, peak, verified = 0, 0, set()
        task_refs = result["plans"]["dag"]["task_refs"]
        for event in result["events"]:
            if event["event"] == "task_started":
                if event["sub_id"] == task_refs["c"]:
                    assert verified == {task_refs["a"], task_refs["b"]}
                active += 1
                peak = max(peak, active)
            elif event["event"] == "task_finished":
                assert event["state"] == "verified"
                verified.add(event["sub_id"])
                active -= 1
        assert peak == 2 and active == 0
        assert all((task["budget"]["model_rounds_used"] is None) == (sub_backend != "langchain")
                   for task in result["tasks"])
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("mode", ["cancel", "invalid_config"])
def test_cli_configuration_failure_never_starts_model(tmp_path, mode):
    """Cancellation during probing and rejected MCP configuration both prevent model launch."""
    import threading
    import time
    from types import SimpleNamespace
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config

    started, model = tmp_path / "probe-started", tmp_path / "model-started"
    messages = []
    owner = SimpleNamespace(workspace=str(tmp_path), is_break=lambda: False, message_echo=messages.append)
    probe = [sys.executable, "-c", "import json; print(json.dumps({'ok': False}))"]
    options = {"validate": {"argv": probe, "expect": "result.ok"}}
    if mode == "cancel":
        options = {"inspect": [sys.executable, "-c",
                   f"from pathlib import Path; import time; Path({str(started)!r}).touch(); time.sleep(30)"]}
    backend = UCAgentCmdLineBackend(owner, Config({}), argv=[sys.executable, "-c",
                                    f"from pathlib import Path; Path({str(model)!r}).touch()"], **options)
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:12345/mcp", "token": "test-only"}
    thread = None
    try:
        if mode == "cancel":
            thread = threading.Thread(target=backend.run_turn, args=({"messages": ["test"]},))
            thread.start()
            deadline = time.monotonic() + 3
            while not started.exists():
                assert time.monotonic() < deadline
                threading.Event().wait(0.01)
            backend.cancel()
            thread.join(3)
            assert not thread.is_alive() and backend.wait_idle(0)
        else:
            with pytest.raises(RuntimeError, match="validation failed"):
                backend.run_turn({"messages": ["test"]})
        assert not model.exists() and messages == []
    finally:
        backend.cancel()
        if thread is not None:
            thread.join(3)
        backend.close()


@pytest.mark.parametrize("busy_seconds", [0, 0.3])
def test_generic_cli_keeps_idle_timeout_and_tool_activity(tmp_path, busy_seconds):
    """Single and multi CLI execution share silence timeout while honoring in-flight tools."""
    import time
    from types import SimpleNamespace
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config

    started = time.monotonic()
    owner = SimpleNamespace(workspace=str(tmp_path), is_break=lambda: False,
                            message_echo=lambda text: None,
                            test_tools=[SimpleNamespace(name="Check", is_busy=lambda: time.monotonic() < started + busy_seconds)])
    backend = UCAgentCmdLineBackend(owner, Config({'common': {'agent': {'cmd_timeout': 0.15}}}),
                                    argv=[sys.executable, "-c", "import time; time.sleep(30)"])
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:12345/mcp", "token": "test-only"}
    try:
        with pytest.raises(RuntimeError, match="idle timeout"):
            backend.run_turn({"messages": ["test"]})
        elapsed = time.monotonic() - started
        assert busy_seconds + 0.1 <= elapsed < 3
        assert backend.process is None and backend.wait_idle(0)
    finally:
        backend.close()


@pytest.mark.parametrize("managed", [False, True])
def test_codex_preserves_tool_names_through_mcp_calls_and_resume(tmp_path, monkeypatch, managed):
    """The installed CLI advertises and calls canonical tools in independent, resumable sessions."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import shutil
    import threading
    from types import SimpleNamespace

    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.core.stage.vmanager import ToolSetCurrentStageJournal
    from ucagent.util.config import Config

    executable = shutil.which("codex")
    if executable is None:
        pytest.skip("Codex CLI is not installed")
    (tmp_path / "codex-home").mkdir()
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    requests = []
    expected_namespace = ""
    expected_name = "SetCurrentStageJournal"
    advertised_calls = []

    class ModelHandler(BaseHTTPRequestHandler):
        """Emit deterministic Responses events without contacting an external model."""

        def log_message(self, *args):
            """Keep local HTTP traffic out of test output."""

        def do_POST(self):
            """Request the exact expected tool once, then finish after its real MCP result."""
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            number = len(requests)
            if number % 2:
                # Codex can advertise MCP tools as flat functions or inside a namespace.
                advertised = [entry for entry in body["tools"] if entry.get("name", "").startswith("mcp__")]
                if len(advertised) == 1 and advertised[0]["type"] == "namespace":
                    entry = advertised[0]
                    calls = [(entry["name"], tool["name"]) for tool in entry["tools"]
                             if tool["type"] == "function"]
                else:
                    calls = [(None, entry["name"]) for entry in advertised if entry["type"] == "function"]
                advertised_calls.append(calls)
                namespace, name = calls[0] if calls else (None, expected_name)
                item = {"id": f"fc_{number}", "type": "function_call", "status": "completed",
                        "call_id": f"call_{number}", "name": name,
                        "arguments": json.dumps({"journal": f"evidence-{number}", "mode": "append"})}
                if namespace is not None:
                    item["namespace"] = namespace
            else:
                item = {"id": f"msg_{number}", "type": "message", "role": "assistant",
                        "status": "completed", "content": [
                            {"type": "output_text", "text": "Journal recorded.", "annotations": []}]}
            response = {"id": f"resp_{number}", "object": "response", "status": "completed",
                        "output": [item], "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
            events = [
                {"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
                {"type": "response.output_item.added", "output_index": 0, "item": item},
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {"type": "response.completed", "response": response},
            ]
            data = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
    thread = threading.Thread(target=model.serve_forever, daemon=True)
    thread.start()
    identities, names, directories, journals = [], [], [], []
    try:
        for index in range(2):
            workspace = tmp_path / f"sub-{index}"
            workspace.mkdir()
            recorded = []

            def record_journal(journal, mode):
                """Observe the canonical UCAgent tool receiving the exact model arguments."""
                recorded.append((journal, mode))
                return "Set journal success."

            tool = ToolSetCurrentStageJournal().set_function(record_journal)
            owner = SimpleNamespace(workspace=str(workspace), is_break=lambda: False,
                                    message_echo=lambda text: None, test_tools=[tool])
            if managed:
                owner.execution_session = SimpleNamespace(directory=workspace / "session", yielded=lambda: False)
            cfg = Config({'common': {'agent': {'cmd_timeout': 15, 'openai': {'model_name': 'local-fixture', 'openai_api_base': f'http://127.0.0.1:{model.server_port}/v1', 'openai_api_key': 'local-fixture-key'}}}})
            backend = UCAgentCmdLineBackend(owner, cfg, client_config="config_codex.yaml", executable=executable)
            backend.init()
            try:
                with sub_endpoint(owner.test_tools, cfg) as endpoint:
                    backend.endpoint = endpoint
                    expected_namespace = f"mcp__{backend._context()['server_name']}"
                    names.append(expected_namespace)
                    directories.append(backend.directory)
                    for turn in range(2):
                        start = len(requests)
                        backend.run_turn({"messages": ["Record a journal entry through the provided tool."]})
                        assert len(requests) == start + 2
                        assert advertised_calls[-1] in (
                            [(expected_namespace, expected_name)],
                            [(None, f"{expected_namespace}__{expected_name}")],
                        )
                        assert "Set journal success." in json.dumps(requests[start + 1]["input"])
                        assert "unsupported call" not in json.dumps(requests[start + 1]["input"])
                        assert recorded[-1] == (f"evidence-{start + 1}", "append")
                        if turn == 0:
                            identities.append(backend.cli_session_id)
                        else:
                            assert backend.cli_session_id == identities[-1]
                    assert len(recorded) == 2 and backend._call_count == 2
                    journals.append(list(recorded))
            finally:
                backend.close()
        assert len(set(identities)) == len(set(names)) == len(set(directories)) == 2
        assert journals[0] != journals[1]
    finally:
        model.shutdown()
        model.server_close()
        thread.join(3)

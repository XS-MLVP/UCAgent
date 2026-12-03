"""Exercise classified output at real producer boundaries, including cursor and ownership limits."""

import asyncio
import logging
import sys

import pytest

from test_runtime_host import make_host
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.output import OUTPUT_OWNER, ServiceLogHandler
from ucagent.util.log import info, warning
from ucagent.util.output import AGENT_ACTOR, OUTPUT_SINK, output_context


def test_independent_budgets_partial_lines_restart_and_pagination():
    """HTTP floods cannot evict activity; partial text, byte limits and lost history are explicit."""
    events = EventBuffer(max_records=3, max_bytes=32)
    events.append("half", source="model")
    first = events.read("activity")
    assert first["data"][0]["text"] == "half"
    for index in range(10):
        events.append(f"GET {index}\n", view="system", source="http")
    assert events.read("activity")["data"] == first["data"]
    events.append(" line\n", source="model")
    assert events.read("activity", after=first["cursor"])["data"][0]["text"] == " line\n"
    page = events.read("system", after=0, limit=2)
    assert page["gap"] and page["has_more"] and len(page["data"]) == 2
    assert len(events.read("system", after=page["cursor"])["data"]) == 1
    reset = events.read("activity", after=999, generation="old-process")
    assert reset["reset"] and len(reset["data"]) == 2
    tail = events.read("activity", tail=True)
    assert tail["data"] == [] and tail["cursor"] == reset["cursor"]
    events.append("界" * 100, source="tool")
    large = events.read("activity")["data"][-1]
    assert large["truncated"] and len(large["text"].encode()) <= 32
    # Callers cannot mutate retained records.
    large["text"] = "mutated"
    assert events.read("activity")["data"][-1]["text"] != "mutated"


@pytest.mark.parametrize("view,after,limit", [("unknown", None, 10), ("raw", -1, 10), ("raw", None, 0)])
def test_invalid_event_queries_fail(view, after, limit):
    """Reject invalid cursors and page budgets rather than silently skipping output."""
    with pytest.raises(ValueError):
        EventBuffer().read(view, after=after, limit=limit)


def test_model_echo_once_with_and_without_tui_and_real_log_metadata(tmp_path):
    """Web retains messages through TUI changes; stage INFO and unknown warnings remain distinguishable."""
    host, _ = make_host(tmp_path)
    host.start()
    try:
        host.message_echo("model says INFO GET /api/status", end="")
        host.attach_control("tui-test", messages=True)
        host.message_echo(" while attached")
        host.detach_control("tui-test")
        host.message_echo("after detach")
        owner = OUTPUT_OWNER.set(host.output)
        try:
            with output_context(source="stage"):
                info("Checking stage")
            warning("Unknown diagnostic")
        finally:
            OUTPUT_OWNER.reset(owner)
        activity = host.events.read("activity")["data"]
        model = "".join(row["text"] for row in activity if row["source"] == "model")
        assert model == "model says INFO GET /api/status while attached\nafter detach\n"
        assert any(row["source"] == "stage" and row["level"] == "INFO" and "Checking stage" in row["text"] for row in host.events.read("system")["data"])
        system = host.events.read("system")
        assert not any("model says" in row["text"] for row in system["data"])
        assert system["system_notice"]["level"] == "WARNING"
        assert "while attached" in "".join(host.messages.get_lines())
    finally:
        host.request_shutdown()
        host.wait(3)


@pytest.mark.parametrize("worker", [None, "plan/sub-01"])
def test_console_capture_preserves_original_output_and_excludes_message_echo(tmp_path, monkeypatch, worker):
    """Every printed Console chunk survives with its owner, without inherited message metadata."""
    from ucagent.util import log
    monkeypatch.setattr(log, "get_log_time_str", lambda: "2026-12-02 12:34:56")
    host, _ = make_host(tmp_path)
    host.start()
    actor = AGENT_ACTOR.set({"worker_id": worker, "worker_attempt": 2, "role": "sub"} if worker else None)
    try:
        with host.capture_output():
            with output_context(source="tool", kind="call", message_id="inherited-call",
                                message_role="tool_call", tool_call_id="call-1", content="INHERITED BODY"):
                log.info("Reading text file")
                log.debug("Timeout configured")
                log.echo("ordinary output\n  indented detail")
                log.echo_g("colored detail")
                log.warning("ToolCheck:\nexplicit result body")
            with output_context(source="backend", kind="message", message_role="assistant"):
                print("backend diagnostic", end="")
                host.message_echo("MODEL ANSWER")
            with output_context(source="command", kind="output"):
                host.output.emit("command stdout\n")
            host.output.write(b"plain bytes\r\n")
        rows = host.events.read("system", after=0)["data"]
        text = "".join(row["text"] for row in rows)
        assert text == ("\x1b[32m[2026-12-02 12:34:56 INFO] Reading text file\x1b[0m\n"
                        "[2026-12-02 12:34:56 DEBUG] Timeout configured\n"
                        "ordinary output\n  indented detail\n\x1b[32mcolored detail\x1b[0m\n"
                        "\x1b[33m[2026-12-02 12:34:56 WARN] ToolCheck:\nexplicit result body\x1b[0m\n"
                        "backend diagnosticcommand stdout\nplain bytes\r\n")
        assert all(row.get("worker_id") == worker for row in rows)
        assert all(row["kind"] in {"log", "output"} for row in rows)
        assert all(not any(key in row for key in ("message_id", "message_role", "tool_call_id", "content"))
                   for row in rows)
        assert "".join(row["text"] for row in host.events.read("activity", after=0)["data"]) == "MODEL ANSWER\n"
        raw = "".join(row["text"] for row in host.events.read("raw", after=0)["data"])
        assert raw.count("MODEL ANSWER") == 1
    finally:
        AGENT_ACTOR.reset(actor)
        host.request_shutdown()
        host.wait(3)


@pytest.mark.parametrize("worker_context", [False, True])
def test_service_records_are_owned_classified_once_and_handlers_restored(tmp_path, worker_context):
    """A service record and its terminal echo produce one classified record in the right instance."""
    logger = logging.getLogger("uvicorn.access")
    original_handlers = list(logger.handlers)
    original_propagate = logger.propagate
    original_level = logger.level
    # Install a terminal handler before acquiring the bridge, matching service logging setup.
    logger.handlers = [logging.StreamHandler(sys.stderr)]
    logger.propagate = False
    logger.setLevel(logging.INFO)
    saved = list(logger.handlers)
    first, _ = make_host(tmp_path / "first")
    second, _ = make_host(tmp_path / "second")
    first.start()
    second.start()
    try:
        # Point the retained handler at the live bridge to exercise echo suppression.
        saved[0].stream = sys.stderr
        owner = OUTPUT_OWNER.set(first.output)
        actor = AGENT_ACTOR.set({"role": "sub", "worker_id": "plan/sub-01", "worker_attempt": 1}
                               if worker_context else None)
        try:
            with output_context(source="tool", operation_id="worker-operation"):
                logger.info('GET /api/status 200')
            first.message_echo("Sub explains HTTP/GET behavior")
        finally:
            AGENT_ACTOR.reset(actor)
            OUTPUT_OWNER.reset(owner)
        rows = first.events.read("system")["data"]
        hits = [row for row in rows if "GET /api/status" in row["text"]]
        assert len(hits) == 1 and hits[0]["source"] == "http" and hits[0]["scope"] == "instance"
        assert not second.events.read("system")["data"]
        assert not hits[0].get("worker_id") and hits[0]["operation_id"] is None
        raw_hits = [row for row in first.events.read("raw")["data"] if "GET /api/status" in row["text"]]
        assert raw_hits and all(not row.get("worker_id") and row["operation_id"] is None for row in raw_hits)
        activity = first.events.read("activity")["data"]
        assert len(activity) == 1 and activity[0]["text"] == "Sub explains HTTP/GET behavior\n"
        assert activity[0].get("worker_id") == ("plan/sub-01" if worker_context else None)
        logger.warning("unowned process log")
        assert second.events.read("system")["data"][-1]["scope"] == "process"
        with output_context(source="stage"):
            print("unowned stage diagnostic")
        assert any("unowned stage" in row["text"] and row["scope"] == "process"
                   for row in second.events.read("system")["data"])
        assert any("unowned stage" in row["text"] for row in second.events.read("raw")["data"])
        assert not second.events.read("activity")["data"]
        assert second.events.read("raw")["data"][-1]["scope"] == "process"
        first.request_shutdown()
        first.wait(3)
        assert ServiceLogHandler.installed
    finally:
        first.request_shutdown()
        first.wait(3)
        second.request_shutdown()
        second.wait(3)
        assert not ServiceLogHandler.installed
        assert logger.handlers == saved and logger.propagate is False
        logger.handlers = original_handlers
        logger.propagate = original_propagate
        logger.setLevel(original_level)


def test_mcp_tool_results_are_activity_without_a_model_cli_transcript():
    """An external MCP client still exposes tool start/result through the injected runtime sink."""
    from pydantic import BaseModel
    from ucagent.core.tools.uctool import UCTool, to_mcp_tool

    class Arguments(BaseModel):
        """Minimal tool request used without an external model."""
        value: str

    class Echo(UCTool):
        """Return explicit tool output for the MCP conversion boundary."""
        name: str = "event_echo"
        description: str = "Echo a value"
        args_schema: type[BaseModel] = Arguments

        def _run(self, value, **kwargs):
            """Preserve a model-visible value."""
            return value

    events = EventBuffer()
    sink = OUTPUT_SINK.set(events.append)
    try:
        # Call the SDK function directly to exercise conversion without network/model use.
        result = asyncio.run(to_mcp_tool(Echo()).fn(value="tool result"))
        assert result == "tool result"
    finally:
        OUTPUT_SINK.reset(sink)
    rows = events.read("activity")["data"]
    assert [row["kind"] for row in rows] == ["call", "result"]
    assert all(row["source"] == "tool" for row in rows)
    assert [row["text"] for row in rows] == ["event_echo: started\n", "event_echo: tool result\n"]
    assert rows[-1]["content"] == "tool result"
    assert rows[0]["tool_call_id"] == rows[1]["tool_call_id"]
    assert "value" in rows[0]["content"]


def test_real_http_access_records_stay_with_their_runtime(tmp_path):
    """Live listener requests retain instance ownership without inheriting a launching operation."""
    import httpx
    from ucagent.interfaces.server.api_cmd import ControlApiServer

    first, runtime = make_host(tmp_path / "http")
    second, _ = make_host(tmp_path / "other")
    runtime.agent.cfg.set_value("cmd_api", {"xpra": {}, "waveform_viewers": {}})
    logger = logging.getLogger("uvicorn.access")
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    first.start()
    second.start()
    server = ControlApiServer(first.controller, registry=first.registry, operations=first.operations,
                              services=first.services, host_control=first, port=0, sock="")
    try:
        with output_context(source="command", operation_id="launch-only"):
            assert first.services.start("cmd", lambda: server)["ok"]
        response = httpx.get(server.url() + "/api/events", timeout=3)
        assert response.status_code == 200
        hits = [row for row in first.events.read("system")["data"] if row["source"] == "http"]
        assert hits and any("/api/events" in row["text"] for row in hits)
        assert all(row["scope"] == "instance" and row["operation_id"] is None for row in hits)
        assert not any(row["source"] == "http" for row in second.events.read("system")["data"])
        assert not any("GET /api/events" in row["text"] for row in first.events.read("activity")["data"])
    finally:
        first.request_shutdown()
        first.wait(3)
        second.request_shutdown()
        second.wait(3)
        logger.setLevel(previous_level)


@pytest.mark.parametrize("streaming", [False, True])
def test_langchain_output_distinguishes_model_messages_from_tool_results(streaming):
    """Long answers remain model messages; empty tool-call text never creates fake tool activity."""
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage, ToolMessage
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    from ucagent.util.output import OUTPUT_METADATA

    captured = []

    def echo(text, end="\n"):
        """Observe real backend output metadata without constructing a model client."""
        captured.append({**OUTPUT_METADATA.get(), "text": text + end})

    answer = AIMessage(content="answer " * 300)
    result = ToolMessage(content="tool result", tool_call_id="tool-id")
    values = [("values", {"messages": [answer]}), ("values", {"messages": [answer, result]})]
    frames = [("messages", (answer, {})), *values] if streaming else values
    backend = UCAgentLangChainBackend.__new__(UCAgentLangChainBackend)
    backend.vagent = SimpleNamespace(message_echo=echo, is_break=lambda: False)
    backend.agent = SimpleNamespace(stream=lambda *args, **kwargs: iter(frames))
    backend.prepare = lambda: None
    backend.state_record_mesg = lambda message: None
    backend.check_tool_call_error = lambda message: None
    if streaming:
        backend.do_work_stream({}, {})
    else:
        backend.do_work_values({}, {})
    assert any(row["source"] == "model" and row["kind"] == "message" and "answer " in row["text"] for row in captured)
    assert any(row["source"] == "tool" and row["kind"] == "result" and "tool result" in row["text"] for row in captured)
    assert not any(row["kind"] == "call" for row in captured)


def test_archive_reopens_each_view_and_appends_startup_events_after_history(tmp_path):
    """Busy system logs cannot erase the last assistant replies when default is reopened."""
    path = tmp_path / "events.jsonl"
    first = EventBuffer(max_records=2)
    first.archive(path, session_id="default")
    first.append("old assistant reply")
    for index in range(20):
        first.append(f"system {index}", view="system", level="WARNING")
    last = first.read("combined")["cursor"]
    restored = EventBuffer(max_records=2)
    restored.append("startup")
    restored.archive(path, session_id="default")
    page = restored.read("combined", generation=first.generation)
    assert page["reset"] and page["gap"]
    assert [row["text"] for row in restored.read("activity")["data"]] == ["old assistant reply", "startup"]
    assert page["cursor"] == last + 1
    restored.append("new assistant reply")
    lines = [__import__("json").loads(line) for line in path.read_text().splitlines()]
    assert [row["id"] for row in lines] == list(range(1, len(lines) + 1))
    assert restored.read("system")["system_notice"]["level"] == "WARNING"


@pytest.mark.parametrize("archived", [False, True])
def test_actor_filter_precedes_recent_selection_and_incremental_pagination(tmp_path, archived):
    """Unrelated traffic cannot delay an old worker, and its drained cursor skips that traffic."""
    from ucagent.runtime.events import read_event_archive
    events = EventBuffer(max_records=10000, max_bytes=1024 * 1024)
    path = tmp_path / "events.jsonl"
    events.archive(path, task_id="task", client_id="client")
    for worker, attempt, count in ((None, 1, 300), ("target", 1, 3), ("target", 2, 5), ("sibling", 1, 300)):
        token = AGENT_ACTOR.set({"worker_id": worker, "worker_attempt": attempt} if worker else None)
        try:
            for index in range(count):
                events.append(f"{worker}/{attempt}/{index}\n")
        finally:
            AGENT_ACTOR.reset(token)
    before = path.read_bytes()
    read = (lambda **kwargs: read_event_archive(path, view="activity", **kwargs)) if archived else (
        lambda **kwargs: events.read("activity", **kwargs))
    recent = read(after=None, worker_id="target", worker_attempt=2, limit=2)
    assert [row["text"] for row in recent["data"]] == ["target/2/3\n", "target/2/4\n"]
    assert recent["cursor"] == 608 and recent["gap"] and not recent["has_more"]
    assert read(after=recent["cursor"], worker_id="target", worker_attempt=2)["data"] == []
    first = read(after=0, worker_id="target", worker_attempt=2, limit=3)
    assert first["has_more"] and [row["id"] for row in first["data"]] == [304, 305, 306]
    last = read(after=first["cursor"], worker_id="target", worker_attempt=2, limit=3)
    assert [row["id"] for row in last["data"]] == [307, 308]
    assert last["cursor"] == 608 and not last["has_more"]
    parent = read(after=None, worker_id="", limit=2)
    assert [row["id"] for row in parent["data"]] == [299, 300]
    assert path.read_bytes() == before
    token = AGENT_ACTOR.set({"worker_id": "target", "worker_attempt": 2})
    try:
        events.append("new target message")
    finally:
        AGENT_ACTOR.reset(token)
    following = read(after=last["cursor"], worker_id="target", worker_attempt=2)
    assert [row["text"] for row in following["data"]] == ["new target message"]


def test_recent_archive_read_keeps_incomplete_tail_and_reports_gap(tmp_path):
    """Recent display follows the same integrity contract as full historical pagination."""
    from ucagent.runtime.events import read_event_archive
    path = tmp_path / "events.jsonl"
    events = EventBuffer()
    events.archive(path)
    events.append("complete")
    with path.open("ab") as stream:
        stream.write(b'{"id": 2')
    before = path.read_bytes()
    page = read_event_archive(path, after=None, worker_id="")
    assert page["gap"] and "archive_warning" in page
    assert [row["text"] for row in page["data"]] == ["complete"]
    assert path.read_bytes() == before

"""Sub-owned telemetry and message bodies across local and real MCP execution."""
import asyncio
import json
import logging
import sys
import threading
from pathlib import Path

import httpx2
import pytest
from langchain_core.messages import ToolMessage
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from test_multi_agent import make_agent, parallel_agent, parallel_plan, stage, tool, finish
from ucagent.core.multi_agent.super_agent.display import tool_body
from ucagent.interfaces.server.sub_mcp import sub_endpoint
from ucagent.runtime.agent_view import runtime_agent_snapshot
from ucagent.runtime.host import RuntimeHost


@pytest.mark.parametrize("value, expected", [
    ({"context": "  exact body\n", "path": "out/a", "count": 9}, "  exact body\n"),
    ({"content": "body", "metadata": {"size": 4}}, "body"),
    ({"context": '{ "context": "literal JSON field", "n": 1 }\n'},
     '{ "context": "literal JSON field", "n": 1 }\n'),
    ({"content": [{"type": "text", "text": '{"context":"MCP body","count":1}'}]}, "MCP body"),
    (ToolMessage(content='{"context":"ToolMessage body","count":1}', tool_call_id="1"), "ToolMessage body"),
    ({"context": "partial", "error": "failed", "next_action": "retry"},
     "partial\nerror: failed\nnext_action: retry"),
    ({"passed": False, "diagnostic": {"error": "missing evidence"}},
     "passed: False\ndiagnostic:\n  error: missing evidence"),
])
def test_tool_body_preserves_literal_content_and_diagnostics(value, expected):
    """Display unwraps envelopes while preserving literal task content and errors."""
    assert tool_body(value) == expected


def test_delegated_subtree_statistics_and_final_state(tmp_path):
    """A completed sub retains only its lease, calls and files after teardown."""
    from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
    agent = make_agent(tmp_path, stages=[stage("parent", output_files=["out/0.txt"], stage=[
        stage("child0", output_files=["out/0.txt"]),
        stage("child1", output_files=["out/1.txt"])]), stage("later")])
    agent.suppress_tool_result_messages = True
    service = agent.multi_agent
    live = []
    echoes = []
    agent.message_echo = lambda text, **kwargs: echoes.append(text)

    def run(sub):
        for i in range(2):
            tips = tool(sub, "CurrentTips")
            tool(sub, "EditTextFile", path=f"out/{i}.txt", content=f"evidence {i}")
            if i == 1:
                reader = next(t for t in sub.test_tools if t.name == "ReadTextFile")
                reply = reader.invoke({"path": "out/0.txt"})
            tool(sub, "SetCurrentStageJournal", journal=f"Produced {i}.txt")
            assert tool(sub, "CompleteSubStage", step_token=tips["step_token"])["validation"]["complete"]
        backend = UCAgentLangChainBackend.__new__(UCAgentLangChainBackend)
        backend.vagent = sub
        rendered = backend.format_message(ToolMessage(content=reply if isinstance(reply, str) else json.dumps(reply), name=reader.name, tool_call_id="read"))
        assert "evidence 0" in rendered and '"context"' not in rendered
        assert not any("Tool Call:" in text or "Tool Result:" in text for text in echoes)
        sub.display.scanned_at = 0
        live.append(service.sub_snapshots()[sub.record.key])
        tool(sub, "SubmitTaskResult", summary="Produced both delegated outputs")

    service.runner_factory = run
    try:
        service.submit({"plan_id": "scoped", "tasks": [{"task_ref": "work", "instruction": "complete the subtree"}]})
        result = finish(service, "scoped")
        assert result["plans"]["scoped"]["state"] == "completed", json.dumps(result["events"], indent=2)
        sub_id = service.status("scoped")["tasks"][0]["sub_id"]
        final = service.sub_snapshots()[sub_id]
        assert service.records[sub_id].sub is None
        for snapshot in [*live, final]:
            rows = snapshot["mission"]["stages"]
            assert len(rows) == 3 and all("later" not in r["name"] for r in rows)
            assert all(r["title"] == agent.stage_manager.stages[r["index"]].title() for r in rows)
            assert {r["path"] for r in snapshot["changed_files"]} == {"out/0.txt", "out/1.txt"}
            counts = {r["name"]: r["call_count"] for r in snapshot["tools"]}
            assert counts["EditTextFile"] == 2 and counts["ReadTextFile"] == 1
            assert "SubAgentTool" not in counts
            assert snapshot["statistics"]["Tool Calls"] == sum(counts.values())
        assert all(r["is_completed"] for r in final["mission"]["stages"])
        assert not any(r["is_hot"] for r in final["tools"])
        assert "time_label" not in final["mission"]
        final_times = {row["name"]: row["time_cost_seconds"] for row in final["mission"]["stages"]}
        live_times = {row["name"]: row["time_cost_seconds"] for row in live[-1]["mission"]["stages"]}
        assert final_times["parent"] >= live_times["parent"]
        assert final_times["child0"] == live_times["child0"]
        assert final_times["child1"] == live_times["child1"]
        run_time = float(final["statistics"]["Run Time"].removesuffix("s"))
        assert final_times["parent"] == pytest.approx(run_time, abs=0.1)
    finally:
        service.close(5)
        agent._startup_cleanup.close()


def test_parallel_mcp_subs_keep_tools_files_and_logs_separate(tmp_path, monkeypatch):
    """Real concurrent HTTP tool calls route detail and Console events to their own Sub."""
    profiles = {name: {"agent": {"backend": {"key_name": "codex"}}, "system": name + " task", "allowed_tools": ["ReadTextFile", "EditTextFile"]}
             for name in ("author", "reviewer")}
    agent = parallel_agent(tmp_path, count=2, profiles=profiles,
                           config_overrides={"agent_run": {"agent_role": "super", "task_id": "super-a", "client_id": "client-1"}})
    logger = logging.getLogger("uvicorn.access")
    previous_level = logger.level
    terminal_handler = logging.StreamHandler(sys.stderr)
    monkeypatch.setattr(logger, "handlers", [terminal_handler])
    monkeypatch.setattr(logger, "propagate", False)
    logger.setLevel(logging.INFO)
    host = RuntimeHost(agent)
    host.start()
    terminal_handler.stream = sys.stderr
    host.attach_control("test-display", messages=True)
    host.events.identity = {"task_id": "super-a", "client_id": "client-1"}
    barrier = threading.Barrier(2)
    returns = {}

    def run(sub):
        task = sub.record.spec.task_ref
        original = sub.invoke
        def logged(action, delegate, arguments):
            logging.getLogger("uvicorn.error").warning("MCP execution %s", task)
            return original(action, delegate, arguments)
        sub.invoke = logged
        barrier.wait(timeout=5)
        async def exercise(endpoint):
            async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + endpoint["token"]}) as http:
                async with streamable_http_client(endpoint["url"], http_client=http) as (read, write):
                    async with ClientSession(read, write, read_timeout_seconds=10) as session:
                        await session.initialize()
                        path = sub.record.spec.outputs[0]
                        result = await session.call_tool("EditTextFile", {"path": path, "content": "evidence " + task})
                        assert not result.is_error, result
                        # Exercise both omitted options and explicitly supplied default values.
                        arguments = {"path": path}
                        if task == "t1":
                            arguments.update(start=1, count=-1, include_line_numbers=True, structured_output=False,
                                             include_sha256=False, include_total_lines=False)
                        result = await session.call_tool("ReadTextFile", arguments)
                        assert not result.is_error, result
                        returns[task] = result.content[0].text
                        result = await session.call_tool("SubmitTaskResult", {"summary": "Produced " + task})
                        assert not result.is_error, result
        with sub_endpoint(sub.test_tools, sub.cfg) as endpoint:
            asyncio.run(exercise(endpoint))

    agent.multi_agent.runner_factory = run
    plan = parallel_plan(count=2)
    plan["tasks"][1].update(depends_on=[], inputs=[])
    try:
        with host.capture_output():
            logging.getLogger("uvicorn.error").warning("SUPER DIAGNOSTIC")
        agent.multi_agent.submit(plan)
        result = finish(agent.multi_agent, "parallel", 20)
        assert result["plans"]["parallel"]["state"] == "completed", result
        snapshot = runtime_agent_snapshot(host)
        events = host.events.read("activity", after=0)["data"] + host.events.read("system", after=0)["data"]
        access = [e for e in events if e["source"] == "http"]
        assert access and {e.get("sub_id") for e in access} == set(snapshot["children"][i]["sub_id"] for i in range(2))
        assert all(e["http"]["path"] == "/mcp" for e in access)
        raw_access = [e for e in host.events.read("raw", after=0)["data"] if "HTTP/1.1" in e["text"]]
        assert raw_access and all(e.get("sub_id") for e in raw_access)
        super_logs = "".join(e["text"] for e in events if e["source"] == "service" and not e.get("sub_id"))
        assert "SUPER DIAGNOSTIC" in super_logs and "MCP execution" not in super_logs
        for i, child in enumerate(sorted(snapshot["children"], key=lambda r: r["sub_id"])):
            task = f"t{i}"
            assert child["sub_id"] == f"stage-001-parallel-sub-{i + 1:03d}"
            assert child["backend"] == "codex"
            assert {row["path"] for row in child["changed_files"]} == {f"out/{i}.txt"}
            counts = {r["name"]: r["call_count"] for r in child["tools"]}
            assert counts["ReadTextFile"] == counts["EditTextFile"] == counts["SubmitTaskResult"] == 1
            rows = [e for e in events if e.get("sub_id") == child["sub_id"]]
            assert rows and all(e["sub_attempt"] == 1 for e in rows)
            calls = [e for e in rows if e.get("message_role") == "tool_call"]
            replies = [e for e in rows if e.get("message_role") == "tool"]
            assert len(calls) == len(replies) == 3
            assert {e["tool_call_id"] for e in calls} == {e["tool_call_id"] for e in replies}
            reads = [e for e in calls if e["content"].startswith("ReadTextFile\n")]
            assert len(reads) == 1
            sender = "Sub:super-a/" + child["sub_id"]
            expected = f"[{sender}] \nTool Call: ReadTextFile\npath: out/{i}.txt\n"
            if i == 1:
                expected += ("start: 1\ncount: -1\ninclude_line_numbers: True\nstructured_output: False\n"
                             "include_sha256: False\ninclude_total_lines: False\n")
            assert reads[0]["text"] == expected
            assert json.loads(reads[0]["content"].split("\n", 1)[1]) == (
                {"path": "out/0.txt"} if i == 0 else
                {"path": "out/1.txt", "start": 1, "count": -1, "include_line_numbers": True,
                 "structured_output": False, "include_sha256": False, "include_total_lines": False}
            )
            read_replies = [e for e in replies if e["tool_call_id"] == reads[0]["tool_call_id"]]
            assert len(read_replies) == 1
            assert read_replies[0]["text"].startswith(f"[{sender}] \nTool Result: ReadTextFile (")
            assert read_replies[0]["text"].endswith("s)\n" + tool_body(returns[task]) + "\n")
            assert all(": started\n" not in e["text"] for e in calls)
            logs = "".join(e["text"] for e in rows if e["source"] == "service")
            assert f"MCP execution {task}" in logs and f"MCP execution t{1-i}" not in logs
            assert "SUPER DIAGNOSTIC" not in logs
            tool_logs = [e for e in rows if e["view"] == "system" and "Reading text file" in e["text"]]
            assert len(tool_logs) == 1 and tool_logs[0]["level"] == "INFO"
            assert f"out/{i}.txt" in tool_logs[0]["text"] and not tool_logs[0].get("message_role")
            assert read_replies[0]["content"] == returns[task]
            assert "evidence " + task in read_replies[0]["content"]
            assert not any(e["kind"] == "tool_detail" for e in rows)
    finally:
        agent.multi_agent.close(10)
        host.request_shutdown()
        assert host.wait(10)["instance"] == "closed"
        logger.setLevel(previous_level)


def test_sub_mcp_failure_keeps_original_format_once(monkeypatch):
    """Failed calls keep the old Sub tool error block without a second MCP copy."""
    from types import SimpleNamespace
    from ucagent.core.multi_agent.super_agent.sub import BoundTool
    from ucagent.core.tools.uctool import EmptyArgs, to_mcp_tool
    from ucagent.runtime.events import EventBuffer
    from ucagent.util.output import OUTPUT_SINK

    async def fail(self, arguments):
        """Exercise a dispatch failure without a model, task or network service."""
        raise RuntimeError("tool unavailable")

    monkeypatch.setattr(BoundTool, "ainvoke", fail)
    sub = SimpleNamespace(message_sender="Sub:sub-1")
    bound = BoundTool(name="Read", description="Read inputs", args_schema=EmptyArgs, sub=sub)
    events = EventBuffer()
    token = OUTPUT_SINK.set(events.append)
    try:
        with pytest.raises(RuntimeError, match="tool unavailable"):
            asyncio.run(to_mcp_tool(bound).fn())
    finally:
        OUTPUT_SINK.reset(token)
    rows = events.read("activity")["data"]
    assert [row["text"] for row in rows] == [
        "[Sub:sub-1] \nTool Call: Read\n{}\n",
        "[Sub:sub-1] \nTool Error: Read\ntool unavailable\n",
    ]
    assert rows[0]["tool_call_id"] == rows[1]["tool_call_id"]

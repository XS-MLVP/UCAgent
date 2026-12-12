"""MCP SDK conversion and HTTP client tests using an isolated local server."""

import asyncio
import builtins
import json
import socket
from types import SimpleNamespace
from typing import Annotated

import pytest
from langchain_core.tools import BaseTool, InjectedToolArg, StructuredTool
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from ucagent.interfaces.server.api_mcp import McpServer
from ucagent.core.tools.uctool import UCTool, to_mcp_tool
from ucagent.util.config import Config


class EchoArgs(BaseModel):
    """Strict arguments shared by local and MCP echo invocations."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(description="Text to echo")
    count: int = Field(default=1, ge=1, le=3, description="Number of repetitions")


class EchoTool(UCTool):
    """Return structured output through the normal UCAgent dispatch path."""

    name: str = "Echo"
    description: str = "Repeat text up to three times."
    args_schema: type[BaseModel] = EchoArgs

    def _run(self, text: str, count: int = 1) -> dict:
        """Echo the validated input without external files or services."""
        return {"text": text * count}


@pytest.fixture
def mcp_server():
    """Start a real MCP HTTP endpoint on a temporary loopback port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    agent = SimpleNamespace(
        tool_list_base=[EchoTool()],
        tool_list_task=[],
        tool_list_ext=[],
        tool_list_file=[],
        cfg=Config({"mcp_server": {"init_prompt": "MCP test"}, "tools": {}}),
    )
    server = McpServer(agent.tool_list_base, cfg=agent.cfg, host="127.0.0.1", port=port)
    ok, message = server.start(timeout=5)
    assert ok, message
    try:
        yield server
    finally:
        ok, message = server.stop()
        assert ok, message


def test_mcp_http_discovery_and_call(mcp_server):
    """The SDK client must discover the exact schema and execute a UCAgent tool."""
    async def exercise():
        """Initialize a client session and check both valid and invalid requests."""
        async with streamable_http_client(mcp_server.url() + "/mcp") as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=5) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert [tool.name for tool in tools.tools] == ["Echo"]
                assert tools.tools[0].input_schema == to_mcp_tool(EchoTool()).parameters

                # The immediate result must arrive before the first one-second heartbeat tick.
                result = await session.call_tool("Echo", {"text": "hello", "count": 2}, read_timeout_seconds=0.75)
                assert not result.is_error
                assert json.loads(result.content[0].text) == {"text": "hellohello"}

                invalid = await session.call_tool("Echo", {"text": "hello", "count": 0})
                assert invalid.is_error
                assert "count" in invalid.content[0].text

    asyncio.run(exercise())


def test_mcp_conversion_preserves_local_defaults_and_validation():
    """Converted tools must preserve defaults, constraints, and strict arguments."""
    tool = EchoTool()
    converted = to_mcp_tool(tool)
    assert tool.invoke({"text": "hello"}) == {"text": "hello"}
    assert asyncio.run(converted.run({"text": "hello"}, context=None)) == {
        "text": "hello",
    }
    for arguments in ({}, {"text": "hello", "typo": True}, {"text": "hello", "count": 4}):
        with pytest.raises(ToolError):
            asyncio.run(converted.run(arguments, context=None))


@pytest.mark.parametrize("action,payload,visible,hidden", [
    ("tips", {"stage": "Current stage\n  Write the report", "planning_token": "coordination-marker",
              "profiles": {"sub": {}}, "max_parallel_subs": 2}, ["Current stage\n  Write the report"],
     ["coordination-marker", "profiles", "max_parallel_subs"]),
    ("submit", {"accepted": False, "error": "Finish the current stage", "next_action": "CompleteSubStage",
                "step_token": "coordination-marker", "budget": {"seconds_remaining": 2}},
     ["Finish the current stage", "CompleteSubStage"], ["coordination-marker", "seconds_remaining"]),
    ("status", {"workflow_state": "failed", "running": 0, "max_parallel_subs": 2,
                "plans": {"plan": {"state": "failed", "tasks": ["sub-1"]}},
                "tasks": [{"sub_id": "sub-1", "error": "missing artifact", "budget": {"seconds_remaining": 2}}],
                "events": [{"event": "tool_failed", "error": "compiler unavailable"}], "metrics": {"plans": 1}},
     ["sub-1", "missing artifact", "compiler unavailable"], ["seconds_remaining", "metrics"]),
    ("global", {"agents": [{"task_id": "task-000001", "status": "running", "dut_name": "Adder",
                            "workflow": "toffee-ut:ut", "internal_detail": "coordination-marker"}]},
     ["task-000001 | running | Adder / toffee-ut:ut"], ["coordination-marker"]),
    ("check", {"check_pass": False, "failure_summary": {"error": "missing report", "next_action": "write report"},
               "check_info": {"internal": "coordination-marker"}},
     ["Check | FAIL", "Error: missing report", "Next: write report"], ["coordination-marker"]),
])
def test_mcp_result_display_uses_existing_tool_projection(action, payload, visible, hidden):
    """MCP display reuses tool-owned summaries while model replies and archived bodies stay intact."""
    import copy
    from ucagent.core.tools.delegation import SupervisorTool, NoArgs
    from ucagent.core.tools.global_agent import GlobalTool
    from ucagent.core.stage.vmanager import ToolDoCheck
    from ucagent.util.output import OUTPUT_SINK

    original = copy.deepcopy(payload)
    service = SimpleNamespace(charge_planning_tool=lambda action: None,
                              observe_supervisor_success=lambda *args: None,
                              planning_context=lambda: payload,
                              submit=lambda arguments: payload,
                              status=lambda: payload)
    arguments = {}
    if action == "global":
        service.dispatch = lambda *args, **kwargs: payload
        tool = GlobalTool(name="ListAgents", description="List tasks", args_schema=NoArgs,
                          service=service, action="list_agents")
    elif action == "check":
        tool = ToolDoCheck().set_function(lambda *args, **kwargs: payload)
        arguments = {"timeout": 1}
    else:
        tool = SupervisorTool(name={"tips": "CurrentTips", "submit": "SubAgentTool", "status": "TaskStatus"}[action],
                              description="Inspect workflow", args_schema=NoArgs, service=service, action=action)
    rows = []
    token = OUTPUT_SINK.set(lambda text, **metadata: rows.append(dict(text=text, **metadata)))
    try:
        result = asyncio.run(to_mcp_tool(tool).run(arguments, context=None))
    finally:
        OUTPUT_SINK.reset(token)
    assert result == payload == original
    assert len(rows) == 2 and [row["kind"] for row in rows] == ["call", "result"]
    assert rows[0]["tool_call_id"] == rows[1]["tool_call_id"]
    assert rows[0]["text"] == f"{tool.name}: started\n"
    assert rows[1]["text"] == f"{tool.name}: {tool.display_result(original)}\n"
    assert all(value in rows[1]["text"] for value in visible)
    assert all(value not in rows[1]["text"] for value in hidden)
    assert json.loads(rows[1]["content"]) == original


@pytest.mark.parametrize("payload,expected", [
    ({"items": [{"path": "out/a", "error": "first\nsecond"}], "ok": False},
     "items:\n  - path: out/a\n    error: first\n      second\nok: False"),
    ([{"path": "out/a"}, "next\nline"], "- path: out/a\n- next\n  line"),
    ('{"content": "literal JSON file", "budget": 7}', '{"content": "literal JSON file", "budget": 7}'),
])
def test_mcp_result_display_formats_structures_without_rewriting_literal_text(payload, expected):
    """Unprojected values use existing field formatting; literal file text is never parsed as control data."""
    from ucagent.core.tools.uctool import EmptyArgs
    from ucagent.util.output import OUTPUT_SINK

    def read_value():
        """Return domain data without a tool-specific display policy."""
        return payload

    tool = StructuredTool.from_function(read_value, name="Read", args_schema=EmptyArgs)
    rows = []
    token = OUTPUT_SINK.set(lambda text, **metadata: rows.append(dict(text=text, **metadata)))
    try:
        result = asyncio.run(to_mcp_tool(tool).run({}, context=None))
    finally:
        OUTPUT_SINK.reset(token)
    assert result == payload
    assert rows[-1]["text"] == f"Read: {expected}\n"
    assert (rows[-1]["content"] if isinstance(payload, str) else json.loads(rows[-1]["content"])) == payload


def test_mcp_conversion_keeps_additional_arguments():
    """Schemas allowing extra arguments must pass them through MCP validation."""
    class FlexibleArgs(BaseModel):
        """Arguments whose additional fields are intentionally part of the input."""
        model_config = ConfigDict(extra="allow")
        text: str = Field(description="Text to echo")

    def echo(text: str, **kwargs) -> dict:
        """Return every received argument for the conversion assertion."""
        return {"text": text, **kwargs}

    tool = StructuredTool.from_function(echo, args_schema=FlexibleArgs)
    converted = to_mcp_tool(tool)
    arguments = {"text": "hello", "details": {"items": [1, 2]}}
    assert converted.parameters["additionalProperties"] is True
    assert asyncio.run(converted.run(arguments, context=None)) == tool.invoke(arguments)


@pytest.mark.parametrize("args_schema", [None, {"type": "object", "properties": {}}])
def test_mcp_conversion_rejects_non_model_schema(args_schema):
    """A missing or dictionary schema must fail with an actionable contract error."""
    class InvalidTool(BaseTool):
        """Minimal tool exposing an unsupported schema for conversion."""
        name: str = "Invalid"
        description: str = "Unsupported schema"

        def _run(self, **kwargs):
            """Provide a callable body without affecting schema validation."""
            return kwargs

    with pytest.raises(ValueError, match="pydantic.BaseModel"):
        to_mcp_tool(InvalidTool(args_schema=args_schema))


def test_mcp_conversion_rejects_injected_arguments():
    """Hidden LangChain arguments must not silently disappear during conversion."""
    class InjectedArgs(BaseModel):
        """Input with a value that requires LangChain injection."""
        text: str = Field(description="Visible text")
        secret: Annotated[str, InjectedToolArg] = Field(description="Injected value")

    def echo(text: str, secret: str) -> str:
        """Return a string only after the runtime has injected the hidden value."""
        return text + secret

    tool = StructuredTool.from_function(echo, args_schema=InjectedArgs)
    with pytest.raises(NotImplementedError, match="injected arguments"):
        to_mcp_tool(tool)


def test_mcp_server_reports_missing_sdk(monkeypatch):
    """Startup reports the exact missing SDK import without an alternate import path."""
    original_import = builtins.__import__

    def without_mcp(name, *args, **kwargs):
        """Simulate a missing SDK without changing the installed environment."""
        if name == "mcp.server.mcpserver":
            raise ModuleNotFoundError(name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_mcp)
    server = McpServer([], cfg=Config({}))
    ok, message = server.start()
    assert not ok and "mcp.server.mcpserver" in message
    assert not server.is_running


def test_mcp_file_tools_create_read_and_edit_with_workflow_requirements(tmp_path):
    """The discovered file tools must write a real plan while retaining workspace permissions."""
    from ucagent.core.tools.fileops import ReadTextFile, EditTextFile, ReplaceStringInFile, DeleteTextLines
    from ucagent.interfaces.server.api_mcp import _collect_mcp_tools

    output = tmp_path / "out"
    output.mkdir()
    cfg = Config({
        "mcp_server": {"init_prompt": "File tools acceptance"}, "tools": {},
        "runtime_options": {"required_mcp_tools": [
            "ReadTextFile", "EditTextFile", "ReplaceStringInFile", "DeleteTextLines",
        ]},
    })
    agent = SimpleNamespace(
        cfg=cfg, tool_list_base=[ReadTextFile(str(tmp_path))],
        tool_list_task=[], tool_list_ext=[],
        tool_list_file=[cls(str(tmp_path), write_dirs=["out"]) for cls in
                        (EditTextFile, ReplaceStringInFile, DeleteTextLines)],
    )
    with pytest.raises(ValueError, match="Required workflow MCP tools"):
        _collect_mcp_tools(agent, True)
    server = McpServer(_collect_mcp_tools(agent, False), cfg=cfg, port=0)

    async def exercise():
        """Use the actual MCP client to discover tools, create a plan and refine it."""
        async with streamable_http_client(server.url() + "/mcp") as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=5) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {tool.name for tool in tools.tools} == set(cfg.runtime_options.required_mcp_tools)
                content = "\n# Verification plan\n\nCheck reset behavior.\n"
                result = await session.call_tool("EditTextFile", {"path": "out/plan.md", "content": content})
                assert not result.is_error, result
                assert (output / "plan.md").read_text() == content
                result = await session.call_tool("ReadTextFile", {"path": "out/plan.md"})
                assert not result.is_error, result
                assert "Check reset behavior." in result.content[0].text
                result = await session.call_tool("ReplaceStringInFile", {
                    "path": "out/plan.md", "old_string": "Check reset behavior.",
                    "new_string": "Check reset and addition behavior.",
                })
                assert not result.is_error, result
                assert "Check reset and addition behavior." in (output / "plan.md").read_text()
                await session.call_tool("EditTextFile", {"path": "blocked.txt", "content": "denied"})
                assert not (tmp_path / "blocked.txt").exists()

    try:
        ok, message = server.start()
        assert ok, message
        asyncio.run(exercise())
    finally:
        ok, message = server.stop()
        assert ok, message

"""Offline public CLI protocol fixture; all stage decisions go through real MCP tools."""

import asyncio
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

SESSION = None


def emit(kind, **data):
    """Expose distinct CLI output dialects through configured event fields."""
    if "--dialect-simple" in sys.argv:
        if kind == "thread.started":
            event = {"event": "start", "conversation": data["thread_id"]}
        elif kind == "item.completed":
            event = {"event": "message", "body": data["item"]}
        else:
            event = {"event": "done"}
    elif "--output-format=json" in sys.argv:
        if kind == "thread.started":
            event = {"type": "session.start", "data": {"sessionId": data["thread_id"]}}
        elif kind == "item.completed":
            event = {"type": "assistant.message", "data": {"content": data["item"].get("text")}}
        else:
            event = {"type": "result"}
    elif "stream-json" in sys.argv:
        if kind == "thread.started":
            event = {"type": "system", "subtype": "init", "session_id": data["thread_id"]}
        elif kind == "item.completed":
            event = {"type": "assistant", "message": {"content": [
                {"type": "text", "text": data["item"].get("text")}]}}
        else:
            event = {"type": "result", "is_error": False}
    elif "--format" in sys.argv:
        if kind == "thread.started":
            event = {"type": "step_start", "sessionID": data["thread_id"]}
        elif kind == "item.completed":
            item = data["item"]
            event = {"type": "text" if item["type"] == "agent_message" else "tool_use",
                     "sessionID": SESSION, "part": item}
        else:
            event = {"type": "step_finish", "sessionID": SESSION, "part": {"reason": "stop"}}
    else:
        event = {"type": kind, **data}
    print(json.dumps(event), flush=True)


async def main():
    """Exercise managed Super/Sub identity, tools, and explicit continuation."""
    global SESSION
    if "--version" in sys.argv[1:]:
        print(os.environ.get("UCAGENT_TEST_OPENCODE_VERSION", "2.4.2"))
        return
    if sys.argv[-3:] == ["mcp", "list", "--json"]:
        owned = next((arg.split(".")[1] for arg in sys.argv if arg.startswith("mcp_servers.ucagent_")), None)
        servers = [{"name": "other_agent", "enabled": owned is None,
                    "transport": {"type": "stdio", "command": "fixture-mcp"}}]
        if owned is not None:
            assert 'mcp_servers={"other_agent"={enabled=false,command="fixture-mcp"}}' in sys.argv
            servers.append({"name": owned, "enabled": True})
        print(json.dumps(servers))
        return
    if sys.argv[-2:] == ["debug", "config"]:
        if "--pure" in sys.argv:
            path = Path(os.getenv("KILO_CONFIG") or os.getenv("OPENCODE_CONFIG", ""))
            if path.is_file():
                config = json.loads(path.read_text())
                print(json.dumps({"mcp": config.get("mcp", {})}))
            else:
                print(json.dumps({"mcp": {"other_agent": {"enabled": True}}}))
        else:
            assert "--pure" not in sys.argv
            print(json.dumps([{"type": "document", "info": {"mcp": {"servers": {
                "other_agent": {"type": "remote", "url": "http://127.0.0.1:1/mcp"}}}}}]))
        return

    # Version and configuration probes run in separate processes and never open MCP sessions.
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    options = sys.argv[1:]
    assert "--last" not in options and "--continue" not in options
    if "--dialect-simple" in options:
        resumed = "--resume-id" in options
        session_id = options[options.index("--resume-id") + 1] if resumed else "conversation-" + uuid4().hex
    elif "--output-format=json" in options:
        config_file = next(option.split("@", 1)[1] for option in options if option.startswith("--additional-mcp-config=@"))
        cfg = json.loads(Path(config_file).read_text())
        own = next(iter(cfg["mcpServers"].values()))
        assert own["url"] == os.environ["UCAGENT_WORKER_MCP_URL"]
        assert own["headers"]["Authorization"] == "Bearer " + os.environ["UCAGENT_WORKER_MCP_TOKEN"]
        resumed = any(option.startswith("--resume=") for option in options)
        prefix = "--resume=" if resumed else "--session-id="
        session_id = next(option.removeprefix(prefix) for option in options if option.startswith(prefix))
    elif "stream-json" in options:
        if "--mcp-config" in options:
            config_file = options[options.index("--mcp-config") + 1]
        else:
            config_file = os.environ["QWEN_CODE_SYSTEM_SETTINGS_PATH"]
        cfg = json.loads(Path(config_file).read_text())
        own = next(iter(cfg["mcpServers"].values()))
        assert own.get("url", own.get("httpUrl")) == os.environ["UCAGENT_WORKER_MCP_URL"]
        assert "Authorization" in own["headers"]
        resumed = "--resume" in options
        first_id = options[options.index("--session-id") + 1] if "--session-id" in options else str(uuid4())
        session_id = options[options.index("--resume") + 1] if resumed else first_id
    elif "--format" in options:
        config_file = os.getenv("KILO_CONFIG") or os.environ["OPENCODE_CONFIG"]
        cfg = json.loads(Path(config_file).read_text())
        name = options[options.index("--agent") + 1]
        if "--pure" in options:
            servers = cfg["mcp"]
            assert servers["other_agent"] == {"enabled": False}
            permission = cfg["agent"][name]["permission"]
            assert permission == {"*": "deny", name + "_*": "allow"} or (
                permission.get("bash") == "deny" and permission.get("external_directory") == "deny"
            )
            assert servers[name]["enabled"] is True
            assert servers[name]["url"] == os.environ["UCAGENT_WORKER_MCP_URL"]
            assert servers[name]["headers"]["Authorization"] == "Bearer {env:UCAGENT_WORKER_MCP_TOKEN}"
        else:
            assert "--standalone" in options
            servers = cfg["mcp"]["servers"]
            assert servers["other_agent"] == {"disabled": True}
            permissions = cfg["agents"][name]["permissions"]
            assert [(r["action"], r["effect"]) for r in permissions] == [
                ("*", "deny"), ("execute", "allow"), (name + "_*", "allow")]
            assert servers[name]["url"] == os.environ["UCAGENT_WORKER_MCP_URL"]
            assert servers[name]["codemode"] and servers[name]["oauth"] is False
            assert servers[name]["headers"]["Authorization"] == "Bearer {env:UCAGENT_WORKER_MCP_TOKEN}"
        resumed = "--session" in options
        session_id = options[options.index("--session") + 1] if resumed else "ses_" + uuid4().hex
    else:
        assert 'mcp_servers={"other_agent"={enabled=false,command="fixture-mcp"}}' in options
        assert 'features.shell_tool=false' in options and 'sandbox_mode="read-only"' in options
        assert 'include_permissions_instructions=false' in options
        assert any('approval_mode="approve"' in arg for arg in options)
        resumed = "resume" in options
        session_id = options[options.index("resume") + 1] if resumed else str(uuid4())
    SESSION = session_id
    emit("thread.started", thread_id=session_id)
    directory = Path(os.environ["UCAGENT_WORKER_SESSION_DIR"])
    with (directory / "invocations.jsonl").open("a") as stream:
        stream.write(json.dumps({"session_id": session_id, "pid": os.getpid(), "resumed": resumed}) + "\n")
    token = os.environ["UCAGENT_WORKER_MCP_TOKEN"]
    async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + token} if token else {}) as client:
        async with streamable_http_client(os.environ["UCAGENT_WORKER_MCP_URL"], http_client=client) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=5) as session:
                await session.initialize()
                catalog = (await session.list_tools()).tools
                names = {t.name for t in catalog}
                if "SubAgentTool" in names:
                    schema = next(t.input_schema for t in catalog if t.name == "SubAgentTool")
                    tasks = schema["properties"]["tasks"]["items"]
                    assert tasks["type"] == "object" and "instruction" in tasks["required"] and "id" in tasks["properties"]

                async def call(name, **arguments):
                    """Require real tool acceptance and expose its public completion event."""
                    result = await session.call_tool(name, arguments)
                    assert not result.is_error, result
                    emit("item.completed", item={"type": "mcp_tool_call", "tool": name})
                    try:
                        return json.loads(result.content[0].text)
                    except json.JSONDecodeError:
                        return result.content[0].text

                if "StartSuper" in names:
                    agents = await call("ListAgents")
                    if "--sequence-fixture" in options:
                        assert all(agent["status"] == "succeeded" for agent in agents["agents"]), agents
                        schedule = [("DUT", "multi-evidence:verify"), ("DUT", "multi-evidence:review"), ("ALU", "multi-evidence:verify")]
                        index = len(agents["agents"])
                        if index < len(schedule):
                            dut, workflow = schedule[index]
                            sources = await call("ListDUTs", query=dut)
                            source = next(row for row in sources["duts"] if row["dut_name"] == dut)
                            result = await call("StartSuper", workflow=workflow, dut_name=dut,
                                source_workspace=source["source_workspace"], instruction="Complete sequential verification")
                            assert result["accepted"], result
                    elif any(flag in options for flag in ("--pause-fixture", "--restart-fixture")) and any(a["status"] != "succeeded" for a in agents["agents"]):
                        emit("item.completed", item={"type": "agent_message", "text": "Task needs operator action; inspect its recovery state."})
                        emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                        return
                    elif not agents["agents"]:
                        workflows = await call("ListWorkflows")
                        duts = await call("ListDUTs", query="DUT")
                        assert len(duts["duts"]) == 1, duts
                        await call("StartSuper", workflow=workflows["workflows"][0]["workflow"],
                                   dut_name="DUT", source_workspace=duts["duts"][0]["source_workspace"],
                                   instruction="Complete the requested evidence workflow")
                    else:
                        assert all(agent["status"] == "succeeded" for agent in agents["agents"]), agents
                    emit("item.completed", item={"type": "agent_message", "text": "Verified results received."})
                    emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                    return
                tips = await call("CurrentTips")
                if "--relay-fixture" in options:
                    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
                    from relay_fakes import decision, worker_action
                    if "SubAgentTool" in names:
                        name, arguments = decision(tips)
                        await call(name, **arguments)
                    else:
                        source = ""
                        for index in range(6):
                            name, arguments = worker_action(index, tips, source)
                            result = await call(name, **arguments)
                            if index == 1:
                                source = str(result)
                            if name == "Check":
                                assert result["check_pass"], result
                    emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                    return
                if "SubAgentTool" in names:
                    assert not names & {"EditTextFile", "Complete", "SubmitTaskResult"}
                    if any(flag in options for flag in ("--pause-fixture", "--restart-fixture")) and not Path("operator-ready.txt").is_file():
                        status = await call("TaskStatus")
                        reported = next((task for task in reversed(status["tasks"])
                                         if task["stage_index"] == tips["stage_index"]
                                         and task["state"] == "needs_attention" and task["issue"]), None)
                        if reported:
                            issue = reported["issue"]
                            paused = await call("PauseWorkflow", planning_token=tips["planning_token"],
                                task_id=reported["task_id"], kind=issue["kind"], reason=issue["summary"],
                                next_action=issue["next_action"], conditions=issue["conditions"],
                                coordination="The workflow requires an external source file; no authorized role can produce it.")
                            assert paused["paused"], paused
                            emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                            return
                    if tips["stage"] is not None:
                        await call("SubAgentTool", plan_id=f"cli-{tips['stage_index']}-{uuid4().hex[:8]}",
                                   planning_token=tips["planning_token"],
                                   tasks=[{"id": "work", "instruction": "Complete the authorized stage"}])
                elif "Complete" in names:
                    paths = set(re.findall(r'out/[A-Za-z0-9_.-]+', json.dumps(tips)))
                    assert paths, tips
                    for path in paths:
                        await call("EditTextFile", path=path, content="evidence")
                    await call("SetCurrentStageJournal", journal="Produced required evidence")
                    await call("Complete")
                    if resumed or "--solo-fixture" in options:
                        await call("Exit")
                else:
                    assert "SubmitTaskResult" in names and "SubAgentTool" not in names
                    assert "Complete" not in names
                    if "--stop-fixture" in options:
                        await call("EditTextFile", path="out/result.txt", content="in-progress evidence")
                        await asyncio.Event().wait()
                    if "--batch-fixture" in options:
                        assert "Check" in names and "CompleteSubStage" not in names
                        name = "second" if resumed else "first"
                        await call("EditTextFile", path=f"out/{name}.txt", content=f"{name} batch evidence")
                        checked = await call("Check")
                        if not resumed:
                            assert not checked["check_pass"]
                            assert checked["progress_summary"]["status"] == "batch_advanced"
                            rejected = await call("SubmitTaskResult", summary="Only the first batch")
                            assert not rejected["submitted"] and rejected["next_action"] == "Check"
                            emit("item.completed", item={"type": "agent_message", "text": "First batch checked."})
                        else:
                            assert checked["check_pass"] and checked["next_action"] == "SetCurrentStageJournal"
                            await call("SetCurrentStageJournal", journal="Both batches checked in this session")
                            submitted = await call("SubmitTaskResult", summary="All batches passed Check")
                            assert submitted["submitted"] and submitted["validation_pending"]
                        emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                        return
                    if "--pause-fixture" in options and not Path("operator-ready.txt").is_file():
                        await call("SubmitTaskResult", status="needs_attention", summary="Waiting for required input",
                                   issue={"kind": "environment", "summary": "operator-ready.txt is missing",
                                          "next_action": "Provide the input and recheck",
                                          "conditions": [{"kind": "file_exists", "value": "operator-ready.txt"}]})
                        emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                        return
                    if "Check" not in names:
                        for path in tips["task"]["inputs"]:
                            assert "evidence" in await call("ReadTextFile", path=path)
                        for path in tips["task"]["outputs"]:
                            await call("EditTextFile", path=path, content="evidence")
                        await call("SubmitTaskResult", summary="Produced task output")
                        emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                        return
                    while not tips["scope_done"]:
                        if "--restart-fixture" in options and tips.get("stage_index") == 1 and not Path("operator-ready.txt").is_file():
                            await call("SubmitTaskResult", status="needs_attention", summary="First stage accepted; input required",
                                issue={"kind": "environment", "summary": "Required input missing", "next_action": "Provide input",
                                       "conditions": [{"kind": "file_exists", "value": "operator-ready.txt"}]})
                            emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                            return
                        if "--pause-fixture" in options or ("--restart-fixture" in options and tips.get("stage_index") == 1):
                            await call("ReadTextFile", path="operator-ready.txt")
                        paths = set(re.findall(r'out/[A-Za-z0-9_.-]+', json.dumps(tips)))
                        assert paths, tips
                        for path in paths:
                            await call("EditTextFile", path=path, content="evidence")
                        await call("SetCurrentStageJournal", journal="Produced required evidence")
                        if "CompleteSubStage" not in names:
                            checked = await call("Check")
                            assert checked["check_pass"], checked
                            break
                        tips = await call("CompleteSubStage", step_token=tips["step_token"])
                        assert tips["validation"]["complete"], tips
                        if not resumed and not tips["scope_done"]:
                            # A plain assistant reply must cause SAME-session continuation.
                            emit("item.completed", item={"type": "agent_message", "text": "First child complete."})
                            emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})
                            return
                    await call("SubmitTaskResult", summary="Completed all authorized steps")
    emit("item.completed", item={"type": "agent_message", "text": "Turn complete."})
    emit("turn.completed", usage={"input_tokens": 10, "output_tokens": 4})


if __name__ == "__main__":
    asyncio.run(main())

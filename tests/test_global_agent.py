"""Global default-session reuse through the public Master task and result contracts."""
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlencode
import copy
import hashlib
import json
import pytest

from ucagent.core.orchestration.session_contracts import GlobalSettings, OrchestrationRequest
from ucagent.core.task.contracts import WorkflowSpec
from ucagent.core.orchestration.service import GlobalAgentService
from ucagent.core.task.result import verify_workflow_run_result
from ucagent.core.tools.global_agent import global_tools
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
from ucagent.runtime.global_session.sessions import GlobalSession
from ucagent.runtime.task_contracts import task_controls
from ucagent.util.persistence import DirectoryLease
from ucagent.util.workspace_identity import format_task_id, task_directory
from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV


class Entry:
    """Declare a small workflow without requiring a simulator."""
    unavailable = None

    def __init__(self, inputs=()):
        """Keep real request validation while replacing only plugin discovery."""
        self.ref = "p:produce"
        self.owner = SimpleNamespace(selector="p")
        self.workflow = SimpleNamespace(inputs=dict.fromkeys(inputs, "input"), outputs={"out/result.txt": "result"}, config_file=None, template_context_factory=None)

    def describe(self):
        """Expose the same catalog metadata as a plugin entry."""
        return {"workflow": self.ref, "purpose": "Produce", "inputs": self.workflow.inputs, "outputs": self.workflow.outputs}


class Client(MasterTaskClient):
    """Record HTTP contract calls while retaining authoritative simulated Master records."""

    def __init__(self, *, management_root=None):
        """Keep launch and relaunch observations independent of Global state."""
        self.management_root = management_root
        self.rows, self.calls = {}, []

    def tasks(self, **filters):
        """Return detached management-space facts."""
        mapping = {"source": "source_workspace", "owner": "owner_session_id", "business": "business_key", "status": "process_status", "dut": "dut_name"}
        return copy.deepcopy([row for row in self.rows.values() if all(
            row.get(mapping.get(key, key)) in value if isinstance(value, (list, tuple, set, frozenset))
            else row.get(mapping.get(key, key)) == value for key, value in filters.items())])

    def task_page(self, *, after="", before="", limit=50, **filters):
        """Emulate stable indexed pages and explicit continuation metadata."""
        candidates = sorted(self.tasks(**filters), key=lambda row: row["task_id"])
        rows = [row for row in candidates if (row["task_id"] < before if before else row["task_id"] > after)]
        rows = rows[-limit:] if before else rows[:limit]
        from ucagent.runtime.agent_view import task_summary
        first, last = (rows[0]["task_id"], rows[-1]["task_id"]) if rows else (before or after, before or after)
        summaries = [task_summary(row) for row in rows]
        for task in summaries:
            if self.management_root is not None:
                task["management_root"] = self.management_root
            actions = task["actions"] = task_controls(task)
            if task["process_status"] in {"stopped", "failed"}:
                actions["history"] = "/task/history/?" + urlencode({"task": task["task_id"], "client": task["client_id"]})
            elif task["cmd_api"]["status"] == "running":
                key, client = quote(task["task_id"], safe=""), quote(task["client_id"], safe="")
                actions["connect"] = f"/task/{key}/execution/{client}/cmd/"
        return {"tasks": summaries, "cursor": last, "first": first,
                "has_more": any(row["task_id"] > last for row in candidates),
                "has_previous": any(row["task_id"] < first for row in candidates), "watermark": 0}

    def counts(self, roots, workflows):
        """Match management scope without mixing historical tasks into active counts."""
        rows = [row for row in self.rows.values() if row.get("workflow") in workflows
                and any(Path(row["source_workspace"]).is_relative_to(root) for root in roots)
                and row["process_status"] not in {"stopped", "failed"} and not row.get("task_outcome")]
        return {"active": len(rows), "waiting_human": sum(row.get("execution") == "waiting_human" for row in rows)}

    def notices(self, after, owner):
        """Read one authorized page of durable workflow facts."""
        return {"items": [], "cursor": after, "has_more": False}

    def changes(self, after):
        """Expose test mutations as idempotent observations without launching work."""
        from ucagent.runtime.agent_view import task_summary
        return {"changes": [{"task_id": key, "task": task_summary(row), "deleted": False} for key,row in self.rows.items()],
                "cursor": after + 1, "has_more": False}

    def status_batch(self, task_ids):
        """Match the bounded notification query without invoking per-task HTTP."""
        assert 0 < len(task_ids) <= 100
        return {key: copy.deepcopy(self.rows[key]) for key in task_ids if key in self.rows}

    def task(self, task_id):
        """Read a stable task identity."""
        from ucagent.runtime.task_contracts import TaskNotFound
        if task_id not in self.rows:
            raise TaskNotFound(task_id)
        return copy.deepcopy(self.rows[task_id])

    def status(self, task_id):
        """Use the production projection without an HTTP transport."""
        from ucagent.runtime.agent_view import project_task_status
        return project_task_status(self.task(task_id))

    def sub_status(self, task_id, sub_id, client_id):
        """Resolve the same exact live or saved sub contract used by the real transport."""
        row = self.status(task_id)
        children = [child for child in row["children"] if child["sub_id"] == sub_id
                    and child["client_id"] == client_id]
        if not children:
            children = [self.request("GET", f"/api/task/{task_id}/sub/{client_id}/{sub_id}")["sub"]]
        return {**row, "children": children}

    def workspaces(self, source_workspace=None, *, workspace_id=""):
        """Record discovery through the common test transport."""
        rows = self.request("GET", "/api/workspaces", params={"source_workspace": source_workspace})["workspaces"]
        return [row for row in rows if not workspace_id or row.get("workspace_id") == workspace_id]

    def submit(self, request):
        """Record task admission through the common test transport."""
        return self.request("POST", "/api/tasks", body=request)["task"]

    def relaunch(self, request):
        """Record fenced continuation through the common test transport."""
        return self.request("POST", "/api/relaunch", body=request)["task"]

    def pause_task(self, task_id, *, expected_client_id):
        """Pause an exact execution without releasing its process or launching another one."""
        self.calls.append(("POST", "pause", {"task_id": task_id, "expected_client_id": expected_client_id}))
        assert self.rows[task_id]["client_id"] == expected_client_id
        self.rows[task_id]["execution"] = "paused"
        return {"instance": "ready", "execution": "paused"}

    def stop_task(self, task_id, *, expected_client_id=None):
        """Record a task stop without creating execution resources."""
        return self.request("POST", f"/api/task/{task_id}/stop", body={"expected_client_id": expected_client_id})["task"]

    def guide(self, task_id, message, *, expected_client_id):
        """Record guidance without changing execution state."""
        assert self.rows[task_id]["client_id"] == expected_client_id
        self.calls.append(("POST", "guide", {"task_id": task_id, "message": message}))
        return {"accepted": True}

    def recover(self, task_id, request, *, expected_client_id):
        """Apply a single authorized interruption response."""
        assert self.rows[task_id]["client_id"] == expected_client_id
        self.calls.append(("POST", "recover", copy.deepcopy(request)))
        assert request["issue_id"] == self.rows[task_id]["recovery"]["issue"]["id"]
        self.rows[task_id].update(execution="running", recovery={"issue": None})
        return {"accepted": True}

    def resume(self, task_id, message, *, expected_client_id):
        """Record an ordinary live pause continuation."""
        assert self.rows[task_id]["client_id"] == expected_client_id
        self.calls.append(("POST", "resume", {"task_id": task_id, "message": message}))
        self.rows[task_id]["execution"] = "running"
        return {"accepted": True}

    def request(self, method, path, *, body=None, params=None):
        """Emulate only the documented task submission and relaunch responses."""
        self.calls.append((method, path, copy.deepcopy(body)))
        if path.endswith("/children"):
            row = self.status(path.split("/")[3])
            return {"children": row["children"], "cursor": "", "has_more": False,
                    "complete": row.get("history_complete", False)}
        if path.endswith("/subs"):
            return {"subs": [], "cursor": "", "has_more": False}
        if path == "/api/workspaces":
            return {"workspaces": [{key: row[key] for key in ("workspace_dir", "workspace_id", "workflow_preparation") if key in row} for row in self.rows.values()]}
        if path == "/api/tasks":
            task_id = format_task_id(len(self.rows) + 1)
            row = {**body, "task_id": task_id, "workspace_id": task_id, "client_id": "client-1",
                   "workspace_dir": str(task_directory(body["source_workspace"] if body.get("agent_role") == "single" else "/managed", task_id, body["dut_name"], body["workflow"], body.get("task_name"))),
                   "process_status": "waiting", "cmd_api": {}}
            self.rows[task_id] = row
        elif path == "/api/relaunch":
            row = self.rows[body["task_id"]]
            assert row["client_id"] == body["expected_client_id"]
            row.update(client_id="client-2", process_status="waiting", task_outcome=None)
            if row["agent_role"] == "super" and not body["retry_preparation"]:
                row["resume_loop"] = body.get("loop", row.get("resume_loop", True))
        elif path.endswith("/stop"):
            row = self.rows[path.split("/")[-2]]
            row.update(process_status="stopping")
        else:
            raise AssertionError(path)
        return {"task": copy.deepcopy(row)}


@pytest.fixture
def runtime(tmp_path):
    """Create a persistent session with a shared, independently owned Master client."""
    source = tmp_path / "source"
    source.mkdir()
    (source / "dut.v").write_text("module dut; endmodule")
    settings = GlobalSettings(launch={"profiles": {"standard": {}}}, management={},
                              policy={"allowed_workflows": ["p:produce", "p:merge"]})
    catalog = SimpleNamespace(plugins={}, entries={"p:produce": Entry(), "p:merge": Entry(["inputs/a.txt"])})
    engine = GlobalSession(source, settings=settings, catalog=catalog, client=Client())
    yield engine
    engine.close()


def tool_service(runtime):
    """Bind only tool actions and the read-only planning query, as the launcher does."""
    service = GlobalAgentService(runtime.settings, runtime.catalog)
    service.execute = runtime.dispatch
    service.context_tasks = runtime.context_tasks
    return service


def start(runtime, *, independent=False, request_id="request", task_id=None, mode="multi"):
    """Submit an exact DUT/workflow request using the canonical public tool contract."""
    return runtime.start_workflow(OrchestrationRequest(workflow="p:produce", dut_name="dut",
        source_workspace=str(runtime.workspace), instruction="Verify", independent=independent, task_id=task_id, agent_mode=mode), request_id=request_id)


def test_default_reopens_references_and_does_not_duplicate_running_task(runtime):
    """Reconstructing Global reuses Master tasks and never overwrites saved references."""
    first = start(runtime)
    runtime.client.rows[first["task_id"]]["process_status"] = "running"
    restored = GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog, client=runtime.client)
    second = start(restored, request_id="next-request")
    assert restored.session_id == "global"
    assert first["task_id"] == second["task_id"]
    assert len([call for call in runtime.client.calls if call[0] == "POST"]) == 1
    assert restored.references.keys() == runtime.references.keys()
    assert restored.references[first["task_id"]]["request_id"] == "next-request"


def test_exited_partial_task_relaunches_original_workspace(runtime):
    """Continuation changes the client, preserving both business task and workspace identity."""
    first = start(runtime)
    runtime.client.rows[first["task_id"]].update(process_status="stopped", task_outcome="failed")
    second = start(runtime, request_id="continue")
    assert second["task_id"] == first["task_id"]
    assert second["workspace_id"] == first["workspace_id"]
    assert second["workspace_dir"] == first["workspace_dir"]
    assert second["client_id"] != first["client_id"]
    assert runtime.client.calls[-1][1] == "/api/relaunch"
    assert runtime.client.calls[-1][2]["expected_client_id"] == first["client_id"]
    assert runtime.client.calls[-1][2]["owner_session_id"] == str(runtime.root)
    assert "execution_policy" not in runtime.client.calls[-1][2]
    assert runtime.client.rows[first["task_id"]]["execution_policy"]["max_parallel_supers"] == runtime.settings.management.max_parallel_supers


def test_accepted_result_reused_across_conversations(runtime):
    """A fresh conversation sees management-space evidence even without local references."""
    first = start(runtime)
    runtime.client.rows[first["task_id"]].update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    runtime.references.clear()
    assert start(runtime, request_id="new")["task_id"] == first["task_id"]
    assert len([call for call in runtime.client.calls if call[0] == "POST"]) == 1


def test_explicit_independent_work_and_ambiguity(runtime):
    """Independent work is opt-in; later ambiguous matches require explicit selection."""
    first = start(runtime)
    second = start(runtime, independent=True, request_id="independent")
    assert second["task_id"] != first["task_id"]
    result = start(runtime, request_id="ambiguous")
    assert result["accepted"] is False and len(result["candidates"]) == 2
    assert start(runtime, task_id=first["task_id"])["task_id"] == first["task_id"]


def test_source_revision_cannot_reuse_stale_success(runtime):
    """Changed RTL is a different compatibility identity even when its DUT name is unchanged."""
    first = start(runtime)
    runtime.client.rows[first["task_id"]].update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    (runtime.workspace / "dut.v").write_text("module dut(input a); endmodule")
    assert start(runtime, request_id="changed")["task_id"] != first["task_id"]


def test_corrupt_session_is_not_overwritten(runtime):
    """Malformed persistent data must remain available for diagnosis."""
    path = runtime.root / "session.json"
    path.write_text("broken")
    with pytest.raises(ValueError):
        GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog, client=runtime.client)
    assert path.read_text() == "broken"


def test_controller_lease_does_not_depend_on_pid_timeout(tmp_path):
    """A second controller fails while the OS lease is held, then succeeds after release."""
    lease = DirectoryLease(tmp_path / "controller.lock")
    with pytest.raises(RuntimeError, match="active controller"):
        DirectoryLease(tmp_path / "controller.lock")
    lease.close()
    DirectoryLease(tmp_path / "controller.lock").close()


def test_tools_use_canonical_schema_and_protected_recovery(runtime):
    """Local and MCP tools share task/client identity without public Global attempts."""
    tools = {tool.name: tool for tool in global_tools(tool_service(runtime))}
    for tool in tools.values():
        assert to_mcp_tool(tool).parameters
    assert "workflow" in tools["StartWorkflowTask"].args_schema.model_fields
    assert set(tools["ContinueWorkflowTask"].args_schema.model_fields) == {"task_id", "message"}
    assert len(tools) == 13
    resume_schema = to_mcp_tool(tools["ResumeWorkflowTask"]).parameters
    assert resume_schema["required"] == ["task_id"]
    assert resume_schema["properties"]["force_stage_index"]["minimum"] == 0
    assert resume_schema["properties"]["loop"]["type"] == "boolean"
    assert set(tools["PauseWorkflowTask"].args_schema.model_fields) == {"task_id"}
    assert tools["AgentHistory"].args_schema.model_fields["limit"].default == 20
    task_id = start(runtime)["task_id"]
    with runtime.delivering({"id": "message-1", "request_id": "request-1", "event_id": None}):
        result = tools["ContinueWorkflowTask"].invoke({"task_id": task_id})
    assert result["continuation"]["status"] == "pending"
    with pytest.raises(ValueError):
        tools["ContinueWorkflowTask"].args_schema(task_id=task_id, force_stage_index=0)


@pytest.mark.parametrize("mutation", ["client", "workflow", "artifact", "stage", "path"])
def test_receipt_fences_identity_and_recomputes_evidence(tmp_path, mutation):
    """Wrong clients, incomplete stages and altered or escaping artifacts cannot pass acceptance."""
    workspace = tmp_path / "workspace"
    (workspace / "out").mkdir(parents=True)
    artifact = workspace / "out/result.txt"
    artifact.write_text("evidence")
    payload = {"task_id": "task-1", "workspace_id": "task-1", "client_id": "client-1",
               "workflow": "p:produce", "status": "succeeded", "stages": [{"index": 0, "name": "verify", "completed": True}],
               "artifacts": [{"path": "out/result.txt", "size": 8, "sha256": hashlib.sha256(b"evidence").hexdigest()}]}
    if mutation == "client": payload["client_id"] = "client-old"
    if mutation == "workflow": payload["workflow"] = "p:other"
    if mutation == "artifact": artifact.write_text("tampered")
    if mutation == "stage": payload["stages"][0]["completed"] = False
    if mutation == "path": payload["artifacts"][0]["path"] = "../secret"
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(payload))
    spec = WorkflowSpec(agent_mode="multi", task_id="task-1", workflow="p:produce", applications=["p:produce"], instruction="Verify")
    with pytest.raises(ValueError):
        verify_workflow_run_result(receipt, workspace, spec, ["out/result.txt"], client_id="client-1", workspace_id="task-1")


def test_model_configuration_change_does_not_discard_business_progress(runtime):
    """Changing providers must not allocate a fresh workspace for compatible work."""
    config = runtime.workspace / "model.yaml"
    config.write_text('common:\n  agent:\n    backend:\n      key_name: first\n')
    runtime.config_file = str(config)
    first = start(runtime)
    config.write_text('common:\n  agent:\n    backend:\n      key_name: second\n')
    second = start(runtime, request_id="new-provider")
    assert second["task_id"] == first["task_id"]


def test_startup_requests_remain_distinct_across_default_reopen(runtime):
    """Each explicit startup request has its own durable launch allowance."""
    first = runtime.start_initial_task(workflow="p:produce", dut_name="dut")
    restored = GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog, client=runtime.client)
    second = restored.start_initial_task(workflow="p:produce", dut_name="dut")
    assert first["task_id"] == second["task_id"]
    assert restored.references[second["task_id"]]["request_id"] == "startup-000002"
    assert restored.progress["startup_sequence"] == 2


def test_notifications_wait_for_acceptance_and_deduplicate_valid_json(runtime):
    """Reported receipts do not wake Global until verification has finished."""
    from ucagent.runtime.global_session.events import GlobalInbox
    from ucagent.runtime.events import EventBuffer
    host = SimpleNamespace(events=EventBuffer(), _wake=SimpleNamespace(set=lambda: None))
    inbox = GlobalInbox(host, runtime.root)
    class Notices:
        """Retain actual durable submission without starting a model executor."""
        submit = inbox.submit
        def tick(self):
            """Leave delivery queued for inspection."""
    runtime.inbox = Notices()
    runtime.host = SimpleNamespace(log_settings={}, exit_on_completion=False)
    first = start(runtime)
    row = runtime.client.rows[first["task_id"]]
    row.update(process_status="stopped", evidence_status="reported")
    runtime.tick()
    assert not inbox.items
    row.update(evidence_status="accepted", task_outcome="succeeded", artifacts={"long": "x" * 50000})
    runtime.tick()
    runtime.tick()
    assert len(inbox.items) == 1
    payload = json.loads(inbox.items[0]["text"].split("\n", 1)[1])
    assert payload["task_id"] == first["task_id"] and payload["evidence_status"] == "accepted"
    assert payload["next_action"]


def test_global_close_preserves_tasks_owned_by_other_sessions(runtime):
    """Viewing a task does not authorize stopping another session's active execution on close."""
    first = start(runtime)
    runtime.client.rows[first["task_id"]].update(process_status="running", owner_session_id="another-session")
    assert runtime.close() == {"closed": True}
    assert not any(path.endswith("/stop") for _, path, _ in runtime.client.calls)
    assert runtime.client.rows[first["task_id"]]["process_status"] == "running"



def test_global_output_does_not_change_source_identity(runtime):
    """Controller and task output changes cannot make identical source work appear new."""
    root = runtime.workspace / "global/.ucagent"
    engine = runtime
    assert engine.root == root
    first = start(engine)
    from ucagent.runtime.task_contracts import validate_launch_fields
    submitted = runtime.client.calls[-1][2]
    validate_launch_fields(submitted)
    assert submitted["dut_name"] == "dut"
    engine.client.rows[first["task_id"]]["process_status"] = "running"
    (root / "runtime-state.txt").write_text("controller changed")
    output = runtime.workspace / "task-1@dut@p@produce"
    engine.client.rows[first["task_id"]]["workspace_dir"] = str(output)
    output.mkdir(parents=True)
    (output / "not-source.v").write_text("module not_source; endmodule")
    second = start(engine, request_id="next")
    assert second["task_id"] == first["task_id"]
    assert [row["dut_name"] for row in engine.list_duts()["duts"]] == ["dut"]


def test_master_submission_keeps_catalog_application_sources(runtime, monkeypatch):
    """Pin local providers and preserve installed IDs despite same-named directories."""
    (runtime.workspace / "installed").mkdir()
    monkeypatch.chdir(runtime.workspace)
    local = str(runtime.root / "ucagent-plugin.toml")
    runtime.catalog.plugins = {
        "installed": SimpleNamespace(plugin=SimpleNamespace(kind="application"),
                                     selector="installed", source="entrypoint", python_import_root=None),
        "local": SimpleNamespace(plugin=SimpleNamespace(kind="application"),
                                 selector="local", source=local, python_import_root=runtime.root),
        "extension": SimpleNamespace(plugin=SimpleNamespace(kind="plugin")),
    }
    start(runtime)
    body = next(body for method, path, body in runtime.client.calls if method == "POST" and path == "/api/tasks")
    assert json.loads(body["env"][CONFIG_APPLICATION_SOURCES_ENV]) == {"installed": "installed", "local": local}


def test_referenced_business_configuration_controls_task_reuse(runtime, tmp_path):
    """Resolve catalog/factory references and invalidate only changed business content."""
    from ucagent.core.plugins import LoadedPlugin, Plugin, PluginWorkflow
    provider = tmp_path / "provider"
    provider.mkdir()
    fragment = provider / "dut.yaml"
    fragment.write_text('entry: {name: first, desc: "{LABEL}", task: [verify]}\n')
    loaded = LoadedPlugin(Plugin("shared", "1.0", "Configuration provider", provider,
                                workflows=(PluginWorkflow("shared", fragment),)),
                          str(provider), str(provider), python_import_root=provider)
    runtime.catalog.plugins = {"shared": loaded}
    workflow = tmp_path / "consumer.yaml"
    workflow.write_text('stage: ["$(ref: shared:{DUT}.yaml::entry)"]\n')
    entry = runtime.catalog.entries["p:produce"].workflow
    entry.config_file = workflow
    entry.template_context_factory = lambda cfg, values: {"LABEL": values["DUT"] + " evidence"}
    owner = LoadedPlugin(Plugin("p", "1.0", "Selected workflow", tmp_path,
        workflows=(PluginWorkflow("produce", workflow, template_context_factory=entry.template_context_factory),)), "p", "test")
    runtime.catalog.plugins["p"] = owner
    first = start(runtime)
    assert start(runtime, request_id="same")["task_id"] == first["task_id"]
    fragment.write_text('entry: {name: second, desc: "{LABEL}", task: [verify]}\n')
    assert start(runtime, request_id="changed")["task_id"] != first["task_id"]


@pytest.mark.parametrize("process_status,evidence_status", [("running", None), ("stopped", "reported")])
def test_global_exit_waits_for_terminal_notification(runtime, process_status, evidence_status):
    """Completion during inbox delivery must be reconciled before Global can exit."""
    first = start(runtime)
    row = runtime.client.rows[first["task_id"]]
    row.update(process_status=process_status, evidence_status=evidence_status)
    notices, shutdowns = [], []
    runtime.host = SimpleNamespace(log_settings={}, exit_on_completion=True, operations=SimpleNamespace(_model_id=None),
                                   request_shutdown=lambda *args, **kwargs: shutdowns.append((args, kwargs)))
    runtime.inbox = SimpleNamespace(
        items=[{"state": "delivered"}], pending=lambda: bool(notices), failed=lambda: False,
        submit=lambda *args, **kwargs: notices.append((args, kwargs)),
        tick=lambda: row.update(process_status="stopped", evidence_status="accepted", task_outcome="succeeded"),
    )
    runtime.tick()
    assert not shutdowns and not notices
    runtime.tick()
    assert len(notices) == 1 and not shutdowns
    notices.clear()
    runtime.tick()
    assert len(shutdowns) == 1 and shutdowns[0][1]["exit_code"] == 0


@pytest.mark.parametrize("hidden", [".include/defs.vh", ".constraints.sdc"])
def test_hidden_business_input_invalidates_reuse(runtime, hidden):
    """Hidden files copied into a prepared workspace participate in reuse identity."""
    path = runtime.workspace / hidden
    path.parent.mkdir(exist_ok=True)
    path.write_text("original input")
    first = start(runtime)
    runtime.client.rows[first["task_id"]].update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    path.write_text("revised input")
    second = start(runtime, request_id="updated")
    assert second["task_id"] != first["task_id"]


def test_start_super_reuses_the_continuation_path_and_delivers_instruction(runtime):
    """Reusing live or exited work applies the new instruction exactly once."""
    first = start(runtime)
    row = runtime.client.rows[first["task_id"]]
    row.update(process_status="running", execution="running", cmd_api={"status": "running"})
    request = OrchestrationRequest(workflow="p:produce", dut_name="dut", source_workspace=str(runtime.workspace),
                           instruction="Also verify reset transitions")
    live = runtime.start_workflow(request, request_id="attach")
    assert live["action"] == "already_running"
    assert runtime.client.calls[-1][1:] == ("guide", {"task_id": first["task_id"], "message": request.instruction})
    row.update(process_status="stopped", task_outcome="failed", cmd_api={})
    retried = runtime.start_workflow(request, request_id="retry")
    assert retried["action"] == "starting" and retried["continuation"]["status"] == "pending"
    assert row["instruction"] == "Verify" and runtime.client.calls[-1][2]["instruction"] == request.instruction
    assert "force_stage_index" not in runtime.client.calls[-1][2]
    row.update(process_status="running", execution="running", cmd_api={"status": "running"})
    runtime.tick()
    assert runtime.client.calls[-1][1:] == ("guide", {"task_id": first["task_id"], "message": request.instruction})
    row.update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    reused = runtime.start_workflow(request, request_id="accepted")
    assert reused["action"] == "reused_result" and reused["continuation"]["status"] == "succeeded"


def test_deleted_task_notifies_once_and_other_tasks_continue(runtime, monkeypatch):
    """A missing task closes its reference without terminating unrelated task reconciliation."""
    from ucagent.runtime.global_session.events import GlobalInbox
    from ucagent.runtime.events import EventBuffer
    first, second = start(runtime), start(runtime, independent=True, request_id="second")
    host = SimpleNamespace(events=EventBuffer(), _wake=SimpleNamespace(set=lambda: None))
    inbox = GlobalInbox(host, runtime.root)
    runtime.inbox = SimpleNamespace(submit=inbox.submit, tick=lambda: None)
    runtime.host = SimpleNamespace(log_settings={}, exit_on_completion=False)
    del runtime.client.rows[first["task_id"]]
    runtime.client.rows[second["task_id"]].update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    queries = []
    original = runtime.client.changes
    def batch(after):
        """Count one transport round trip for a complete notification pass."""
        queries.append(True)
        return original(after)
    def individual(*args):
        """Fail if reconciliation or list projection performs individual task probes."""
        raise AssertionError("unexpected per-task query")
    monkeypatch.setattr(runtime.client, "changes", batch)
    monkeypatch.setattr(runtime.client, "status", individual)
    runtime.tick()
    assert len(queries) == 1 and len(inbox.items) == 2
    assert runtime.references[first["task_id"]]["deleted"]
    assert first["task_id"] not in runtime.current_tasks
    runtime.tick()
    assert len(queries) == 2 and len(inbox.items) == 2
    assert runtime.list_agents()["agents"][0]["task_id"] == second["task_id"]
    assert len(queries) == 2  # Listing a page does not replay the changes feed.
    restored = GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog, client=runtime.client)
    restored.inbox, restored.host = runtime.inbox, runtime.host
    restored.tick()
    assert len(inbox.items) == 2


def test_global_and_attached_tui_share_projection(runtime):
    """Both views fence runtime identities and preserve accepted evidence exactly."""
    from ucagent.runtime.views.tasks import TaskViews
    first = start(runtime)
    task = runtime.client.rows[first["task_id"]]
    task.update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted",
                artifacts={"report": "verified"}, stages=[{"completed": True}],
                runtime_snapshot={"task_id": first["task_id"], "client_id": first["client_id"],
                                  "process_status": "running", "artifacts": {}, "stages": [], "statistics": {"calls": 5}})
    attached = TaskViews(runtime.client)
    row, _ = runtime.task_views.super_snapshot(first["task_id"])
    assert row == attached.super_snapshot(first["task_id"])[0]
    assert row["process_status"] == "stopped" and row["artifacts"] == {"report": "verified"}
    assert row["stages"] == [{"completed": True}] and row["statistics"] == {"calls": 5}
    task["runtime_snapshot"]["client_id"] = "another-execution"
    row = runtime.agent_status(first["task_id"])
    assert "connection_error" in row and "statistics" not in row



def test_full_inbox_defers_notifications_without_stopping_delivery(runtime):
    """Backpressure cannot drop a notification, mark it delivered or stop Global reconciliation."""
    from ucagent.runtime.global_session.events import InboxFull
    first = start(runtime)
    runtime.client.rows[first["task_id"]].update(process_status="stopped", evidence_status="accepted", task_outcome="succeeded")
    drained = []
    def full(*args, **kwargs):
        """Emulate durable admission rejection before any message has been accepted."""
        raise InboxFull("pending turns must drain")
    runtime.inbox = SimpleNamespace(submit=full, tick=lambda: drained.append(True), items=[{}],
                                    pending=lambda: False, failed=lambda: False)
    runtime.host = SimpleNamespace(log_settings={}, exit_on_completion=True, operations=SimpleNamespace(_model_id=None),
                                   request_shutdown=lambda *args, **kwargs: pytest.fail("must keep processing"))
    runtime.tick()
    assert drained == [True] and not runtime.notifications
    notices = []
    runtime.inbox.submit = lambda *args, **kwargs: notices.append((args, kwargs))
    runtime.host.exit_on_completion = False
    runtime.tick()
    assert len(notices) == 1 and len(runtime.notifications) == 1


def test_preparation_failure_notification_includes_phase_and_log_location(runtime):
    """Global receives actionable preparation facts even when no Super process started."""
    notices = []
    runtime.host = SimpleNamespace(log_settings={}, exit_on_completion=False)
    runtime.inbox = SimpleNamespace(tick=lambda: None, submit=lambda text, **kwargs: notices.append(text))
    task = start(runtime)
    runtime.client.rows[task["task_id"]].update(process_status="failed", evidence_status="missing",
        task_outcome="failed", preparation_progress="Validating simulator interface",
        preparation_failure={"phase": "Validating simulator interface", "exit_code": 7,
                             "log_path": "/execution/preparation.log", "next_action": "Inspect preparation log"})
    runtime.tick()
    payload = json.loads(notices[0].split("\n", 1)[1])
    assert payload["preparation_failure"]["exit_code"] == 7
    assert payload["preparation_failure"]["log_path"] == "/execution/preparation.log"
    assert payload["preparation_progress"] == "Validating simulator interface"


def test_checker_circuit_change_does_not_discard_business_progress(runtime):
    """Changing the relocated runtime circuit retains the same task and workspace."""
    config = runtime.workspace / "circuit.yaml"
    config.write_text("vmanager: {checker_repeat_failures: 2}\n")
    runtime.config_file = str(config)
    first = start(runtime)
    config.write_text("vmanager: {checker_repeat_failures: 10}\n")
    second = start(runtime, request_id="new-circuit-limit")
    assert second["task_id"] == first["task_id"]


def test_continuation_inherits_last_worker_declarations(runtime):
    """Changed Global settings must not replace a saved execution implicitly."""
    from ucagent.core.agent.settings import resolve_agent_config
    from ucagent.util.config import Config
    runtime.cfg = resolve_agent_config(Config({"global": {"agent": {"cmd_timeout": 17}}}), "global")
    first = start(runtime)
    original = runtime.client.calls[-1][2]["execution_config"]
    runtime.client.rows[first["task_id"]].update(process_status="stopped", task_outcome="failed")
    runtime.cfg = resolve_agent_config(Config({"global": {"agent": {"cmd_timeout": 31}},
        "multi": {"super": {"agent": {"cmd_timeout": 23}},
        "sub": {"agent": {"cmd_timeout": 7}}}}), "global")
    continued = start(runtime, request_id="new-execution-settings")
    assert not {"config", "profile", "execution_config"}.intersection(runtime.client.calls[-1][2])
    assert runtime.client.rows[first["task_id"]]["execution_config"] == original
    assert continued["task_id"] == first["task_id"]
    assert continued["workspace_id"] == first["workspace_id"]
    assert continued["client_id"] != first["client_id"]


def test_initial_task_composition_survives_submission_and_affects_reuse(runtime):
    """Additional apps and plugins reach Master and prevent reuse of a differently composed task."""
    runtime.catalog.plugins["helper"] = SimpleNamespace(selector="helper", source="helper",
        python_import_root=None, plugin=SimpleNamespace(kind="application"))
    first = runtime.start_initial_task(workflow="p:produce", dut_name="dut",
        applications=["helper", "p:produce"], plugins=["extension"])
    submitted = runtime.client.rows[first["task_id"]]
    assert set(submitted["applications"]) == {"helper", "p:produce"}
    assert submitted["application_sources"] == ["helper", "p"]
    assert submitted["plugin"] == ["extension"]
    submitted.update(process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    second = runtime.start_initial_task(workflow="p:produce", dut_name="dut")
    assert second["task_id"] != first["task_id"]


@pytest.mark.parametrize(("upstream", "downstream"), [("multi", "multi"), ("single", "multi"), ("multi", "single")])
def test_followup_inputs_and_task_identity_survive_global_reopen(runtime, upstream, downstream):
    """Each downstream mode retains the exact input execution across controller restart."""
    source = start(runtime, mode=upstream)
    runtime.client.rows[source["task_id"]].update(
        process_status="stopped", task_outcome="succeeded", evidence_status="accepted")
    inputs = {"inputs/a.txt": {"task_id": source["task_id"], "client_id": source["client_id"],
                               "path": "out/result.txt"}}
    request = OrchestrationRequest(workflow="p:merge", dut_name="dut", source_workspace=str(runtime.workspace),
                           instruction="Consume the accepted evidence", inputs=inputs, agent_mode=downstream)
    successor = runtime.start_workflow(request, request_id="request")
    assert successor["task_id"] != source["task_id"]
    assert successor["agent_mode"] == downstream and source["agent_mode"] == upstream
    submitted = [body for method, endpoint, body in runtime.client.calls if endpoint == "/api/tasks"]
    assert len(submitted) == 2 and submitted[-1]["inputs"] == inputs
    runtime.client.rows[successor["task_id"]]["process_status"] = "running"
    restored = GlobalSession(runtime.workspace, settings=runtime.settings, catalog=runtime.catalog, client=runtime.client)
    try:
        resumed = restored.start_workflow(request, request_id="reopened")
        assert resumed["task_id"] == successor["task_id"]
        assert resumed["workspace_id"] == successor["workspace_id"]
        assert len([call for call in runtime.client.calls if call[1] == "/api/tasks"]) == 2
    finally:
        restored.close()


def test_named_super_business_reuse_is_scoped_to_the_requested_name(runtime):
    """A name selects a compatible task without changing its business fingerprint."""
    def named(name):
        return runtime.start_workflow(dict(workflow="p:produce", dut_name="dut",
            source_workspace=str(runtime.workspace), instruction="Verify", task_name=name))
    first = named("Adder")
    second = named("Adder-2")
    assert first["task_id"] != second["task_id"]
    assert first["business_key"] == second["business_key"]
    runtime.client.rows[first["task_id"]]["process_status"] = "running"
    assert named("Adder")["task_id"] == first["task_id"]
    assert len(runtime.client.rows) == 2


def test_explicit_single_controls_do_not_create_super_ownership(runtime, monkeypatch):
    """Single control stays outside scheduling, notifications, evidence and shutdown."""
    key = "project-local"
    runtime.client.rows[key] = dict(task_id=key, workspace_id=key, client_id="client-1",
        workspace_dir=str(runtime.workspace / "Adder"), agent_role="single", workflow="p:produce",
        process_status="running", execution="running", cmd_api={"status": "running"})
    commands = []
    monkeypatch.setattr(runtime.client, "single_command", lambda *args: commands.append(args))
    assert [row["task_id"] for row in runtime.list_agents()["agents"]] == [key]
    def events(task_id, *, view, client_id, **selection):
        assert task_id == key and client_id == "client-1" and view == "message"
        return {"client_id": client_id, "data": [{"text": "x" * 9000}, {"text": "latest"}]}
    monkeypatch.setattr(runtime.client, "events_page", events)
    output = runtime.agent_status(key, view="message")["recent_output"]
    assert len(output["text"]) == 8192 and output["text"].endswith("latest")
    assert runtime.pause_workflow(key, control_id="pause")["execution"] == "paused"
    assert runtime.continue_workflow(key, "resume", control_id="continue")["accepted"]
    assert runtime.message_workflow(key, "check", control_id="message")["accepted"]
    assert commands == [(key, "client-1", "loop", "resume"), (key, "client-1", "workflow_message", "check")]
    runtime.cancel_workflow(key, control_id="stop")
    runtime.client.rows[key]["process_status"] = "stopped"
    assert runtime.continue_workflow(key, control_id="restart")["agent_role"] == "single"
    assert not runtime.current_tasks and not runtime.references and not runtime.has_active()
    runtime.client.rows[key]["workflow"] = "other:ut"
    assert not runtime.list_agents()["agents"]
    runtime.client.rows[key]["workflow"] = "p:produce"
    runtime.client.rows[key]["workspace_dir"] = str(runtime.workspace.parent / "external")
    assert not runtime.list_agents()["agents"]


def test_sub_event_visibility_is_bound_to_parent_scope_and_selected_sub(runtime):
    """A child stream inherits workflow and source restrictions without becoming a task."""
    row = runtime.client.rows[start(runtime)["task_id"]]
    child = dict(row, agent_role="sub", sub_id="sub-1")
    runtime.require_visible(child, sub_id="sub-1")
    assert not runtime._visible(child)
    for patch in ({"workflow": "unknown:flow"}, {"source_workspace": str(runtime.workspace.parent)},
                  {"sub_id": "sub-2"}, {"agent_role": "unknown"}):
        with pytest.raises(ValueError, match="outside"):
            runtime.require_visible({**child, **patch}, sub_id="sub-1")


@pytest.mark.parametrize("transport", ["local", "mcp"])
@pytest.mark.parametrize("options", [{}, {"force_stage_index": 0, "loop": False, "max_subs": 2}])
def test_resume_tool_forwards_only_explicit_settings(runtime, transport, options):
    import asyncio

    task_id = start(runtime)["task_id"]
    runtime.client.rows[task_id].update(process_status="stopped", cmd_api={})
    tool = next(t for t in global_tools(tool_service(runtime)) if t.name == "ResumeWorkflowTask")
    fields = {"task_id": task_id, **options}
    with runtime.delivering({"id": "request-1", "request_id": "batch", "event_id": None}):
        if transport == "mcp":
            result = asyncio.run(to_mcp_tool(tool).run(fields, context=None))
        else:
            result = tool.invoke(fields)
    assert isinstance(result, dict) and result["accepted"], result
    [launch] = [call[2] for call in runtime.client.calls if call[1] == "/api/relaunch"]
    assert launch.keys() == {"task_id", "expected_client_id", "submission_key", "request_id",
                             "owner_session_id", "retry_preparation", *options}
    assert options.items() <= launch.items()

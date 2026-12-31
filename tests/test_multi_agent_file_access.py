"""File authorization across stage handoffs, split subs and CLI sandbox presentation."""

import json
import stat
from pathlib import Path

import pytest

from test_multi_agent import finish, make_agent, stage, submit_ready, tool


@pytest.mark.parametrize("scope", ["stage", "task"])
@pytest.mark.parametrize("backend", ["langchain", "codex"])
def test_later_stage_can_read_and_update_previous_output(tmp_path, backend, scope):
    """A later owner may revise an existing artifact explicitly declared as its output."""
    relative = "out/shared.txt"
    agent = make_agent(tmp_path, stages=[stage("first", output_files=[relative]),
                                       stage("second", output_files=[relative])],
                       config_overrides={"common.agent.backend.key_name": backend})
    observed = []

    def run(sub):
        """Use production bound file tools in two distinct stage subs."""
        artifact = sub.artifact_path(relative)
        index = sub.stage_manager.stage_index
        if index:
            assert artifact.read_text() == "first stage"
            assert artifact.stat().st_mode & stat.S_IWUSR
            assert relative not in tool(sub, "CurrentTips")["file_access"]["un_write_dirs"]
        tool(sub, "EditTextFile", path=relative, content="second stage" if index else "first stage")
        if not sub.record.split:
            tool(sub, "SetCurrentStageJournal", journal="Updated the assigned artifact.")
        submit_ready(sub, summary="Updated the assigned artifact.")
        observed.append(sub.session_id)

    agent.multi_agent.runner_factory = run
    try:
        for index in range(2):
            plan_id = f"stage-{index}"
            agent.multi_agent.submit({"plan_id": plan_id, "scope": scope, "tasks": [{
                "task_ref": "author", "instruction": "Revise the assigned artifact.",
                "inputs": [relative] if index else [], "outputs": [relative]}]})
            result = finish(agent.multi_agent, plan_id)
            assert result["plans"][plan_id]["state"] == "completed", result
            if index == 0:
                (tmp_path / relative).chmod(0o640)
        assert (tmp_path / relative).read_text() == "second stage"
        assert stat.S_IMODE((tmp_path / relative).stat().st_mode) == 0o640
        assert len(observed) == len(set(observed)) == 2
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("backend", ["langchain", "codex"])
def test_split_sub_can_create_only_its_output_parent_directories(tmp_path, backend):
    """Nested output scaffolding is writable without granting sibling files or directories."""
    relative = "out/nested/deep/result.txt"
    agent = make_agent(tmp_path, stages=[stage("split", output_files=[relative])],
                       config_overrides={"common.agent.backend.key_name": backend})

    def run(sub):
        """Create required directories and prove task output fences still reject siblings."""
        result = tool(sub, "CreateDirectory", path="out/nested/deep")
        assert (Path(sub.workspace) / "out/nested/deep").is_dir(), result
        with pytest.raises(PermissionError, match="outside this task"):
            tool(sub, "CreateDirectory", path="out/unassigned")
        with pytest.raises(PermissionError, match="outside this task"):
            tool(sub, "EditTextFile", path="out/nested/deep/other.txt", content="denied")
        tool(sub, "EditTextFile", path=relative, content="assigned evidence")
        submit_ready(sub, summary="Created the assigned output.")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "nested", "scope": "task", "tasks": [{
            "task_ref": "author", "instruction": "Create the nested output.", "outputs": [relative]}]})
        result = finish(agent.multi_agent, "nested")
        assert result["plans"]["nested"]["state"] == "completed", result
        assert (tmp_path / relative).read_text() == "assigned evidence"
        assert not (tmp_path / "out/unassigned").exists()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("backend", ["langchain", "codex"])
def test_split_input_only_artifact_is_reported_and_enforced_as_read_only(tmp_path, backend):
    """Input protection is task-local and denies edits before corrupting source content."""
    source = "out/reference.txt"
    output = "out/result.txt"
    agent = make_agent(tmp_path, stages=[stage("one", output_files=[output])],
                       config_overrides={"common.agent.backend.key_name": backend})
    (tmp_path / "out").mkdir(exist_ok=True)
    (tmp_path / source).write_text("reference evidence")

    def run(sub):
        """Observe the same effective write policy used by the actual file tools."""
        with pytest.raises(PermissionError, match="read-only input"):
            tool(sub, "EditTextFile", path=source, content="must not replace source")
        assert (tmp_path / source).read_text() == "reference evidence"
        access = tool(sub, "CurrentTips")["file_access"]
        assert source in access["un_write_dirs"]
        tool(sub, "EditTextFile", path=output, content="derived evidence")
        submit_ready(sub, summary="Derived output ready.")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "read-only-input", "scope": "task", "tasks": [{
            "task_ref": "author", "instruction": "Use the reference.", "inputs": [source], "outputs": [output]}]})
        result = finish(agent.multi_agent, "read-only-input")
        assert result["plans"]["read-only-input"]["state"] == "completed", result
        assert agent.cfg.un_write_dirs == []
    finally:
        agent._startup_cleanup.close()


def test_unprotect_all_does_not_reprotect_previous_files(tmp_path):
    """Removing all active protections must not leave stale entries for the next call."""
    agent = make_agent(tmp_path)
    first, second = tmp_path / "out/first.txt", tmp_path / "out/second.txt"
    first.parent.mkdir(exist_ok=True)
    first.write_text("first")
    second.write_text("second")
    try:
        agent.protect_files_on(["out/first.txt"])
        agent.protect_files_off([])
        assert first.stat().st_mode & stat.S_IWUSR
        agent.protect_files_on(["out/second.txt"])
        assert first.stat().st_mode & stat.S_IWUSR
        assert not second.stat().st_mode & stat.S_IWUSR
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("managed", [True, False])
def test_codex_managed_sandbox_banner_does_not_override_mcp_file_authority(managed):
    """Managed MCP authorization remains separate from native Codex sandbox presentation."""
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config

    backend = UCAgentCmdLineBackend(None, Config({}), client_config="config_codex.yaml")
    argv = json.loads(backend.templates.from_string(backend.argv).render(
        executable="codex", managed=managed, inherited=[], server_name="ucagent_test",
        mcp_url="http://127.0.0.1:12345/mcp", tool_timeout=300, mcp_token="test-token",
        tools=["EditTextFile"], vars=backend.template_vars))
    if managed:
        assert 'sandbox_mode="read-only"' in argv
        assert 'features.shell_tool=false' in argv
        assert "include_permissions_instructions=false" in argv
        assert 'mcp_servers.ucagent_test.tools.EditTextFile.approval_mode="approve"' in argv
    else:
        assert 'sandbox_mode="workspace-write"' in argv
        assert "include_permissions_instructions=false" not in argv
        assert 'mcp_servers.ucagent_test.tools.EditTextFile.approval_mode="approve"' in argv


@pytest.mark.parametrize("managed", [False, True])
def test_codex_inherited_servers_share_one_complete_override(managed):
    """Whole-table overrides retain every disabled server and a valid transport."""
    import tomllib

    inherited = [
        {"name": "local", "transport": {"type": "stdio", "command": "mcp-local"}},
        {"name": "remote.with.dot", "transport": {"type": "streamable_http", "url": "http://localhost:1/mcp"}},
        {"name": 'quoted"name', "transport": {"type": "stdio", "command": "mcp-other"}},
    ]
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config

    backend = UCAgentCmdLineBackend(None, Config({}), client_config="config_codex.yaml")
    argv = json.loads(backend.templates.from_string(backend.argv).render(
        executable="codex", managed=managed, inherited=inherited, server_name="ucagent_test",
        mcp_url="http://localhost:12345/mcp", tool_timeout=300, mcp_token="", tools=[],
        vars=backend.template_vars))
    overrides = [argument for argument in argv if argument.startswith("mcp_servers=")]
    assert len(overrides) == 1
    servers = tomllib.loads(overrides[0])["mcp_servers"]
    assert set(servers) == {server["name"] for server in inherited}
    for server in inherited:
        transport = server["transport"]
        field = "command" if transport["type"] == "stdio" else "url"
        assert servers[server["name"]] == {"enabled": False, field: transport[field]}


@pytest.mark.parametrize("declare_output", [False, True])
def test_in_place_output_still_requires_its_declared_input(tmp_path, declare_output):
    """An absent declared input cannot become a fabricated in-place update."""
    relative = "out/missing.txt"
    agent = make_agent(tmp_path, stages=[stage("one", output_files=[relative])])
    started = []

    def run(sub):
        """Record an invalid execution that must be rejected before tools are exposed."""
        started.append(sub.record.key)
        tool(sub, "EditTextFile", path=relative, content="invented source")
        submit_ready(sub, summary="Unexpected execution.")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "missing", "tasks": [{
            "task_ref": "author", "instruction": "Revise the existing input.",
            "inputs": [relative], "outputs": [relative] if declare_output else []}]})
        result = finish(agent.multi_agent, "missing")
        assert result["plans"]["missing"]["state"] == "failed", result
        assert not started
        assert not (tmp_path / relative).exists()
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("scope", ["stage", "task"])
def test_declared_in_place_output_cannot_override_workflow_read_only_policy(tmp_path, scope):
    """Declaring a file as an output never grants authority over protected workflow inputs."""
    relative = "out/protected.txt"
    path = tmp_path / relative
    path.parent.mkdir()
    path.write_text("protected source")
    path.chmod(0o640)
    agent = make_agent(tmp_path, config_overrides={"un_write_dirs": [relative]})
    try:
        with pytest.raises(PermissionError, match="no-write entry"):
            agent.multi_agent.submit({"plan_id": "protected", "scope": scope, "tasks": [{
                "task_ref": "author", "instruction": "Attempt to modify a protected file.",
                "inputs": [relative], "outputs": [relative]}]})
        assert path.read_text() == "protected source"
        assert not agent.multi_agent.records
    finally:
        agent._startup_cleanup.close()
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


@pytest.mark.parametrize("scope", ["stage", "auto", "subtree"])
@pytest.mark.parametrize("backend", ["langchain", "codex"])
@pytest.mark.parametrize("declare_report", [False, True])
def test_stage_handoff_can_update_inputs_without_listing_them_as_outputs(
        tmp_path, scope, backend, declare_report):
    """Stage/subtree tools and final validation permit workflow-writable input updates."""
    api = "out/DUT_api.py"
    report = "out/review.txt"
    environment = (stage("environment", output_files=[api]) if scope == "stage" else
                   stage("environment", stage=[stage("bundle", output_files=[api]),
                                               stage("fixture", output_files=[api])]))
    agent = make_agent(tmp_path, stages=[stage("create_dut", output_files=[api]), environment],
                       config_overrides={"common.agent.backend.key_name": backend})
    observed = []

    def run(sub):
        """Create the API in one session and extend it in a later stage-owned session."""
        observed.append(sub.session_id)
        if sub.stage_manager.get_current_stage().name == "create_dut":
            tool(sub, "EditTextFile", path=api, content="dut_ready = True\n")
            tool(sub, "SetCurrentStageJournal", journal="Created DUT construction.")
        else:
            assert api in sub.record.spec.inputs
            assert api not in sub.record.spec.outputs
            assert api not in tool(sub, "CurrentTips")["file_access"]["un_write_dirs"]
            if declare_report:
                tool(sub, "EditTextFile", path=report, content="Environment implementation review")
            old = "dut_ready = True"
            for addition in ("bundle_ready = True", "env_ready = True"):
                new = old + "\n" + addition
                result = tool(sub, "ReplaceStringInFile", path=api,
                              old_string=old, new_string=new)
                assert addition in (tmp_path / api).read_text(), result
                tool(sub, "SetCurrentStageJournal", journal="Implemented " + addition)
                if sub.record.lease.steps:
                    tips = tool(sub, "CurrentTips")
                    result = tool(sub, "CompleteSubStage", step_token=tips["step_token"])
                    assert result["validation"]["complete"], result
                old = new
        submit_ready(sub, summary="Completed the assigned API implementation.")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "create", "scope": "stage", "tasks": [{
            "task_ref": "author", "instruction": "Create the API.", "outputs": [api]}]})
        result = finish(agent.multi_agent, "create")
        assert result["plans"]["create"]["state"] == "completed", result
        (tmp_path / api).chmod(0o640)
        task = {"task_ref": "author", "instruction": "Implement the Bundle and environment.", "inputs": [api]}
        if declare_report:
            task["outputs"] = [report]
        agent.multi_agent.submit({"plan_id": "environment", "scope": scope, "tasks": [task]})
        result = finish(agent.multi_agent, "environment")
        assert result["plans"]["environment"]["state"] == "completed", result
        assert "env_ready = True" in (tmp_path / api).read_text()
        assert stat.S_IMODE((tmp_path / api).stat().st_mode) == 0o640
        assert len(set(observed)) == 2
        assert agent.cfg.un_write_dirs == []
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("scope", ["stage", "auto", "subtree", "task"])
def test_workflow_read_only_input_stays_protected_without_explicit_outputs(tmp_path, scope):
    """Stage input semantics never grant writes denied by the workflow policy."""
    source, output = "out/protected.txt", "out/result.md"
    (tmp_path / "out").mkdir()
    (tmp_path / source).write_text("protected evidence")
    stages = [stage("root", stage=[stage("child", output_files=[output])])] if scope == "subtree" else None
    agent = make_agent(tmp_path, stages=stages, config_overrides={"un_write_dirs": [source]})

    def run(sub):
        """Reject a protected input and allow only a legitimate output."""
        assert source in tool(sub, "CurrentTips")["file_access"]["un_write_dirs"]
        with pytest.raises(PermissionError, match="read-only input|no-write entry"):
            tool(sub, "EditTextFile", path=source, content="unauthorized change")
        assert (tmp_path / source).read_text() == "protected evidence"
        tool(sub, "EditTextFile", path=output, content="valid output")
        if not sub.record.split:
            tool(sub, "SetCurrentStageJournal", journal="Preserved the protected input.")
            if sub.record.lease.steps:
                result = tool(sub, "CompleteSubStage", step_token=tool(sub, "CurrentTips")["step_token"])
                assert result["validation"]["complete"], result
        submit_ready(sub, summary="Wrote the authorized output.")

    agent.multi_agent.runner_factory = run
    try:
        task = {"task_ref": "author", "instruction": "Use the protected input.", "inputs": [source]}
        if scope == "task":
            task["outputs"] = [output]
        agent.multi_agent.submit({"plan_id": "protected-input", "scope": scope, "tasks": [task]})
        result = finish(agent.multi_agent, "protected-input")
        assert result["plans"]["protected-input"]["state"] == "completed", result
        assert (tmp_path / source).read_text() == "protected evidence"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("scope", ["stage", "task"])
def test_immutable_input_changes_still_fail_final_validation(tmp_path, scope):
    """Final validation detects external changes to workflow-protected or split-only inputs."""
    source, output = "out/source.txt", "out/result.md"
    (tmp_path / "out").mkdir()
    path = tmp_path / source
    path.write_text("original evidence")
    agent = make_agent(tmp_path, config_overrides={"un_write_dirs": [source] if scope == "stage" else []},
                       limits={"task_max_attempts": 1})

    def run(sub):
        """Simulate an external writer bypassing tools in this temporary test workspace."""
        tool(sub, "EditTextFile", path=output, content="derived evidence")
        path.chmod(0o600)
        path.write_text("changed by external writer")
        if not sub.record.split:
            tool(sub, "SetCurrentStageJournal", journal="Output ready for validation.")
        submit_ready(sub, summary="Output ready for validation.")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit({"plan_id": "input-change", "scope": scope, "tasks": [{
            "task_ref": "author", "instruction": "Preserve the source.", "inputs": [source], "outputs": [output]}]})
        result = finish(agent.multi_agent, "input-change")
        assert result["plans"]["input-change"]["state"] == "failed", result
        assert "Input artifact changed" in result["tasks"][0]["error"]
    finally:
        agent._startup_cleanup.close()


def isolated_review(tmp_path, backend="langchain"):
    """Use the real admission path and permit a single automatic retry."""
    names = ["design", "test", "counter"]
    outputs = {name: f"out/{name}.json" for name in names}
    profiles = {name: {"system": f"Assess {name}."} for name in names}
    contracts = {name: {"rules": [{"path": output, "json_keys": ["basis"]}], "allowed_profiles": [name]}
                 for name, output in outputs.items()}
    (tmp_path / "case.md").write_text("OBSERVATION input")
    (tmp_path / "other.md").write_text("OBSERVATION private")
    agent = make_agent(tmp_path, stages=[stage("trial", output_files=list(outputs.values()))],
                       profiles=profiles, default_profile=names[0], task_contracts=contracts,
                       isolated_stages={"trial": {"inputs": ["case.md"], "contracts": names}},
                       limits={"task_max_attempts": 2},
                       config_overrides={"common.agent.backend.key_name": backend})
    plan = {"plan_id": "independent", "scope": "task", "tasks": [
        {"task_ref": name, "profile": name, "contract": name, "instruction": "Read the input.",
         "outputs": [output]} for name, output in outputs.items()]}
    return agent, plan


@pytest.mark.parametrize("backend", ["langchain", "codex"])
def test_isolated_stage_enforces_views_before_tools_and_accepts_retry(tmp_path, backend):
    """A broad query cannot see previous opinions, even when launched in sequence."""
    agent, plan = isolated_review(tmp_path, backend)
    attempts = []

    def run(sub):
        spec = sub.record.spec
        attempts.append((spec.profile, sub.record.sub_attempt, sub.workspace))
        assert spec.inputs == ["case.md"]
        assert Path(sub.workspace) != tmp_path
        assert not (Path(sub.workspace) / "other.md").exists()
        text = str(tool(sub, "SearchText", pattern="OBSERVATION"))
        assert "OBSERVATION input" in text and "private" not in text and "peer" not in text, text
        if spec.profile != "design":
            assert (tmp_path / "out/design.json").exists()
            assert not (Path(sub.workspace) / "out/design.json").exists()
        with pytest.raises(PermissionError):
            tool(sub, "EditTextFile", path="case.md", content="overwrite")
        body = {} if spec.profile == "test" and sub.record.sub_attempt == 1 else {"basis": "OBSERVATION peer"}
        tool(sub, "EditTextFile", path=spec.outputs[0], content=json.dumps(body))
        submit_ready(sub, summary="Review delivered")

    try:
        service = agent.multi_agent
        service.runner_factory = run
        assert "scope=task" in service.planning_context()["split_policy"]
        service.submit(plan)
        result = finish(service, "independent")
        assert result["plans"]["independent"]["state"] == "completed", result
        assert sorted((p, i) for p, i, _ in attempts) == [("counter", 1), ("design", 1), ("test", 1), ("test", 2)]
        assert len({path for _, _, path in attempts}) == len(attempts)
        assert (tmp_path / "case.md").read_text() == "OBSERVATION input"
        assert json.loads((tmp_path / "out/test.json").read_text())["basis"] == "OBSERVATION peer"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("fault", ["auto", "stage", "extra", "duplicate", "missing", "role", "dependency", "input", "output"])
def test_isolation_constraints_fail_before_admission(tmp_path, fault):
    """A planner cannot switch to a shared workspace or widen a contract."""
    agent, plan = isolated_review(tmp_path)
    tasks = plan["tasks"]
    if fault in ("auto", "stage"):
        plan.update(scope=fault, tasks=[tasks[0]])
    elif fault == "extra":
        tasks.append({"instruction": "extra", "outputs": ["out/extra"]})
    elif fault == "duplicate":
        tasks[0]["contract"] = "test"
    elif fault == "missing":
        tasks[0].pop("contract")
    elif fault == "role":
        tasks[0]["profile"] = "test"
    elif fault == "dependency":
        tasks[1]["depends_on"] = ["design"]
    elif fault == "input":
        tasks[0]["inputs"] = ["case.md", "out/test.json"]
    elif fault == "output":
        tasks[0]["outputs"].append("out/extra")
    try:
        with pytest.raises((ValueError, PermissionError)):
            agent.multi_agent.submit(plan)
        assert not agent.multi_agent.records and agent.multi_agent.driver.active_lease is None
    finally:
        agent._startup_cleanup.close()


def test_unknown_isolated_stage_cannot_fall_back_to_shared(tmp_path):
    """Reject a typo before a planner receives a broader view."""
    agent = make_agent(tmp_path, task_contracts={"one": {"rules": [{"path": "out/result.md"}]}},
                       isolated_stages={"typo": {"contracts": ["one"], "inputs": ["case.md"]}})
    try:
        with pytest.raises(ValueError, match="existing workflow stage"):
            agent.multi_agent.submit({"plan_id": "try", "tasks": [{"instruction": "Do the work"}]})
        assert not agent.multi_agent.records and agent.multi_agent.driver.active_lease is None
    finally:
        agent._startup_cleanup.close()


def test_changed_private_input_invalidates_the_attempt(tmp_path):
    """A native process cannot substitute its local input copy to get an accepted output."""
    agent, plan = isolated_review(tmp_path)
    agent.multi_agent.settings.limits.task_max_attempts = 1

    def run(sub):
        if sub.record.spec.profile == "design":
            (Path(sub.workspace) / "case.md").write_text("changed privately")
        tool(sub, "EditTextFile", path=sub.record.spec.outputs[0], content='{"basis":"ready"}')
        submit_ready(sub, summary="Evidence ready")

    try:
        agent.multi_agent.runner_factory = run
        agent.multi_agent.submit(plan)
        result = finish(agent.multi_agent, "independent")
        assert result["plans"]["independent"]["state"] != "completed"
        assert not (tmp_path / "out/design.json").exists()
        assert (tmp_path / "case.md").read_text() == "OBSERVATION input"
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("contracts, inputs, other", [
    ([], ["evidence.txt"], "out/b"),
    (["a", "missing"], ["evidence.txt"], "out/b"),
    (["a", "a"], ["evidence.txt"], "out/b"),
    (["a", "b"], [], "out/b"),
    (["a", "b"], ["out/a"], "out/b"),
    (["a", "b"], ["evidence.txt"], "out/a"),
    (["a", "b"], ["evidence.txt", "evidence.txt"], "out/b"),
])
def test_invalid_isolated_stage_contracts(contracts, inputs, other):
    """No missing, ambiguous or overlapping selections can form an isolated group."""
    from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings

    with pytest.raises(ValueError):
        DelegationSettings(
            task_contracts={"a": {"rules": [{"path": "out/a"}]}, "b": {"rules": [{"path": other}]}},
            isolated_stages={"review": {"contracts": contracts, "inputs": inputs}},
        )


def scoped_agent(tmp_path):
    for key in ("left", "right"):
        folder = tmp_path / "jobs" / key
        folder.mkdir(parents=True)
        (folder / "input.txt").write_text("OBSERVATION " + key)
    return make_agent(
        tmp_path,
        stages=[stage(k, output_files=[f"jobs/{k}/out/result.md"]) for k in ("left", "right")],
        profiles={
            "observer": {
                "system": "Check this experiment",
                "allowed_tools": ["SearchText", "ReadTextFile", "EditTextFile"],
            },
            "another": {"system": "Unrelated"},
        },
        default_profile="observer",
        scoped_stages={k: {"directory": f"jobs/{k}", "profile": "observer"} for k in ("left", "right")},
        config_overrides={
            "write_dirs": ["jobs/left/out", "jobs/right/out"],
            "un_write_dirs": ["jobs/left/out/locked", "jobs/right/out/locked"],
        },
    )


def test_scoped_stage_uses_fresh_directory_and_the_parent_gate(tmp_path):
    agent = scoped_agent(tmp_path)
    observed = []

    def run(sub):
        name = sub.record.lease.root.name
        assert Path(sub.workspace) == tmp_path / "jobs" / name
        policy = tool(sub, "CurrentTips")["file_access"]
        assert policy["write_dirs"] == ["out"] and policy["un_write_dirs"] == ["out/locked"]
        observed.append(str(tool(sub, "SearchText", pattern="OBSERVATION")))
        with pytest.raises(PermissionError):
            tool(sub, "EditTextFile", path="out/locked", content="denied")
        tool(sub, "EditTextFile", path="out/result.md", content="OBSERVATION previous " + name)
        submit_ready(sub, summary="Checked selected workspace")

    agent.multi_agent.runner_factory = run
    try:
        for name in ("left", "right"):
            agent.multi_agent.submit(
                {
                    "plan_id": name,
                    "scope": "stage",
                    "tasks": [{"instruction": "Check the isolated experiment."}],
                }
            )
            state = finish(agent.multi_agent, name)
            assert state["plans"][name]["state"] == "completed", state
        assert len(observed) == 2 and "left" in observed[0] and "right" not in observed[0]
        assert "right" in observed[1] and "left" not in observed[1]
        assert agent.cfg.get_value("write_dirs") == ["jobs/left/out", "jobs/right/out"]
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("change", ["contract", "role", "widen", "link", "missing", "task"])
def test_scoped_stage_rejects_misdirected_plans_before_execution(tmp_path, change):
    agent = scoped_agent(tmp_path)
    task = {"instruction": "Read only the chosen input."}
    plan = {"plan_id": "x", "scope": "stage", "tasks": [task]}
    root = tmp_path / "jobs/left"
    if change == "role":
        task["profile"] = "another"
    elif change == "widen":
        task["inputs"] = ["jobs/right/input.txt"]
    elif change == "task":
        plan["scope"] = "task"
        task["outputs"] = ["jobs/right/out/result.md"]
    elif change == "contract":
        task["contract"] = "other"
    else:
        root.rename(tmp_path / "removed")
        if change == "link":
            root.symlink_to(tmp_path / "jobs/right", target_is_directory=True)
    try:
        with pytest.raises((ValueError, PermissionError)):
            agent.multi_agent.submit(plan)
        assert not agent.multi_agent.records
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize("directory", [".", "../source", "/absolute", "views//one", ".git/copy", "view/*"])
def test_stage_workspace_accepts_only_literal_non_hidden_directories(directory):
    from ucagent.core.multi_agent.super_agent.contracts import ScopedStage

    with pytest.raises(ValueError):
        ScopedStage(directory=directory, profile="observer")


def test_scoped_policy_projects_parent_exclusions_and_rejects_overlapping_stages():
    from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings
    from ucagent.core.multi_agent.super_agent.sub import scoped_paths
    from ucagent.util.config import Config
    from ucagent.util.file_policy import is_file_writeable

    with pytest.raises(ValueError, match="disjoint"):
        DelegationSettings(
            scoped_stages={
                "first": dict(directory="trials/a", profile="x"),
                "next": dict(directory="trials/a/other", profile="y"),
            }
        )
    cfg = Config(
        dict(write_dirs=["jobs/sibling", "jobs/selected/report"], un_write_dirs=["jobs/selected/report/raw"])
    )
    scoped_paths(cfg, "jobs/selected")
    assert not is_file_writeable("sibling/raw", cfg.un_write_dirs, cfg.write_dirs)[0]
    assert is_file_writeable("report/new", cfg.un_write_dirs, cfg.write_dirs)[0]
    assert not is_file_writeable("report/raw/index", cfg.un_write_dirs, cfg.write_dirs)[0]
    cfg = Config(dict(write_dirs=["jobs/sibling"], un_write_dirs=[]))
    scoped_paths(cfg, "jobs/selected")
    assert not is_file_writeable("anything", cfg.un_write_dirs, cfg.write_dirs)[0]


def test_scoped_directory_replacement_keeps_parent_and_sibling_private(tmp_path):
    agent = scoped_agent(tmp_path)
    seen = []

    def run(sub):
        assert not {"StageJournal", "AllStageJournal"} & {t.name for t in sub.test_tools}
        directory = Path(sub.workspace)
        directory.rename(tmp_path / "saved")
        directory.mkdir()
        with pytest.raises(PermissionError, match="directory changed"):
            tool(sub, "ReadTextFile", path="input.txt")
        seen.append(True)
        raise RuntimeError("external replacement")

    agent.multi_agent.runner_factory = run
    try:
        agent.multi_agent.submit(
            {"plan_id": "replace", "scope": "stage", "tasks": [{"instruction": "inspect"}]}
        )
        finish(agent.multi_agent, "replace")
        assert seen
    finally:
        agent._startup_cleanup.close()


@pytest.mark.parametrize(
    "writes,exclusions",
    [
        (["jobs"], []),
        (["jobs"], ["jobs/selected/locked"]),
        (["jobs/selected"], ["jobs"]),
        (["jobs"], ["jobs/selected"]),
        (["jobs/selected"], ["jobs/selected"]),
        (["jobs/selected/out"], ["jobs"]),
        (["jobs", "jobs/selected/locked/review"], ["jobs/selected/locked"]),
        (["jobs"], [r"jobs\selected\locked"]),
    ],
)
def test_scoped_permissions_preserve_parent_decisions_at_each_depth(writes, exclusions):
    from ucagent.core.multi_agent.super_agent.sub import scoped_paths
    from ucagent.util.config import Config
    from ucagent.util.file_policy import is_file_writeable

    cfg = Config(dict(write_dirs=writes, un_write_dirs=exclusions))
    scoped_paths(cfg, "jobs/selected")
    for name in ["new", "out/new", "locked", "locked/new", "locked/review/result"]:
        expected = is_file_writeable("jobs/selected/" + name, exclusions, writes)[0]
        assert is_file_writeable(name, cfg.un_write_dirs, cfg.write_dirs)[0] == expected
    assert not is_file_writeable(".ucagent/task", cfg.un_write_dirs, cfg.write_dirs)[0]


def test_unsupported_scoped_policy_does_not_partially_change_config():
    from ucagent.core.multi_agent.super_agent.sub import scoped_paths
    from ucagent.util.config import Config

    cfg = Config(dict(write_dirs=["jobs"], un_write_dirs=["jobs/*/raw"]))
    before = cfg.as_dict()
    with pytest.raises(ValueError, match="literal"):
        scoped_paths(cfg, "jobs/selected")
    assert cfg.as_dict() == before

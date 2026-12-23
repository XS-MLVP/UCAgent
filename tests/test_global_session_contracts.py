"""Direct Super requests and operator policy boundaries."""
import pytest
from pydantic import ValidationError
from ucagent.core.orchestration.session_contracts import OrchestrationRequest, GlobalSettings, load_global_settings
from ucagent.core.task.profiles import WorkflowLaunchProfile
from ucagent.util.config import Config

def policy(**values):
    return GlobalSettings(policy={"allowed_workflows": ["try:prepare"]}, management=values,
                          launch={"profiles": {"standard": WorkflowLaunchProfile()}})

def test_direct_request_needs_no_plan():
    request = OrchestrationRequest(workflow="try:prepare", instruction="Generate the inputs")
    assert request.inputs == {} and request.launch_profile == "standard"

@pytest.mark.parametrize("extra", [{"depends_on": []}, {"argv": ["sh"]}, {"template": "dag"}])
def test_reject_executable_or_graph_fields(extra):
    with pytest.raises(ValidationError):
        OrchestrationRequest(workflow="try:prepare", instruction="Do it", **extra)

@pytest.mark.parametrize("target", ["../out", "/tmp/out", "output/a", "inputs/../a"])
def test_input_targets_are_scoped(target):
    with pytest.raises((ValidationError, ValueError)):
        OrchestrationRequest(workflow="try:prepare", instruction="Do it",
                     inputs={target: {"task_id": "a", "client_id": "client-one", "path": "output/a"}})

def test_reject_unknown_policy_field():
    with pytest.raises(ValidationError):
        policy(unrecognized_field={})

@pytest.mark.parametrize("value", [True, 0, -1])
def test_resource_capacity_is_strict(value):
    with pytest.raises(ValidationError):
        policy(resources={"sim": value})

def test_profile_secrets_are_not_in_catalog():
    profile = WorkflowLaunchProfile(super={'agent': {'openai': {'api_key': 'test-secret'}}})
    assert "test-secret" not in str(profile.describe())

@pytest.mark.parametrize("key", ["agent_run.task_id", "applications", "plugin.selectors", "workflow_config_file", "runtime_options.agent_mode"])
def test_protected_profile_values(key):
    with pytest.raises(ValidationError):
        WorkflowLaunchProfile(task={key: True})

def test_enabled_and_disabled_settings():
    assert load_global_settings(Config({"runtime_options": {"agent_mode": "single"}})) is None
    assert load_global_settings(Config({'runtime_options': {'agent_mode': 'multi'}})) is None
    cfg = Config({'runtime_options': {'agent_mode': 'multi'}, 'agent_run': {'agent_role': 'global'},
                  'launch': {'profiles': {'standard': {}}}})
    assert load_global_settings(cfg).management.max_parallel_supers == 2
    with pytest.raises(ValueError):
        load_global_settings(Config({"runtime_options": {"agent_mode": "invalid"}}))


def test_default_task_references_are_scoped_and_deterministic():
    """Omitted Sub names are readable; explicit names and dependencies keep their meaning."""
    from ucagent.core.multi_agent.super_agent.contracts import TaskPlan
    plan = TaskPlan(plan_id="plan-01", tasks=[{"instruction": "One"}, {"instruction": "Two", "depends_on": ["sub-01"]}])
    assert [task.task_ref for task in plan.tasks] == ["sub-01", "sub-02"]
    assert plan.tasks[1].depends_on == ["sub-01"]
    with pytest.raises(ValidationError, match="unique"):
        TaskPlan(plan_id="plan-02", tasks=[{"instruction": "One"}, {"task_ref": "sub-01", "instruction": "Two"}])


@pytest.mark.parametrize("value", [False, ["a,b", "c"], {"path": "a'b,c"}, "line1\nline2", "x@@example.test"])
def test_shared_override_literals_roundtrip(value):
    """The common Master builder can preserve booleans, containers, quoting and multiline strings."""
    from ucagent.interfaces.cli.arguments import get_override_dict
    parsed = get_override_dict(f"sample={value!r},next=True")
    assert parsed == {"sample": value, "next": True}


@pytest.mark.parametrize("source", ["../outside", "/absolute", "out//file", ".ucagent/state", "guide_doc/a", "out/../a", "out\\file"])
def test_accepted_input_references_reject_unsafe_source_paths(source):
    """Only canonical business artifacts can be named as upstream inputs."""
    with pytest.raises(ValidationError):
        OrchestrationRequest(workflow="try:prepare", instruction="Consume accepted evidence",
                     inputs={"inputs/a.json": {"task_id": "task-1", "client_id": "client-1", "path": source}})

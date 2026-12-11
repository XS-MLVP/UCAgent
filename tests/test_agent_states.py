"""Primary Agent states preserve execution, process and acceptance as distinct facts."""
import copy

import pytest

from ucagent.runtime.agent_view import project_task_status, project_worker_status, task_summary


@pytest.mark.parametrize('process,execution,outcome,evidence,expected', [
    ('running', 'idle', None, None, 'idle'),
    ('running', 'running', None, None, 'running'),
    ('running', 'pausing', None, None, 'pausing'),
    ('running', 'paused', None, None, 'paused'),
    ('running', 'waiting_human', None, None, 'waiting_human'),
    ('running', 'handoff', None, None, 'handoff'),
    ('running', 'completed', None, 'reported', 'completed'),
    ('running', 'failed', None, None, 'failed'),
    ('running', 'running', 'failed', None, 'running'),
    ('waiting', 'running', None, None, 'queued'),
    ('preparing', 'paused', None, None, 'preparing'),
    ('starting', 'paused', None, None, 'starting'),
    ('stopping', 'running', None, None, 'stopping'),
    ('unknown', 'running', None, None, 'unknown'),
    ('stopped', 'waiting_human', 'cancelled', 'rejected', 'cancelled'),
    ('stopped', 'running', None, None, 'stopped'),
    ('failed', 'paused', None, None, 'failed'),
    ('stopped', 'completed', 'succeeded', 'accepted', 'succeeded'),
    ('stopped', 'completed', 'failed', 'rejected', 'failed'),
])
def test_list_and_detail_share_primary_status(process, execution, outcome, evidence, expected):
    """A live process can be paused, and a terminal process must not look active."""
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': process,
            'task_outcome': outcome, 'evidence_status': evidence,
            'runtime_snapshot': {'execution': execution}}
    original = copy.deepcopy(task)
    detail = project_task_status(task)
    summary = task_summary(task)
    assert detail['status'] == summary['status'] == expected
    assert project_task_status(summary)['status'] == expected
    assert detail['process_status'] == process
    assert detail['task_outcome'] == outcome and detail['evidence_status'] == evidence
    assert task == original


def test_shutdown_instance_precedes_previous_execution_state():
    """CMD sees shutdown before Master sees the process exit; both views show ending execution."""
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': 'running',
            'runtime_snapshot': {'instance': 'closing', 'execution': 'running'}}
    assert project_task_status(task)['status'] == task_summary(task)['status'] == 'stopping'


@pytest.mark.parametrize('state,expected', [
    ('queued', 'queued'), ('running', 'running'), ('submitted', 'validating'),
    ('verified', 'verified'), ('needs_attention', 'needs_attention'),
    ('waiting_dependency', 'waiting_dependency'), ('failed', 'failed'), ('cancelled', 'cancelled'),
])
def test_worker_status_keeps_scheduler_fact_and_is_idempotent(state, expected):
    """Presentation names are shared without losing the worker's validation/scheduling facts."""
    worker = {'worker_id': 'stage-001-build-sub-001', 'status': state}
    task = {'client_id': 'run', 'process_status': 'running'}
    row = project_worker_status(worker, task)
    assert row['status'] == expected and row['state'] == state
    assert project_worker_status(row, task) == row
    assert worker == {'worker_id': 'stage-001-build-sub-001', 'status': state}


def test_parent_exit_overrides_validating_worker_without_losing_details():
    """An interrupted validation never becomes a completed Sub or an empty historical page."""
    worker = {'worker_id': 'worker', 'status': 'submitted', 'mission': {'stages': [{'time_running': True}]}}
    task = {'client_id': 'run', 'process_status': 'stopped', 'task_outcome': 'cancelled'}
    row = project_worker_status(worker, task)
    assert row['status'] == 'cancelled' and row['state'] == 'submitted'
    assert row['readonly'] and row['partial']
    assert row['mission']['stages'] == [{'time_running': False}]
    assert project_worker_status(row, task) == row


def test_super_owns_execution_projection_and_operator_pause(tmp_path):
    """Workflow phases map once; a user pause differs from a request for human intervention."""
    from test_multi_agent import make_agent
    agent = make_agent(tmp_path)
    service = agent.multi_agent
    try:
        service.workflow_state = 'waiting_plan'
        assert service.execution_state == 'idle'
        service.workflow_state = 'needs_attention'
        assert service.execution_state == 'waiting_human'
        service.set_issue('operator', 'Paused', 'Continue when ready')
        assert service.workflow_state == service.execution_state == 'paused'
        service._running = 1
        agent.set_break(True)
        assert service.execution_state == 'pausing'
        service._running = 0
        assert service.execution_state == 'paused'
        service.set_issue('input', 'Choose input', 'Reply with an input')
        assert service.workflow_state == service.execution_state == 'waiting_human'
    finally:
        service._running = 0
        service.close(3)
        agent._startup_cleanup.close()


def test_idle_super_cannot_erase_a_failed_model_operation(tmp_path):
    """An idle scheduler is not evidence that a model-operation failure has recovered."""
    import time
    from test_multi_agent import make_agent
    from ucagent.runtime.host import RuntimeHost
    agent = make_agent(tmp_path)
    host = RuntimeHost(agent, mode='service')
    host.start()
    def fail(context):
        """Fail before the planner can establish any workflow state."""
        raise RuntimeError('Planner could not start')
    try:
        operation = host.operations.submit('fixture_model', fail, model=True)
        assert host.operations.wait(operation['id'], 2)['state'] == 'failed'
        deadline = time.monotonic() + 2
        while host.snapshot()['task_outcome'] != 'failed' and time.monotonic() < deadline:
            time.sleep(.01)
        assert host.snapshot()['execution'] == 'failed'
        assert host.snapshot()['task_outcome'] == 'failed'
    finally:
        host.request_shutdown()
        assert host.wait(5)['instance'] == 'closed'


def test_attention_count_uses_the_same_execution_as_task_summary(tmp_path):
    """A fresh paused snapshot must not be counted as a stale request for human input."""
    from ucagent.runtime.task_store import TaskStore
    store = TaskStore(tmp_path / 'db')
    try:
        task = {'task_id': 'task', 'client_id': 'run', 'workflow': 'app:flow',
                'source_workspace': str(tmp_path), 'process_status': 'running',
                'execution': 'waiting_human', 'runtime_snapshot': {'execution': 'paused'}}
        store.tasks['task'] = task
        store.flush()
        assert task_summary(task)['status'] == 'paused'
        assert store.active_counts([str(tmp_path)], ['app:flow']) == {'active': 1, 'waiting_human': 0}
        store.tasks['task'] = {**task, 'runtime_snapshot': {'execution': 'waiting_human'}}
        store.flush()
        assert store.active_counts([str(tmp_path)], ['app:flow']) == {'active': 1, 'waiting_human': 1}
    finally:
        store.db.close()

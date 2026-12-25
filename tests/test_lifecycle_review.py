"""Regressions for shutdown traffic, command identities and coherent execution snapshots."""
import copy
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_agent_session_transport import view
from test_global_agent import runtime, start
from test_master_managed import managed, prepare
from test_multi_launch import process_fixture
from test_multi_agent import agent
from ucagent.core.multi_agent.super_agent.service import MultiAgentService
from ucagent.core.multi_agent.super_agent.view import SubSnapshotChanged
from ucagent.runtime.agent_view import runtime_agent_snapshot, runtime_agent_display, runtime_sub_snapshot
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.util.config import Config


def test_shutdown_batches_queries_and_stops_each_execution_once(runtime, monkeypatch):
    """Repeated drain calls neither resubmit shutdown nor scan one status at a time."""
    clock = [0.0]
    monkeypatch.setattr('ucagent.runtime.agent_sessions.time', SimpleNamespace(monotonic=lambda: clock[0]))
    first = start(runtime)['task_id']
    second = start(runtime, independent=True, request_id='second')['task_id']
    for row in runtime.client.rows.values():
        row['process_status'] = 'running'
    runtime.client.tasks = Mock(wraps=runtime.client.tasks)
    runtime.owns_master = True
    try:
        for now in (0, .1, .2, .5, .6, 1.0, 1.1):
            clock[0] = now
            assert runtime.close() == {'closed': False}
        assert runtime.client.tasks.call_count == 3
        assert set(runtime.client.tasks.call_args.kwargs['status']) == {
            'pending', 'preparing', 'starting', 'running', 'stopping', 'unknown', 'waiting'}
        stops = [(path, body) for _, path, body in runtime.client.calls if path.endswith('/stop')]
        assert stops == [(f'/api/task/{task}/stop', {'expected_client_id': 'client-1'}) for task in (first, second)]
        for row in runtime.client.rows.values():
            row['process_status'] = 'stopped'
        clock[0] = 1.5
        assert runtime.close() == {'closed': True}
        assert runtime.close() == {'closed': True}
        assert runtime.client.tasks.call_count == 4
    finally:
        runtime.owns_master = False


def test_shutdown_retries_uncertain_stop_and_fences_replacement(runtime, monkeypatch):
    """An unacknowledged stop remains retryable; a new execution has its own shutdown identity."""
    clock = [0.0]
    monkeypatch.setattr('ucagent.runtime.agent_sessions.time', SimpleNamespace(monotonic=lambda: clock[0]))
    task = start(runtime)['task_id']
    runtime.client.rows[task]['process_status'] = 'running'
    original = runtime.client.stop_task
    stop = Mock(side_effect=[TaskUnavailable('timeout'), None])
    def request(task_id, **kwargs):
        """Fail before acknowledgement once, then use the normal stop transport."""
        stop(task_id, **kwargs)
        return original(task_id, **kwargs)
    monkeypatch.setattr(runtime.client, 'stop_task', request)
    runtime.owns_master = True
    try:
        with pytest.raises(TaskUnavailable):
            runtime.close()
        assert runtime.close() == {'closed': False}
        assert stop.call_count == 1
        clock[0] = .5
        assert runtime.close() == {'closed': False}
        assert stop.call_count == 2
        stop.side_effect = None
        runtime.client.rows[task].update(client_id='client-2', process_status='running')
        clock[0] = 1.0
        assert runtime.close() == {'closed': False}
        assert stop.call_args.kwargs['expected_client_id'] == 'client-2'
    finally:
        runtime.owns_master = False


def test_shutdown_waits_for_admitted_turn_before_closing_storage(runtime, monkeypatch):
    """A turn still returning from task admission cannot race closed session storage."""
    clock = [0.0]
    monkeypatch.setattr('ucagent.runtime.agent_sessions.time', SimpleNamespace(monotonic=lambda: clock[0]))
    runtime.owns_master = True
    task = start(runtime)['task_id']
    runtime.client.rows[task]['process_status'] = 'running'
    runtime.client.tasks = Mock(wraps=runtime.client.tasks)
    try:
        with runtime.service.delivering({'id': 'turn', 'request_id': 'request', 'event_id': None}):
            assert runtime.close() == {'closed': False}
            assert not runtime.session_db._closed
            assert not runtime.client.tasks.called
        clock[0] = .5
        assert runtime.close() == {'closed': False}
        assert runtime.client.tasks.call_count == 1
        assert runtime.client.rows[task]['process_status'] == 'stopping'
        runtime.client.rows[task]['process_status'] = 'stopped'
        clock[0] = 1.0
        assert runtime.close() == {'closed': True}
    finally:
        runtime.owns_master = False


@pytest.mark.parametrize("existing", [False, True])
def test_shutdown_rejects_a_start_that_is_still_resolving_inputs(runtime, monkeypatch, existing):
    """A start admitted before closing cannot publish a late task after its input lookup returns."""
    if existing:
        task = start(runtime)["task_id"]
        runtime.client.rows[task].update(agent_role="single", process_status="stopped")
    before = copy.deepcopy(runtime.client.rows)
    lookup = runtime.client.tasks
    def finish_lookup(**filters):
        """Finish shutdown while an admitted launch is still looking for reusable tasks."""
        rows = lookup(**filters)
        assert runtime.close() == {"closed": True}
        return rows
    monkeypatch.setattr(runtime.client, "tasks", finish_lookup)
    submit = Mock(wraps=runtime.client.submit)
    monkeypatch.setattr(runtime.client, "submit", submit)
    relaunch = Mock(wraps=runtime.client.relaunch)
    monkeypatch.setattr(runtime.client, "relaunch", relaunch)
    with pytest.raises(RuntimeError, match="Global session is closing"):
        start(runtime)
    assert not submit.called and not relaunch.called
    assert runtime.client.rows == before


def test_task_status_union_preserves_pagination_and_owner(managed):
    """A repeated status query uses one indexed union without admitting terminal or foreign rows."""
    from fastapi.testclient import TestClient
    server, request = managed
    base = prepare(server, request)
    for index, status in enumerate(('running', 'stopping', 'stopped', 'waiting', 'failed')):
        task_id = f'query-{index}'
        server._tasks[task_id] = {**copy.deepcopy(base), 'task_id': task_id, 'process_status': status,
                                  'owner_session_id': 'query-owner'}
    server._tasks['foreign'] = {**copy.deepcopy(base), 'task_id': 'foreign', 'process_status': 'running'}
    with TestClient(server._app) as client:
        client.auth = ('', 'operator-test')
        filters = {'status': ['running', 'stopping', 'waiting'], 'owner': 'query-owner', 'limit': 2}
        page = client.get('/api/tasks', params=filters).json()
        assert [row['task_id'] for row in page['tasks']] == ['query-0', 'query-1']
        assert page['has_more']
        last = client.get('/api/tasks', params={**filters, 'after': page['cursor']}).json()
        assert [row['task_id'] for row in last['tasks']] == ['query-3'] and not last['has_more']
        single = client.get('/api/tasks', params={'status': 'running', 'owner': 'query-owner'}).json()
        assert [row['task_id'] for row in single['tasks']] == ['query-0']
        unfiltered = client.get('/api/tasks', params={'status': '', 'owner': 'query-owner'}).json()
        assert [row['task_id'] for row in unfiltered['tasks']] == [f'query-{index}' for index in range(5)]


def test_guidance_returns_real_operation_and_continuation_succeeds(view, runtime, monkeypatch):
    """Actual CMD HTTP results remain queryable when guidance itself also has id/state fields."""
    host, http = view
    instructions = []
    def queue(message):
        """Represent the independent guidance identity, which is never an executor operation."""
        item = {'id': f'guidance-{len(instructions)}', 'state': 'queued', 'message': message}
        instructions.append(item)
        return item
    monkeypatch.setattr(host.agent, 'multi_agent', SimpleNamespace(queue_instruction=queue, execution_state='idle'), raising=False)
    task = start(runtime)['task_id']
    runtime.client.rows[task].update(process_status='running', execution='running', cmd_api={'status': 'running'})
    def guide(task_id, message):
        """Send the real command request instead of returning a fabricated acceptance."""
        import shlex
        response = http.post('/api/cmd', json={'cmd': 'workflow_message ' + shlex.quote(message)})
        assert response.status_code == 200, response.text
        return response.json()
    def operation(task_id, operation_id):
        """Exercise the same polling boundary as Global continuation."""
        response = http.get('/api/operations/' + operation_id)
        assert response.status_code == 200, response.text
        return response.json()['data']
    monkeypatch.setattr(runtime.client, 'guide', guide)
    monkeypatch.setattr(runtime.client, 'operation', operation, raising=False)
    try:
        result = runtime.continue_super(task, 'Check reset behavior', control_id='continue')
        assert result['continuation']['status'] == 'pending'
        runtime.tick()
        assert runtime.agent_status(task)['continuation']['status'] == 'succeeded'
        assert len(instructions) == 1
        runtime.continue_super(task, 'Check reset behavior', control_id='continue')
        assert len(instructions) == 1
        response = http.post('/api/cmd', json={'cmd': 'sleep 0'})
        submitted = response.json()
        assert submitted['operation_id'] == submitted['data']['id']
        assert http.get('/api/operations/' + submitted['operation_id']).status_code == 200
        response = http.post('/api/cmds/batch', json={'cmds': ['workflow_message Also inspect reset', 'sleep 0']})
        batch = host.operations.wait(response.json()['operation_id'], 2)
        assert batch['state'] == 'succeeded'
        assert all(item['state'] == 'succeeded' for item in batch['result'])
        assert len(instructions) == 2
    finally:
        host.agent.multi_agent = None


@pytest.fixture
def capture_host(tmp_path):
    """Keep the real capture owner while controlling a retry at the file-snapshot boundary."""
    service = MultiAgentService.__new__(MultiAgentService)
    service._cv = threading.RLock()
    record = SimpleNamespace(key='stage-001-build-sub-001', sub_attempt=1, state='running', plan_id='plan',
                             display_state={'statistics': {'Tool Calls': 1}})
    service.records = {record.key: record}
    record.sub = SimpleNamespace(isolated=False, display=SimpleNamespace(snapshot=lambda: {'statistics': {'Tool Calls': 1}}))
    service.status = lambda plan_id=None: {'tasks': [{'sub_id': record.key, 'sub_attempt': record.sub_attempt,
        'state': record.state, 'stage_index': 0, 'display_name': '1-build-1'}]}
    service.recovery_status = lambda: {}
    service.stage_issues = lambda: []
    service.operator_instructions = []
    host = SimpleNamespace(agent=SimpleNamespace(multi_agent=service, workspace=str(tmp_path), cfg=Config({
        'agent_run': {'task_id': 'task', 'client_id': 'run'}, 'agent': {'backend': {'key_name': 'blank'}}})),
        events=SimpleNamespace(identity={'task_id': 'task', 'client_id': 'run', 'agent_role': 'super'}),
        snapshot=lambda: {'instance': 'ready', 'execution': 'running'},
        operations=SimpleNamespace(stages=None), registry=SimpleNamespace(describe=lambda: []),
        controller=SimpleNamespace(mission_info=lambda **kw: {}, status=lambda: {},
                                  changed_files=lambda **kw: [], tool_list=lambda **kw: []))
    host.controller.agent = host.agent
    return host, service, record


@pytest.mark.parametrize('reader', ['tree', 'sub', 'persistent'])
def test_snapshot_retries_without_mixing_sub_attempts(capture_host, reader):
    """A retry between the scheduler read and telemetry capture cannot splice old counters into the new run."""
    host, service, record = capture_host
    calls = []
    def transition():
        """Start attempt two exactly while the first attempt's display is being read."""
        calls.append('old')
        record.sub_attempt = 2
        record.sub = SimpleNamespace(isolated=True, display=SimpleNamespace(snapshot=lambda: {'statistics': {'Tool Calls': 2}}))
        return {'statistics': {'Tool Calls': 1}}
    record.sub.display.snapshot = transition
    if reader == 'tree':
        child = runtime_agent_snapshot(host)['children'][0]
    elif reader == 'sub':
        child = runtime_sub_snapshot(host, record.key)
    else:
        child = runtime_agent_display(host, {'mission_name': 'Super', 'task_index': 0,
                                            'task_list': {'stage_list': []}})['children'][0]
    assert calls == ['old']
    assert child['sub_attempt'] == 2 and child['statistics']['Tool Calls'] == 2
    assert child['workspace_active'] and child['workspace_mode'] == 'isolated'
    assert child['status'] == 'running' and child['client_id'] == 'run'
    assert child['task_id'] == 'task' and child['agent_role'] == 'sub'


def test_snapshot_retry_is_bounded_and_does_not_return_mixed_facts(capture_host):
    """Continuous execution replacement reports temporary unavailability instead of fabricated telemetry."""
    _, service, record = capture_host
    calls = []
    def transition():
        """Advance the attempt on every capture to exhaust the bounded retry."""
        calls.append(record.sub_attempt)
        record.sub_attempt += 1
        return {'statistics': {'Tool Calls': 99}}
    record.sub.display.snapshot = transition
    with pytest.raises(SubSnapshotChanged):
        service.sub_snapshots(record.key)
    assert calls == [1, 2, 3]


@pytest.mark.parametrize('path', ['/api/runtime/status', '/api/runtime/sub/sub'])
def test_unstable_snapshot_returns_retryable_http_status(view, monkeypatch, path):
    """Both live read routes report a transient snapshot conflict without a false empty result."""
    _, http = view
    def unstable(*args, **kwargs):
        """Fail capture after its retry budget is exhausted."""
        raise SubSnapshotChanged('Sub execution changed during capture; refresh task status.')
    name = 'runtime_sub_snapshot' if '/sub/' in path else 'runtime_agent_snapshot'
    monkeypatch.setattr('ucagent.runtime.agent_view.' + name, unstable)
    response = http.get(path)
    assert response.status_code == 503
    assert 'refresh task status' in response.json()['detail']


def test_submitted_mcp_planning_turn_is_not_a_workflow_pause(agent, monkeypatch):
    """Ending a planner call after dispatch cannot manufacture pausing or operator authority."""
    service = agent.multi_agent
    monkeypatch.setattr(agent.backend, 'requires_mcp', True)
    service.workflow_state = 'running'
    service.planning = {'submitted': 'plan', 'paused': None, 'deadline': None}
    try:
        assert agent.is_break() and not agent._need_break
        assert service.execution_state == 'running'
        agent.set_break(True)
        assert service.execution_state == 'pausing'
    finally:
        service.planning = None
        service.workflow_state = 'paused'


def test_old_pause_heartbeat_cannot_announce_a_new_interruption(runtime, monkeypatch):
    """After a live resume, a delayed cached pause must not manufacture a second user decision."""
    task = start(runtime)['task_id']
    row = runtime.client.rows[task]
    row.update(process_status='running', execution='running', cmd_api={'status': 'running'})
    runtime.continue_super(task, control_id='resume')
    notices = []
    runtime.inbox = SimpleNamespace(tick=lambda: None, submit=lambda text, **kwargs: notices.append(text))
    runtime.host = SimpleNamespace(exit_on_completion=False)
    runtime.tick()
    assert len(notices) == 1 and '"status": "running"' in notices[0]
    live = runtime.client.status(task)
    row.update(execution='paused', recovery={'issue': {'id': 'old', 'kind': 'operator'}})
    status = Mock(return_value=live)
    monkeypatch.setattr(runtime.client, 'status', status)
    runtime.tick()
    assert status.call_count == 1
    assert len(notices) == 1
    live.update(execution='paused', status='paused', recovery={'issue': {'id': 'new', 'kind': 'operator'}})
    runtime.tick()
    assert len(notices) == 2 and '"id": "new"' in notices[-1]


def test_cached_pause_with_unavailable_live_state_does_not_claim_current_pause(runtime, monkeypatch):
    """An unavailable CMD endpoint cannot turn an old heartbeat into a new confirmed interruption."""
    task = start(runtime)['task_id']
    runtime.client.rows[task].update(process_status='running', execution='paused', cmd_api={'status': 'running'})
    live = runtime.client.status(task)
    live['connection_error'] = 'CMD temporarily unavailable'
    monkeypatch.setattr(runtime.client, 'status', lambda _: live)
    notices = []
    runtime.inbox = SimpleNamespace(tick=lambda: None, submit=lambda text, **kwargs: notices.append(text))
    runtime.host = SimpleNamespace(exit_on_completion=False)
    runtime.tick()
    assert not notices


@pytest.mark.parametrize('workflow_state', ['running', 'paused'])
def test_active_model_uses_super_execution_facts(agent, monkeypatch, workflow_state):
    """A planner handoff or read-only chat cannot override the workflow's actual activity."""
    import time
    from ucagent.runtime.host import RuntimeHost
    service = agent.multi_agent
    monkeypatch.setattr(agent.backend, 'requires_mcp', True)
    service.workflow_state = workflow_state
    if workflow_state == 'running':
        service.planning = {'submitted': 'plan', 'paused': None, 'deadline': None}
    host = RuntimeHost(agent, mode='service')
    entered, release = threading.Event(), threading.Event()
    def model(context):
        """Keep a genuine model operation active while the host projects its state."""
        entered.set()
        assert release.wait(5)
    host.start()
    try:
        host.operations.submit('chat', model, model=True)
        assert entered.wait(2)
        with host._lock:
            host.execution_state = 'idle'
        host._wake.set()
        deadline = time.monotonic() + 2
        while host.snapshot()['execution'] == 'idle' and time.monotonic() < deadline:
            release.wait(.01)
        assert host.snapshot()['execution'] == workflow_state
    finally:
        service.planning = None
        service.workflow_state = 'paused'
        release.set()
        host.request_shutdown()
        assert host.wait(5)['instance'] == 'closed'


def test_inbox_history_excludes_future_user_controls(view, tmp_path, monkeypatch):
    """Queued future instructions cannot enter the current turn under its earlier control identity."""
    from ucagent.runtime.agent_events import GlobalInbox
    host, _ = view
    prompts = []
    monkeypatch.setattr(host.agent, 'one_loop', prompts.append)
    inbox = GlobalInbox(host, tmp_path / 'inbox')
    inbox.submit('Inspect current work')
    inbox.submit('Future instruction: end task B')
    inbox.tick()
    assert host.operations.wait(inbox.active['operation_id'], 2)['state'] == 'succeeded'
    assert len(prompts) == 1 and prompts[0].endswith('Current request:\nInspect current work')
    assert 'Future instruction' not in prompts[0]


def test_automatic_turn_is_labeled_as_notification_in_current_and_history(view, tmp_path, monkeypatch):
    """A model turn caused by a runtime event cannot masquerade as a fresh user request."""
    from ucagent.runtime.agent_events import GlobalInbox
    host, _ = view
    prompts = []
    monkeypatch.setattr(host.agent, 'one_loop', prompts.append)
    inbox = GlobalInbox(host, tmp_path / 'inbox')
    inbox.submit('Recorded task change', request_id='user-request', event_id='task:paused')
    inbox.tick()
    assert host.operations.wait(inbox.active['operation_id'], 2)['state'] == 'succeeded'
    assert 'Automatic task notification (not a user instruction;' in prompts[0]
    assert '\nCurrent request:\n' not in prompts[0]
    inbox.tick()
    inbox.submit('Show current progress')
    inbox.tick()
    assert host.operations.wait(inbox.active['operation_id'], 2)['state'] == 'succeeded'
    assert '"source": "notification"' in prompts[1]
    assert prompts[1].endswith('Current request:\nShow current progress')

"""Task control identities separate request budgets from durable continuation and stop actions."""
import copy
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from test_global_agent import runtime, start
from ucagent.core.multi_agent.global_agent.service import CURRENT_REQUEST
from ucagent.core.multi_agent.global_agent.session_contracts import SuperRequest
from ucagent.core.tools.global_agent import global_tools
from ucagent.runtime.agent_sessions import AgentSessions
from ucagent.runtime.agent_events import GlobalInbox
from ucagent.runtime.events import EventBuffer
from ucagent.runtime.task_store import TaskStore


def running(runtime, *, pending=False):
    """Create a live task or one draining before a continuation can be applied."""
    task_id = start(runtime)['task_id']
    row = runtime.client.rows[task_id]
    row.update(process_status='stopping' if pending else 'running', execution='running',
               cmd_api={'status': 'running'})
    return task_id, row


@pytest.mark.parametrize('pending', [False, True])
def test_cancel_then_new_control_in_same_request(runtime, pending):
    """New authority resumes cancelled work; old Continue and Cancel replays remain inert."""
    task_id, row = running(runtime, pending=pending)
    first = runtime.continue_super(task_id, request_id='batch', control_id='continue-1')
    runtime.cancel_super(task_id, request_id='batch', control_id='cancel-1')
    row.update(process_status='stopped', exit_code=-15, cmd_api={})
    old = runtime.continue_super(task_id, request_id='batch', control_id='continue-1')
    assert old['duplicate'] and old['accepted'] is (not pending)
    assert old['continuation']['status'] == ('cancelled' if pending else 'succeeded')
    assert first['continuation']['status'] == ('pending' if pending else 'succeeded')
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    result = runtime.continue_super(task_id, request_id='batch', control_id='continue-2')
    assert result['accepted'] and result['action'] == 'starting'
    assert runtime.client.calls[-1][2]['request_id'] == 'batch'
    assert len([c for c in runtime.client.calls if c[1] == '/api/relaunch']) == 1
    pointer = runtime.references[task_id]['continuation_id']
    runtime.cancel_super(task_id, request_id='batch', control_id='cancel-1')
    runtime.continue_super(task_id, request_id='batch', control_id='continue-1')
    assert runtime.references[task_id]['continuation_id'] == pointer
    assert runtime.agent_status(task_id)['continuation']['control_id'] == 'continue-2'
    assert len([c for c in runtime.client.calls if c[1].endswith('/stop')]) == 1
    assert row['process_status'] == 'waiting'


def test_three_duts_share_request_but_only_c_restarts(runtime):
    """One message can control distinct tasks without merging their operations or budgets."""
    for dut in 'ABC':
        (runtime.workspace / f'{dut}.v').write_text(f'module {dut}; endmodule')
    rows = [runtime.start_super(SuperRequest(workflow='p:produce', dut_name=dut,
        source_workspace=str(runtime.workspace), instruction=f'Verify {dut}'), request_id='batch') for dut in 'ABC']
    before = copy.deepcopy(runtime.client.rows)
    for task in rows:
        runtime.continue_super(task['task_id'], request_id='batch', control_id='message-1')
    task_id = rows[2]['task_id']
    runtime.cancel_super(task_id, control_id='cancel-C')
    runtime.client.rows[task_id].update(process_status='stopped', exit_code=-15)
    result = runtime.continue_super(task_id, request_id='batch', control_id='message-2')
    assert result['accepted']
    for task in rows[:2]:
        assert runtime.client.rows[task['task_id']] == before[task['task_id']]
        assert runtime.agent_status(task['task_id'])['continuation']['control_id'] == 'message-1'
    assert [c[2]['task_id'] for c in runtime.client.calls if c[1] == '/api/relaunch'] == [task_id]


def test_pending_conflict_cannot_become_delayed_authority(runtime):
    """A rejected competing action stays rejected even after the original operation ends."""
    task_id, row = running(runtime, pending=True)
    runtime.continue_super(task_id, control_id='first')
    second = runtime.continue_super(task_id, 'different guidance', control_id='second')
    assert second['error_code'] == 'CONTINUATION_PENDING'
    runtime.cancel_super(task_id)
    row.update(process_status='stopped', cmd_api={})
    repeated = runtime.continue_super(task_id, 'different guidance', control_id='second')
    assert repeated['duplicate'] and not repeated['accepted']
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)


def test_control_conflict_does_not_change_original_message(runtime):
    """An idempotency identity cannot be reused with a different payload or budget owner."""
    task_id, _ = running(runtime)
    runtime.continue_super(task_id, 'first', request_id='batch', control_id='first')
    for message, request in [('second', 'batch'), ('first', 'other')]:
        result = runtime.continue_super(task_id, message, request_id=request, control_id='first')
        assert not result['accepted'] and result['error_code'] == 'CONTROL_CONFLICT'
    assert len([c for c in runtime.client.calls if c[1] == 'guide']) == 1


def test_stop_drain_then_continue_and_cancel_again(runtime):
    """Continuation waits for stop completion and a second cancellation prevents a late launch."""
    task_id, row = running(runtime)
    runtime.cancel_super(task_id)
    assert runtime.continue_super(task_id, control_id='resume')['continuation']['status'] == 'pending'
    runtime.tick()
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    runtime.cancel_super(task_id)
    row.update(process_status='stopped', cmd_api={})
    runtime.tick()
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    runtime.continue_super(task_id, control_id='resume-new')
    assert len([c for c in runtime.client.calls if c[1] == '/api/relaunch']) == 1


def test_reopening_blocks_pending_but_preserves_terminal_controls(runtime):
    """Restarting Global cannot recreate authority from old controls or delayed retries."""
    task_id, row = running(runtime, pending=True)
    runtime.continue_super(task_id, request_id='batch', control_id='first')
    runtime.cancel_super(task_id, control_id='cancel')
    runtime.continue_super(task_id, request_id='batch', control_id='second')
    restored = AgentSessions(runtime.service, runtime.workspace, client=runtime.client)
    try:
        row.update(process_status='stopped', cmd_api={})
        assert restored.continue_super(task_id, request_id='batch', control_id='first')['continuation']['status'] == 'cancelled'
        replay = restored.continue_super(task_id, request_id='batch', control_id='second')
        assert replay['error_code'] == 'CONTROL_INTERRUPTED' and not replay['accepted']
        assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
        assert restored.continue_super(task_id, request_id='batch', control_id='third')['accepted']
    finally:
        restored.close()


def test_concurrent_controls_relaunch_exactly_once(runtime):
    """Both duplicate and competing concurrent operations share the task's admission lock."""
    task_id, row = running(runtime)
    row.update(process_status='stopped', cmd_api={})
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda identity: runtime.continue_super(task_id, control_id=identity),
                                ['same', 'same', 'other', 'another']))
    assert len([c for c in runtime.client.calls if c[1] == '/api/relaunch']) == 1
    assert sum(r['duplicate'] for r in results) == 1


def test_changed_execution_blocks_pending_control(runtime):
    """A pending command must not attach itself to a replacement execution."""
    task_id, row = running(runtime, pending=True)
    runtime.continue_super(task_id, control_id='first')
    row.update(client_id='external-replacement', process_status='stopped')
    runtime.tick()
    result = runtime.continue_super(task_id, control_id='first')
    assert result['error_code'] == 'STALE_EXECUTION'
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)


def test_mcp_thread_uses_live_delivery_not_captured_request(runtime):
    """A persistent MCP thread may carry an old ContextVar, but controls use the active message."""
    task_id, row = running(runtime, pending=True)
    tool = next(t for t in global_tools(runtime.service.agent) if t.name == 'ContinueSuper')
    def invoke():
        """Simulate an endpoint worker retaining the request from server startup."""
        token = CURRENT_REQUEST.set('obsolete-request')
        try:
            return tool.invoke({'task_id': task_id})
        finally:
            CURRENT_REQUEST.reset(token)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with runtime.service.delivering({'id': 'message-1', 'request_id': 'batch', 'event_id': None}):
            assert pool.submit(invoke).result()['accepted']
            assert pool.submit(invoke).result()['duplicate']
        runtime.cancel_super(task_id)
        row.update(process_status='stopped', cmd_api={})
        with runtime.service.delivering({'id': 'message-2', 'request_id': 'batch', 'event_id': None}):
            assert pool.submit(invoke).result()['accepted']
        assert pool.submit(invoke).result()['error_code'] == 'NO_ACTIVE_USER_TURN'
    assert runtime.client.calls[-1][2]['request_id'] == 'batch'


@pytest.mark.parametrize('action', ['continue_super', 'cancel_super'])
def test_notifications_cannot_control_tasks(runtime, action):
    """Automatic notifications carry context but never grant a fresh control operation."""
    before = len(runtime.client.calls)
    with runtime.service.delivering({'id': 'notification', 'request_id': 'batch', 'event_id': 'state-change'}):
        result = runtime.service.dispatch(action)
    assert not result['accepted'] and result['error_code'] == 'USER_INSTRUCTION_REQUIRED'
    assert len(runtime.client.calls) == before


def test_inbox_binds_and_clears_delivery_even_on_failure(runtime):
    """The actual inbox delivery scopes tools through success, failure and automatic redelivery."""
    actions = []
    host = SimpleNamespace(events=EventBuffer(), _wake=SimpleNamespace(set=lambda: None),
        snapshot=lambda: {'instance': 'ready'}, startup=SimpleNamespace(_ready=SimpleNamespace(is_set=lambda: True)),
        operations=SimpleNamespace(submit=lambda name, action, **kwargs: actions.append(action) or {'id': 'op'}))
    seen = []
    def turn(text):
        """Observe admission metadata within the backend invocation, then simulate failure."""
        seen.append(dict(runtime.service.delivery))
        raise RuntimeError('backend failed')
    host.agent = SimpleNamespace(one_loop=turn)
    inbox = GlobalInbox(host, runtime.root, service=runtime.service)
    item = inbox.submit('Continue C', request_id='batch')
    inbox.tick()
    with pytest.raises(RuntimeError, match='backend failed'):
        actions[0](SimpleNamespace(checkpoint=lambda: None))
    assert seen == [{key: item[key] for key in ('id', 'request_id', 'event_id')}]
    assert runtime.service.delivery is None


def test_new_control_does_not_reset_request_budget(runtime, tmp_path):
    """Independent controls still charge the same persistent request-level launch limit."""
    task_id, row = running(runtime)
    store = TaskStore(tmp_path / 'master')
    original = runtime.client.relaunch
    requests = []
    def launch(request):
        """Run the real budget gate before the simulated process launch."""
        request = copy.deepcopy(request)
        request['execution_policy']['max_runs_per_request'] = 1
        requests.append(request)
        store.charge(request)
        return original(request)
    runtime.client.relaunch = launch
    try:
        row.update(process_status='stopped', cmd_api={})
        runtime.continue_super(task_id, request_id='batch', control_id='one')
        runtime.cancel_super(task_id)
        row.update(process_status='stopped', cmd_api={})
        result = runtime.continue_super(task_id, request_id='batch', control_id='two')
        assert not result['accepted'] and 'persistent launch budget' in result['next_action']
        assert requests[0]['submission_key'] != requests[1]['submission_key']
        assert requests[0]['request_id'] == requests[1]['request_id'] == 'batch'
    finally:
        store.db.close()


def test_invalid_saved_control_reference_is_not_silently_ignored(runtime):
    """Incomplete saved control identities fail before Global can grant new authority."""
    task_id = start(runtime)['task_id']
    runtime.references[task_id]['continuation_id'] = 'missing-control'
    runtime.save()
    with pytest.raises(ValueError, match='invalid control references'):
        AgentSessions(runtime.service, runtime.workspace, client=runtime.client)


def test_notification_start_cannot_bypass_continue_authorization(runtime):
    """Notifications may schedule downstream work but cannot resume a stopped compatible task."""
    task_id, row = running(runtime)
    row.update(process_status='stopped', cmd_api={})
    request = SuperRequest(workflow='p:produce', dut_name='dut',
        source_workspace=str(runtime.workspace), instruction='Verify')
    with runtime.service.delivering({'id': 'notice', 'request_id': 'batch', 'event_id': 'completed'}):
        result = runtime.service.dispatch('start_super', request=request)
    assert result['error_code'] == 'USER_INSTRUCTION_REQUIRED'
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    assert 'continuation_id' not in runtime.references[task_id]


def test_original_start_replay_does_not_restart_cancelled_task(runtime):
    """A repeated creation call observes its task without acquiring continuation authority."""
    request = SuperRequest(workflow='p:produce', dut_name='dut',
        source_workspace=str(runtime.workspace), instruction='Verify')
    first = runtime.start_super(request, request_id='batch', control_id='original')
    runtime.cancel_super(first['task_id'])
    runtime.client.rows[first['task_id']].update(process_status='stopped', cmd_api={})
    replay = runtime.start_super(request, request_id='batch', control_id='original')
    assert replay['duplicate'] and replay['process_status'] == 'stopped'
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    assert runtime.start_super(request, request_id='batch', control_id='new')['accepted']
    assert len([c for c in runtime.client.calls if c[1] == '/api/relaunch']) == 1


def test_uncertain_stop_preserves_withdrawal_and_does_not_reissue(runtime, monkeypatch):
    """A lost stop response leaves recovery withdrawn and retries cannot stop another execution."""
    task_id, row = running(runtime, pending=True)
    runtime.continue_super(task_id, control_id='continue')
    calls = []
    def stop(task_id, *, expected_client_id):
        """Record the process fence and simulate losing Master's reply."""
        calls.append((task_id, expected_client_id))
        raise RuntimeError('response lost')
    monkeypatch.setattr(runtime.client, 'stop_task', stop)
    with pytest.raises(RuntimeError, match='response lost'):
        runtime.cancel_super(task_id, control_id='stop')
    row.update(process_status='stopped', client_id='new-execution')
    runtime.tick()
    replay = runtime.cancel_super(task_id, control_id='stop')
    assert not replay['accepted'] and replay['duplicate']
    assert calls == [(task_id, 'client-1')]
    assert runtime.agent_status(task_id)['continuation']['status'] == 'cancelled'
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)


def test_explicit_control_import_preserves_tasks_and_requires_new_instruction(runtime):
    """Offline conversion preserves historical results and never resumes pending work."""
    from ucagent.runtime.task_store import import_controls
    from ucagent.util.persistence import DirectoryLease
    from ucagent.util.record_store import RecordDatabase
    task_id, row = running(runtime, pending=True)
    runtime.continue_super(task_id, request_id='batch', control_id='before')
    pointer = runtime.references[task_id].pop('continuation_id')
    old = dict(runtime.controls.pop(pointer))
    old.pop('control_id')
    old.pop('task_id')
    runtime.references[task_id]['continuation'] = old
    runtime.save()
    with pytest.raises(ValueError, match='import-controls'):
        AgentSessions(runtime.service, runtime.workspace, client=runtime.client)
    lease = DirectoryLease(runtime.root / 'controller.lock')
    try:
        with pytest.raises(RuntimeError, match='active controller'):
            import_controls(runtime.root)
    finally:
        lease.close()
    assert import_controls(runtime.root) == 1
    assert import_controls(runtime.root) == 0
    backup = RecordDatabase(runtime.root / 'session.before-controls.sqlite3')
    try:
        assert backup.collection('references')[task_id]['continuation'] == old
    finally:
        backup.close()
    restored = AgentSessions(runtime.service, runtime.workspace, client=runtime.client)
    try:
        row.update(process_status='stopped', cmd_api={})
        assert restored.agent_status(task_id)['continuation']['status'] == 'blocked'
        restored.tick()
        assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
        assert restored.continue_super(task_id, request_id='batch', control_id='new')['accepted']
    finally:
        restored.close()


def test_control_import_validates_all_records_before_mutation(runtime):
    """An invalid input leaves all old references intact instead of partially upgrading them."""
    from ucagent.runtime.task_store import import_controls
    from ucagent.util.record_store import RecordDatabase
    first = start(runtime)['task_id']
    runtime.references[first]['continuation'] = {'status': 'cancelled', 'request_id': 'request',
        'client_id': 'client-1', 'message': '', 'issue_id': None, 'relaunched': False,
        'action': 'stopping', 'next_action': 'Continue when ready'}
    runtime.references['invalid-task'] = {'continuation': {'status': 'unexpected'}}
    runtime.save()
    with pytest.raises(ValueError, match='Invalid continuation status'):
        import_controls(runtime.root)
    db = RecordDatabase(runtime.root / 'session.sqlite3')
    try:
        assert db.collection('references')[first]['continuation']['status'] == 'cancelled'
        assert len(db.collection('controls')) == 0
    finally:
        db.close()


def test_continue_during_stop_launches_after_drain(runtime):
    """One new continuation waits for process shutdown, then launches once without resubmission."""
    task_id, row = running(runtime)
    runtime.cancel_super(task_id)
    result = runtime.continue_super(task_id, control_id='after-stop')
    assert result['accepted'] and result['continuation']['status'] == 'pending'
    runtime.tick()
    assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    row.update(process_status='stopped', cmd_api={})
    runtime.tick()
    runtime.tick()
    assert len([c for c in runtime.client.calls if c[1] == '/api/relaunch']) == 1
    assert runtime.agent_status(task_id)['action'] == 'starting'


@pytest.mark.parametrize('status', ['pending', 'succeeded', 'blocked', 'cancelled'])
def test_offline_import_retains_terminal_state_and_task_identity(runtime, status):
    """Only unfinished operations change state during import; no task/client is replaced."""
    from ucagent.runtime.task_store import import_controls
    task_id, row = running(runtime)
    runtime.references[task_id]['continuation'] = {
        'request_id': 'batch', 'client_id': row['client_id'], 'message': '', 'issue_id': None,
        'relaunched': False, 'status': status, 'action': 'resuming', 'next_action': 'Inspect status'}
    runtime.save()
    assert import_controls(runtime.root) == 1
    restored = AgentSessions(runtime.service, runtime.workspace, client=runtime.client)
    try:
        result = restored.agent_status(task_id)
        assert result['client_id'] == row['client_id']
        assert result['continuation']['status'] == ('blocked' if status == 'pending' else status)
        assert not any(c[1] == '/api/relaunch' for c in runtime.client.calls)
    finally:
        restored.close()


def test_pause_then_continue_keeps_process_and_old_pause_replay_is_inert(runtime):
    """Pause interrupts work without ending its process; a later resume is not undone by replay."""
    task_id, row = running(runtime)
    row['pid'] = 12345
    original_client = row['client_id']
    result = runtime.pause_super(task_id, request_id='batch', control_id='pause-1')
    assert result['accepted'] and result['status'] == 'paused'
    assert result['control']['action'] == 'pause' and result['control']['status'] == 'succeeded'
    assert row['process_status'] == 'running' and row['pid'] == 12345
    resumed = runtime.continue_super(task_id, request_id='batch', control_id='continue-1')
    assert resumed['status'] == 'running' and row['client_id'] == original_client
    assert runtime.pause_super(task_id, request_id='batch', control_id='pause-1')['duplicate']
    assert row['execution'] == 'running'
    assert [call[1] for call in runtime.client.calls].count('pause') == 1
    assert not any(call[1].endswith('/stop') or call[1] == '/api/relaunch' for call in runtime.client.calls)
    assert runtime.pause_super(task_id, request_id='other', control_id='pause-1')['error_code'] == 'CONTROL_CONFLICT'


@pytest.mark.parametrize('process', ['waiting', 'preparing', 'starting', 'stopping', 'stopped', 'failed'])
def test_pause_rejects_unavailable_process_without_late_side_effects(runtime, process):
    """Pause cannot silently shut down, launch, or later pause a process that was unavailable."""
    task_id, row = running(runtime)
    row['process_status'] = process
    before = len(runtime.client.calls)
    with pytest.raises(ValueError, match='Pause requires'):
        runtime.pause_super(task_id, control_id='pause')
    row['process_status'] = 'running'
    replay = runtime.pause_super(task_id, control_id='pause')
    assert replay['duplicate'] and not replay['accepted']
    assert replay['control']['status'] == 'blocked'
    assert len(runtime.client.calls) == before


def test_pause_withdraws_pending_continuation_and_waits_for_drain(runtime, monkeypatch):
    """An already queued continuation cannot undo a pause while worker teardown is pending."""
    task_id, row = running(runtime, pending=True)
    runtime.continue_super(task_id, control_id='continue-1')
    row.update(process_status='running', execution='pausing')
    def pause(task_id, *, expected_client_id):
        """Keep the execution draining until the test supplies its paused heartbeat."""
        assert row['client_id'] == expected_client_id
        return {'instance': 'ready', 'execution': 'pausing'}
    monkeypatch.setattr(runtime.client, 'pause_task', pause)
    result = runtime.pause_super(task_id, control_id='pause')
    assert result['status'] == 'pausing'
    assert runtime.continue_super(task_id, control_id='continue-1')['continuation']['status'] == 'cancelled'
    assert runtime.continue_super(task_id, control_id='continue-2')['continuation']['status'] == 'pending'
    runtime.tick()
    assert not any(call[1] == 'resume' for call in runtime.client.calls)
    row['execution'] = 'paused'
    runtime.tick()
    assert row['execution'] == 'running'
    assert [call[1] for call in runtime.client.calls].count('resume') == 1


def test_pause_tool_requires_current_user_instruction(runtime):
    """Local and MCP schema callers cannot turn a notification into authority to pause."""
    task_id, row = running(runtime)
    tool = next(tool for tool in global_tools(runtime.service.agent) if tool.name == 'PauseSuper')
    assert tool.invoke({'task_id': task_id})['error_code'] == 'NO_ACTIVE_USER_TURN'
    with runtime.service.delivering({'id': 'notification', 'request_id': 'batch', 'event_id': 'event'}):
        assert tool.invoke({'task_id': task_id})['error_code'] == 'USER_INSTRUCTION_REQUIRED'
    assert row['execution'] == 'running'
    with runtime.service.delivering({'id': 'pause-message', 'request_id': 'batch', 'event_id': None}):
        assert tool.invoke({'task_id': task_id})['status'] == 'paused'
        assert tool.invoke({'task_id': task_id})['duplicate']


def test_pause_transport_error_is_recorded_and_not_replayed(runtime, monkeypatch):
    """An uncertain response cannot cause an old control to interrupt future work."""
    from ucagent.runtime.task_contracts import TaskUnavailable
    task_id, row = running(runtime)
    def unavailable(*args, **kwargs):
        """Simulate a lost response after possible admission."""
        raise TaskUnavailable('CMD disconnected')
    monkeypatch.setattr(runtime.client, 'pause_task', unavailable)
    with pytest.raises(TaskUnavailable, match='disconnected'):
        runtime.pause_super(task_id, control_id='pause')
    result = runtime.pause_super(task_id, control_id='pause')
    assert result['duplicate'] and not result['accepted']
    assert result['control']['status'] == 'blocked'


def test_mixed_pause_and_end_tools_keep_separate_effects(runtime):
    """One instruction may pause A and end B without merging their control effects."""
    from ucagent.core.tools.uctool import to_mcp_tool
    a, a_row = running(runtime)
    b = start(runtime, independent=True, request_id="other")["task_id"]
    b_row = runtime.client.rows[b]
    b_row.update(process_status="running", execution="running", cmd_api={"status": "running"})
    tools = {tool.name: tool for tool in global_tools(runtime.service.agent)}
    for name, phrase in (("PauseSuper", "Stop or pause"), ("CancelSuper", "only when the user explicitly requests")):
        assert phrase in tools[name].description
        assert phrase in to_mcp_tool(tools[name]).description
    assert "Use PauseSuper for stop or pause" in runtime.service.planning_context()
    with runtime.service.delivering({"id": "mixed-control", "request_id": "mixed-request", "event_id": None}):
        paused = tools["PauseSuper"].invoke({"task_id": a})
        ended = tools["CancelSuper"].invoke({"task_id": b})
    assert paused["accepted"] and paused["status"] == "paused"
    assert a_row["process_status"] == "running"
    assert ended["accepted"] and b_row["process_status"] == "stopping"
    assert not any(call[1] == f"/api/task/{a}/stop" for call in runtime.client.calls)
    assert [call[1] for call in runtime.client.calls].count(f"/api/task/{b}/stop") == 1

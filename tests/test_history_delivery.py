"""Archiving preserves delivery acknowledgements, execution identity and failure visibility."""
import copy
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from test_global_agent import runtime, start
from test_master_managed import managed, prepare
from test_multi_launch import process_fixture
from test_runtime_operations import runtime as operations_runtime
from ucagent.core.multi_agent.super_agent.service import MultiAgentService
from ucagent.runtime.agent_events import InboxFull
from ucagent.util.record_store import RecordDatabase


def test_full_inbox_does_not_acknowledge_settled_task_change(runtime):
    """Backpressure must retry a changed archived reference instead of skipping its event."""
    task = start(runtime)
    key = task['task_id']
    runtime.references[key]['settled'] = True
    runtime.save()
    runtime.client.rows[key].update(process_status='stopped', evidence_status='accepted', task_outcome='succeeded')
    def full(*args, **kwargs):
        """Represent durable inbox admission pressure."""
        raise InboxFull('full')
    runtime.inbox = SimpleNamespace(submit=full, tick=lambda: None)
    runtime.host = SimpleNamespace(exit_on_completion=False)
    before = runtime.progress['change_cursor']
    runtime.tick()
    assert runtime.progress['change_cursor'] == before
    delivered = []
    runtime.inbox.submit = lambda text, **kwargs: delivered.append(kwargs['event_id'])
    runtime.tick()
    assert runtime.progress['change_cursor'] > before and len(delivered) == 1
    runtime.tick()
    assert len(delivered) == 1


def test_operation_storage_failure_remains_visible_and_stops_admission(operations_runtime):
    """The host completion cursor sees disk errors even when no archive row can be written."""
    _, owner, _ = operations_runtime
    owner._archive.execute("CREATE TRIGGER fail_history BEFORE INSERT ON completed BEGIN SELECT RAISE(ABORT,'disk error'); END")
    result = owner.record_result('query', {'actual_result': 42})
    cursor, page = owner.completed_since(0)
    assert cursor == 1 and page[0]['state'] == 'failed'
    assert page[0]['error']['code'] == 'history_write_failed'
    assert owner.get(result['id'])['result'] == {'actual_result': 42}
    assert not owner._accepting
    from ucagent.runtime.control.controller import ControlError
    with pytest.raises(ControlError, match="history is unavailable"):
        owner.record_result("query", {"later": True})
    assert len(owner._records) == 1


def test_worker_export_ack_survives_reopen_without_rewriting_execution_identity(tmp_path):
    """Identical worker IDs from successive clients retain distinct archive identities."""
    service = MultiAgentService.__new__(MultiAgentService)
    service._cv = threading.Condition(threading.RLock())
    service.history_db = RecordDatabase(tmp_path / 'history.sqlite3')
    service.history_meta = service.history_db.collection('metadata')
    service.past_workers = service.history_db.collection('workers')
    for client in ('first', 'second'):
        service.past_workers[client + '/worker'] = {'task_id': 'worker', 'client_id': client,
            'plan_id': 'plan', 'state': 'verified', 'summary': client, 'display_state': {}}
    service.history_db.flush()
    page = service.worker_updates()
    assert [(row['client_id'], row['worker_id']) for row in page['workers']] == [('first', 'worker'), ('second', 'worker')]
    assert service.worker_updates() == page  # No acknowledgement, no loss.
    service.acknowledge_workers(page['cursor'])
    service.history_db.close()
    service.history_db = RecordDatabase(tmp_path / 'history.sqlite3')
    service.history_meta = service.history_db.collection('metadata')
    service.past_workers = service.history_db.collection('workers')
    assert service.worker_updates()['workers'] == []
    assert service.worker_updates()['cursor'] == page['cursor']
    service.history_db.close()


def test_master_commits_worker_page_before_ack_and_rejects_partial_invalid_page(managed):
    """Retries are idempotent and an invalid page cannot publish its valid prefix later."""
    server, request = managed
    task = prepare(server, request)
    client_id = task['client_id']
    row = {'worker_id': 'stage-001-sub-001', 'client_id': client_id, 'status': 'verified', 'summary': 'checked'}
    body = {'id': client_id, 'worker_updates': {'workers': [row], 'cursor': 7, 'has_more': False}}
    with TestClient(server._app) as client:
        headers = {'X-Access-Key': 'report-test'}
        for _ in range(2):
            response = client.post('/api/register', headers=headers, json=body)
            assert response.status_code == 200, response.text
            assert response.json()['worker_cursor'] == 7
        key = task['task_id'] + '/' + client_id + '/' + row['worker_id']
        assert server.store.workers[key]['summary'] == 'checked'
        invalid = copy.deepcopy(body)
        invalid['worker_updates']['workers'] = [{**row, 'worker_id': 'valid-prefix'}, {**row, 'worker_id': '../escape'}]
        assert client.post('/api/register', headers=headers, json=invalid).status_code == 400
        server._save_db()
        assert server.store.workers[key]['state'] == 'verified'
        assert server.store.worker_page(task['task_id'])['workers'] == [
            server.store.workers[key]]
        client.auth = ('', 'operator-test')
        assert client.get(f"/api/task/{task['task_id']}/worker/{client_id}/{row['worker_id']}").json()['worker']['readonly']


def test_archived_budget_consumes_planning_time_and_survives_restart(tmp_path, monkeypatch):
    """A cold budget retains attempts and loses automatic time, excluding stopped downtime."""
    from test_multi_agent import make_agent
    from ucagent.core.multi_agent.super_agent.service import TaskBudget
    import ucagent.core.multi_agent.super_agent.service as module
    clock = [100.0]
    monkeypatch.setattr(module, 'time', SimpleNamespace(monotonic=lambda: clock[0], time=module.time.time))
    value = make_agent(tmp_path)
    service = value.multi_agent
    try:
        service._task_budgets[(0, ('out/result.md',))] = TaskBudget(attempts=2, calls=9, deadline=160.0)
        clock[0] = 110.0
        service._archive_finished_plans(keep='')
        assert not service._task_budgets
        clock[0] = 130.0
        service.save_state()
        clock[0] = 500.0  # Process downtime does not consume the task's remaining thirty seconds.
        restored = MultiAgentService(value, service.settings)
        restored.restore_state()
        monkeypatch.setattr(restored, '_schedule', lambda: None)
        restored.submit({'plan_id': 'continued', 'scope': 'task', 'tasks': [
            {'id': 'item', 'instruction': 'Repair the checked output', 'outputs': ['out/result.md']}]})
        budget = next(iter(restored.records.values())).budget
        assert (budget.attempts, budget.calls) == (2, 9)
        assert budget.deadline - clock[0] == pytest.approx(30)
        # The scheduler is disabled in this budget-only test; finalize its cancelled queue explicitly.
        restored.cancel('continued')
        restored.plans['continued']['state'] = 'cancelled'
        assert restored.close(1)['closed']
        restored.history_db.close()
    finally:
        value._startup_cleanup.close()


def test_exit_waits_for_inflight_worker_ack_before_final_notification(tmp_path, monkeypatch):
    """The final sender cannot race an ordinary heartbeat into duplicate or regressed acks."""
    from ucagent.interfaces.server.api_master.client import MasterClient
    from ucagent.util.config import Config
    entered, release, final_sent = threading.Event(), threading.Event(), threading.Event()
    calls, acknowledged, result = [], [], []
    def post(url, *, json, **kwargs):
        """Hold the first durable acknowledgement while exit starts on another thread."""
        calls.append(json)
        if len(calls) == 1:
            entered.set()
            assert release.wait(3)
        if json.get('client_exit'):
            final_sent.set()
        return SimpleNamespace(ok=True, status_code=200, json=lambda: {'status': 'ok', 'worker_cursor': 1},
                               raise_for_status=lambda: None)
    monkeypatch.setattr('requests.post', post)
    client = MasterClient('http://localhost:8800', payload=lambda: {}, workspace=str(tmp_path), cfg=Config({}))
    client.worker_updates = lambda cursor: {'workers': [{'worker_id': 'worker'}] if cursor < 1 else [], 'cursor': 1}
    client.worker_ack = acknowledged.append
    client.start()
    assert entered.wait(2)
    closing = threading.Thread(target=lambda: result.append(client.send_exit_heartbeat()))
    closing.start()
    try:
        assert not final_sent.wait(.1)
        assert len(calls) == 1
    finally:
        release.set()
        closing.join(3)
        client.stop(3)
    assert not closing.is_alive() and result[0][0]
    assert len(calls) == 2 and calls[-1]['client_exit']
    assert acknowledged == [1]

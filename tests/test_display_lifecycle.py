"""Presentation survives execution teardown without loading unrelated task history."""
import copy
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ucagent.runtime.agent_view import project_task_status, runtime_agent_display, task_summary
from ucagent.runtime.task_store import TaskStore, repair_displays
from ucagent.interfaces.terminal.presentation import format_mission
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.util.config import Config
from test_master_managed import managed, prepare
from test_multi_launch import process_fixture


def display(task, *, revision=1, final=False):
    """Describe the actual fields used by stages, tools, files and the bottom status bar."""
    return {"task_id": task['task_id'], "client_id": task['client_id'], "revision": revision, "final": final,
            "captured_at": 100, "mission": {"mission_name": "Verification", "current_index": 1, "stages": [
                {"index": 0, "name": "prepare", "title": "Prepare verified inputs", "is_completed": True,
                 "fail_count": 2, "time_cost": "02m 08s", "time_running": False}]},
            "statistics": {"LLM": "fixture", "Tool Calls": 12}, "backend": "fixture",
            "tools": [{"name": "ReadTextFile", "call_count": 12, "is_hot": False}],
            "changed_files": [{"path": "out/result.txt", "mtime": 100}], "children": []}


def test_completed_projection_matches_live_and_survives_reopen(tmp_path):
    """Acceptance's short stage receipt cannot erase final stage presentation."""
    task = {"task_id": "one", "client_id": "run", "process_status": "running", "evidence_status": "accepted",
            "stages": [{"index": 0, "name": "prepare", "completed": True}]}
    saved = display(task, final=True)
    live = project_task_status(task, {**saved, "statistics": saved['statistics']})
    store = TaskStore(tmp_path)
    store.tasks['one'] = task
    store.save_display(task, saved)
    store.flush()
    store.db.close()
    store = TaskStore(tmp_path)
    try:
        task.update(process_status='stopped', task_outcome='succeeded', display_snapshot=store.displays['one/run'])
        ended = project_task_status(task)
        for field in ('mission', 'statistics', 'tools', 'backend', 'changed_files'):
            assert ended[field] == live[field]
        assert format_mission(ended['mission']) == format_mission(live['mission'])
        assert '02m 08s' in format_mission(ended['mission'])[0]
        assert 'mission' not in task_summary(task)
        assert 'display_snapshot' not in task_summary(task)
    finally:
        store.db.close()


def test_display_identity_revision_and_final_fences(tmp_path):
    """A delayed heartbeat or a replacement execution cannot overwrite completed display facts."""
    store = TaskStore(tmp_path)
    task = {'task_id': 'one', 'client_id': 'old'}
    try:
        store.save_display(task, display(task, revision=3))
        store.save_display(task, display(task, revision=2))
        assert store.displays['one/old']['revision'] == 3
        store.save_display(task, display(task, revision=4, final=True))
        store.save_display(task, display(task, revision=5))
        assert store.displays['one/old']['final']
        with pytest.raises(ValueError, match='different execution'):
            store.save_display({'task_id': 'one', 'client_id': 'new'}, display(task))
        store.save_display({'task_id': 'one', 'client_id': 'new'}, display({'task_id': 'one', 'client_id': 'new'}))
        assert len(store.displays) == 2
    finally:
        store.db.close()


def test_history_failure_does_not_discard_current_worker():
    """Archive unavailability is reported locally while the live worker still renders."""
    task = {'task_id': 'one', 'client_id': 'run', 'cmd_api': {'status': 'running'},
            'children': [{'worker_id': 'sub', 'status': 'running'}]}
    def unavailable(*args, **kwargs):
        """Represent a recoverable history transport failure."""
        raise TaskUnavailable('History temporarily unavailable')
    provider = SimpleNamespace(client=SimpleNamespace(request=unavailable), agent_status=lambda _: copy.deepcopy(task))
    view = SuperAgentView(provider, 'one', snapshot={**task, 'children': []})
    row = view.snapshot()
    assert row['connected'] and row['children'][0]['worker_id'] == 'sub'
    assert 'History temporarily unavailable' in row['workers_error']


def test_registration_persists_display_and_child_names(managed):
    """Use real routes for durable detail, lightweight summaries and lazy tree children."""
    server, request = managed
    task = prepare(server, request)
    saved = display(task, final=True)
    saved['children'] = [{'worker_id': 'sub', 'display_name': '1-prepare-1', 'status': 'verified', 'attempt': 1}]
    with TestClient(server._app) as client:
        result = client.post('/api/register', headers={'X-Access-Key': 'report-test'}, json={
            'id': task['client_id'], 'display_snapshot': saved})
        assert result.status_code == 200, result.text
        response = client.get(f"/api/task/{task['task_id']}", auth=('', 'operator-test')).json()
        assert response['task']['display_snapshot'] == saved
        children = client.get(f"/api/task/{task['task_id']}/children", auth=('', 'operator-test')).json()
        assert children['children'][0]['display_name'] == '1-prepare-1'
        assert 'mission' not in children['children'][0]
        summaries = client.get('/api/tasks', auth=('', 'operator-test')).json()['tasks']
        assert 'display_snapshot' not in summaries[0]
        assert client.get('/task/history/', auth=('', 'operator-test')).status_code == 200


def test_offline_repair_restores_only_observed_stage_fields(tmp_path):
    """Repair is repeatable and preserves both acceptance data and a pre-repair backup."""
    store = TaskStore(tmp_path)
    task = {'task_id': 'one', 'client_id': 'run', 'process_status': 'stopped', 'task_outcome': 'succeeded'}
    store.tasks['one'] = task
    saved = display(task)['mission']
    store.agents['run'] = {'id': 'run', 'client_exit': True, 'last_seen': 100,
                          'task_list': {'mission_name': saved['mission_name'], 'task_index': saved['current_index'],
                                        'task_list': {'stage_list': saved['stages']}}}
    store.db.close()
    assert repair_displays(tmp_path) == 1
    assert repair_displays(tmp_path) == 0
    store = TaskStore(tmp_path)
    try:
        assert store.tasks['one'] == task
        assert store.displays['one/run']['mission'] == saved
        assert store.displays['one/run']['partial']
        assert 'statistics' not in store.displays['one/run']
        assert (tmp_path / 'management.before-display-repair.sqlite3').is_file()
    finally:
        store.db.close()


def test_scoped_active_counts_exclude_other_pages_and_history(tmp_path):
    """Counts depend on scope and live state, never on the currently displayed page."""
    store = TaskStore(tmp_path)
    try:
        for index in range(120):
            store.tasks[str(index)] = {'task_id': str(index), 'workflow': 'app:flow', 'source_workspace': '/project/dut',
                                      'process_status': 'running', 'execution': 'waiting_human' if index == 119 else 'running'}
        store.tasks['history'] = {'task_id': 'history', 'workflow': 'app:flow', 'source_workspace': '/project/dut', 'process_status': 'stopped'}
        store.tasks['other'] = {'task_id': 'other', 'workflow': 'app:flow', 'source_workspace': '/project-other', 'process_status': 'running'}
        store.flush()
        assert store.active_counts(['/project'], ['app:flow']) == {'active': 120, 'waiting_input': 1}
    finally:
        store.db.close()


def test_reverse_worker_pages_do_not_need_a_navigation_stack(tmp_path):
    """Forward and reverse keyset queries preserve exact membership, including pending records."""
    store = TaskStore(tmp_path)
    try:
        for i in range(151):
            store.save_worker('task', 'run', {'worker_id': f'sub-{i:03d}', 'status': 'verified'})
        first = store.worker_page('task')
        assert len(first['workers']) == 50 and not first['has_previous'] and first['has_more']
        second = store.worker_page('task', after=first['cursor'])
        third = store.worker_page('task', after=second['cursor'])
        back = store.worker_page('task', before=third['first'])
        assert back['workers'] == second['workers']
        assert store.worker_page('task', before=back['first'])['workers'] == first['workers']
        store.flush()
        assert store.worker_page('task', before=third['first'])['workers'] == second['workers']
    finally:
        store.db.close()


def test_capture_display_is_local_durable_and_freezes_final_values(tmp_path):
    """Final capture happens while counters are available and survives later backend teardown."""
    from ucagent.runtime.services import ServiceManager
    import threading
    task = {'mission_name': 'Mission', 'task_index': 1, 'task_list': {'stage_list': [
        {'index': 0, 'title': 'Finished stage', 'fail_count': 3, 'time_cost': '05s', 'is_completed': True}]}}
    controller = SimpleNamespace(task_status=lambda: task, status=lambda: {'LLM': 'fixture', 'Tool Calls': 8},
        tool_list=lambda **kwargs: [{'name': 'Check', 'call_count': 8, 'is_hot': True}],
        changed_files=lambda **kwargs: [{'path': 'result.txt'}])
    agent = SimpleNamespace(workspace=str(tmp_path), cfg=Config({'agent_run': {'task_id': 'task', 'client_id': 'run'},
        'agent': {'backend': {'key_name': 'fixture'}}, 'skill': {'use_skill': False}}))
    agent.runtime_host = SimpleNamespace(agent=agent, controller=controller)
    service = object.__new__(ServiceManager)
    service.agent, service.controller, service._lock = agent, controller, threading.RLock()
    initial = service.capture_display(task=task)
    assert service.capture_display(task=task)['revision'] == initial['revision']
    final = service.capture_display(final=True, task=task)
    assert final['final'] and final['revision'] > initial['revision']
    assert not final['tools'][0]['is_hot']
    controller.status = lambda: pytest.fail('Released backend must not be queried')
    assert service.capture_display() == final
    assert json.loads((tmp_path / '.ucagent/display/run.json').read_text()) == final


def test_display_payload_cannot_overwrite_acceptance(tmp_path):
    """Presentation has an explicit field boundary separate from authoritative task outcome."""
    store = TaskStore(tmp_path)
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': 'stopped', 'task_outcome': 'failed'}
    try:
        payload = {**display(task), 'task_outcome': 'succeeded'}
        with pytest.raises(ValueError, match='Invalid display'):
            store.save_display(task, payload)
        assert project_task_status({**task, 'display_snapshot': payload})['task_outcome'] == 'failed'
    finally:
        store.db.close()


def test_task_pages_support_reverse_navigation(managed):
    """Returning from later history does not depend on a browser cursor stack."""
    server, _ = managed
    for index in range(120):
        key = f'page-{index:03d}'
        server._tasks[key] = {'task_id': key, 'client_id': 'run', 'process_status': 'stopped'}
    server._save_db()
    with TestClient(server._app) as client:
        auth = ('', 'operator-test')
        first = client.get('/api/tasks?limit=50', auth=auth).json()
        second = client.get('/api/tasks', params={'limit': 50, 'after': first['cursor']}, auth=auth).json()
        back = client.get('/api/tasks', params={'limit': 50, 'before': second['first']}, auth=auth).json()
        assert back['tasks'] == first['tasks']
        assert second['has_previous'] and not back['has_previous']


@pytest.mark.parametrize('acknowledged', [False, True])
def test_final_display_delivery_requires_master_ack(tmp_path, monkeypatch, acknowledged):
    """A successful HTTP response alone does not prove final presentation was persisted."""
    from ucagent.interfaces.server.api_master.client import MasterClient
    saved = display({'task_id': 'task', 'client_id': 'run'}, final=True)
    def post(*args, **kwargs):
        """Return the durable version only when the simulated store committed it."""
        assert kwargs['json']['display_snapshot'] == saved
        return SimpleNamespace(ok=True, json=lambda: {'status': 'ok',
            'display_revision': saved['revision'] if acknowledged else None})
    monkeypatch.setattr('requests.post', post)
    client = MasterClient('http://fixture', payload=lambda: {'display_snapshot': saved},
                          workspace=str(tmp_path), cfg=Config({}), agent_id='run')
    ok, message = client.send_exit_heartbeat()
    assert ok is acknowledged
    if not acknowledged:
        assert 'did not acknowledge' in message


def test_repair_recovers_local_final_snapshot_after_transport_failure(tmp_path):
    """A stopped manager can recover the exact local copy without inventing missing metrics."""
    store = TaskStore(tmp_path / 'master')
    workspace = tmp_path / 'workspace'
    task = {'task_id': 'task', 'client_id': 'run', 'workspace_id': 'workspace', 'process_status': 'stopped'}
    saved = display(task, final=True)
    path = workspace / '.ucagent/display/run.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(saved))
    store.tasks['task'] = task
    store.workspaces['workspace'] = {'workspace_id': 'workspace', 'picker_workspace': str(workspace)}
    store.db.close()
    assert repair_displays(tmp_path / 'master') == 1
    assert repair_displays(tmp_path / 'master') == 0
    store = TaskStore(tmp_path / 'master')
    try:
        assert store.displays['task/run'] == saved
    finally:
        store.db.close()


def test_worker_labels_use_stage_number_and_keep_stage_order(tmp_path):
    """Stage identity determines the label even for retries, subsets and archived summaries."""
    from ucagent.runtime.agent_view import label_sub_agents
    rows = [
        {'worker_id': 'stage-003-check-sub-001', 'stage_index': 2, 'status': 'running', 'display_name': '3-check-1'},
        {'worker_id': 'stage-002-build-sub-002', 'stage_index': 1, 'status': 'verified', 'display_name': '2-build-2'},
        {'worker_id': 'stage-002-build-sub-001', 'stage_index': 1, 'status': 'verified', 'display_name': '2-build-1'},
        {'worker_id': 'stage-001-prepare-sub-001', 'stage_index': 0, 'status': 'verified', 'display_name': '1-prepare-1'},
    ]
    expected = ['1-prepare-1', '2-build-1', '2-build-2', '3-check-1']
    assert [row['display_name'] for row in label_sub_agents(copy.deepcopy(rows))] == expected
    assert label_sub_agents([copy.deepcopy(rows[0])])[0]['display_name'] == '3-check-1'
    store = TaskStore(tmp_path)
    try:
        for row in rows:
            store.save_worker('task', 'run', row)
        store.flush()
        for summary in (True, False):
            result = store.worker_page('task', summary=summary)['workers']
            assert [row['display_name'] for row in result] == expected
            assert [row['status'] for row in result] == ['verified'] * 3 + ['running']
    finally:
        store.db.close()


def test_super_merges_current_and_archived_workers_in_stage_order():
    """A later running stage does not jump ahead of previously verified stages."""
    current = {'worker_id': 'stage-003-check-sub-001', 'stage_index': 2, 'display_name': '3-check-1',
               'client_id': 'run', 'status': 'running'}
    archived = {'worker_id': 'stage-002-build-sub-001', 'stage_index': 1, 'display_name': '2-build-1',
                'client_id': 'run', 'status': 'verified'}
    task = {'task_id': 'one', 'client_id': 'run', 'cmd_api': {'status': 'running'}, 'children': [current]}
    provider = SimpleNamespace(agent_status=lambda _: copy.deepcopy(task), client=SimpleNamespace(
        request=lambda *args, **kwargs: {'workers': [archived], 'cursor': '', 'has_more': False}))
    row = SuperAgentView(provider, 'one').snapshot()
    assert [child['display_name'] for child in row['children']] == ['2-build-1', '3-check-1']
    assert [child['status'] for child in row['children']] == ['verified', 'running']


def test_global_children_api_merges_stages_without_live_first_order(managed):
    """Global summaries and the opened saved Sub use the same stage label and ordering."""
    server, request = managed
    task = prepare(server, request)
    saved = display(task)
    saved['children'] = [{'worker_id': 'stage-003-check-sub-001', 'stage_index': 2,
                          'display_name': '3-check-1', 'status': 'running', 'attempt': 1}]
    server.store.save_display(task, saved)
    worker = {'worker_id': 'stage-002-build-sub-001', 'stage_index': 1, 'display_name': '2-build-1',
              'status': 'verified', 'attempt': 1}
    server.store.save_worker(task['task_id'], task['client_id'], worker)
    with TestClient(server._app) as client:
        path = f"/api/task/{task['task_id']}"
        response = client.get(path + '/children', auth=('', 'operator-test'))
        assert response.status_code == 200
        children = response.json()['children']
        assert [row['display_name'] for row in children] == ['2-build-1', '3-check-1']
        assert [row['status'] for row in children] == ['verified', 'running']
        assert all('mission' not in row for row in children)
        detail = client.get(path + f"/worker/{task['client_id']}/{worker['worker_id']}",
                            auth=('', 'operator-test')).json()['worker']
        assert detail['display_name'] == children[0]['display_name']

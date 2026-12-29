"""Presentation survives execution teardown without loading unrelated task history."""
import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ucagent.runtime.views.tasks import TaskViews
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
        rendered = format_mission(ended['mission'])[0]
        assert '02m 08s' in rendered
        assert 'Stage total' not in rendered and 'Run Time' not in rendered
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


def test_history_failure_does_not_discard_current_sub():
    """Archive unavailability is reported locally while the live sub still renders."""
    task = {'task_id': 'one', 'client_id': 'run', 'cmd_api': {'status': 'running'},
            'children': [{'sub_id': 'sub', 'status': 'running'}]}
    def unavailable(*args, **kwargs):
        """Represent a recoverable history transport failure."""
        raise TaskUnavailable('History temporarily unavailable')
    provider = TaskViews(SimpleNamespace(history=unavailable, status=lambda _: copy.deepcopy(task)))
    view = SuperAgentView(provider, 'one', snapshot={**task, 'children': []})
    row = view.snapshot()
    assert row['connected'] and row['children'][0]['sub_id'] == 'sub'
    assert 'History temporarily unavailable' in row['subs_error']


def test_registration_persists_display_and_child_names(managed):
    """Use real routes for durable detail, lightweight summaries and lazy tree children."""
    server, request = managed
    task = prepare(server, request)
    saved = display(task, final=True)
    saved['children'] = [{'sub_id': 'sub', 'display_name': '1-prepare-1', 'status': 'verified', 'sub_attempt': 1}]
    with TestClient(server._app) as client:
        result = client.post('/api/register', headers={'X-Access-Key': 'report-test'}, json={
            'id': task['client_id'], 'display_snapshot': saved})
        assert result.status_code == 200, result.text
        response = client.get(f"/api/task/{task['task_id']}", auth=('', 'operator-test')).json()
        observed = response['task']['display_snapshot']
        assert {key: value for key, value in observed.items() if key != 'children'} == {
            key: value for key, value in saved.items() if key != 'children'}
        assert all(observed['children'][0][key] == value for key, value in saved['children'][0].items())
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
            store.tasks[str(index)] = {'task_id': str(index), 'workflow': 'app:flow', 'agent_role': 'super', 'source_workspace': '/project/dut',
                                      'process_status': 'running', 'execution': 'waiting_human' if index == 119 else 'running'}
        store.tasks['history'] = {'task_id': 'history', 'workflow': 'app:flow', 'agent_role': 'super', 'source_workspace': '/project/dut', 'process_status': 'stopped'}
        store.tasks['other'] = {'task_id': 'other', 'workflow': 'app:flow', 'agent_role': 'super', 'source_workspace': '/project-other', 'process_status': 'running'}
        store.flush()
        assert store.active_counts(['/project'], ['app:flow']) == {'active': 120, 'waiting_human': 1}
        for key, root in [('single', '/project/Adder'), ('nested', '/project/other/DUT'), ('external', '/src/DUT')]:
            store.tasks[key] = dict(task_id=key, agent_role='single', workspace_dir=root,
                process_status='running', execution='waiting_human')
        store.flush()
        assert store.active_counts(['/project', '/src'], ['app:flow']) == {'active': 121, 'waiting_human': 2}
        assert store.active_counts(['/project'], []) == {'active': 1, 'waiting_human': 1}
    finally:
        store.db.close()


def test_reverse_sub_pages_do_not_need_a_navigation_stack(tmp_path):
    """Forward and reverse keyset queries preserve exact membership, including pending records."""
    store = TaskStore(tmp_path)
    try:
        for i in range(151):
            store.save_sub('task', 'run', {'sub_id': f'sub-{i:03d}', 'status': 'verified'})
        first = store.sub_page('task')
        assert len(first['subs']) == 50 and not first['has_previous'] and first['has_more']
        second = store.sub_page('task', after=first['cursor'])
        third = store.sub_page('task', after=second['cursor'])
        back = store.sub_page('task', before=third['first'])
        assert back['subs'] == second['subs']
        assert store.sub_page('task', before=back['first'])['subs'] == first['subs']
        store.flush()
        assert store.sub_page('task', before=third['first'])['subs'] == second['subs']
    finally:
        store.db.close()


def test_capture_display_is_local_durable_and_freezes_final_values(tmp_path):
    """Final capture happens while counters are available and survives later backend teardown."""
    from ucagent.runtime.services import ServiceManager
    task = {'mission_name': 'Mission', 'task_index': 1, 'task_list': {'stage_list': [
        {'index': 0, 'title': 'Finished stage', 'fail_count': 3, 'time_cost': '05s', 'is_completed': True}]}}
    controller = SimpleNamespace(task_status=lambda: task, status=lambda: {'LLM': 'fixture', 'Tool Calls': 8},
        tool_list=lambda **kwargs: [{'name': 'Check', 'call_count': 8, 'is_hot': True}],
        changed_files=lambda **kwargs: [{'path': 'result.txt'}])
    agent = SimpleNamespace(workspace=str(tmp_path), cfg=Config({'agent_run': {'task_id': 'task', 'client_id': 'run'},
        'agent': {'backend': {'key_name': 'fixture'}}, 'skill': {'enabled': False}}))
    agent.runtime_host = SimpleNamespace(agent=agent, controller=controller)
    service = ServiceManager(agent, controller=controller)
    entered, release = threading.Event(), threading.Event()

    def blocked_task():
        entered.set()
        assert release.wait(5)
        return task

    controller.task_status = blocked_task
    with ThreadPoolExecutor(max_workers=2) as pool:
        capture = pool.submit(service.capture_display)
        try:
            assert entered.wait(2)
            assert pool.submit(service.status, "cmd").result(timeout=2)["state"] == "stopped"
        finally:
            release.set()
        initial = capture.result(timeout=2)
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
    task = {'task_id': 'task', 'client_id': 'run', 'workspace_id': 'task', 'process_status': 'stopped'}
    saved = display(task, final=True)
    path = workspace / '.ucagent/display/run.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(saved))
    store.tasks['task'] = task
    store.workspaces['task'] = {'workspace_id': 'task', 'task_id': 'task', 'agent_role': 'single',
                                'workspace_dir': str(workspace)}
    store.db.close()
    assert repair_displays(tmp_path / 'master') == 1
    assert repair_displays(tmp_path / 'master') == 0
    store = TaskStore(tmp_path / 'master')
    try:
        assert store.displays['task/run'] == saved
    finally:
        store.db.close()


def test_sub_labels_use_stage_number_and_keep_stage_order(tmp_path):
    """Stage identity determines the label even for retries, subsets and archived summaries."""
    from ucagent.runtime.agent_view import label_sub_agents
    rows = [
        {'sub_id': 'stage-003-check-sub-001', 'stage_index': 2, 'status': 'running', 'display_name': '3-check-1'},
        {'sub_id': 'stage-002-build-sub-002', 'stage_index': 1, 'status': 'verified', 'display_name': '2-build-2'},
        {'sub_id': 'stage-002-build-sub-001', 'stage_index': 1, 'status': 'verified', 'display_name': '2-build-1'},
        {'sub_id': 'stage-001-prepare-sub-001', 'stage_index': 0, 'status': 'verified', 'display_name': '1-prepare-1'},
    ]
    expected = ['1-prepare-1', '2-build-1', '2-build-2', '3-check-1']
    assert [row['display_name'] for row in label_sub_agents(copy.deepcopy(rows))] == expected
    assert label_sub_agents([copy.deepcopy(rows[0])])[0]['display_name'] == '3-check-1'
    store = TaskStore(tmp_path)
    try:
        for row in rows:
            store.save_sub('task', 'run', row)
        store.flush()
        for summary in (True, False):
            result = store.sub_page('task', summary=summary)['subs']
            assert [row['display_name'] for row in result] == expected
            assert [row['status'] for row in result] == ['verified'] * 3 + ['running']
            assert [row['state'] for row in result] == ['verified'] * 3 + ['running']
    finally:
        store.db.close()


def test_super_merges_current_and_archived_subs_in_stage_order():
    """A later running stage does not jump ahead of previously verified stages."""
    current = {'sub_id': 'stage-003-check-sub-001', 'stage_index': 2, 'display_name': '3-check-1',
               'client_id': 'run', 'status': 'running'}
    archived = {'sub_id': 'stage-002-build-sub-001', 'stage_index': 1, 'display_name': '2-build-1',
                'client_id': 'run', 'status': 'verified', 'state': 'verified'}
    task = {'task_id': 'one', 'client_id': 'run', 'cmd_api': {'status': 'running'}, 'children': [current]}
    provider = TaskViews(SimpleNamespace(status=lambda _: copy.deepcopy(task),
        history=lambda *args, **kwargs: {'subs': [archived], 'cursor': '', 'has_more': False}))
    row = SuperAgentView(provider, 'one').snapshot()
    assert [child['display_name'] for child in row['children']] == ['2-build-1', '3-check-1']
    assert [child['status'] for child in row['children']] == ['verified', 'running']


def test_global_children_api_merges_stages_without_live_first_order(managed):
    """Global summaries and the opened saved Sub use the same stage label and ordering."""
    server, request = managed
    task = prepare(server, request)
    saved = display(task)
    saved['children'] = [{'sub_id': 'stage-003-check-sub-001', 'stage_index': 2,
                          'display_name': '3-check-1', 'status': 'running', 'sub_attempt': 1}]
    server.store.save_display(task, saved)
    sub = {'sub_id': 'stage-002-build-sub-001', 'stage_index': 1, 'display_name': '2-build-1',
              'status': 'verified', 'sub_attempt': 1}
    server.store.save_sub(task['task_id'], task['client_id'], sub)
    with TestClient(server._app) as client:
        path = f"/api/task/{task['task_id']}"
        response = client.get(path + '/children', auth=('', 'operator-test'))
        assert response.status_code == 200
        children = response.json()['children']
        assert [row['display_name'] for row in children] == ['2-build-1', '3-check-1']
        assert [row['status'] for row in children] == ['verified', 'running']
        assert all('mission' not in row for row in children)
        detail = client.get(path + f"/sub/{task['client_id']}/{sub['sub_id']}",
                            auth=('', 'operator-test')).json()['sub']
        assert detail['display_name'] == children[0]['display_name']


def test_sub_stage_order_across_reversed_client_ids_and_pages(tmp_path):
    """Restart UUIDs cannot move stage one behind later work, even across page boundaries."""
    store = TaskStore(tmp_path)
    try:
        for client, started in [('z-old', 10), ('a-new', 20)]:
            store.tasks['task'] = {'task_id': 'task', 'client_id': client, 'started_at': started,
                                   'process_status': 'running'}
            for stage in (3, 1, 2):
                store.save_sub('task', client, {'sub_id': f'stage-{stage:03d}-work-sub-001',
                    'status': 'verified', 'sub_attempt': 1})
            store.archive(store.tasks['task'])
        first = store.sub_page('task', limit=3, summary=True)
        second = store.sub_page('task', after=first['cursor'], limit=3, summary=True)
        assert [(r['stage_index'], r['client_id']) for r in first['subs'] + second['subs']] == [
            (0, 'z-old'), (0, 'a-new'), (1, 'z-old'), (1, 'a-new'), (2, 'z-old'), (2, 'a-new')]
        assert store.sub_page('task', before=second['first'], limit=3, summary=True)['subs'] == first['subs']
        assert not first['has_previous'] and first['has_more']
        assert second['has_previous'] and not second['has_more']
        store.db.close()
        store = TaskStore(tmp_path)
        assert store.sub_page('task', after=first['cursor'], limit=3, summary=True) == second
    finally:
        store.db.close()


@pytest.mark.parametrize('outcome,expected', [('cancelled', 'cancelled'), ('failed', 'interrupted')])
def test_running_sub_snapshot_survives_exit_and_fresh_page(managed, outcome, expected):
    """A Sub never opened live retains all sections after an exit without a final heartbeat."""
    from ucagent.interfaces.terminal.tui.agent_view import SubAgentView
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    server, request = managed
    task = prepare(server, request)
    task.update(process_status='running', cmd_api={'status': 'running'})
    saved = display(task)
    sub = {key: copy.deepcopy(saved[key]) for key in ('mission', 'statistics', 'backend', 'tools', 'changed_files')}
    sub.update(sub_id='stage-002-build-sub-001', stage_index=1, sub_attempt=1, status='running', final=False, captured_at=100)
    sub['mission']['stages'][0]['time_running'] = True
    sub['tools'][0]['is_hot'] = True
    saved['children'] = [sub]
    with TestClient(server._app) as http:
        http.auth = ('', 'operator-test')
        response = http.post('/api/register', headers={'X-Access-Key': 'report-test'},
                             json={'id': task['client_id'], 'display_snapshot': saved})
        assert response.status_code == 200, response.text
        task.update(process_status='stopped', task_outcome=outcome, execution='running', cmd_api={'status': 'stopped'})
        path = f"/api/task/{task['task_id']}"
        children = http.get(path + '/children').json()['children']
        assert children[0]['status'] == expected
        assert 'mission' not in children[0]
        transport = MasterTaskClient('http://test')

        def request_api(method, path, *, body=None, params=None):
            """Use actual Master routes for both saved parent and fresh Sub navigation."""
            response = http.request(method, path, json=body, params=params)
            assert response.status_code == 200, response.text
            return response.json()

        transport.request = request_api
        provider = TaskViews(transport)
        parent = SuperAgentView(provider, task['task_id'])
        snapshot = parent.snapshot()
        assert snapshot['status'] == outcome and snapshot['readonly'] and snapshot['partial']
        child = SubAgentView(parent, sub['sub_id'], client_id=task['client_id']).initial_snapshot()
        assert child['status'] == expected and child['readonly'] and child['partial']
        assert not child['connected']
        for key in ('statistics', 'backend', 'changed_files'):
            assert child[key] == sub[key]
        assert child['mission']['mission_name'] == sub['mission']['mission_name']
        assert child['tools'][0]['call_count'] == 12
        assert not child['tools'][0]['is_hot'] and not child['mission']['stages'][0]['time_running']
        server.store.flush()
        reader = TaskStore(server._db_dir)
        try:
            archived = reader.sub_page(task['task_id'])['subs'][0]
            assert archived['status'] == expected and archived['mission'] == child['mission']
        finally:
            reader.db.close()


def test_final_sub_beats_delayed_active_snapshot_and_attempts_stay_separate(tmp_path):
    """Late checkpoints cannot erase cancellation, and retries cannot inherit old tool counters."""
    store = TaskStore(tmp_path)
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': 'running'}
    store.tasks['task'] = task
    sub = {'sub_id': 'stage-002-build-sub-001', 'sub_attempt': 1, 'status': 'running',
              'mission': {'stages': []}, 'tools': [{'name': 'Check', 'call_count': 9}], 'captured_at': 100}
    try:
        saved = display(task)
        saved['children'] = [sub]
        store.save_display(task, saved)
        store.save_sub('task', 'run', {**sub, 'status': 'cancelled', 'final': True, 'captured_at': 101})
        saved.update(revision=2)
        store.save_display(task, saved)
        assert store.sub_page('task')['subs'][0]['status'] == 'cancelled'
        store.save_sub('task', 'run', {'sub_id': sub['sub_id'], 'sub_attempt': 2, 'status': 'running'})
        store.save_sub('task', 'run', {**sub, 'status': 'cancelled', 'final': True, 'captured_at': 102})
        latest = store.sub_page('task')['subs'][0]
        assert latest['sub_attempt'] == 2 and latest['status'] == 'running' and 'tools' not in latest
        from ucagent.runtime.views.management import ManagementViews
        from ucagent.runtime.task_contracts import TaskNotFound
        views = ManagementViews(store, None)
        prior = views.sub_detail('task', 'run', sub['sub_id'], 1)
        assert prior['sub_attempt'] == 1 and prior['readonly'] and prior['status'] == 'cancelled'
        assert prior['tools'] == [{**sub['tools'][0], 'is_hot': False}]
        with pytest.raises(TaskNotFound):
            views.sub_detail('task', 'run', sub['sub_id'], 3)
        assert {r['sub_attempt'] for r in store.sub_page('task')['subs']} == {1, 2}
    finally:
        store.db.close()


def test_live_capture_contains_scoped_sub_details_before_completion(tmp_path):
    """Periodic parent captures include the sub's own telemetry, never the Super's counters."""
    task = {'mission_name': 'Super', 'task_index': 0, 'task_list': {'stage_list': []}}
    sub = {'mission': {'mission_name': 'Sub', 'stages': [{'index': 1, 'title': 'Build'}]},
              'statistics': {'Tool Calls': 3}, 'tools': [{'name': 'ReadTextFile', 'call_count': 3}],
              'changed_files': [{'path': 'out/sub.txt'}], 'backend': 'sub-backend', 'sub_attempt': 1,
              'state': 'running', 'stage_index': 1, 'display_name': '2-build-1'}
    multi = SimpleNamespace(_cv=threading.RLock(), sub_snapshots=lambda: {'stage-002-build-sub-001': sub},
        records={'sub': SimpleNamespace(key='stage-002-build-sub-001', display_name='2-build-1',
                                        state='running', sub_attempt=1, stage_index=1, sub=None)})
    controller = SimpleNamespace(status=lambda: {'Tool Calls': 100}, tool_list=lambda **kwargs: [],
                                 changed_files=lambda **kwargs: [])
    from ucagent.runtime.services import ServiceManager
    agent = SimpleNamespace(multi_agent=multi, workspace=str(tmp_path),
        cfg=Config({'agent_run': {'task_id': 'task', 'client_id': 'run'}}))
    agent.runtime_host = SimpleNamespace(agent=agent, controller=controller)
    services = ServiceManager(agent, controller=controller)
    snapshot = services.capture_display(task=task)
    child = snapshot['children'][0]
    assert all(child[key] == value for key, value in sub.items())
    assert child['status'] == 'running' and snapshot['statistics']['Tool Calls'] == 100
    assert services.capture_display(task=task) == snapshot

    # A new attempt must bypass the heartbeat cache even when its state is still running.
    multi.records['sub'].sub_attempt = sub['sub_attempt'] = 2
    sub['statistics'] = {'Tool Calls': 0}
    restarted = services.capture_display(task=task)
    assert restarted['children'][0]['sub_attempt'] == 2
    assert restarted['children'][0]['statistics'] == {'Tool Calls': 0}
    assert restarted['revision'] > snapshot['revision']
    saved = json.loads((tmp_path / '.ucagent/display/run.json').read_text())
    assert saved == restarted


def test_tool_changes_refresh_display_on_heartbeat_without_idle_rescans(tmp_path, monkeypatch):
    """Counts, hot-to-idle transitions and periodic file refresh have independent triggers."""
    from ucagent.runtime.services import ServiceManager
    from ucagent.core.agent.settings import validate_scopes
    from ucagent.util.config import get_config

    clock = [0]
    scans = []
    monkeypatch.setattr("ucagent.runtime.services.time.monotonic", lambda: clock[0])
    project = tmp_path / "config.yaml"
    project.write_text("applications: []\n")
    cfg = get_config(str(project), {"services.master.display_snapshot_interval": 7}, workspace=str(tmp_path))
    validate_scopes(cfg)
    cfg = Config({"agent_run": {"task_id": "task", "client_id": "run"},
                  "agent": {"backend": {"key_name": "fixture"}}, "services": cfg.services.as_dict()})
    task = {"mission_name": "Super", "task_index": 0, "task_list": {"stage_list": []}}
    parent = {"name": "SubAgentTool", "call_count": 1, "is_hot": False}
    tool = {"name": "EditTextFile", "call_count": 1, "is_hot": True}
    sub = SimpleNamespace(display=SimpleNamespace(tool_snapshot=lambda: [tool.copy()]))
    record = SimpleNamespace(key="sub", state="running", sub_attempt=1, sub=sub)
    multi = SimpleNamespace(_cv=threading.RLock(), records={"sub": record}, issue=None,
        sub_snapshots=lambda: {"sub": {"state": "running", "sub_attempt": 1,
            "tools": sub.display.tool_snapshot(), "statistics": {"Tool Calls": tool["call_count"]}}})
    controller = SimpleNamespace(status=lambda: {}, tool_list=lambda **kwargs: [parent.copy()],
        changed_files=lambda **kwargs: scans.append(clock[0]) or [])
    agent = SimpleNamespace(cfg=cfg, workspace=str(tmp_path), multi_agent=multi)
    agent.runtime_host = SimpleNamespace(agent=agent, controller=controller)
    services = ServiceManager(agent, controller=controller)

    def heartbeat(at):
        clock[0] = at
        return services.capture_display(task=task)

    first = heartbeat(0)
    assert heartbeat(1) == first and scans == [0]
    tool["call_count"] = 2
    second = heartbeat(2)
    assert second["children"][0]["statistics"]["Tool Calls"] == 2
    assert second["revision"] > first["revision"]
    tool["is_hot"] = False
    settled = heartbeat(3)
    assert not settled["children"][0]["tools"][0]["is_hot"]
    assert second["children"][0]["tools"][0]["is_hot"]
    parent.update(call_count=2, is_hot=True)
    assert heartbeat(4)["tools"] == [parent]
    parent["is_hot"] = False
    idle = heartbeat(5)
    assert idle["tools"] == [parent]
    assert heartbeat(11) == idle and scans == [0, 2, 3, 4, 5]
    assert heartbeat(12) == idle and scans == [0, 2, 3, 4, 5, 12]
    tool["is_hot"] = True
    final = services.capture_display(task=task, final=True)
    assert not final["children"][0]["tools"][0]["is_hot"]
    assert heartbeat(20) == final


def test_sub_terminal_update_wins_capture_during_cleanup(tmp_path):
    """A capture taken between display finalization and record finalization cannot mask verification."""
    store = TaskStore(tmp_path)
    try:
        sub = {'sub_id': 'stage-001-build-sub-001', 'sub_attempt': 1, 'status': 'running',
                  'captured_at': 102, 'final': True, 'mission': {'stages': []}}
        store.save_sub('task', 'run', sub)
        store.save_sub('task', 'run', {**sub, 'captured_at': 101, 'status': 'verified'})
        assert store.sub_page('task')['subs'][0]['status'] == 'verified'
        assert store.sub_page('task')['subs'][0]['state'] == 'verified'
    finally:
        store.db.close()


@pytest.mark.parametrize('children', [[{'sub_id': '../other'}], [{'sub_id': 'sub', 'client_id': 'other'}],
                                     [{'sub_id': 'sub'}, {'sub_id': 'sub'}]])
def test_invalid_display_children_do_not_publish_partial_snapshot(tmp_path, children):
    """Reject cross-execution and malformed Sub identities before any display record is staged."""
    store = TaskStore(tmp_path)
    task = {'task_id': 'task', 'client_id': 'run'}
    try:
        saved = display(task)
        saved['children'] = children
        with pytest.raises(ValueError, match='sub identities'):
            store.save_display(task, saved)
        assert not store.displays and not store.subs and not store.display_children
    finally:
        store.db.close()


def test_live_summary_preserves_saved_sub_and_super_page_membership():
    """Cheap heartbeats retain scoped detail without appending a later active stage to every page."""
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': 'running', 'cmd_api': {'status': 'running'}}
    saved = display(task)
    saved['children'] = [{'sub_id': 'stage-100-build-sub-001', 'client_id': 'run', 'status': 'running',
                          'mission': {'stages': [{'index': 99, 'name': 'build'}]}}]
    row = project_task_status({**task, 'display_snapshot': saved}, {'execution': 'running', 'child_count': 1})
    assert row['children'][0]['mission'] == saved['children'][0]['mission']
    history = [{'sub_id': 'stage-001-prepare-sub-001', 'client_id': 'run', 'status': 'verified'}]
    provider = TaskViews(SimpleNamespace(status=lambda _: copy.deepcopy(row), history=lambda *args, **kwargs: {
        'subs': history, 'cursor': 'first', 'has_more': True, 'has_previous': False}))
    view = SuperAgentView(provider, 'task')
    assert [c['sub_id'] for c in view.snapshot()['children']] == ['stage-001-prepare-sub-001']


@pytest.mark.parametrize(('process_status', 'live_attempt', 'live_status', 'saved_attempt', 'saved_status',
                          'expected_attempt', 'expected_status', 'keep_mission'), [
    ('stopped', 1, 'running', 1, 'verified', 1, 'verified', True),
    ('stopped', 1, 'running', 2, 'verified', 2, 'verified', False),
    ('running', 2, 'running', 1, 'verified', 2, 'running', True),
])
def test_sub_history_reconciles_stale_display_child(process_status, live_attempt, live_status, saved_attempt,
                                                       saved_status, expected_attempt, expected_status, keep_mission):
    """A stale display cannot hide a newer sub attempt or its terminal result."""
    from ucagent.runtime.agent_view import project_task_status

    sub_id = 'stage-001-build-sub-001'
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': process_status,
            'task_outcome': 'failed' if process_status == 'stopped' else None,
            'cmd_api': {'status': 'stopped' if process_status == 'stopped' else 'running'}}
    stale = {'sub_id': sub_id, 'client_id': 'run', 'sub_attempt': live_attempt, 'status': live_status,
             'stage_index': 0, 'mission': {'stages': [{'index': 0, 'name': 'build'}]}}
    saved_display = display(task, final=process_status == 'stopped')
    saved_display['children'] = [stale]
    history = [{'sub_id': sub_id, 'client_id': 'run', 'sub_attempt': saved_attempt,
                'state': saved_status, 'status': saved_status, 'stage_index': 0,
                'final': saved_status in {'verified', 'failed', 'cancelled'}, 'partial': False,
                'display_name': '1-build-1'}]
    provider = TaskViews(SimpleNamespace(
        status=lambda _: project_task_status({**task, 'display_snapshot': saved_display}),
        history=lambda *args, **kwargs: {
            'subs': copy.deepcopy(history), 'cursor': 'first', 'has_more': False, 'has_previous': False}))

    child = SuperAgentView(provider, 'task').snapshot()['children'][0]
    assert child['sub_attempt'] == expected_attempt
    assert child['state'] == expected_status
    assert child['status'] == expected_status
    assert ('mission' in child) is keep_mission


@pytest.mark.parametrize('endpoint', ['children', 'subs'])
def test_unknown_sub_cursor_requests_first_page(managed, endpoint):
    """A stale or foreign page cursor returns an actionable client error."""
    server, request = managed
    task = prepare(server, request)
    with TestClient(server._app) as client:
        response = client.get(f"/api/task/{task['task_id']}/{endpoint}", params={'after': 'missing'},
                              auth=('', 'operator-test'))
        assert response.status_code == 400
        assert 'first Sub page' in response.json()['detail']


@pytest.mark.parametrize("paged", [False, True])
def test_live_snapshot_and_archive_share_sub_identity(tmp_path, paged):
    """Real snapshot producers merge one live Sub once and keep earlier executions distinct."""
    from ucagent.runtime.agent_view import runtime_agent_snapshot
    sub_id = "stage-001-prepare-sub-001"
    workspace = tmp_path / "task-1@DUT@toffee-ut@ut"
    task = {"task_id": "task", "client_id": "run", "process_status": "running",
            "agent_role": "super", "workspace_dir": str(workspace), "cmd_api": {"status": "running"}}
    multi = SimpleNamespace(
        sub_snapshots=lambda: {sub_id: {"sub_attempt": 2, "state": "running", "summary": "Live attempt"}},
        status=lambda: {"tasks": [{"sub_id": sub_id, "sub_attempt": 2, "state": "running"}]},
        recovery_status=lambda: {}, stage_issues=lambda: [], operator_instructions=[])
    host = SimpleNamespace(
        events=SimpleNamespace(identity={"agent_role": "super", "task_id": "task", "client_id": "run"}),
        agent=SimpleNamespace(cfg=Config({"agent_run": {"task_id": "task", "client_id": "run"}}),
                              multi_agent=multi, workspace=str(workspace)),
        snapshot=lambda: {"instance": "ready", "execution": "running"},
        operations=SimpleNamespace(stages=None), registry=SimpleNamespace(describe=lambda: []),
        controller=SimpleNamespace(mission_info=lambda **kw: {}, status=lambda: {},
                                   changed_files=lambda **kw: [], tool_list=lambda **kw: []))
    host.controller.agent = host.agent
    store = TaskStore(tmp_path / "history")
    try:
        store.tasks["task"] = task
        store.history["task/old"] = {**task, "client_id": "old", "process_status": "stopped"}
        store.save_sub("task", "old", {"sub_id": sub_id, "status": "verified", "sub_attempt": 1})
        store.save_sub("task", "run", {"sub_id": sub_id, "status": "running", "sub_attempt": 1,
                                           "summary": "Earlier heartbeat"})
        history = store.sub_page("task")
        if paged:
            history.update(has_more=True)
        provider = TaskViews(SimpleNamespace(
            history=lambda *a, **kw: copy.deepcopy(history),
            status=lambda _: project_task_status(task, runtime_agent_snapshot(host))))
        row = SuperAgentView(provider, "task").snapshot()
        assert row["display_name"] == runtime_agent_snapshot(host)["display_name"] == workspace.name
        children = row["children"]
        assert len(children) == 2
        live = next(child for child in children if child["client_id"] == "run")
        assert live["sub_id"] == sub_id and live["sub_attempt"] == 2
        assert live["summary"] == "Live attempt" and not live.get("historical")
        old = next(child for child in children if child["client_id"] == "old")
        assert old["status"] == "verified" and old["historical"]
        assert runtime_agent_snapshot(host)["children"][0]["client_id"] == "run"
    finally:
        store.db.close()


def test_live_sub_restart_timestamp_is_filled_before_merging_history():
    """A host-only projection cannot pin a restarted sub at timestamp zero."""
    from ucagent.runtime.agent_view import project_sub_status, project_task_status, label_sub_agents
    current = {"sub_id": "stage-001-build-sub-003", "client_id": "new", "status": "running"}
    current = project_sub_status(current, {"execution": "running"})
    assert "execution_started_at" not in current
    # Also reconcile a cached snapshot from the initial metadata-free projection.
    current["execution_started_at"] = 0
    task = {"task_id": "task", "client_id": "new", "started_at": 200,
            "process_status": "running", "children": [current]}
    row = project_task_status(task)
    assert row["children"][0]["execution_started_at"] == 200
    old = {"sub_id": "stage-001-build-sub-002", "client_id": "old",
           "status": "cancelled", "execution_started_at": 100}
    for status in ("running", "verified"):
        row["children"][0]["status"] = status
        children = label_sub_agents([row["children"][0], old])
        assert [child["display_name"] for child in children] == ["1-build-2", "1-build-3"]
    assert project_sub_status(old, task)["execution_started_at"] == 100


def test_sub_stage_times_track_each_sub_stage_and_freeze_at_finish(tmp_path):
    """A Sub's stage rows use its own Run Time intervals, even after the parent refreshes them."""
    from ucagent.core.multi_agent.super_agent.view import SubDisplay, scope_mission

    class Stage:
        def __init__(self, name, total):
            self.name = name
            self.total = total
            self.fail_count = 0
            self.skill_list = []
            self.time_start = 1
            self.time_end = 2
            self.time_paused_at = None

        def title(self):
            return self.name

        def is_completed(self):
            return True

        def is_skipped(self):
            return False

        def get_time_cost(self):
            return self.total

    stages = [Stage('first', 300), Stage('second', 600), Stage('parent', 900)]
    manager = SimpleNamespace(stages=stages, stage_index=0,
        cfg=SimpleNamespace(mission=SimpleNamespace(name='Mission')))
    record = SimpleNamespace(lease=SimpleNamespace(root=stages[2], steps=(stages[0], stages[1])),
        budget=SimpleNamespace(backend_turns=0), started=10.0, split=False, spec=None)
    sub = SimpleNamespace(record=record, stage_manager=manager, workspace=str(tmp_path))
    display = SubDisplay(sub)
    try:
        display.start()
        assert display.active_stage_index == 0 and display.stage_started_at == 10.0
        assert display._stage_time_costs(15.0) == {0: 5.0, 2: 5.0}
        display.advance_stage(0, 1, at=15.0)
        assert display._stage_time_costs(19.0) == {0: 5.0, 1: 4.0, 2: 9.0}
        display.advance_stage(1, 2, at=20.0)
        manager.stage_index = 2
        display.ended_at = 22.0
        sub_times = display._stage_time_costs(100.0)
        assert sub_times == {0: 5.0, 1: 5.0, 2: 12.0}

        super_mission = scope_mission(manager, stages)
        sub_mission = scope_mission(manager, stages, time_costs=sub_times)
        assert [row['time_cost_seconds'] for row in super_mission['stages']] == [300, 600, 900]
        assert [row['time_cost_seconds'] for row in sub_mission['stages']] == [5.0, 5.0, 12.0]
        assert not any(row['time_running'] for row in sub_mission['stages'])
        assert 'time_label' not in sub_mission
        assert [row['time_cost'] for row in sub_mission['stages']] == ['05s', '05s', '12s']
        rendered = '\n'.join(format_mission(sub_mission))
        assert all(value in rendered for value in ('05s', '12s'))
        assert 'Stage total' not in rendered and 'Run Time' not in rendered
    finally:
        if display.baseline is not None:
            display._cleanup()
            display._cleanup.detach()

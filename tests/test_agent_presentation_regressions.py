"""End-to-end boundaries for presentation caching, browsing and durable capture."""
import asyncio
import copy
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from textual.widgets import Tree
from test_global_agent import runtime, start
from test_global_tui import global_session, saved_output, wait_for_agent_messages
from test_master_managed import managed, prepare
from test_multi_launch import process_fixture
from test_display_lifecycle import display
from ucagent.runtime.task_contracts import TaskUnavailable
from ucagent.runtime.views.tasks import TaskViews
from ucagent.interfaces.terminal.tui.global_app import GlobalApp
from ucagent.interfaces.terminal.tui.agent_view import SuperAgentView


async def wait_for_initial_child_page(pilot, task):
    """Wait for the first child page and its in-flight refresh to finish."""
    app = pilot.app
    async with asyncio.timeout(5):
        while app.refreshing or task not in app.child_pages:
            await pilot.pause(.02)
            await app.refresh_global()


@pytest.mark.asyncio
async def test_terminal_transition_refreshes_children(global_session):
    """Stopping a Super refreshes the last live Sub status instead of freezing running."""
    frontend, runtime, _ = global_session
    task = start(runtime)['task_id']
    runtime.tick()
    saved_output(runtime, task)
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.global_timer.stop()
        await wait_for_initial_child_page(pilot, task)
        assert app.child_pages[task]['children'][0]['status'] == 'running'
        row = runtime.client.rows[task]
        row.update(process_status='stopped', task_outcome='succeeded', cmd_api={'status': 'stopped'})
        row['children'][0]['status'] = 'verified'
        await app.refresh_global()
        await app.refresh_global()
        actual = app.query_one('#agent-tree', Tree).root.children[0].children[0].label.plain
        assert actual.startswith('Verified'), actual


def test_actual_exact_last_page_has_no_next(managed):
    """An exactly full final page has no continuation in the real HTTP contract."""
    server, _ = managed
    for index in range(50):
        key = f'page-{index:03d}'
        server._tasks[key] = {'task_id': key, 'client_id': 'run', 'process_status': 'stopped'}
    server._save_db()
    with TestClient(server._app) as client:
        first = client.get('/api/tasks?limit=50', auth=('', 'operator-test')).json()
        second = client.get('/api/tasks', params={'limit': 50, 'after': first['cursor']}, auth=('', 'operator-test')).json()
        assert len(first['tasks']) == 50 and not second['tasks']
        assert not first['has_more'], first['has_more']


def test_ack_reports_saved_display_revision(managed):
    """An ignored update must acknowledge the retained version, never the submitted version."""
    server, request = managed
    task = prepare(server, request)
    frozen = display(task, revision=10, final=True)
    server.store.save_display(task, frozen)
    server._save_db()
    newer = display(task, revision=11, final=True)
    newer['statistics']['Tool Calls'] = 99
    with TestClient(server._app) as client:
        result = client.post('/api/register', headers={'X-Access-Key': 'report-test'}, json={
            'id': task['client_id'], 'display_snapshot': newer})
        assert result.status_code == 200
        actual = server.store.displays[task['task_id'] + '/' + task['client_id']]
        assert result.json()['display_revision'] == actual['revision'], (result.json()['display_revision'], actual['revision'])


@pytest.mark.asyncio
@pytest.mark.parametrize('follow', [True, False])
async def test_eviction_preserves_following_new_output(global_session, follow):
    """Reopening an evicted page preserves automatic following of fresh messages."""
    frontend, runtime, _ = global_session
    tasks = [start(runtime, independent=True, request_id=f'audit-{i}')['task_id'] for i in range(4)]
    for task in tasks:
        saved_output(runtime, task)
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        for task in tasks:
            app.open_agent(task)
            await wait_for_agent_messages(pilot, task, 'SUPER DETAILS')
            assert app.screen.messages_panel.auto_scroll
            if task == tasks[0] and not follow:
                app.screen.messages_panel._enter_manual_scroll()
            app.screen.action_back()
            await pilot.pause(.05)
            await app.release_hidden_pages()
        assert tasks[0] not in app.pages
        app.open_agent(tasks[0])
        await wait_for_agent_messages(pilot, tasks[0], 'SUPER DETAILS')
        assert app.screen.messages_panel.auto_scroll == follow
        assert app.screen.messages_panel._manual_scroll == (not follow)
        app.screen.messages_panel.append_message('New output after restoration\n')
        await pilot.pause(.1)
        assert app.screen.messages_panel.auto_scroll == follow


def test_final_display_arrival_refreshes_history_once():
    """A final display invalidates history observed before subs finished reporting."""
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': 'stopped', 'children': [], 'cmd_api': {'status': 'stopped'}}
    subs = []
    def request(*args, **kwargs):
        """Return the subs that have reached the history service so far."""
        return {'subs': copy.deepcopy(subs), 'cursor': '', 'has_more': False}
    provider = TaskViews(SimpleNamespace(history=request, status=lambda _: copy.deepcopy(task)))
    view = SuperAgentView(provider, 'task')
    assert not view.snapshot()['children']
    subs.append({'sub_id': 'stage-001-prepare-sub-001', 'client_id': 'run', 'stage_index': 0, 'status': 'verified'})
    task['final'] = True
    assert view.snapshot()['children'], 'Final display arrived but history stayed empty'


def test_parallel_subs_remain_visibly_distinguishable():
    """The stage and creation sequence identify each Sub without depending on pagination."""
    from ucagent.runtime.agent_view import label_sub_agents
    rows = [dict(sub_id=f'stage-002-build-sub-{i:03d}', client_id='run', stage_index=1,
                 display_name=f'2-build-{i}', status='running') for i in (1, 2)]
    labels = [row['display_name'] for row in label_sub_agents(rows)]
    assert labels == ['2-build-1', '2-build-2']


def test_unchanged_files_age_does_not_force_display_rewrite(tmp_path, monkeypatch):
    """A derived file age alone cannot create another durable presentation revision."""
    import json
    import threading
    from unittest.mock import Mock
    from ucagent.runtime.services import ServiceManager
    from ucagent.util.config import Config
    age, clock, scans = [1], [0], []
    monkeypatch.setattr('ucagent.runtime.services.time.monotonic', lambda: clock[0])
    task = {'mission_name': 'Mission', 'task_index': 0, 'task_list': {'stage_list': [
        {'index': 0, 'title': 'Stage', 'fail_count': 0, 'time_cost': '05s', 'is_completed': False}]}}
    def files(**kwargs):
        """Count directory scans and vary only the derived file age."""
        scans.append(clock[0])
        return [{'path': 'result.txt', 'mtime': 100, 'age_seconds': age[0]}]
    controller = SimpleNamespace(task_status=lambda: task, status=lambda: {'LLM': 'fixture'},
        tool_list=lambda **kwargs: [], changed_files=files)
    agent = SimpleNamespace(workspace=str(tmp_path), cfg=Config({'agent_run': {'task_id': 'task', 'client_id': 'run'},
        'agent': {'backend': {'key_name': 'fixture'}}}))
    record_warning = Mock()
    agent.runtime_host = SimpleNamespace(agent=agent, controller=controller, record_warning=record_warning)
    service = object.__new__(ServiceManager)
    service.agent, service.controller, service._lock = agent, controller, threading.RLock()
    first = service.capture_display(task=task)
    age[0] = 6
    second = service.capture_display(task=task)
    assert first['revision'] == second['revision']
    assert len(scans) == 1
    for tick in range(1, 30):
        clock[0] = tick
        assert service.capture_display(task=task)['revision'] == first['revision']
    assert len(scans) == 1
    clock[0] = 30
    assert service.capture_display(task=task)['revision'] == first['revision']
    assert len(scans) == 2  # Sampling observes files, but relative age never causes writes.
    clock[0] = 31
    task['task_list']['stage_list'][0]['fail_count'] = 1
    changed = service.capture_display(task=task)
    assert changed['revision'] != first['revision'] and len(scans) == 3
    task['task_list']['stage_list'][0]['fail_count'] = 2
    snapshot_path = tmp_path / '.ucagent/display/run.json'
    assert json.loads(snapshot_path.read_text()) == changed
    record_warning.assert_not_called()
    write_error = OSError('Simulated snapshot write failure')
    def failed_write(*args, **kwargs):
        """A disk error cannot consume the next successful capture's retry opportunity."""
        raise write_error
    with monkeypatch.context() as patch:
        patch.setattr('ucagent.util.persistence.atomic_json', failed_write)
        assert service.capture_display(task=task) == changed
    record_warning.assert_called_once_with('display', write_error)
    assert json.loads(snapshot_path.read_text()) == changed
    retried = service.capture_display(task=task)
    assert retried['mission']['stages'][0]['fail_count'] == 2 and len(scans) == 5
    assert retried['revision'] > changed['revision']
    assert json.loads(snapshot_path.read_text()) == retried
    record_warning.assert_called_once_with('display', write_error)
    controller.status = lambda: {'LLM': 'final-model', 'Tool Calls': 42}
    final = service.capture_display(final=True, task=task)
    assert final['final'] and final['statistics']['Tool Calls'] == 42 and len(scans) == 6
    clock[0] = 1000
    assert service.capture_display(task=task) == final and len(scans) == 6


@pytest.mark.parametrize('count', [0, 49, 50, 51, 100])
def test_real_task_pages_match_test_transport_boundaries(managed, count):
    """Use the production route to validate the fake's forward and reverse metadata."""
    from test_global_agent import Client
    server, _ = managed
    fake = Client(management_root=server.workspace)
    for index in range(count):
        key = f'page-{index:03d}'
        status = ('stopped', 'running', 'failed', 'starting')[index % 4]
        row = {'task_id': key, 'client_id': f'run-{index}', 'process_status': status,
               'cmd_api': {'status': 'starting' if status == 'starting' else 'running'}}
        fake.rows[key] = row
        server._tasks[key] = row
    server._save_db()
    with TestClient(server._app) as client:
        params = {'limit': 50}
        pages = []
        while True:
            actual = client.get('/api/tasks', params=params, auth=('', 'operator-test')).json()
            expected = fake.task_page(**params)
            for field in ('tasks', 'cursor', 'first', 'has_more', 'has_previous'):
                assert actual[field] == expected[field], field
            pages.append(actual)
            if not actual['has_more']:
                break
            params['after'] = actual['cursor']
        for page in reversed(pages[1:]):
            params = {'limit': 50, 'before': page['first']}
            actual = client.get('/api/tasks', params=params, auth=('', 'operator-test')).json()
            expected = fake.task_page(**params)
            for field in ('tasks', 'cursor', 'first', 'has_more', 'has_previous'):
                assert actual[field] == expected[field], field


def test_search_and_reordered_queue_have_exact_reverse_pages(managed):
    """Boundary checks obey search predicates and the queue's ordering, not raw IDs."""
    server, _ = managed
    for index in range(6):
        key = f'task-{index}'
        server._tasks[key] = {'task_id': key, 'client_id': 'run', 'process_status': 'waiting',
                             'dut_name': 'match' if index in (2, 4) else 'other', 'queue_seq': 6 - index}
    server._save_db()
    with TestClient(server._app) as client:
        auth = ('', 'operator-test')
        first = client.get('/api/tasks', params={'q': 'match', 'limit': 1}, auth=auth).json()
        assert first['tasks'][0]['task_id'] == 'task-2' and not first['has_previous'] and first['has_more']
        second = client.get('/api/tasks', params={'q': 'match', 'limit': 1, 'after': first['cursor']}, auth=auth).json()
        assert second['tasks'][0]['task_id'] == 'task-4' and not second['has_more']
        back = client.get('/api/tasks', params={'q': 'match', 'limit': 1, 'before': second['first']}, auth=auth).json()
        assert back['tasks'] == first['tasks'] and not back['has_previous']
        queue = client.get('/api/tasks', params={'status': 'waiting', 'limit': 3}, auth=auth).json()
        assert [row['task_id'] for row in queue['tasks']] == ['task-5', 'task-4', 'task-3']
        last = client.get('/api/tasks', params={'status': 'waiting', 'limit': 3, 'after': queue['cursor']}, auth=auth).json()
        assert [row['task_id'] for row in last['tasks']] == ['task-2', 'task-1', 'task-0']
        assert not last['has_more']
        back = client.get('/api/tasks', params={'status': 'waiting', 'limit': 3, 'before': last['first']}, auth=auth).json()
        assert back['tasks'] == queue['tasks'] and not back['has_previous'] and back['has_more']


def test_final_display_is_not_history_delivery_confirmation(managed):
    """Final display can precede history delivery; only the drained exit closes that gap."""
    server, request = managed
    task = prepare(server, request)
    with TestClient(server._app) as client:
        auth = ('', 'operator-test')
        path = f"/api/task/{task['task_id']}"
        payload = {'id': task['client_id'], 'display_snapshot': display(task, final=True)}
        assert client.post('/api/register', headers={'X-Access-Key': 'report-test'}, json=payload).status_code == 200
        assert not client.get(path + '/children', auth=auth).json()['complete']
        assert not client.get(path, params={'include_logs': False}, auth=auth).json()['task']['history_complete']
        payload.update(client_exit=True, sub_updates={'cursor': 1, 'subs': [
            {'sub_id': 'stage-001-prepare-sub-001', 'client_id': task['client_id'],
             'stage_index': 0, 'status': 'verified', 'display_name': '1-prepare-1'}]})
        assert client.post('/api/register', headers={'X-Access-Key': 'report-test'}, json=payload).status_code == 200
        children = client.get(path + '/children', auth=auth).json()
        assert children['complete'] and children['children'][0]['display_name'] == '1-prepare-1'
        assert client.get(path, params={'include_logs': False}, auth=auth).json()['task']['history_complete']
        payload['display_snapshot']['statistics']['Tool Calls'] += 1
        assert client.post('/api/register', headers={'X-Access-Key': 'report-test'}, json=payload).status_code == 409


def test_history_retries_until_exit_confirmation_then_stops(monkeypatch):
    """Late subs after a final snapshot are retried and a confirmed cache needs no reads."""
    task = {'task_id': 'task', 'client_id': 'run', 'process_status': 'stopped',
            'final': True, 'revision': 1, 'children': [], 'cmd_api': {'status': 'stopped'}}
    now = 0
    monkeypatch.setattr("ucagent.runtime.views.tasks.time.monotonic", lambda: now)
    subs, calls = [], []

    def request(*args, **kwargs):
        """Record bounded history reads while delivery is incomplete."""
        calls.append(kwargs)
        return {'subs': copy.deepcopy(subs), 'cursor': '', 'has_more': False}

    provider = TaskViews(SimpleNamespace(history=request, status=lambda _: copy.deepcopy(task)))
    view = SuperAgentView(provider, 'task')
    assert not view.snapshot()['children']
    subs.append({'sub_id': 'stage-001-prepare-sub-001', 'client_id': 'run', 'status': 'verified'})
    now += 6
    assert view.snapshot()['children']
    task['history_complete'] = True
    assert view.snapshot()['children']
    total = len(calls)
    now += 60
    assert view.snapshot()['children'] and len(calls) == total


@pytest.mark.asyncio
async def test_global_retries_late_children_until_confirmed(global_session):
    """An ended task may still receive history; confirmation alone permits freezing the cache."""
    frontend, runtime, _ = global_session
    task = start(runtime)['task_id']
    saved_output(runtime, task)
    row = runtime.client.rows[task]
    row.update(process_status='stopped', children=[], cmd_api={'status': 'stopped'})
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.global_timer.stop()
        await wait_for_initial_child_page(pilot, task)
        assert not app.child_pages[task]['children']
        row['children'] = [{'sub_id': 'stage-001-prepare-sub-001', 'status': 'verified'}]
        app.child_pages[task]['loaded_at'] -= 6
        await app.refresh_global()
        assert app.child_pages[task]['children'][0]['status'] == 'verified'
        row['history_complete'] = True
        app.child_pages[task]['loaded_at'] -= 6
        await app.refresh_global()
        reads = sum(path.endswith('/children') for _, path, _ in runtime.client.calls)
        app.child_pages[task]['loaded_at'] -= 60
        await app.refresh_global()
        assert reads == sum(path.endswith('/children') for _, path, _ in runtime.client.calls)


@pytest.mark.asyncio
async def test_global_refresh_stops_when_screen_stack_is_removed():
    """A timer firing during teardown must not access the already removed active screen."""
    app = SimpleNamespace(refreshing=False, is_mounted=True, screen_stack=[])
    await GlobalApp.refresh_global(app)


@pytest.mark.asyncio
async def test_scope_exit_removes_tree_row_before_failed_reload(global_session, monkeypatch):
    """A failed page fetch must not restore a task whose authorization was revoked."""
    frontend, runtime, _ = global_session
    task = start(runtime)["task_id"]
    saved_output(runtime, task)
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        # The first asynchronous page may still be loading when Textual becomes idle.
        app.global_timer.pause()
        async with asyncio.timeout(5):
            while app.refreshing or task not in app.agent_rows or task not in app.child_pages:
                await pilot.pause(.02)
        assert task in app.agent_rows and task in app.child_pages
        runtime.client.rows[task]["source_workspace"] = "/outside"

        def interrupted(*args, **kwargs):
            """Fail the page load following a successful change notification."""
            raise TaskUnavailable("page unavailable")

        with monkeypatch.context() as patch:
            patch.setattr(runtime.client, "task_page", interrupted)
            await app.refresh_global()
            assert task not in app.agent_rows and task not in app.child_pages
            assert not app.agents_tree.root.children
            assert app.change_cursor is None
        await app.refresh_global()
        assert app.change_cursor is not None and not app.agent_rows


@pytest.mark.asyncio
async def test_scope_exit_stops_events_and_control_on_open_page(global_session, monkeypatch):
    """A revoked page cannot keep polling or interrupt its former execution."""
    frontend, runtime, _ = global_session
    task = start(runtime)["task_id"]
    saved_output(runtime, task)
    app = GlobalApp(frontend)
    async with app.run_test(size=(120, 38)) as pilot:
        app.open_agent(task)
        await wait_for_agent_messages(pilot, task, "SUPER DETAILS")
        page = app.screen
        runtime.client.rows[task]["source_workspace"] = "/outside"
        await page.refresh_snapshot()
        assert page.snapshot_data["readonly"] and "outside" in page.snapshot_data["connection_error"]
        monkeypatch.setattr(page.view, "events_since", lambda *a, **kw: pytest.fail("revoked events"))
        monkeypatch.setattr(page.view, "cancel_operation", lambda: pytest.fail("revoked interruption"))
        await page.refresh_events()
        await page.action_interrupt()


@pytest.mark.parametrize(("state", "facts", "expected"), [
    ("waiting", {}, {"cancel"}),
    ("starting", {}, {"stop"}),
    ("running", {"execution": "running"}, {"pause", "stop"}),
    ("running", {"execution": "idle"}, {"continue", "stop"}),
    ("running", {"execution": "paused", "agent_model_enabled": False}, {"stop"}),
    ("running", {"execution": "idle", "recovery": {"issue": "blocked"}}, {"stop"}),
    ("running", {"execution": "running", "awaiting_finalization": True}, {"stop"}),
    ("stopped", {"started_at": 1, "receipt_required": True}, set()),
    ("stopped", {"started_at": 1, "receipt_required": True, "evidence_status": "accepted"}, {"delete"}),
    ("failed", {"subs_drained": False, "launch_mode": "docker"}, set()),
    ("failed", {}, {"delete"}),
])
def test_task_actions_follow_execution_facts(state, facts, expected):
    """An old heartbeat must never authorize controls after exit or before settlement."""
    from ucagent.runtime.task_contracts import task_controls
    task = dict(process_status=state, cmd_api={"status": "running"}, **facts)
    assert task_controls(task) == dict.fromkeys(expected, True)

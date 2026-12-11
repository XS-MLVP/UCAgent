"""Keep accepted verification distinct from optional presentation and telemetry cleanup."""
import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from test_runtime_host import make_host
from test_multi_agent import agent, finish, submit_ready, tool
from test_multi_launch import process_fixture, ROOT, stored_records
from test_master_managed import managed, prepare, complete
from ucagent.runtime.agent_view import project_task_status, task_summary


@pytest.mark.parametrize('step', ['display', 'save'])
def test_completed_mission_distinguishes_display_warning_from_save_failure(tmp_path, monkeypatch, step):
    """Optional final display cannot change success; required progress persistence still can."""
    host, runtime = make_host(tmp_path, exit_on_completion=True)
    write = Mock(return_value=None)
    monkeypatch.setattr('ucagent.core.multi_agent.global_agent.result.write_workflow_run_result', write)
    fault = Mock(side_effect=OSError(step + ' unavailable'))
    if step == 'display':
        monkeypatch.setattr(host.services, 'capture_display', fault)
    else:
        monkeypatch.setattr(runtime.manager, 'save_stage_info', fault)
    host.start()
    host.complete_mission()
    state = host.wait(3)
    assert state['task_outcome'] == 'completed'
    if step == 'display':
        assert state['instance'] == 'closed' and state['exit_code'] == 0
        assert state['errors'] == []
        assert state['warnings'] == [{'step': step, 'message': step + ' unavailable'}]
        assert write.call_args.args[1] == 'succeeded' and write.call_args.kwargs['error'] is None
    else:
        assert state['instance'] == 'failed' and state['exit_code'] == 1
        assert state['warnings'] == []
        assert write.call_args.args[1] == 'failed'
        assert write.call_args.kwargs['error'] == 'save: save unavailable'


@pytest.mark.parametrize('fault', ['render', 'write'])
@pytest.mark.parametrize('cached', [True, False])
def test_failed_display_capture_keeps_previous_revision_and_warns(tmp_path, monkeypatch, fault, cached):
    """A display read/write fault retains its original cached revision for the final heartbeat."""
    host, runtime = make_host(tmp_path)
    runtime.agent.cfg.set_value('agent_run.task_id', 'task')
    runtime.agent.cfg.set_value('agent_run.client_id', 'run')
    task = {'mission_name': 'Mission', 'task_index': 0, 'task_list': {'stage_list': []}}
    previous = {'task_id': 'task', 'client_id': 'run', 'revision': 1, 'final': False,
                'mission': {'stages': []}, 'children': []} if cached else None
    host.services._display_snapshot = copy.deepcopy(previous)
    renderer = Mock(side_effect=OSError('display disk unavailable')) if fault == 'render' else Mock(
        return_value={'task_id': 'task', 'client_id': 'run', 'revision': 2, 'final': True})
    monkeypatch.setattr('ucagent.runtime.agent_view.runtime_agent_display', renderer)
    if fault == 'write':
        monkeypatch.setattr('ucagent.util.persistence.atomic_json', Mock(side_effect=OSError('display disk unavailable')))
    try:
        assert host.services.capture_display(final=True, task=task) == previous
        assert host.services.capture_display(final=True, task=task) == previous
        assert host.snapshot()['warnings'] == [{'step': 'display', 'message': 'display disk unavailable'}]
        assert host.snapshot()['errors'] == []
        ended = project_task_status({'task_id': 'task', 'client_id': 'run', 'process_status': 'stopped',
            'task_outcome': 'succeeded', 'evidence_status': 'accepted',
            **({'display_snapshot': previous} if previous is not None else {}),
            'runtime_snapshot': host.snapshot()})
        assert ended['status'] == 'succeeded'
        if cached:
            assert ended['partial']
        else:
            assert 'mission' not in ended
        assert ended['warnings'] == host.snapshot()['warnings']
    finally:
        host.request_shutdown()
        assert host.wait(3)['instance'] == 'closed'


@pytest.mark.parametrize('fault', ['trace', 'display', 'backend', 'artifact'])
def test_worker_completion_preserves_validation_and_optional_warnings(agent, monkeypatch, fault):
    """Trace/display faults retain verified; undrained backend or invalid outputs cannot pass."""
    service = agent.multi_agent
    service.settings.limits.task_max_attempts = 1
    def fail():
        """Represent a failed release without touching the actual backend or files."""
        raise OSError(fault + ' unavailable')
    def run(worker):
        """Use actual tools and submission gates before injecting a finishing fault."""
        tool(worker, 'EditTextFile', path='out/result.md', content='real evidence')
        submit_ready(worker, summary='Produced result')
        if fault == 'trace':
            worker._release_trace = fail
        elif fault == 'display':
            monkeypatch.setattr(worker.display, 'snapshot', Mock(side_effect=OSError('display unavailable')))
        elif fault == 'backend':
            from ucagent.core.backends.blank import BlankBackend
            worker.backend = BlankBackend(worker, worker.cfg)
            monkeypatch.setattr(worker.backend, 'exit', fail)
        else:
            (Path(agent.workspace) / 'out/result.md').unlink()
    service.runner_factory = run
    service.submit({'plan_id': 'one', 'tasks': [{'id': 'work', 'instruction': 'Write evidence', 'outputs': ['out/result.md']}]})
    result = finish(service, 'one')
    row = result['tasks'][0]
    if fault in {'trace', 'display'}:
        assert result['plans']['one']['state'] == 'completed'
        assert row['state'] == 'verified' and not row['error'] and row['attempt'] == 1
        assert row['warnings'] == [{'step': fault, 'message': fault + ' unavailable'}]
        service.save_state()
        update = service.worker_updates()['workers'][0]
        assert update['status'] == 'verified' and update['warnings'] == row['warnings']
    else:
        assert result['plans']['one']['state'] == 'failed'
        assert row['state'] == 'failed' and row['error'] and not row['warnings']
        if fault == 'backend':
            assert row['error'] == 'backend unavailable'


def test_worker_warning_survives_indexed_history_and_task_summary(managed):
    """Persisted warning arrays must survive SQLite summary projection without becoming strings."""
    server, request = managed
    task = prepare(server, request)
    complete(server, task)
    warning = {'step': 'trace', 'message': 'Trace export unavailable'}
    server.store.save_worker(task['task_id'], task['client_id'], {
        'worker_id': 'stage-001-evidence-sub-001', 'status': 'verified', 'attempt': 1,
        'warnings': [warning], 'final': True})
    server.store.flush()
    page = server.store.worker_page(task['task_id'], summary=True)
    assert page['workers'][0]['status'] == 'verified'
    assert page['workers'][0]['warnings'] == [warning]
    task['runtime_snapshot'] = {'warnings': [warning]}
    summary = task_summary(task)
    assert summary['status'] == 'succeeded' and summary['warnings'] == [warning]


@pytest.mark.parametrize('fault', ['display', 'trace', 'save'])
def test_real_completed_workflow_reports_warning_or_required_failure(process_fixture, fault):
    """Real processes preserve acceptance after optional faults while rejecting failed persistence."""
    import subprocess
    import sys
    workspace, plugin, config = process_fixture
    provider = next((plugin / 'src').glob('*/__init__.py'))
    injections = {
        'display': '''
import ucagent.runtime.agent_view as views
original_display = views.runtime_agent_display
def display(host, task, *, final=False):
    """Fail display capture throughout managed shutdown, including the final heartbeat."""
    if host.agent.cfg.get_value('agent_run.role', None) == 'super' and host.snapshot()['instance'] == 'closing':
        raise OSError('fixture final display unavailable')
    return original_display(host, task, final=final)
views.runtime_agent_display = display
''',
        'trace': '''
from ucagent.core.multi_agent.super_agent.worker import WorkerSession
original_close = WorkerSession.close
def release():
    """Represent an unavailable optional trace exporter."""
    raise OSError('fixture trace unavailable')
def close(self):
    """Retain real tool/backend draining while failing optional trace release."""
    self._release_trace = release
    return original_close(self)
WorkerSession.close = close
''',
        'save': '''
from ucagent.core.multi_agent.super_agent.service import MultiAgentService
original_save = MultiAgentService.save_state
def save(self):
    """Fail required progress persistence only after business completion."""
    host = getattr(self.agent, 'runtime_host', None)
    if host and host.snapshot()['instance'] == 'closing':
        raise OSError('fixture final save unavailable')
    return original_save(self)
MultiAgentService.save_state = save
'''}
    provider.write_text(provider.read_text() + injections[fault])
    command = [sys.executable, str(ROOT / 'ucagent.py'), str(workspace), 'DUT', '--agent-mode', 'multi',
        '--override', 'multi.global.policy.application_selectors=' + json.dumps([str(plugin)]),
        '--config', str(config), '--application', 'multi-evidence:verify',
        '--exit-on-completion', '--no-embed-tools', '--no-history']
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=70)
    tasks = stored_records(workspace / '.ucagent/master_db/management.sqlite3', 'tasks')
    task = next(iter(tasks.values()))
    if fault == 'save':
        assert result.returncode != 0
        assert task['task_outcome'] == 'failed' and task['evidence_status'] == 'rejected'
        return
    assert result.returncode == 0, result.stdout[-8000:] + result.stderr[-4000:]
    assert task['task_outcome'] == 'succeeded' and task['evidence_status'] == 'accepted'
    assert task_summary(task)['status'] == 'succeeded'
    workers = stored_records(workspace / '.ucagent/master_db/management.sqlite3', 'workers')
    assert workers and all(row['status'] == 'verified' for row in workers.values())
    if fault == 'display':
        assert task['runtime_snapshot']['warnings'][0]['step'] == 'display'
    else:
        assert all(row['warnings'][0]['step'] == 'trace' for row in workers.values())

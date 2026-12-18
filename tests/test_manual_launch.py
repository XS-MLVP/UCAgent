"""Manual Web and CLI launches share task identity, preparation and queue semantics."""
from contextlib import ExitStack
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.preparation import prepare_launch
from ucagent.util.config import Config
from ucagent.util.project import read_project
from test_multi_launch import process_fixture


@pytest.fixture
def manual(process_fixture):
    root, plugin, config = process_fixture
    external = root.parent / 'external'
    external.mkdir()
    (external / 'DUT.v').write_text('module DUT; endmodule')
    (external / 'README.md').write_text('DUT requirements')
    cfg = Config({'applications': ['multi-evidence:verify'], 'launch': {'file_browser_roots': [str(external)], 'default_args': {
        'launch_mode': ['process'], 'mcp_server': True, 'loop': True}},
        'multi': {'global': {'policy': {'application_selectors': [str(plugin)],
            'allowed_workflows': ['multi-evidence:verify']}, 'launch_profiles': {'standard': {
                'super': {'agent': {'backend': {'key_name': 'fixture_multi'}}}}}}}})
    server = MasterApiServer(workspace=str(root), cfg=cfg, password='operator')
    with TestClient(server._app) as client:
        client.auth = ('', 'operator')
        yield server, client, external, plugin, config
    server.stop()


def submit(client, mode, **fields):
    roots = client.get('/api/launch/file-roots').json()['roots']
    root = next(item for item in roots if item['name'] == 'external')
    fields = {'source_root': root['id'], 'source_path': '', 'agent_mode': mode,
        'dut_name': 'DUT', 'workflow': 'multi-evidence:verify',
        'source_files': '["DUT.v","README.md"]',
        'source_categories': '{"DUT.v":"main_verilog","README.md":"requirement"}', **fields}
    response = client.post('/api/launch/start', data=fields)
    assert response.status_code == 200, response.text
    return response.json()['task']


def finish_preparation(server, task):
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[task['task_id']]
    job.thread.join(5)
    assert job.done.is_set() and job.error is None, job.error
    server._refresh_workflow_tasks()
    return Path(task['workspace_dir'])


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_manual_source_and_identity(manual, mode):
    server, client, external, _, _ = manual
    task = submit(client, mode, task_name='named', preparation='{"marker":"prepared"}')
    assert task['process_status'] == 'waiting'
    root = finish_preparation(server, task)
    assert root.name == 'task-1@DUT@multi-evidence@verify@named'
    assert read_project(root)['mode'] == ('single' if mode == 'single' else 'super')
    assert (root / 'DUT.v').is_file() and (root / 'README.md').is_file()
    assert (root / 'prepared.txt').read_text() == 'prepared'
    assert not (root / 'LocalDUT').exists()
    assert (external / 'DUT.v').read_text() == 'module DUT; endmodule'
    req = server._normalized_launch_request(server._get_task(task['task_id'])['waiting_request'])
    ws, prepared = server._validated_launch_context(req)
    assert prepared['workspace_dir'] == str(root)
    assert ws['task_id'] == task['task_id']


def test_cli_and_web_share_sequence(manual):
    server, client, external, plugin, config = manual
    first = submit(client, 'multi')
    finish_preparation(server, first)
    request = LaunchRequest(**parse_launch_options(get_args([server.workspace, 'DUT',
        '--source', str(external), '--application', 'multi-evidence:verify', '--config', str(config),
        '--override', 'plugin.search_paths=' + json.dumps([str(plugin)]), '--backend', 'blank',
        '--no-embed-tools', '--prepare-only', '--task-name', 'cli'])))
    with ExitStack() as cleanup:
        prepared, _, _ = prepare_launch(request, cleanup=cleanup)
    assert Path(prepared.workspace).name == 'task-2@DUT@multi-evidence@verify@cli'
    third = submit(client, 'single')
    assert third['task_id'] == 'task-3'


def test_source_roots_default_to_examples_and_allow_added_paths(manual, tmp_path):
    server, client, external, _, _ = manual
    roots = client.get('/api/launch/file-roots').json()['roots']
    assert Path(roots[0]['path']) == Path(__file__).resolve().parents[1] / 'examples'
    listing = client.get('/api/launch/files', params={'root_id': roots[0]['id']}).json()
    assert 'Adder' in [item['name'] for item in listing['dirs']]
    added = tmp_path / 'new-duts'
    added.mkdir()
    response = client.post('/api/launch/file-roots', json={'path': str(added)})
    assert response.status_code == 200
    row = response.json()['root']
    assert row['path'] == str(added)
    assert client.post('/api/launch/file-roots', json={'path': str(added)}).json()['root'] == row
    assert str(added) in {str(root) for root in server.workflow_source_roots()}
    for path in ['', str(added / 'missing'), str(external / 'DUT.v')]:
        assert client.post('/api/launch/file-roots', json={'path': path}).status_code == 400


def test_source_selection_rejects_escape_and_examples_root(manual, tmp_path):
    server, client, external, _, _ = manual
    roots = client.get('/api/launch/file-roots').json()['roots']
    fields = {'agent_mode': 'single', 'dut_name': 'DUT', 'workflow': 'multi-evidence:verify'}
    assert client.post('/api/launch/start', data={**fields, 'source_root': roots[0]['id'], 'source_path': ''}).status_code == 400
    outside = tmp_path / 'outside'
    outside.mkdir()
    (external / 'escape').symlink_to(outside, target_is_directory=True)
    root = next(item for item in roots if item['path'] == str(external))
    for path in ['../outside', 'escape']:
        assert client.post('/api/launch/start', data={**fields, 'source_root': root['id'], 'source_path': path}).status_code == 400
        assert client.get('/api/launch/files', params={'root_id': root['id'], 'path': path}).status_code == 403
    assert not list(server._tasks)


@pytest.mark.parametrize('mode', ['single', 'multi'])
def test_command_preview_reuses_builder_without_creating_tasks(manual, monkeypatch, mode):
    server, client, external, _, _ = manual
    roots = client.get('/api/launch/file-roots').json()['roots']
    root = next(item for item in roots if item['path'] == str(external))
    before = list(Path(server.workspace).iterdir())
    server.cfg.set_value('launch.default_args.workspace_base', {'process':'/tmp/launch-base','*':'/tmp/other-base'})
    calls = []
    original = server._build_ucagent_command
    def build(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)
    monkeypatch.setattr(server, '_build_ucagent_command', build)
    response = client.post('/api/launch/preview', json={'source_root': root['id'], 'source_path': '',
        'agent_mode': mode, 'dut_name': 'DUT', 'workflow': 'multi-evidence:verify',
        'backend': 'fixture_multi', 'master': 'host:1234 test-preview-key',
        'source_files': '["DUT.v","README.md"]',
        'source_categories': '{"DUT.v":"main_verilog","README.md":"requirement"}',
        'launch_options': '{"mcp_server":false,"loop":false}', 'env': '{"API_KEY":"test-preview-env"}'})
    assert response.status_code == 200, response.text
    command = response.json()['command']
    assert len(calls) == 1
    assert '--workspace-base /tmp/launch-base' in command
    assert calls[0]['client_id'] == '<client-id>'
    assert '<task-directory>' in command and '--application multi-evidence:verify' in command
    if mode == 'single':
        assert '--no-loop' in command and '--backend fixture_multi' in command
    else:
        context = calls[0]['launch_config']['overrides'][0]
        assert context['multi.super.agent.backend.key_name'] == 'fixture_multi'
        assert context['multi.super.launch.loop'] is False
    assert ('--internal-super' in command) == (mode == 'multi')
    assert 'test-preview-key' not in command and 'test-preview-env' not in command
    assert not list(server._tasks)
    assert list(Path(server.workspace).iterdir()) == before


def test_failed_preparation_retains_identity_and_error(manual):
    server, client, external, _, _ = manual
    task = submit(client, 'single')
    (external / 'DUT.v').write_text('changed')
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[task['task_id']]
    job.thread.join(5)
    server._refresh_workflow_tasks()
    row = server._get_task(task['task_id'])
    assert row['process_status'] == 'failed' and 'changed' in row['error']
    assert read_project(row['workspace_dir'])['task_id'] == task['task_id']


def test_form_keeps_advanced_options_and_secret_inheritance(manual, monkeypatch):
    server, client, _, _, _ = manual
    task = submit(client, 'single', launch_options='{"mcp_server":false,"loop":false}')
    req = server._get_task(task['task_id'])['waiting_request']
    assert req['mcp_server'] is False and req['loop'] is False
    from ucagent.runtime.agent_sessions import CONFIG_APPLICATION_SOURCES_ENV
    assert set(req['env']) == {CONFIG_APPLICATION_SOURCES_ENV}
    assert client.get('/api/launch/workflows').json()['workflows'][0]['workflow'] == 'multi-evidence:verify'
    assert client.get('/api/launch/workflows').json()['default_workflow'] == 'multi-evidence:verify'
    assert client.get('/api/launch/config').status_code == 200
    assert client.get('/api/workspace').status_code == 404


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_cancel_task_releases_reservation_and_preserves_source(manual, mode):
    """Cancel before preparation releases the reservation without touching DUT inputs."""
    server, client, source, _, _ = manual
    task = submit(client, mode)
    assert source.is_dir()
    response = client.delete(f"/api/task/{task['task_id']}")
    assert response.status_code == 200, response.text
    assert (source / "DUT.v").is_file()
    assert task["workspace_id"] not in server._workspaces
    assert not Path(task["workspace_dir"]).exists()


def test_cli_source_root_excludes_other_managed_tasks(tmp_path):
    """Copying from a management root must not import sibling task outputs or logs."""
    from types import SimpleNamespace
    from ucagent.runtime.task_workspaces import prepare_new_task
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "DUT.v").write_text("module DUT; endmodule")
    (root / "log").mkdir()
    (root / "log/old.log").write_text("old execution")
    (root / "global").mkdir()
    (root / "global/session.txt").write_text("global execution")
    workflow = SimpleNamespace(prepare_workspace=None, preparation_schema=None)
    options = dict(workspace_root=root, source=root, dut="DUT", workflow_ref="fixture:verify", workflow=workflow)
    first = prepare_new_task(**options)
    (first / "result.txt").write_text("old task result")
    second = prepare_new_task(**options)
    assert (second / "DUT.v").is_file()
    assert not (second / first.name).exists()
    assert not (second / "log").exists()
    assert not (second / "global").exists()
    assert read_project(second)["task_id"] == "task-2"


def test_manual_launch_copies_only_selected_files(manual):
    server, client, external, _, _ = manual
    (external / 'unused.txt').write_text('must not enter task workspace')
    task = submit(client, 'single', source_files='["DUT.v","README.md"]',
        source_categories='{"DUT.v":"main_verilog","README.md":"requirement"}')
    root = finish_preparation(server, task)
    assert {'DUT.v', 'README.md'} <= {path.name for path in root.rglob('*') if path.is_file()}
    assert 'unused.txt' not in {path.name for path in root.rglob('*') if path.is_file()}
    assert (external / 'unused.txt').is_file()


@pytest.mark.parametrize(('source_files', 'source_categories', 'message'), [
    ('[]', '{}', 'Select at least one'),
    ('["DUT.v"]', '{"DUT.v":"main_verilog"}', 'Verification Needs'),
    ('["../outside.v","README.md"]', '{"../outside.v":"main_verilog","README.md":"requirement"}', 'Invalid selected'),
])
def test_manual_launch_requires_valid_rtl_and_requirement_files(manual, source_files, source_categories, message):
    server, client, external, _, _ = manual
    roots = client.get('/api/launch/file-roots').json()['roots']
    root = next(item for item in roots if item['path'] == str(external))
    response = client.post('/api/launch/start', data={'source_root': root['id'], 'source_path': '',
        'agent_mode': 'single', 'dut_name': 'DUT', 'workflow': 'multi-evidence:verify',
        'source_files': source_files, 'source_categories': source_categories})
    assert response.status_code == 400
    assert message in response.text


def test_selected_inputs_preserve_subdirectories_and_ignore_unselected_sources(manual):
    server, client, external, _, _ = manual
    include = external / 'include'
    include.mkdir()
    (include / 'defs.vh').write_text('`define WIDTH 8')
    (external / 'unselected-link').symlink_to(external.parent, target_is_directory=True)
    task = submit(client, 'single', source_files='["DUT.v","README.md","include/defs.vh"]',
        source_categories='{"DUT.v":"main_verilog","README.md":"requirement","include/defs.vh":"rtl_extra"}')
    (external / 'unselected.txt').write_text('added after submission')
    root = finish_preparation(server, task)
    assert (root / 'include/defs.vh').read_text() == '`define WIDTH 8'
    assert not (root / 'unselected-link').exists()
    assert not (root / 'unselected.txt').exists()


def test_upload_files_flow_through_managed_preparation_and_are_removed(manual):
    server, client, _, _, _ = manual
    response = client.post('/api/launch/upload', files=[
        ('files', ('DUT.v', b'module DUT; endmodule', 'text/plain')),
        ('files', ('README.md', b'DUT requirements', 'text/markdown')),
    ])
    assert response.status_code == 200, response.text
    uploaded = response.json()
    source = Path(uploaded['root']['path'])
    assert (source / 'DUT.v').is_file() and (source / 'README.md').is_file()
    task = submit(client, 'single', source_root=uploaded['root']['id'], source_path='',
        source_files='["DUT.v","README.md"]',
        source_categories='{"DUT.v":"main_verilog","README.md":"requirement"}', upload_id=uploaded['upload_id'])
    task_root = finish_preparation(server, task)
    assert (task_root / 'DUT.v').is_file() and (task_root / 'README.md').is_file()
    assert not source.exists()


def test_yaml_application_resolves_fields_and_files_relative_to_yaml(manual):
    server, client, external, _, _ = manual
    (external / 'launch.yaml').write_text('''
dut_name: DUT
task_name: from-yaml
files:
  main_rtl: DUT.v
  requirement: README.md
''')
    root = next(item for item in client.get('/api/launch/file-roots').json()['roots'] if item['path'] == str(external))
    response = client.post('/api/launch/apply-yaml', json={'root_id': root['id'], 'path': 'launch.yaml'})
    assert response.status_code == 200, response.text
    spec = response.json()
    assert spec['fields'] == {'task_name': 'from-yaml', 'dut_name': 'DUT'}
    assert spec['source_path'] == ''
    assert spec['source_files'] == ['DUT.v', 'README.md']
    assert spec['source_categories'] == {'DUT.v': 'main_verilog', 'README.md': 'requirement'}
    task = submit(client, 'single', source_root=root['id'], source_path=spec['source_path'],
        dut_name=spec['fields']['dut_name'], task_name=spec['fields']['task_name'],
        source_files=json.dumps(spec['source_files']), source_categories=json.dumps(spec['source_categories']))
    assert Path(task['workspace_dir']).name.endswith('@from-yaml')


def test_yaml_application_rejects_paths_outside_the_yaml_directory(manual, tmp_path):
    _, client, external, _, _ = manual
    (external / 'launch.yaml').write_text('files:\n  main_rtl: ../outside.v\n')
    roots = client.get('/api/launch/file-roots').json()['roots']
    root = next(item for item in roots if item['path'] == str(external))
    response = client.post('/api/launch/apply-yaml', json={'root_id': root['id'], 'path': 'launch.yaml'})
    assert response.status_code == 400
    assert 'stay within the selected source root' in response.text

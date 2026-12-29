"""Manual Web and CLI launches share task identity, preparation and queue semantics."""
from hashlib import sha256
import json
import os
import re
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.interfaces.server.api_master.server import MasterApiServer
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.submission import _local_request
from ucagent.util.config import Config
from ucagent.util.workspace_identity import read_workspace_identity
from test_multi_launch import process_fixture


@pytest.fixture
def manual(process_fixture):
    root, plugin, config = process_fixture
    configs = root.parent / "configs"
    configs.mkdir()
    (configs / "task.yaml").write_bytes(config.read_bytes())
    config = configs / "task.yaml"
    external = root.parent / 'external'
    external.mkdir()
    (external / 'DUT.v').write_text('module DUT; endmodule')
    (external / 'README.md').write_text('DUT requirements')
    cfg = Config({'applications': ['multi-evidence:verify'], 'management': {'file_browser_roots': [str(external), str(configs)], 'web': {'services': {'mcp': {'mode': 'full'}}}, 'task_defaults': {'single': {'execution': {'loop': True}}}, 'catalog': {'application_selectors': [str(plugin)], 'allowed_workflows': ['multi-evidence:verify']}, 'profiles': {'standard': {}}}, 'deployment': {'launch_mode': ['process']}})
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
    assert read_workspace_identity(root)['agent_mode'] == mode
    assert (root / 'DUT.v').is_file() and (root / 'README.md').is_file()
    assert (root / 'prepared.txt').read_text() == 'prepared'
    assert not (root / 'LocalDUT').exists()
    assert (external / 'DUT.v').read_text() == 'module DUT; endmodule'
    req = server._normalized_launch_request(server._get_task(task['task_id'])['waiting_request'])
    ws, prepared = server._validated_launch_context(req)
    assert prepared['workspace_dir'] == str(root)
    assert ws['task_id'] == task['task_id']


def test_manual_multi_preserves_super_launch_defaults(manual):
    """Omitting form options must not clear the child workflow's launch settings."""
    from ucagent.core.task.profiles import WorkflowLaunchProfile

    server, client, *_ = manual
    task = submit(client, "multi")
    req = server._get_task(task["task_id"])["waiting_request"]
    overrides = WorkflowLaunchProfile.model_validate(req["profile"]).config_overrides("multi")
    assert not any(key.startswith("multi.super.execution") for key in overrides)

    server.cfg.set_value("management.profiles.standard.super.execution.exit_on_completion", True)
    task = submit(client, "multi", launch_options='{"loop":false}')
    req = server._get_task(task["task_id"])["waiting_request"]
    overrides = WorkflowLaunchProfile.model_validate(req["profile"]).config_overrides("multi")
    assert overrides["multi.super.execution.loop"] is False
    assert overrides["multi.super.execution.exit_on_completion"] is True


def test_cli_and_web_share_sequence(manual):
    server, client, external, plugin, config = manual
    first = submit(client, 'multi')
    finish_preparation(server, first)
    args = get_args(['run', str(external), '--root', server.workspace, '--dut', 'DUT', '--app', 'multi-evidence:verify', '--config', str(config),
        '--override', 'plugin.search_paths=' + json.dumps([str(plugin)]), '--backend', 'langchain',
        '--embed-tools', 'off', '--name', 'cli'])
    request = LaunchRequest(**parse_launch_options(args))
    root, payload, existing, _ = _local_request(request, args)
    assert root == Path(server.workspace) and existing is None
    second = server.management.submit(server._normalized_launch_request(payload), local_source=True)
    assert Path(second["workspace_dir"]).name == 'task-2@DUT@multi-evidence@verify@cli'
    assert second["submission_source"] == "cli" and second["waiting_request"]["task_name"] == "cli"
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
    server, client, external, _, config = manual
    roots = client.get('/api/launch/file-roots').json()['roots']
    root = next(item for item in roots if item['path'] == str(external))
    before = list(Path(server.workspace).iterdir())
    server.cfg.set_value('deployment.workspace_base', {'process':'/tmp/launch-base','*':'/tmp/other-base'})
    calls = []
    original = server._build_ucagent_command
    def build(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)
    monkeypatch.setattr(server, '_build_ucagent_command', build)
    response = client.post('/api/launch/preview', json={'source_root': root['id'], 'source_path': '',
        'agent_mode': mode, 'dut_name': 'DUT', 'workflow': 'multi-evidence:verify',
        'backend': 'fixture_multi', 'config': str(config), 'master': 'host:1234 test-preview-key',
        'source_files': '["DUT.v","README.md"]',
        'source_categories': '{"DUT.v":"main_verilog","README.md":"requirement"}',
        'launch_options': '{"mcp_server":false,"loop":false}', 'env': '{"API_KEY":"test-preview-env"}'})
    assert response.status_code == 200, response.text
    command = response.json()['command']
    assert len(calls) == 1
    assert calls[0]['workspace_base'] == '/tmp/launch-base'
    assert '--extract-dir' not in command
    archive, _ = original({**calls[0], 'use_zip_workspace': True}, {
        'workspace_dir': str(external), 'dut_name': 'DUT'}, {'host': '127.0.0.1', 'port': 8801, 'password': ''})
    assert archive[archive.index('--extract-dir') + 1] == '/tmp/launch-base'
    assert calls[0]['client_id'] == '<client-id>'
    assert '<task-directory>' in command and '--app multi-evidence:verify' in command
    if mode == 'single':
        assert '--no-loop' in command and '--backend fixture_multi' in command
    else:
        context = calls[0]['launch_config']['overrides'][0]
        assert context['multi.super.agent.backend.key_name'] == 'fixture_multi'
        assert context['multi.super.execution.loop'] is False
    assert ('--internal-super' in command) == (mode == 'multi')
    assert 'host:1234' not in command
    assert calls[0].get('master', '').startswith('host:1234') == (mode == 'single')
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
    assert read_workspace_identity(row['workspace_dir'])['task_id'] == task['task_id']
    actions = client.get(f"/api/task/{task['task_id']}").json()["task"]["actions"]
    assert actions["retry_preparation"] and "resume" not in actions


def test_form_keeps_advanced_options_and_secret_inheritance(manual, monkeypatch):
    server, client, _, _, _ = manual
    task = submit(client, 'single', launch_options='{"mcp_server":false,"loop":false}')
    req = server._get_task(task['task_id'])['waiting_request']
    assert req['mcp_server'] is False and req['loop'] is False
    from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
    assert set(req['env']) == {CONFIG_APPLICATION_SOURCES_ENV}
    assert client.get('/api/launch/workflows').json()['workflows'][0]['workflow'] == 'multi-evidence:verify'
    assert client.get('/api/launch/workflows').json()['default_workflow'] == 'multi-evidence:verify'
    response = client.get('/api/launch/config')
    assert response.status_code == 200
    assert set(response.json()["task_options"]) == {
        "interaction_mode", "force_todo", "use_todo_tools", "loop", "loop_msg", "embed_tools",
        "exit_on_completion", "stream_output", "human", "tui", "web_console", "web_terminal",
        "mcp_server", "mcp_server_no_file_tools", "mcp_server_host", "mcp_server_port",
        "log", "log_file", "msg_file", "template_cfg_override", "use_skill", "extra_skill_path",
        "seed", "sys_tips", "ex_tools", "no_write", "gen_instruct_file", "append_py_path",
        "ref", "skip", "unskip", "enable_context_manage_tools", "extra_args",
    }
    assert client.get('/api/workspace').status_code == 404


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_cancel_task_releases_reservation_and_preserves_source(manual, mode):
    """Cancel before preparation releases the reservation without touching DUT inputs."""
    server, client, source, _, _ = manual
    task = submit(client, mode)
    assert source.is_dir()
    response = client.post(f"/api/task/{task['task_id']}/cancel", json={"expected_client_id": task["client_id"]})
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
    assert read_workspace_identity(second)["task_id"] == "task-2"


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


@pytest.mark.parametrize("name", ["Adder", "ALU754", "FSM", "Mux"])
def test_bundled_manifests_resolve_current_workflow_inputs(manual, name):
    """Every shipped launch manifest must resolve its source files and preview successfully."""
    server, client, *_ = manual
    server.cfg.set_value("management.catalog.application_selectors", ["toffee-ut"])
    server.cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:ut"])
    source = Path(__file__).resolve().parents[1] / "examples" / name
    root = server._add_launch_root(str(source))
    data = server._manual_apply_yaml(root["id"], "launch.yaml")
    assert data["fields"]["dut_name"] == name
    assert data["source_categories"][name + ".v"] == "main_verilog"
    assert data["source_categories"]["README.md"] == "requirement"
    fields = dict(data["fields"], source_root=root["id"], source_path=data["source_path"],
                  workflow="toffee-ut:ut", agent_mode="single", source_files=data["source_files"],
                  source_categories=data["source_categories"])
    response = client.post("/api/launch/preview", json=fields)
    assert response.status_code == 200, response.text
    assert not server._tasks


def test_operator_required_environment_applies_before_preview_and_submission(manual, monkeypatch):
    """Validate explicit requirements on the server even when the browser omits a row."""
    server, client, source, *_ = manual
    monkeypatch.delenv("TEAM_JOB", raising=False)
    monkeypatch.delenv("TEAM_OPTIONAL", raising=False)
    server.cfg.set_value("deployment.default_env", ["TEAM_JOB", {"TEAM_OPTIONAL": "$TEAM_OPTIONAL"}])
    fields = {"source_root": server._add_launch_root(str(source))["id"], "agent_mode": "single",
              "dut_name": "DUT", "workflow": "multi-evidence:verify",
              "source_files": ["DUT.v", "README.md"],
              "source_categories": {"DUT.v": "main_verilog", "README.md": "requirement"}}
    form = {key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in fields.items()}
    for endpoint, payload in (("preview", {"json": fields}), ("start", {"data": form})):
        response = client.post("/api/launch/" + endpoint, **payload)
        assert response.status_code == 400 and "TEAM_JOB" in response.text
    assert not server._tasks and not server._workspaces
    assert client.post("/api/launch/preview", json={**fields, "env": {"TEAM_JOB": "set"}}).status_code == 200
    monkeypatch.setenv("TEAM_JOB", "configured")
    assert client.post("/api/launch/preview", json=fields).status_code == 200


def test_preview_and_backend_lookup_accept_json_values(manual):
    """JSON clients and the browser form must resolve identical preview commands."""
    server, client, source, *_ = manual
    root = server._add_launch_root(str(source))
    fields = {"source_root": root["id"], "source_path": "", "workflow": "multi-evidence:verify",
              "agent_mode": "single", "dut_name": "DUT"}
    structured = {"source_files": ["DUT.v", "README.md"],
                  "source_categories": {"DUT.v": "main_verilog", "README.md": "requirement"},
                  "launch_options": {"loop": False}, "env": {"EXAMPLE": "value"}, "inputs": {},
                  "workflow_settings": {"skill.enabled": False}, "preparation": {"marker": "custom"}}
    for endpoint in ("backends", "preview"):
        url = "/api/launch/" + endpoint
        native = client.post(url, json={**fields, **structured})
        encoded = client.post(url, json={**fields, **{k: json.dumps(v) for k, v in structured.items()}})
        assert native.status_code == encoded.status_code == 200, native.text
        assert native.json() == encoded.json()
    assert not server._tasks and not server._workspaces


@pytest.mark.parametrize("field,invalid", [
    ("launch_options", []), ("env", None), ("inputs", False), ("preparation", 3), ("workflow_settings", "{"),
    ("source_files", {}), ("source_categories", []), ("config", {}), ("dut_name", 42),
    ("env", {"NAME": None}), ("env", {"INVALID=NAME": "value"}), ("env", {"NAME": "bad\0value"}),
    ("launch_options", {"extra_args": True}), ("launch_options", {"loop": "false"}),
])
def test_launch_preview_rejects_mistyped_fields_before_admission(manual, field, invalid):
    """Identify malformed fields without allocating task IDs or workspaces."""
    server, client, source, *_ = manual
    root = server._add_launch_root(str(source))
    fields = {"source_root": root["id"], "agent_mode": "single", "dut_name": "DUT",
              "workflow": "multi-evidence:verify", "source_files": ["DUT.v", "README.md"],
              "source_categories": {"DUT.v": "main_verilog", "README.md": "requirement"}, field: invalid}
    response = client.post("/api/launch/preview", json=fields)
    assert response.status_code == 400 and field in response.text
    assert not server._tasks and not server._workspaces


def test_yaml_application_resolves_fields_and_files_relative_to_yaml(manual):
    server, client, external, _, _ = manual
    (external / 'launch.yaml').write_text('''
dut: DUT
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


def upload_dut(client, value):
    """Upload same-named files whose contents identify the selected submission."""
    response = client.post("/api/launch/upload", files=[
        ("files", ("DUT.v", value)), ("files", ("README.md", b"doc-" + value))])
    assert response.status_code == 200
    data = response.json()
    return {"source_root": data["root"]["id"], "upload_id": data["upload_id"]}, Path(data["root"]["path"])


def test_upload_claim_is_unique_and_bound_to_bytes(manual):
    """Removal of an earlier root must not alias another upload or allow a second claim."""
    server, client, *_ = manual
    a, first = upload_dut(client, b"A")
    b, second = upload_dut(client, b"B")
    task = submit(client, "single", **a)
    with pytest.raises(KeyError):
        server._manual_launch_source(a)
    finish_preparation(server, task)
    assert not first.exists()
    server._get_task(task["task_id"])["process_status"] = "stopped"
    c, third = upload_dut(client, b"C")
    assert len({item["source_root"] for item in (a, b, c)}) == 3
    with pytest.raises(ValueError, match="do not match"):
        server._manual_launch_source({**c, "upload_id": b["upload_id"]})
    target = finish_preparation(server, submit(client, "single", **c))
    assert (target / "DUT.v").read_bytes() == b"C"
    assert (target / "README.md").read_bytes() == b"doc-C"
    assert second.exists() and not third.exists()


def test_upload_failure_retry_and_stale_delete(manual, monkeypatch):
    """Keep failed inputs and fence a replacement against the previous page's delayed DELETE."""
    server, client, *_ = manual
    fields, source = upload_dut(client, b"A")
    task = submit(client, "single", **fields)
    key = task["task_id"]
    (source / "DUT.v").write_bytes(b"changed")
    server._dispatch_waiting_tasks()
    server._preparation_jobs[key].thread.join(5)
    server._refresh_workflow_tasks()
    assert (source / "DUT.v").exists()
    assert client.get(f"/api/task/{key}/logs").json()["preparation"]
    assert not server._relaunch_status(task_id=key)["can_relaunch"]
    (source / "DUT.v").write_bytes(b"A")
    from ucagent.util.persistence import DirectoryLease
    body = {"task_id": key, "retry_preparation": True, "expected_client_id": task["client_id"]}
    partial = Path(task["workspace_dir"])
    lease = DirectoryLease(partial / ".ucagent/controller.lock")
    try:
        response = client.post("/api/relaunch", json=body)
        assert response.status_code == 409 and "active controller" in response.text
        assert server._get_task(key)["client_id"] == task["client_id"]
        assert read_workspace_identity(partial)["prepared"] is False
    finally:
        lease.close()
    retry = server._run_relaunch(body)
    assert client.delete(f"/api/task/{key}", params={"expected_client_id": task["client_id"], "permanent": True}).status_code == 409
    assert server._get_task(key)["client_id"] == retry["client_id"]
    finish_preparation(server, retry)
    assert not source.exists()
    assert client.post(f"/api/task/{key}/cancel", json={"expected_client_id": retry["client_id"]}).is_success


def test_cleanup_failure_does_not_block_other_preparations(manual, monkeypatch, caplog):
    """An OS error after successful copying must not strand another completed job."""
    server, client, *_ = manual
    fields, source = upload_dut(client, b"first")
    first = submit(client, "single", **fields)
    second = submit(client, "single")
    server._dispatch_waiting_tasks()
    for job in server._preparation_jobs.values():
        job.thread.join(5)
    with monkeypatch.context() as patch:
        def deny(path):
            """Simulate an inaccessible temporary directory after copying."""
            raise PermissionError(path)
        patch.setattr("ucagent.interfaces.server.api_master.manual_launch.shutil.rmtree", deny)
        server._refresh_workflow_tasks()
    assert not server._preparation_jobs and source.exists()
    assert "Cannot release upload" in caplog.text
    for task in (first, second):
        assert server._get_workspace(task["workspace_id"])["workflow_preparation"]["status"] == "ready"


def test_manual_invalid_preparation_fails_before_reservation(manual):
    """Preview and start reject unknown options without reserving a name."""
    server, client, external, *_ = manual
    fields = {"source_root": server._add_launch_root(str(external))["id"], "agent_mode": "single",
              "workflow": "multi-evidence:verify", "task_name": "valid", "dut_name": "DUT",
              "source_files": '["DUT.v","README.md"]', "preparation": '{"invalid": true}',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    assert client.post("/api/launch/preview", json=fields).status_code == 400
    assert client.post("/api/launch/start", data=fields).status_code == 400
    assert not server._workspaces and not server._tasks
    assert submit(client, "single", task_name="valid")["task_id"] == "task-1"


def test_manual_policy_and_single_counts(manual):
    """Use root policy for Web Supers and task paths for externally sourced Singles."""
    server, client, *_ = manual
    server.cfg.set_value("management.max_parallel_supers", 3)
    server.cfg.set_value("management.resources", {"simulator": 1})
    server.cfg.set_value("management.profiles.standard.resources", ["simulator"])
    task = submit(client, "multi")
    req = server._get_task(task["task_id"])["waiting_request"]
    assert req["execution_policy"]["max_parallel_supers"] == 3
    assert server.management.capacity(req)
    single = submit(client, "single")
    row = server._get_task(single["task_id"])
    server._merge_task_agent_runtime_info(row, {"id": single["client_id"], "extra": {"runtime": {"execution": "waiting_human"}}})
    server._save_db()
    assert server.store.active_counts([server.workspace], []) == {"active": 1, "waiting_human": 1}


@pytest.mark.parametrize("app,workflow", [("Formal", "formal:formal"), ("ToffeeUT", "toffee-ut:ut")])
def test_nested_yaml_stages_only_selected_inputs(manual, app, workflow):
    """Resolve a sibling config once, ignoring unrelated layouts through plugin staging."""
    server, client, source, *_ = manual
    plugin = Path(__file__).resolve().parents[1] / "ucagent/applications" / app
    server.cfg.set_value("management.catalog.application_selectors", [str(plugin)])
    server.cfg.set_value("management.catalog.allowed_workflows", [workflow])
    root = server._add_launch_root(str(source))
    demo = source / "demo"
    (demo / "DUT_RTL").mkdir(parents=True)
    (demo / "DUT_RTL/DUT.v").write_text("wrong")
    (demo / "DUT.v").write_text("module DUT; endmodule")
    (demo / "README.md").write_text("selected")
    (demo / "knobs.yaml").write_text("vmanager:\n  checker_repeat_failures: 7\n")
    (demo / "task.yaml").write_text("dut: DUT\nconfig: knobs.yaml\nfiles:\n  main_rtl: DUT.v\n  requirement: README.md\n")
    data = server._manual_apply_yaml(root["id"], "demo/task.yaml")
    assert data["source_path"] == "demo" and data["fields"]["config"] == "knobs.yaml"
    task = submit(client, "single", **data["fields"], workflow=workflow, source_root=root["id"],
                  source_path=data["source_path"], source_files=json.dumps(data["source_files"]),
                  source_categories=json.dumps(data["source_categories"]))
    target = finish_preparation(server, task) / "DUT"
    assert (target / "DUT.v").read_text() == "module DUT; endmodule"
    assert (target / "README.md").read_text() == "selected"
    req = server._get_task(task["task_id"])["waiting_request"]
    assert server._normalized_launch_request(req)["config"] == str(target / "knobs.yaml")
    (target / "knobs.yaml").unlink()
    with pytest.raises(ValueError, match="configuration is missing"):
        server._normalized_launch_request(req)


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_launch_checks_the_effective_backend_before_allocation(manual, mode):
    """Validate inherited names but let a valid explicit backend replace a broken default."""
    server, client, source, *_ = manual
    if mode == "single":
        server.cfg.set_value("management.task_config", str(Path(server.workspace) / "config.yaml"))
        (Path(server.workspace) / "config.yaml").write_text("single: {agent: {backend: {key_name: missing}}}")
    else:
        server.cfg.set_value("management.profiles.standard.super.agent.backend.key_name", "missing")
    fields = {"agent_mode": mode, "workflow": "multi-evidence:verify", "dut_name": "DUT",
              "source_root": server._add_launch_root(str(source))["id"], "source_path": "",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    for response in (client.post("/api/launch/preview", json=fields), client.post("/api/launch/start", data=fields)):
        assert response.status_code == 400 and "Unknown backend 'missing'" in response.text
    assert not server._tasks and not server._workspaces
    fields["backend"] = "opencode"
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    assert client.post("/api/launch/start", data=fields).json()["task"]["task_id"] == "task-1"


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_toffee_launch_checks_staged_config_before_allocation(manual, mode):
    """Check paths against copied inputs, including misc files and excluding unselected siblings."""
    server, client, source, *_ = manual
    server.cfg.set_value("management.catalog.application_selectors", ["toffee-ut"])
    server.cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:ut"])
    (source / "src").mkdir()
    (source / "src/DUT.v").write_text("module DUT; endmodule")
    (source / "src/ignored.v").write_text("unselected")
    (source / "DUT").mkdir()
    (source / "DUT/DUT.v").write_text("unrelated")
    (source / "needs.md").write_text("requirements")
    categories = {"src/DUT.v": "main_verilog", "needs.md": "requirement",
                  "DUT/DUT.v": "misc", "README.md": "misc"}
    fields = {"source_root": server._add_launch_root(str(source))["id"], "source_path": "",
              "agent_mode": mode, "workflow": "toffee-ut:ut", "dut_name": "DUT",
              "source_files": json.dumps(list(categories)), "source_categories": json.dumps(categories)}
    config = Path(server.workspace) / "config.yaml"
    server.cfg.set_value("management.task_config", str(config))
    for key, value, error in (("ut_workers", 0, "ut_workers"),
                              ("ut_timeout", 3601, "ut_timeout"),
                              ("ut_document_mode", "unknown-mode", "ut_document_mode"),
                              ("ut_task_stages", ["unknown-stage"], "ut_task"),
                              ("ut_run_seed", -1, "ut_run_seed"),
                              ("ut_reference_model", 1, "ut_reference_model"),
                              ("ut_rtl_dirs", ["DUT"], "ut_rtl_dirs"),
                              ("ut_rtl_dirs", ["."], "ut_rtl_dirs"),
                              ("ut_documents", ["README.md"], "ut_documents"),
                              ("ut_documents", ["needs.md", "missing.md"], "ut_documents"),
                              ("ut_native_build_recipe", {"source_file": "DUT/DUT.v"}, "Main RTL")):
        config.write_text(json.dumps({"runtime_options": {"ut_task": "Inspect DUT", key: value}}))
        preview = client.post("/api/launch/preview", json=fields)
        start = client.post("/api/launch/start", data=fields)
        assert preview.status_code == start.status_code == 400
        assert preview.json()["detail"] == start.json()["detail"] and error in start.text
    assert not server._tasks and not server._workspaces
    (config.parent / "paths.yaml").write_text("sources: [src]\n")
    config.write_text(json.dumps({"runtime_options": {
        "ut_rtl_dirs": "$(ref: paths.yaml::sources)", "ut_documents": ["needs.md"],
        "ut_native_build_recipe": {"source_file": "src/{DUT}.v"}}}))
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    task = client.post("/api/launch/start", data=fields).json()["task"]
    assert task["task_id"] == "task-1"
    root = finish_preparation(server, task)
    assert (root / "src/DUT.v").is_file() and not (root / "src/ignored.v").exists()


@pytest.mark.parametrize("app,workflow,manifest", [
    ("ToffeeUT", "toffee-ut:ut", "toffee_ut_launch_inputs.json"),
    ("Formal", "formal:formal", "formal_inputs.json"),
])
@pytest.mark.parametrize("mode", ["single", "multi"])
def test_missing_launch_selection_never_discovers_misc_sources(manual, app, workflow, manifest, mode):
    """Losing Web labels before the first inspection must stop both initial load and resume."""
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.core.plugins import load_plugin

    server, client, source, *_ = manual
    plugin = str(Path(__file__).resolve().parents[1] / "ucagent/applications" / app)
    server.cfg.set_value("management.catalog.application_selectors", [plugin])
    server.cfg.set_value("management.catalog.allowed_workflows", [workflow])
    (source / "src").mkdir()
    (source / "src/DUT.v").write_text("module DUT(input i, output o); assign o = i; endmodule")
    (source / "needs.md").write_text("selected")
    categories = {"src/DUT.v": "main_verilog", "needs.md": "requirement", "DUT.v": "misc", "README.md": "misc"}
    task = submit(client, mode, workflow=workflow, source_files=json.dumps(list(categories)),
                  source_categories=json.dumps(categories))
    workspace = finish_preparation(server, task)
    path = workspace / ".ucagent" / manifest
    original = path.read_bytes()
    settings = dict(plugins=[load_plugin(plugin)], applications=[workflow])
    path.unlink()
    with pytest.raises(ValueError, match=manifest):
        resolve_task_configuration(str(workspace), "DUT", **settings)
    path.write_bytes(original)
    resolved = resolve_task_configuration(str(workspace), "DUT", **settings)
    if app == "ToffeeUT":
        assert resolved.cfg.runtime_options.ut_rtl_dirs == ["DUT/src/DUT.v"]
        assert resolved.cfg.runtime_options.ut_documents == ["DUT/needs.md"]
    path.unlink()
    with pytest.raises(ValueError, match=manifest):
        resolve_task_configuration(str(workspace), "DUT", **settings)


def test_duplicate_submission_and_monitor_progress(manual, monkeypatch):
    """Simultaneous form submissions claim once and unrelated jobs still reach dispatch."""
    from concurrent.futures import ThreadPoolExecutor
    import threading

    server, client, *_ = manual
    upload, path = upload_dut(client, b"payload")
    fields = {**upload, "agent_mode": "single", "dut_name": "DUT", "workflow": "multi-evidence:verify",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    assert all(root["id"] != upload["source_root"] for root in client.get("/api/launch/file-roots").json()["roots"])
    assert client.post("/api/launch/start", data={**fields, "upload_id": ""}).status_code == 400
    direct = server._manual_launch_request(fields)
    direct.pop("upload_root")
    assert client.post("/api/tasks", json=direct).status_code == 400
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: client.post("/api/launch/start", data={**fields, "task_name": name}),
                                ("left", "right")))
    assert sorted(response.status_code for response in results) == [200, 400]
    first = next(response.json()["task"] for response in results if response.is_success)
    second = submit(client, "single", task_name="unrelated")
    received = set()
    done = threading.Event()

    def dispatch(req, ws, prepared):
        """Observe real scheduler dispatch without invoking the model backend."""
        task = server._get_task(req["task_id"])
        task.update(process_status="stopped", task_outcome="cancelled")
        received.add(task["task_id"])
        if len(received) == 2:
            done.set()
        return task

    monkeypatch.setattr(server, "_launch_validated_task", dispatch)
    monkeypatch.setattr(server, "MONITOR_INTERVAL", .03)
    monkeypatch.setattr(server, "host", "127.0.0.1")
    monkeypatch.setattr(server, "port", 0)
    monkeypatch.setattr(server, "sock", None)
    assert server.start()[0]
    assert done.wait(10) and server.is_ready
    assert received == {first["task_id"], second["task_id"]}
    assert not path.exists()
    assert (Path(first["workspace_dir"]) / "DUT.v").read_bytes() == b"payload"


def test_cancel_before_preparation_keeps_retry_bound_to_source(manual):
    """A stale client, missing client or new source must not consume the queued upload."""
    server, client, external, *_ = manual
    fields, source = upload_dut(client, b"original")
    task = submit(client, "single", **fields)
    key = task["task_id"]
    expected = {"expected_client_id": task["client_id"]}
    assert client.post(f"/api/task/{key}/stop", json=expected).is_success
    assert server._get_task(key)["preparation_failure"]["phase"] == "queued"
    retry = {"workspace_id": task["workspace_id"], "retry_preparation": True}
    assert client.post("/api/relaunch", json=retry).status_code == 409
    assert client.post("/api/relaunch", json={**retry, **expected, "source_workspace": str(external)}).status_code == 400
    assert source.exists()
    response = client.post("/api/relaunch", json={**retry, **expected})
    assert response.is_success, response.text
    new = response.json()["task"]
    assert new["task_id"] == key and new["client_id"] != task["client_id"]
    assert (finish_preparation(server, new) / "DUT.v").read_bytes() == b"original"


def test_stop_after_worker_commit_keeps_ready_workspace(manual, monkeypatch):
    """A late stop must neither restart execution nor invalidate completed preparation."""
    server, client, *_ = manual
    fields, source = upload_dut(client, b"ready")
    task = submit(client, "single", **fields)
    key = task["task_id"]
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[key]
    job.thread.join(5)
    assert job.done.is_set() and not job.error
    expected = {"expected_client_id": task["client_id"]}
    assert client.post(f"/api/task/{key}/stop", json=expected).is_success
    server._refresh_workflow_tasks()
    assert server._get_task(key)["process_status"] == "stopped"
    assert server._get_workspace(task["workspace_id"])["workflow_preparation"]["status"] == "ready"
    assert read_workspace_identity(task["workspace_dir"])["prepared"] and not source.exists()
    saved = server._get_task(key)["cli_args_structured"]
    saved.update(web_terminal="127.0.0.1:12345", service_requests={"web_terminal": True})
    monkeypatch.setattr(server, "_launch_validated_task", server._enqueue_waiting_task)
    reopened = server._run_relaunch({"task_id": key, **expected})
    assert reopened["client_id"] != task["client_id"]
    assert reopened["waiting_request"]["web_terminal"] is True
    assert reopened["workspace_dir"] == task["workspace_dir"]


def test_shutdown_releases_only_unclaimed_uploads(manual):
    """Unsubmitted uploads expire at shutdown, queued submissions retain their files."""
    server, client, *_ = manual
    fields, claimed = upload_dut(client, b"claimed")
    submit(client, "single", **fields)
    _, unclaimed = upload_dut(client, b"unclaimed")
    assert server.stop()[0]
    assert (claimed / "DUT.v").read_bytes() == b"claimed" and not unclaimed.exists()


def test_web_multi_dispatch_failure_shows_error_without_log_files(manual, monkeypatch):
    """Keep validation failures visible when dispatch ends before starting a Super."""
    server, client, *_ = manual
    task = submit(client, "multi")
    finish_preparation(server, task)

    def fail_validation(req):
        """Reject the request before any process or log file exists."""
        raise ValueError("Invalid staged configuration")

    monkeypatch.setattr(server, "_validated_launch_context", fail_validation)
    server._dispatch_waiting_tasks()
    key = task["task_id"]
    assert server._get_task(key)["process_status"] == "failed"
    assert "Invalid staged configuration" in client.get(f"/api/task/{key}/logs").json()["stderr"]


def test_web_multi_resume_checks_staged_configuration(manual, monkeypatch):
    """Bind business settings to the selected staged config before replacing an execution."""
    server, client, source, *_ = manual
    monkeypatch.delenv("WORKERS", raising=False)
    settings = "evidence:\n  workers: $(WORKERS: 7)\n"
    (source / "knobs.yaml").write_text(settings)
    task = submit(client, "multi", config="knobs.yaml", source_files='["DUT.v","README.md","knobs.yaml"]',
                  source_categories='{"DUT.v":"main_verilog","README.md":"requirement","knobs.yaml":"config"}')
    root = finish_preparation(server, task)
    key = task["task_id"]
    monkeypatch.setattr(server, "_launch_validated_task", server._enqueue_waiting_task)
    # Stand in for the process after the real dispatch has resolved and pinned the config.
    row = server._get_task(key)
    server._validated_launch_context(server._normalized_launch_request(row["waiting_request"]))
    row.update(process_status="stopped", task_outcome="cancelled", evidence_status="missing")
    server._save_db()
    body = {"task_id": key, "expected_client_id": task["client_id"]}
    (source / "knobs.yaml").unlink()
    (root / "knobs.yaml").write_text(settings.replace("7", "9"))
    response = client.post("/api/relaunch", json=body)
    assert response.status_code == 400 and "Business configuration changed" in response.text
    assert server._get_task(key)["client_id"] == task["client_id"]
    (root / "knobs.yaml").write_text(settings)
    response = client.post("/api/relaunch", json={**body, "env": {"WORKERS": "12"}})
    assert response.status_code == 400
    assert response.json()["detail"] == "重启失败：Unknown Super resume fields: env"
    assert server._get_task(key)["client_id"] == task["client_id"]
    replacement = server._run_relaunch(body)
    assert replacement["client_id"] != task["client_id"]


def test_web_multi_digest_uses_child_default_config(manual, tmp_path, monkeypatch):
    """Only the bound project may affect admission, including after the task is staged."""
    server, client, *_ = manual
    bound = tmp_path / "bound.yaml"
    bound.write_text("output: reviewed\n")
    object.__setattr__(server.cfg, "_user_config_file", str(bound))
    monkeypatch.chdir(tmp_path)
    task = submit(client, "multi")
    root = finish_preparation(server, task)
    req = server._normalized_launch_request(server._get_task(task["task_id"])["waiting_request"])
    server._validated_launch_context(req)
    (tmp_path / "config.yaml").write_text("runtime_options: {ut_workers: 2}\n")
    server._validated_launch_context(req)
    (root / "config.yaml").write_text("runtime_options: {ut_workers: 3}\n")
    server._validated_launch_context(req)
    bound.write_text("output: altered\n")
    with pytest.raises(ValueError, match="Business configuration changed"):
        server._validated_launch_context(req)


@pytest.mark.parametrize("invalid", [{"task_name": "task-1"}, {"dut_name": "Invalid DUT"},
                                    {"backend": "missing_backend"}, {"launch_options": '{"unknown_option":true}'},
                                    {"launch_options": '{"extra_args":"--loop"}'},
                                    {"launch_options": '{"extra_args":["--override","global.agent.cmd_timeout=1"]}'},
                                    {"launch_options": '{"extra_args":["--multi"]}'},
                                    {"launch_mdoe": "docker"}, {"unknown_field": "process"}, {"launch_options": '{"loop":"false"}'}])
def test_preview_and_submit_reject_invalid_form_without_reserving_a_task(manual, invalid):
    """Both endpoints must reject invalid settings before any workspace allocation."""
    server, client, external, *_ = manual
    root = server._add_launch_root(str(external))
    fields = {"source_root": root["id"], "source_path": "", "agent_mode": "single",
              "workflow": "multi-evidence:verify", "dut_name": "DUT",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}', **invalid}
    preview = client.post("/api/launch/preview", json=fields)
    start = client.post("/api/launch/start", data=fields)
    assert preview.status_code == start.status_code == 400, (preview.text, start.text)
    assert preview.json()["detail"] == start.json()["detail"]
    assert not list(server._tasks) and not list(server._workspaces)


def test_formal_manual_source_preserves_relative_includes(manual):
    """Keep the whole selection relative to one root, even for colliding basenames."""
    server, client, source, *_ = manual
    plugin = Path(__file__).resolve().parents[1] / "ucagent/applications/Formal"
    server.cfg.set_value("management.catalog.application_selectors", [str(plugin)])
    server.cfg.set_value("management.catalog.allowed_workflows", ["formal:formal"])
    root = server._add_launch_root(str(source))
    for folder in ("rtl", "include"):
        (source / folder).mkdir()
    (source / "rtl/Gate.v").write_text('`include "../include/defs.vh"\nmodule Gate(output y); assign y=`BIT; endmodule\n')
    (source / "include/defs.vh").write_text("`define BIT 1'b1\n")
    (source / "rtl/defs.vh").write_text("// unrelated file\n")
    (source / "defs.vh").write_text("// at root\n")
    categories = {"rtl/Gate.v": "main_verilog", "include/defs.vh": "rtl_extra", "rtl/defs.vh": "rtl_extra",
                  "defs.vh": "rtl_extra"}
    fields = {"source_root": root["id"], "source_path": "", "agent_mode": "single", "workflow": "formal:formal",
              "dut_name": "Wrong", "source_files": json.dumps(list(categories)), "source_categories": json.dumps(categories)}
    for response in (client.post("/api/launch/preview", json=fields), client.post("/api/launch/start", data=fields)):
        assert response.status_code == 400 and "Wrong.v" in response.text
    assert not list(server._tasks)
    fields["dut_name"] = "Gate"
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    started = client.post("/api/launch/start", data=fields)
    assert started.status_code == 200, started.text
    target = finish_preparation(server, started.json()["task"]) / "Gate"
    for name in categories:
        assert (target / name).read_bytes() == (source / name).read_bytes()
    assert (target / "rtl/../include/defs.vh").is_file()


def test_unprepared_single_projects_and_released_name(manual):
    """Expose queued and failed preparations accurately and release only deleted reservations."""
    server, client, external, *_ = manual
    task = submit(client, "single", task_name="again")
    key = task["task_id"]
    row = client.get(f"/api/task/{key}").json()["task"]
    assert row["process_status"] == "waiting" and "preparation_failure" not in row
    assert server.store.workspace_name_in_use("again")
    (external / "DUT.v").write_text("updated while queued")
    server._dispatch_waiting_tasks()
    job = server._preparation_jobs[key]
    job.thread.join(5)
    assert job.done.is_set() and job.error
    server._refresh_workflow_tasks()
    row = client.get(f"/api/task/{key}").json()["task"]
    assert row["preparation_failure"] and row["process_status"] == "failed"
    assert server.store.workspace_name_in_use("again")
    directory = Path(task["workspace_dir"])
    assert read_workspace_identity(directory)["prepared"] is False
    assert client.delete(f"/api/task/{key}", params={"expected_client_id": task["client_id"], "permanent": True}).status_code == 200
    assert not directory.exists()
    assert not client.get("/api/tasks").json()["tasks"]
    server._load_db()
    assert not server.store.workspace_name_in_use("again")
    assert not any(record["task_id"] == key for record in server.store.history.values())
    replacement = submit(client, "single", task_name="again")
    assert replacement["task_id"] != key
    finish_preparation(server, replacement)
    assert server.store.workspace_name_in_use("again")
    assert not directory.exists()


def test_review_rejects_ordinary_rtl_before_allocation(manual):
    """A review requires the review plan even when the ordinary RTL tags are present."""
    server, client, source, *_ = manual
    plugin = Path(__file__).resolve().parents[1] / "ucagent/applications/ToffeeUT"
    server.cfg.set_value("management.catalog.application_selectors", [str(plugin)])
    server.cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:bug_review"])
    root = server._add_launch_root(str(source))
    fields = {"source_root": root["id"], "source_path": "", "agent_mode": "single",
              "workflow": "toffee-ut:bug_review", "dut_name": "DUT",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    for response in (client.post("/api/launch/preview", json=fields), client.post("/api/launch/start", data=fields)):
        assert response.status_code == 400 and "prepare-review" in response.text
    assert not list(server._tasks)


@pytest.mark.parametrize("invalid", ["backend: [langchain]", "launch_mode: false", "launch_mode: unknown", "launch_mode: local"])
def test_invalid_yaml_execution_choices_never_fall_back_to_defaults(manual, invalid):
    """Reject unsupported and malformed executor selections before updating the form."""
    server, client, source, *_ = manual
    root = server._add_launch_root(str(source))
    (source / "task.yaml").write_text("dut: DUT\nfiles:\n  main_rtl: DUT.v\n  requirement: README.md\n" + invalid)
    response = client.post("/api/launch/apply-yaml", json={"root_id": root["id"], "path": "task.yaml"})
    assert response.status_code == 400 and invalid.split(":")[0] in response.text


def test_archived_failed_workspace_cannot_reserve_a_name_forever(manual):
    """Reconcile historical unprepared records without discarding ready projects on a missing disk."""
    server, client, *_ = manual
    task = submit(client, "single", task_name="orphan")
    workspace = server._workspaces[task["workspace_id"]]
    workspace["workflow_preparation"]["status"] = "failed"
    del server._tasks[task["task_id"]]
    server._save_db()
    server._load_db()
    assert not server.store.workspace_name_in_use("orphan")
    assert not client.get("/api/tasks").json()["tasks"]
    workspace = server._workspaces[task["workspace_id"]]
    workspace["workflow_preparation"]["status"] = "ready"
    assert server.store.workspace_name_in_use("orphan")
    status = server._relaunch_status(task_id=task["task_id"])
    assert not status["can_relaunch"] and "identity" in status["message"]


def test_master_only_backend_is_not_a_child_backend(manual):
    """Do not treat the Master's own service configuration as a child declaration."""
    server, client, source, _, config = manual
    server.cfg.set_value("agent", {"backend": {"master_only": {"clss": "ucagent.core.backends.UCAgentCmdLineBackend"}}})
    root = server._add_launch_root(str(source))
    fields = {"source_root": root["id"], "source_path": "", "agent_mode": "single", "config": str(config),
              "workflow": "multi-evidence:verify", "dut_name": "DUT", "backend": "master_only",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    for response in (client.post("/api/launch/preview", json=fields), client.post("/api/launch/start", data=fields)):
        assert response.status_code == 400 and "master_only" in response.text
    assert not list(server._tasks)
    fields["backend"] = "fixture_multi"
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    response = client.post("/api/launch/start", data=fields)
    assert response.status_code == 200, response.text
    task = server._get_task(response.json()["task"]["task_id"])
    assert task["waiting_request"]["backend"] == "fixture_multi"


@pytest.mark.parametrize("stale", ["toffee-ut:old-name", "removed-application:old-name"])
@pytest.mark.parametrize("enable_ut", [True, False])
def test_missing_launch_default_preserves_catalog_but_rejects_explicit_request(manual, stale, enable_ut):
    """An obsolete default must neither break the form nor redirect explicit launches."""
    server, client, source, *_ = manual
    server.cfg.set_value("management.task_defaults.applications", [stale])
    if enable_ut:
        server.cfg.set_value("management.catalog.application_selectors", ["toffee-ut"])
        server.cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:ut"])
    response = client.get("/api/launch/workflows")
    assert response.status_code == 200
    catalog = response.json()
    assert catalog["default_workflow"] == ("toffee-ut:ut" if enable_ut else "")
    assert [row["workflow"] for row in catalog["workflows"]] == [
        "toffee-ut:ut" if enable_ut else "multi-evidence:verify"]
    fields = {"source_root": server._add_launch_root(str(source))["id"], "source_path": "",
              "agent_mode": "single", "workflow": stale, "dut_name": "DUT",
              "source_files": '["DUT.v"]', "source_categories": '{"DUT.v":"main_verilog"}'}
    assert client.post("/api/launch/preview", json=fields).status_code == 400
    assert client.post("/api/launch/start", data=fields).status_code == 400
    assert not server._tasks and not server._workspaces


def test_manual_launch_excludes_in_place_only_workflows(manual):
    """Reject attempts to create new tasks for workflows that require an existing project."""
    server, client, source, *_ = manual
    workflows = ["toffee-ut:" + name for name in ("ut", "bug_review", "adopt", "review", "fix")]
    server.cfg.set_value("applications", ["toffee-ut:review"])
    server.cfg.set_value("management.catalog.application_selectors", ["toffee-ut"])
    server.cfg.set_value("management.catalog.allowed_workflows", workflows)
    catalog = client.get("/api/launch/workflows").json()
    assert catalog["default_workflow"] == "toffee-ut:ut"
    assert {row["workflow"]: row["required_source_categories"] for row in catalog["workflows"]} == {
        "toffee-ut:ut": ["main_verilog", "requirement"], "toffee-ut:bug_review": []}
    for workflow in workflows[2:]:
        fields = {"source_root": server._add_launch_root(str(source))["id"], "source_path": "",
                  "agent_mode": "single", "workflow": workflow, "dut_name": "DUT",
                  "source_files": '["DUT.v"]', "source_categories": '{"DUT.v":"main_verilog"}'}
        for response in (client.post("/api/launch/preview", json=fields), client.post("/api/launch/start", data=fields)):
            assert response.status_code == 400 and "cannot create a task" in response.text
    assert not server._tasks and not server._workspaces


@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("config_name", ["config.yaml", "profile.yaml"])
def test_manual_default_config_matches_child(manual, mode, config_name):
    """Use the same absolute configuration during backend validation, preview and dispatch."""
    server, client, source, _, config = manual
    file = Path(server.workspace) / config_name
    file.write_bytes(config.read_bytes())
    if config_name != "config.yaml":
        server.cfg.set_value("management.profiles.standard.config" if mode == "multi" else
                             "management.task_config", str(file))
    else:
        object.__setattr__(server.cfg, "_user_config_file", str(file))
    fields = {"source_root": server._add_launch_root(str(source))["id"], "source_path": "", "agent_mode": mode,
              "workflow": "multi-evidence:verify", "dut_name": "DUT", "backend": "fixture_multi",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    if mode == "single" or config_name == "config.yaml":
        options = client.get("/api/launch/config").json()["backend_options"]
        assert "fixture_multi" in {item["value"] for item in options}
    preview = client.post("/api/launch/preview", json=fields)
    assert preview.status_code == 200 and str(file) in preview.json()["command"], preview.text
    task = submit(client, mode, backend="fixture_multi")
    finish_preparation(server, task)
    request = server._normalized_launch_request(server._get_task(task["task_id"])["waiting_request"])
    assert request["config"] == str(file)
    if mode == "multi":
        assert request["profile"]["config"] == str(file)


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_dut_data_does_not_become_implicit_config(manual, mode, monkeypatch):
    """Allow a selected config.yaml as data without interpreting it as child settings."""
    from ucagent.util.config import get_config
    server, client, source, *_ = manual
    (source / "config.yaml").write_text("runtime_options: {ut_workers: 753}\n")
    task = submit(client, mode, source_files='["DUT.v","README.md","config.yaml"]',
                  source_categories='{"DUT.v":"main_verilog","README.md":"requirement","config.yaml":"misc"}')
    root = finish_preparation(server, task)
    request = server._normalized_launch_request(server._get_task(task["task_id"])["waiting_request"])
    assert request.get("config") != str(root / "config.yaml")
    monkeypatch.chdir(root)
    assert get_config(workspace=root).get_value("runtime_options.ut_workers") != 753
    assert get_config("config.yaml", workspace=root).get_value("runtime_options.ut_workers") == 753


@pytest.mark.parametrize("mode,visible,hidden", [
    ("single", "single_local", "super_local"),
    ("multi", "super_local", "single_local"),
])
def test_launch_backends_match_child_scope_and_workflow(manual, mode, visible, hidden):
    """Only offer the selected role's declarations, including those from the workflow."""
    server, client, source, plugin, _ = manual
    backend = "clss: ucagent.core.backends.UCAgentCmdLineBackend"
    workflow = next(plugin.glob("src/*/workflow.yaml"))
    with workflow.open("a") as stream:
        stream.write(f"\ncommon:\n  agent:\n    backend:\n      from_workflow: {{{backend}}}\n")
    server.cfg.set_value("management.task_config", str(Path(server.workspace) / "config.yaml"))
    (Path(server.workspace) / "config.yaml").write_text(
        f"single:\n  agent:\n    backend:\n      single_local: {{{backend}}}\n"
        f"multi:\n  super:\n    agent:\n      backend:\n        super_local: {{{backend}}}\n")
    defaults = {item["value"] for item in client.get("/api/launch/config").json()["backend_options"]}
    assert {"single_local", "from_workflow", "langchain"} <= defaults and "super_local" not in defaults
    fields = {"agent_mode": mode, "workflow": "multi-evidence:verify"}
    response = client.post("/api/launch/backends", json=fields)
    assert response.status_code == 200, response.text
    options = {item["value"] for item in response.json()["backend_options"]}
    assert {"from_workflow", visible} <= options and hidden not in options
    assert "langchain" in options
    fields.update(source_root=server._add_launch_root(str(source))["id"], source_path="", dut_name="DUT",
                  source_files='["DUT.v","README.md"]',
                  source_categories='{"DUT.v":"main_verilog","README.md":"requirement"}')
    assert client.post("/api/launch/preview", json={**fields, "backend": visible}).status_code == 200
    for name in [hidden]:
        invalid = {**fields, "backend": name}
        assert client.post("/api/launch/preview", json=invalid).status_code == 400
        assert client.post("/api/launch/start", data=invalid).status_code == 400
    server.cfg.set_value("management.task_defaults.single.agent.backend.key_name", hidden)
    inherited = client.post("/api/launch/preview", json=fields)
    assert inherited.status_code == (400 if mode == "single" else 200)
    assert not server._tasks and not server._workspaces
    task = submit(client, mode, backend=visible)
    request = server._get_task(task["task_id"])["waiting_request"]
    if mode == "single":
        assert request["backend"] == visible
    else:
        assert request["profile"]["super"]["agent"]["backend"]["key_name"] == visible


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_launch_validates_configuration_in_selected_application_scope(manual, mode):
    """Business sections from the workflow or user config must survive discovery and admission."""
    server, client, source, plugin, config = manual
    workflow = next(plugin.glob("src/*/workflow.yaml"))
    with workflow.open("a") as stream:
        stream.write("\nevidence: {format: text}\n")
    server.cfg.set_value("management.task_config", str(config))
    fields = {"agent_mode": mode, "workflow": "multi-evidence:verify", "backend": "fixture_multi",
              "source_root": server._add_launch_root(str(source))["id"], "source_path": "", "dut_name": "DUT",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}'}
    assert "fixture_multi" in {row["value"] for row in client.get("/api/launch/config").json()["backend_options"]}
    original = config.read_text()
    config.write_text(original + "\nundeclared: {enabled: true}\n")
    assert client.post("/api/launch/backends", json=fields).status_code == 400
    assert client.post("/api/launch/preview", json=fields).status_code == 400
    assert client.post("/api/launch/start", data=fields).status_code == 400
    assert not server._tasks and not server._workspaces

    config.write_text(original + "\nevidence: {format: json}\n")
    choices = client.post("/api/launch/backends", json=fields)
    assert "fixture_multi" in {row["value"] for row in choices.json()["backend_options"]}
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    response = client.post("/api/launch/start", data=fields)
    assert response.status_code == 200, response.text
    assert response.json()["task"]["workflow"] == fields["workflow"]


def test_launch_backends_follow_profile_and_explicit_config_without_exposing_values(manual):
    """Use profile declarations and config precedence without requiring a prepared DUT."""
    server, client, source, _, config = manual
    (Path(server.workspace) / "profile.yaml").write_bytes(config.read_bytes())
    server.cfg.set_value("management.profiles.custom", {
        "config": str(Path(server.workspace) / "profile.yaml"), "super": {"agent": {"backend": {
            "from_profile": {"clss": "ucagent.core.backends.UCAgentCmdLineBackend",
                             "args": {"name": "private-profile-value"}}}}}})
    fields = {"agent_mode": "multi", "workflow": "multi-evidence:verify"}

    def options(**extra):
        response = client.post("/api/launch/backends", json={**fields, **extra})
        assert response.status_code == 200, response.text
        assert "private-profile-value" not in response.text and "clss" not in response.text
        return {item["value"] for item in response.json()["backend_options"]}

    assert not {"from_profile", "fixture_multi"} & options()
    fields["launch_profile"] = "custom"
    assert {"from_profile", "fixture_multi"} <= options()
    explicit = options(agent_mode="single", config=str(config), source_root=server._add_launch_root(str(source))["id"],
                       source_files='["DUT.v"]', source_categories='{"DUT.v":"main_verilog"}')
    assert explicit - options(agent_mode="single") == {"fixture_multi"}
    (source / "selected.yaml").write_text(
        "common:\n  agent:\n    backend:\n      from_file: {clss: ucagent.core.backends.UCAgentCmdLineBackend}\n")
    fields.update(config="selected.yaml", source_root=server._add_launch_root(str(source))["id"], source_path="",
                  source_files='["DUT.v","README.md","selected.yaml"]',
                  source_categories='{"DUT.v":"main_verilog","README.md":"requirement","selected.yaml":"config"}')
    selected = options()
    assert {"from_profile", "from_file"} <= selected and "fixture_multi" not in selected
    for invalid in ({"workflow": "missing:app"}, {"launch_profile": "missing"},
                    {"source_categories": fields["source_categories"].replace('"config"', '"misc"')},
                    {"config": "../config.yaml"}):
        assert client.post("/api/launch/backends", json={**fields, **invalid}).status_code == 400
    assert not server._tasks and not server._workspaces
    fields.update(dut_name="DUT", backend="from_file")
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    accepted = client.post("/api/launch/start", data=fields)
    assert accepted.status_code == 200, accepted.text
    task = accepted.json()["task"]
    directory = finish_preparation(server, task)
    request = server._normalized_launch_request(server._get_task(task["task_id"])["waiting_request"])
    assert request["config"] == request["profile"]["config"] == str(directory / "selected.yaml")


@pytest.mark.parametrize("invalid", ["agent_mode: global", "agent_mode: single\nlaunch_profile: standard",
                                      "workflow: other:unknown", "preparation: [wrong]", "inputs: false",
                                      "files: {undeclared: DUT.v}", "files: [DUT.v]", "main: DUT.v",
                                      "files: {main: DUT.v}", "cfg: knobs.yaml", "target_dut: ignored",
                                      "task: ignored", "module: DUT", "dut_name: DUT", "inputs: {date: 2026-01-01}"])
def test_invalid_yaml_workflow_settings_do_not_allocate_tasks(manual, invalid):
    server, client, source, *_ = manual
    root = server._add_launch_root(str(source))
    (source / "task.yaml").write_text("dut: DUT\n" + invalid)
    response = client.post("/api/launch/apply-yaml", json={"root_id": root["id"], "path": "task.yaml"})
    assert response.status_code == 400
    assert not server._tasks and not server._workspaces


def test_yaml_uses_selected_workflow_mode_and_preparation(manual):
    server, client, source, *_ = manual
    root = server._add_launch_root(str(source))
    (source / "task.yaml").write_text("""
workflow: multi-evidence:verify
agent_mode: multi
launch_profile: standard
dut: DUT
files:
  main_verilog: DUT.v
  requirement: README.md
preparation: {marker: custom}
workflow_settings: {skill.enabled: false}
""")
    data = client.post("/api/launch/apply-yaml", json={"root_id": root["id"], "path": "task.yaml"}).json()
    fields = dict(data["fields"], source_root=root["id"], source_path=data["source_path"],
                  source_files=json.dumps(data["source_files"]), source_categories=json.dumps(data["source_categories"]))
    assert client.post("/api/launch/preview", json=fields).status_code == 200
    assert not server._tasks
    task = client.post("/api/launch/start", data=fields).json()["task"]
    assert task["agent_role"] == "super"
    assert (finish_preparation(server, task) / "prepared.txt").read_text() == "custom"


@pytest.fixture
def design_picker(manual, monkeypatch):
    """Supply the DesignWithPPA launch prerequisite without invoking a hardware build."""
    _, _, source, *_ = manual
    picker = source.parent / "test-bin" / "picker"
    picker.parent.mkdir()
    picker.write_text('#!/bin/sh\n[ "$1" = "--version" ] && echo "picker test"\nexit 0\n')
    picker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{picker.parent}{os.pathsep}{os.environ['PATH']}")


def test_workflow_validation_reads_only_its_own_environment(manual, monkeypatch, design_picker):
    """Per-task YAML substitutions must match launch without contaminating the next preview."""
    server, client, source, *_ = manual
    monkeypatch.delenv("SOURCE_PATH", raising=False)
    plugin = Path(__file__).resolve().parents[1] / "ucagent/applications/DesignWithPPA"
    server.cfg.set_value("management.catalog.application_selectors", [str(plugin)])
    server.cfg.set_value("management.catalog.allowed_workflows", ["design-with-ppa:repo-module-tdd"])
    root = server._add_launch_root(str(source))
    fields = dict(source_root=root["id"], source_path="", workflow="design-with-ppa:repo-module-tdd",
                  agent_mode="single", dut_name="DUT", source_files='["README.md"]',
                  source_categories='{"README.md":"requirement"}')
    catalog, entry, target = server._manual_launch_target(fields, require_source=True)
    target.update(workflow=entry.ref, env={"SOURCE_PATH": str(source)})
    server._manual_child_settings(catalog, entry, target)
    target["env"] = {}
    with pytest.raises(ValueError, match="SOURCE_PATH"):
        server._manual_child_settings(catalog, entry, target)
    assert not server._tasks


@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("kind", ["ref", "include", "expand", "nested", "template", "aliases", "alias_include"])
def test_selected_yaml_dependencies_must_be_staged(manual, monkeypatch, mode, kind):
    """A bare relative dependency cannot fall back to an operator's settings after copying."""
    from ucagent.core.agent.configuration import resolve_task_configuration

    server, client, source, *_ = manual
    server.cfg.set_value("management.catalog.application_selectors", ["toffee-ut"])
    server.cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:ut"])
    home = source.parent / "operator"
    monkeypatch.setenv("HOME", str(home))
    (home / ".ucagent").mkdir(parents=True)
    (home / ".ucagent/defaults.yaml").write_text("seed: 771\n")
    (source / "defaults.yaml").write_text("runtime_options: {ut_run_seed: 42}\n" if kind in {"include", "alias_include"} else
                                           "seed: 42\ndocs: [DUT/README.md]\n")
    (source / "conf").mkdir()
    (source / "conf/seeds.yaml").write_text('number: "$(ref: ../defaults.yaml::seed)"\n')
    (source / "knobs.yaml").write_text({
        "aliases": 'template_overwrite: {A: "{B}", B: "{C}", C: defaults.yaml}\nruntime_options: {ut_run_seed: "$(ref: {A}::seed)"}\n',
        "alias_include": 'template_overwrite: {A: "{B}", B: defaults.yaml}\ninclude: "{A}"\n',
        "template": 'template_overwrite: {SEEDS: defaults.yaml}\nruntime_options: {ut_run_seed: "$(ref: {SEEDS}::seed)"}\n',
        "nested": 'runtime_options: {ut_run_seed: "$(ref: conf/seeds.yaml::number)"}\n',
        "ref": 'runtime_options:\n  ut_run_seed: "$(ref: defaults.yaml::seed)"\n',
        "expand": 'runtime_options:\n  ut_documents: ["$(expand: defaults.yaml::docs)"]\n',
        "include": "include: defaults.yaml\n",
    }[kind])
    manifest = source / "task.yaml"
    manifest.write_text("dut: DUT\nworkflow: toffee-ut:ut\nconfig: knobs.yaml\nfiles:\n  main_rtl: DUT.v\n  requirement: README.md\n")
    root = server._add_launch_root(str(source))
    for selected in (False, True):
        configs = ["conf/seeds.yaml"] if kind == "nested" else []
        if selected:
            configs.append("defaults.yaml")
        manifest.write_text(manifest.read_text().split("  config:")[0] + f"  config: {json.dumps(configs)}\n")
        data = client.post("/api/launch/apply-yaml", json={"root_id": root["id"], "path": manifest.name}).json()
        fields = dict(data["fields"], agent_mode=mode, source_root=root["id"], source_path=data["source_path"],
                      source_files=json.dumps(data["source_files"]), source_categories=json.dumps(data["source_categories"]))
        preview = client.post("/api/launch/preview", json=fields)
        start = client.post("/api/launch/start", data=fields)
        if not selected:
            assert preview.status_code == start.status_code == 400
            assert "defaults.yaml" in start.text and "Config" in preview.text
            assert not server._tasks and not server._workspaces
        else:
            assert preview.status_code == start.status_code == 200, (preview.text, start.text)
            task = start.json()["task"]
            workspace = finish_preparation(server, task)
            config = server._get_task(task["task_id"])["waiting_request"]["config"]
            settings = dict(config_file=config, applications=["toffee-ut:ut"])
            resolved = resolve_task_configuration(str(workspace), "DUT", **settings).cfg
            if kind == "expand":
                assert resolved.runtime_options.ut_documents == ["DUT/README.md"]
            else:
                assert resolved.runtime_options.ut_run_seed == 42
            row = server._get_task(task["task_id"])
            server._normalized_launch_request(row["waiting_request"])
            (Path(config).parent / "defaults.yaml").unlink()
            with pytest.raises(ValueError, match="defaults.yaml"):
                server._normalized_launch_request(row["waiting_request"])
            # A later edit or removal after dispatch cannot switch the child to a HOME fragment.
            with pytest.raises(ValueError, match="defaults.yaml"):
                resolve_task_configuration(str(workspace), "DUT", **settings)


def test_design_upload_flat_spec(manual, design_picker):
    """Staging restores the specification directory for Markdown uploaded by basename."""
    server, client, *_ = manual
    plugin = Path(__file__).resolve().parents[1] / "ucagent/applications/DesignWithPPA"
    server.cfg.set_value("management.catalog.application_selectors", [str(plugin)])
    server.cfg.set_value("management.catalog.allowed_workflows", ["design-with-ppa:unit-design-tdd"])
    dut = "LowPrecisionMatMul2x2"
    source = plugin / "cases" / dut
    spec = "01_numeric_formats.md"
    upload = client.post("/api/launch/upload", files=[
        ("files", ("README.md", (source / "README.md").read_bytes())),
        ("files", (spec, (source / "spec" / spec).read_bytes()))]).json()
    categories = {"README.md": "requirement", spec: "spec"}
    fields = dict(source_root=upload["root"]["id"], upload_id=upload["upload_id"], source_path="",
                  workflow="design-with-ppa:unit-design-tdd", agent_mode="single", dut_name=dut,
                  source_files=json.dumps(list(categories)), source_categories=json.dumps(categories))
    preview = client.post("/api/launch/preview", json=fields)
    assert preview.status_code == 200, preview.text
    task = client.post("/api/launch/start", data=fields).json()["task"]
    root = finish_preparation(server, task) / dut
    assert (root / "spec" / spec).read_bytes() == (source / "spec" / spec).read_bytes()
    assert not (root / spec).exists()


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_backend_lookup_uses_explicit_output_and_dut_for_staged_yaml(manual, mode):
    """Backend discovery and launch must select exactly the same configuration fragments."""
    server, client, source, *_ = manual
    (source / "knobs.yaml").write_text('vmanager: {checker_repeat_failures: "$(ref: {DUT}-{OUT}.yaml::seed)"}\n')
    (source / "DUT-custom.yaml").write_text("seed: 42\n")
    roles = {"DUT.v": "main_verilog", "README.md": "requirement", "knobs.yaml": "config", "DUT-custom.yaml": "config"}
    fields = dict(source_root=server._add_launch_root(str(source))["id"], source_path="", dut_name="DUT",
                  agent_mode=mode, workflow="multi-evidence:verify", config="knobs.yaml", output="custom",
                  source_files=json.dumps(list(roles)), source_categories=json.dumps(roles))
    for url in ("/api/launch/backends", "/api/launch/preview"):
        response = client.post(url, json=fields)
        assert response.status_code == 200, response.text
        assert client.post(url, json={**fields, "output": "missing"}).status_code == 400
    result = client.post("/api/launch/start", data=fields)
    assert result.status_code == 200, result.text
    req = server._get_task(result.json()["task"]["task_id"])["waiting_request"]
    assert req["source_config_files"] == ["DUT-custom.yaml"]


@pytest.mark.parametrize("selector", ['A: "{B}", B: "{A}"', 'A: "{UNKNOWN}"'])
def test_unresolved_source_templates_are_rejected_before_admission(manual, selector):
    """An incomplete reference must not leave behind a workspace or a waiting task."""
    server, client, source, *_ = manual
    (source / "knobs.yaml").write_text("template_overwrite: {" + selector + "}\n"
        'vmanager: {checker_repeat_failures: "$(ref: {A}::seed)"}\n')
    fields = dict(source_root=server._add_launch_root(str(source))["id"], source_path="", dut_name="DUT",
                  agent_mode="single", workflow="multi-evidence:verify", config="knobs.yaml",
                  source_files='["DUT.v","README.md","knobs.yaml"]',
                  source_categories='{"DUT.v":"main_verilog","README.md":"requirement","knobs.yaml":"config"}')
    assert client.post("/api/launch/preview", json=fields).status_code == 400
    assert client.post("/api/launch/start", data=fields).status_code == 400
    assert not server._tasks and not server._workspaces


@pytest.mark.parametrize("target", ["alternate.yaml", None])
def test_single_relaunch_can_replace_staged_config(manual, monkeypatch, target):
    """A deliberate switch detaches only this run from the original staged configuration."""
    server, client, source, *_ = manual
    (source / "base.yaml").write_text('vmanager: {checker_repeat_failures: "$(ref: defaults.yaml::seed)"}\n')
    (source / "defaults.yaml").write_text("seed: 42\n")
    (source / "alternate.yaml").write_text("vmanager: {checker_repeat_failures: 43}\n")
    roles = {"DUT.v": "main_verilog", "README.md": "requirement", "base.yaml": "config",
             "defaults.yaml": "config", "alternate.yaml": "config"}
    task = submit(client, "single", config="base.yaml", source_files=json.dumps(list(roles)),
                  source_categories=json.dumps(roles))
    root = finish_preparation(server, task)
    key, client_id = task["task_id"], task["client_id"]
    assert client.post(f"/api/task/{key}/stop", json={"expected_client_id": client_id}).is_success
    monkeypatch.setattr(server.management, "capacity", lambda req: False)
    args = {"task_id": key, "expected_client_id": client_id}
    (root / "defaults.yaml").unlink()
    for fields in ({}, {"config": "missing.yaml"}, {"config": "base.yaml"}, {"config": str(root / "base.yaml")}):
        assert client.post("/api/relaunch", json={**args, **fields}).status_code == 400
        assert server._get_task(key)["client_id"] == client_id
    result = client.post("/api/relaunch", json={**args, "config": target})
    assert result.status_code == 200, result.text
    req = server._get_task(key)["waiting_request"]
    assert req.get("config") == (str(root / target) if target else None)
    assert req["switch_config"] and "source_config" not in req and "source_config_files" not in req
    assert server.store.execution(key, client_id)["cli_args_structured"]["source_config_files"] == ["defaults.yaml"]


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_manual_submission_replay_after_upload_consumption(manual, mode):
    """A lost receipt must reconcile without re-reading a released source or allocating twice."""
    server, client, *_ = manual
    fields, directory = upload_dut(client, b"original")
    fields.update(submission_key="a" * 32, task_name="only-once")
    first = submit(client, mode, **fields)
    finish_preparation(server, first)
    assert not directory.exists()
    replay = submit(client, mode, **fields)
    assert (replay["task_id"], replay["client_id"]) == (first["task_id"], first["client_id"])
    assert len(server._tasks) == 1
    assert first["agent_mode"] == mode
    conflict = client.post("/api/launch/start", data={**fields, "agent_mode": mode, "dut_name": "different"})
    assert conflict.status_code == 400 and "conflict" in conflict.text.lower()
    assert len(server._tasks) == 1
    assert server.stop()[0]
    reopened = MasterApiServer(workspace=server.workspace, cfg=server.cfg, password="operator")
    try:
        with TestClient(reopened._app) as browser:
            browser.auth = ("", "operator")
            receipt = submit(browser, mode, **fields)
            assert (receipt["task_id"], receipt["client_id"]) == (first["task_id"], first["client_id"])
            assert len(reopened._tasks) == 1
    finally:
        assert reopened.stop()[0]


def test_manual_submission_key_is_explicit_and_scoped(manual):
    """Repeated explicit starts use independent IDs and malformed keys cannot reserve a task."""
    server, client, *_ = manual
    invalid = client.post("/api/launch/start", data={"submission_key": "bad"})
    assert invalid.status_code == 400 and "submission_key" in invalid.text
    assert not server._tasks
    first = submit(client, "single", submission_key="1" * 32)
    second = submit(client, "single", submission_key="2" * 32)
    assert first["task_id"] != second["task_id"]


def test_manual_super_uses_a_task_budget_without_global_ownership(manual):
    """Each direct workflow has independent retry accounting and no fabricated session."""
    server, client, *_ = manual
    first = submit(client, "multi")
    second = submit(client, "multi")
    for task in (first, second):
        req = server._get_task(task["task_id"])["waiting_request"]
        assert req["submission_source"] == task["submission_source"] == "web"
        assert "owner_session_id" not in req and "request_id" not in req
        server.management.charge(req)
        server.management.charge(req)
    budgets = list(server.store.budgets.values())
    assert len(budgets) == 2
    assert all(len(entry["submissions"]) == 1 for entry in budgets)


def test_web_submission_continues_while_http_is_detached(manual):
    """A queue admitted through the network continues under its original runtime owner."""
    import threading
    import httpx

    server, _, *_ = manual
    owner = server.management
    release, dispatched = threading.Event(), threading.Event()
    launches = []

    def wait_for_detach():
        assert release.wait(10)

    def launch(request):
        row = owner.task(request["task_id"])
        launches.append(row["client_id"])
        row["process_status"] = "running"
        dispatched.set()

    owner.start_monitor(launch, probes=[wait_for_detach], interval=.01)
    adapter = MasterApiServer(management=owner, host="127.0.0.1", port=0, sock="", password="operator")
    try:
        assert adapter.start()[0]
        with httpx.Client(base_url=adapter.url(), auth=("", "operator"), trust_env=False) as browser:
            task = submit(browser, "single", submission_key="5" * 32)
        assert task["process_status"] == "waiting"
        assert adapter.stop()[0]
        assert not adapter.is_running and owner.monitor.healthy
        release.set()
        assert dispatched.wait(5)
        assert (Path(task["workspace_dir"]) / "DUT.v").is_file()
        assert adapter.start()[0]
        with httpx.Client(base_url=adapter.url(), auth=("", "operator"), trust_env=False) as browser:
            recovered = submit(browser, "single", submission_key="5" * 32)
            detail = browser.get(f"/api/task/{task['task_id']}").json()["task"]
        assert recovered["task_id"] == task["task_id"] and len(owner.store.tasks) == 1
        assert detail["process_status"] == "running" and detail["client_id"] == task["client_id"]
        assert launches == [task["client_id"]]
    finally:
        release.set()
        assert adapter.stop()[0]


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_equal_inputs_have_equal_cli_web_and_global_previews(manual, mode):
    """Compare effective business settings, sources and limits without ever preparing a directory."""
    from test_management_runtime import _workflow_request
    server, client, source, plugin, config = manual
    root = server._add_launch_root(str(source))["id"]
    web = server._preview_manual_launch({
        "source_root": root, "source_path": "", "agent_mode": mode, "dut_name": "DUT",
        "workflow": "multi-evidence:verify", "config": str(config),
        "source_files": ["DUT.v", "README.md"], "source_categories": {
            "DUT.v": "main_verilog", "README.md": "requirement"}})["effective"]
    args = get_args(["run", str(source), "--root", server.workspace, "--dut", "DUT", "--" + mode,
        "--app", "multi-evidence:verify", "--config", str(config),
        "--override", "plugin.search_paths=" + json.dumps([str(plugin)])])
    _, cli, _, _ = _local_request(LaunchRequest(**parse_launch_options(args)), args)
    direct = server.management.preview(server._normalized_launch_request(cli), local_source=True)
    role = "super" if mode == "multi" else "single"
    global_request = {**_workflow_request(source, plugin, config, role), "submission_source": "global",
        "owner_session_id": "session", "request_id": "request", "preparation": {}, "profile": {}}
    orchestrated = server.management.preview(server._normalized_launch_request(global_request))
    assert web == direct == orchestrated
    assert direct["backend"] and direct["source_count"] == 2 and direct["agent_mode"] == mode
    assert not list(server._tasks) and not list(server._workspaces)
    assert not list(Path(server.workspace).glob("task-*@*"))


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_invalid_backend_is_rejected_consistently_before_allocation(manual, mode):
    from test_management_runtime import _workflow_request
    server, client, source, plugin, config = manual
    root = server._add_launch_root(str(source))["id"]
    web = {"source_root": root, "source_path": "", "agent_mode": mode, "dut_name": "DUT",
           "workflow": "multi-evidence:verify", "config": str(config), "backend": "undeclared_backend",
           "source_files": ["DUT.v", "README.md"], "source_categories": {
               "DUT.v": "main_verilog", "README.md": "requirement"}}
    args = get_args(["run", str(source), "--root", server.workspace, "--dut", "DUT", "--" + mode,
        "--app", "multi-evidence:verify", "--config", str(config), "--backend", web["backend"],
        "--override", "plugin.search_paths=" + json.dumps([str(plugin)])])
    _, cli, _, _ = _local_request(LaunchRequest(**parse_launch_options(args)), args)
    role = "super" if mode == "multi" else "single"
    global_request = {**_workflow_request(source, plugin, config, role), "submission_source": "global",
                      "owner_session_id": "session", "request_id": "request", "profile": {},
                      "execution_config": {"layers": [], "overrides": [
                          {"common.agent.backend.key_name": web["backend"]}]}}
    with pytest.raises(ValueError, match="Unknown backend") as error:
        server._preview_manual_launch(web)
    for request in (cli, global_request):
        normalized = server._normalized_launch_request(request)
        for action in (server.management.preview, server.management.submit):
            with pytest.raises(ValueError) as rejected:
                action(normalized, local_source=True)
            assert str(rejected.value) == str(error.value)
    assert not server._tasks and not server._workspaces


def test_launch_retry_dispatches_and_archives_once(manual):
    """Replay an uncertain Web preparation retry without another attempt or execution."""
    server, client, external, *_ = manual
    form = {"submission_key": "b" * 32}
    original = submit(client, "single", **form)
    task_id = original["task_id"]
    old = original["client_id"]
    (external / "DUT.v").write_text("changed after submission")
    server._dispatch_waiting_tasks()
    assert server._preparation_jobs[task_id].done.wait(5)
    server._refresh_workflow_tasks()
    actions = client.get(f"/api/task/{task_id}").json()["task"]["actions"]
    assert actions["launch"] == f"/launch/?action=retry_preparation&task_id={task_id}&expected_client_id={old}"
    closed = client.post(f"/task/{task_id}/execution/{old}/cmd/api/cmd", json={"cmd": "continue"})
    assert closed.status_code == 503 and "Launch" in closed.json()["detail"]
    assert server._tasks[task_id]["client_id"] == old
    status = client.get("/api/relaunch/status", params={"task_id": task_id}).json()["data"]
    assert status["can_retry_preparation"] and not status["can_relaunch"]
    (external / "DUT.v").write_text("module DUT; endmodule")
    partial = Path(original["workspace_dir"])
    (partial / "diagnosis.txt").write_text("preserve")
    body = {"task_id": task_id, "workspace_id": task_id, "expected_client_id": old,
            "retry_preparation": True, "submission_key": "a" * 32}
    response = client.post("/api/relaunch", json=body)
    assert response.is_success, response.text
    retry = response.json()["task"]
    assert retry["client_id"] != old
    assert client.post("/api/relaunch", json=body).json()["task"]["client_id"] == retry["client_id"]
    backup = Path(server._db_dir) / "task_history" / task_id / old / "preparation"
    assert (backup / "diagnosis.txt").read_text() == "preserve"
    finish_preparation(server, retry)
    current = client.get(f"/api/task/{task_id}").json()["task"]
    assert current["process_status"] == "waiting" and current["client_id"] == retry["client_id"]
    assert not current["actions"].get("launch")
    # A delayed replay of the initial Launch form must still identify the failed first execution.
    receipt = submit(client, "single", **form)
    assert receipt["task_id"] == task_id and receipt["client_id"] == old
    assert receipt["process_status"] == "failed"
    assert server._tasks[task_id]["client_id"] == retry["client_id"]


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_launch_model_policy_agrees_before_allocating_a_task(manual, mode):
    """Preview and admission both reject model startup for a disabled principal."""
    server, client, source, _, config = manual
    fields = {"source_root": server._add_launch_root(str(source))["id"], "source_path": "",
              "workflow": "multi-evidence:verify", "agent_mode": mode, "dut_name": "DUT",
              "config": str(config), "backend": "fixture_multi",
              "source_files": '["DUT.v","README.md"]',
              "source_categories": '{"DUT.v":"main_verilog","README.md":"requirement"}',
              "workflow_settings": '{"runtime_options.agent_model_enabled":false}',
              "launch_options": '{"loop":true}'}
    preview = client.post("/api/launch/preview", json=fields)
    start = client.post("/api/launch/start", data=fields)
    assert preview.status_code == start.status_code == 400, (preview.text, start.text)
    assert "agent_model_enabled" in preview.json()["detail"] == start.json()["detail"]
    assert not list(server._tasks) and not list(server._workspaces)
    fields["launch_options"] = '{"loop":false}'
    preview = client.post("/api/launch/preview", json=fields)
    assert preview.status_code == 200, preview.text
    assert preview.json()["effective"]["agent_model_enabled"] is False

@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("nested", [False, True])
def test_web_skill_directory_in_worker_settings(manual, mode, nested):
    """Both form shapes must reach the selected role and preserve literal paths."""
    server, client, source, _, config = manual
    folder = config.parent / "skills@team"
    folder.mkdir()
    fields = dict(source_root=server._add_launch_root(str(source))["id"], source_path="",
                  agent_mode=mode, workflow="multi-evidence:verify", dut_name="DUT",
                  source_files=["DUT.v", "README.md"],
                  source_categories={"DUT.v": "main_verilog", "README.md": "requirement"})
    def settings(path, enabled):
        if nested:
            return {"workflow_settings": {"skill": {"extra_path": str(path), "enabled": enabled}}}
        return {"launch_options": {"extra_skill_path": str(path), "use_skill": enabled}}

    for invalid in (settings(folder.parent.parent, True), settings(folder, False),
                    {"launch_options": {"extra_args": ["--skill-path", str(folder)]}},
                    {"workflow_settings": {"unknown_section": {"enabled": False}}}):
        response = client.post("/api/launch/preview", json={**fields, **invalid})
        assert response.status_code == 400, response.text
    req = server._manual_launch_request({**fields, **settings(folder, True)})
    catalog, entry, _ = server._manual_launch_target(fields, require_source=True)
    _, resolved = server._manual_child_settings(catalog, entry, req)
    assert resolved.skill.enabled is True
    assert resolved.skill.extra_path == str(folder)
    assert not server._tasks


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_web_config_reference_boundaries(manual, mode):
    server, client, source, _, config = manual
    fields = dict(source_root=server._add_launch_root(str(source))["id"], source_path="",
                  agent_mode=mode, workflow="multi-evidence:verify", dut_name="DUT",
                  source_files=["DUT.v", "README.md"],
                  source_categories={"DUT.v": "main_verilog", "README.md": "requirement"})
    outside = config.parent.parent / "outside.yaml"
    outside.write_text("seed: 14")
    inner = config.parent / "inner.yaml"
    config.write_text("include: inner.yaml")
    for lookup in (f"include: {outside}", "include: ../outside.yaml",
                   f"seed: '$(ref: {outside}::seed)'"):
        inner.write_text(lookup)
        for candidate in (config, outside):
            response = client.post("/api/launch/preview", json={**fields, "config": str(candidate)})
            assert response.status_code == 400, response.text
    inner.write_text("seed: 24")
    assert client.post("/api/launch/preview", json={**fields, "config": str(config)}).status_code == 200
    assert not server._tasks


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_preview_exposes_only_applicable_task_switches_and_short_sources(manual, mode):
    server, client, source, _, config = manual
    with config.open("a") as stream:
        stream.write("\nskill: {enabled: true}\ntools: {context_management: true}\n")
    fields = dict(source_root=server._add_launch_root(str(source))["id"], source_path="",
                  agent_mode=mode, workflow="multi-evidence:verify", dut_name="DUT", config=str(config),
                  source_files=["DUT.v", "README.md"],
                  source_categories={"DUT.v": "main_verilog", "README.md": "requirement"})
    response = client.post("/api/launch/preview", json=fields)
    assert response.status_code == 200, response.text
    switches = response.json()["preferences"]
    expected = {"use_skill", "loop", "exit_on_completion", "enable_context_manage_tools"}
    if mode == "single":
        expected.update({"force_todo", "use_todo_tools"})
    assert switches.keys() == expected
    assert switches["use_skill"] == {"value": True, "source": config.name}
    assert switches["enable_context_manage_tools"] == {"value": True, "source": config.name}
    assert all(type(item["value"]) is bool and "/" not in item["source"] for item in switches.values())
    fields["launch_options"] = {"use_skill": False, "enable_context_manage_tools": False, "web_terminal": False}
    preview = server._preview_manual_launch(fields)
    assert "--no-web-terminal" in preview["command"].split()
    assert preview["preferences"]["use_skill"]["value"] is False
    assert preview["preferences"]["enable_context_manage_tools"]["value"] is False
    with pytest.raises(ValueError, match="Conflicting context tool"):
        server._manual_launch_request({**fields, "workflow_settings": {"tools.context_management": True}})
    assert not server._tasks and "preferences" not in server._manual_launch_request(fields)


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_web_stage_edits_checked_before_allocation(manual, mode):
    server, client, source, _, config = manual
    fields = dict(source_root=server._add_launch_root(str(source))["id"], source_path="",
                  agent_mode=mode, workflow="multi-evidence:verify", dut_name="DUT", config=str(config),
                  source_files=["DUT.v", "README.md"],
                  source_categories={"DUT.v": "main_verilog", "README.md": "requirement"})
    for options in ({"skip": [0], "unskip": [0]}, {"unskip": [1]}, {"extra_args": ["--skip", "1"]}):
        response = client.post("/api/launch/preview", json={**fields, "launch_options": options})
        assert response.status_code == 400, response.text
    response = client.post("/api/launch/preview", json={**fields, "launch_options": {"unskip": [0]}})
    assert response.status_code == 200 and "--unskip 0" in response.json()["command"]
    assert not server._tasks


@pytest.mark.parametrize("mode", ["single", "multi"])
@pytest.mark.parametrize("enabled", [True, False])
def test_web_log_paths_follow_task_and_execution(manual, mode, enabled):
    server, client, *_ = manual
    server.cfg.set_value("management.web.logging", {
        "enabled": True, "file": "system.log", "message_file": "messages.log"})
    task = submit(client, mode, launch_options=json.dumps({} if enabled else {"log": False}))
    root = finish_preparation(server, task)
    req = server._normalized_launch_request(server._get_task(task["task_id"])["waiting_request"])
    server._validated_launch_context(req)
    worker = server._managed_launch_request(req)
    assert worker["log"] is enabled
    if enabled:
        directory = root / "log"
        if mode == "multi":
            directory /= Path(task["task_id"]) / worker["client_id"]
        assert root / worker["log_file"] == directory / "system.log"
        assert root / worker["msg_file"] == directory / "messages.log"
    else:
        assert not worker.get("log_file") and not worker.get("msg_file")


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_web_restart_log_switch_round_trip(manual, monkeypatch, mode):
    server, client, *_ = manual
    server.cfg.set_value("management.web.logging", {
        "enabled": True, "file": "custom.log", "message_file": "chat.log"})
    task = submit(client, mode)
    root = finish_preparation(server, task)
    from types import SimpleNamespace
    monkeypatch.setattr(server, "_start_task_process",
                        lambda *_: SimpleNamespace(pid=99999999, poll=lambda: None))
    server.cfg.set_value("management.web.services.mcp.init_prompt", "verify@@local")
    key = task["task_id"]
    for changes, enabled in [(None, True), ({"log": False}, False), ({}, False), ({"log": True}, True), ({}, True)]:
        if changes is not None:
            server._run_relaunch({"task_id": key, "expected_client_id": task["client_id"], **changes})
        server._dispatch_waiting_tasks()
        task = server._get_task(key)
        assert task["process_status"] == "starting", task.get("error")
        worker = task["cli_args_structured"]
        assert {"services.mcp.init_prompt": "verify@@local"} in worker["launch_config"]["overrides"]
        assert "verify@local" not in " ".join(task["resolved_command"])
        assert worker["log"] is enabled
        if enabled:
            assert (root / worker["log_file"]).name == "custom.log"
            assert (root / worker["msg_file"]).name == "chat.log"
        else:
            assert not worker.get("log_file") and not worker.get("msg_file")
        task.update(process_status="stopped", task_outcome="cancelled", evidence_status="missing", resume_ready=True)
        server.management.close_task_runtime(key)
        server._save_db()


def test_launch_assets_match_the_served_content(manual):
    """Both Launch tabs must request the matching styles and scripts after an upgrade."""
    _, client, *_ = manual
    initial = client.get("/launch/")
    resume = client.get("/launch/?action=existing")
    assert initial.status_code == resume.status_code == 200
    assert initial.text == resume.text
    urls = re.findall(r'(?:src|href)="(/static/[^"]+)"', initial.text)
    assert {url.partition("?")[0] for url in urls} >= {
        "/static/share/launch.js", "/static/share/launch.css", "/static/share/launch-existing.js",
        "/static/share/launch-progress.js", "/static/share/launch-files.js", "/static/share/launch-receipt.js",
    }
    for url in urls:
        asset = client.get(url)
        assert asset.status_code == 200
        assert url.partition("?")[2] == "v=" + sha256(asset.content).hexdigest()[:16], url
    assert initial.headers["cache-control"] == resume.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_launch_defaults_follow_child_and_only_receipt_metadata_is_restored(manual, mode):
    """Read the configured task file before picking sources and compare it to the real admission."""
    server, client, source, _, config = manual
    server.cfg.set_value("management.target_configs", {"multi-evidence:verify": str(config)})
    fields = dict(agent_mode=mode, workflow="multi-evidence:verify")
    initial = client.get("/api/launch/config").json()["defaults"]
    choices = client.post("/api/launch/backends", json=fields).json()["defaults"]
    assert choices["config"] == str(config)
    assert ("interaction_mode" in choices) is (mode == "single")
    if mode == "single":
        assert choices == initial
    fields.update(dut_name="DUT", source_root=server._add_launch_root(str(source))["id"],
                  source_files=["DUT.v", "README.md"],
                  source_categories={"DUT.v": "main_verilog", "README.md": "requirement"})
    preview = client.post("/api/launch/preview", json=fields).json()
    for key in ("backend", "output", "use_skill", "agent_model_enabled"):
        assert choices[key] == preview["effective"][key]
    for key, pref in preview["preferences"].items():
        assert choices[key] == pref["value"]
    task = submit(client, mode, env=json.dumps({"JOB": "not-for-the-receipt"}))
    path = "/api/task/" + task["task_id"]
    assert "launch_summary" not in client.get(path).json()["task"]
    (source / "DUT.v").write_text("changed after admission")
    summary = client.get(path, params={"include_launch": True}).json()["task"]["launch_summary"]
    assert summary == {
        "backend": choices["backend"], "output": choices["output"], "config": str(config),
        "files": [{"name": "DUT.v", "path": "DUT.v", "category": "main_verilog", "size": len("module DUT; endmodule")},
                  {"name": "README.md", "path": "README.md", "category": "requirement", "size": len("DUT requirements")}],
    }


@pytest.mark.parametrize("locale", ["", ".en"])
def test_web_master_guide_launch_manifest(manual, locale):
    """Load the published Adder manifest and check the receipt against the prepared configuration."""
    from ucagent.core.agent.configuration import resolve_task_configuration

    server, client, source, *_ = manual
    server.cfg.set_value("management.catalog.application_selectors", ["toffee-ut"])
    server.cfg.set_value("management.catalog.allowed_workflows", ["toffee-ut:ut"])
    repo = Path(__file__).resolve().parents[1]
    guide = (repo / f"docs/content/02_usage/07_web_master{locale}.md").read_text()
    manifest, = (block.split("\n```")[0] for block in guide.split("```yaml\n")[1:]
                 if block.startswith("workflow: toffee-ut:ut\n"))
    for name in ("Adder.v", "README.md"):
        (source / name).write_bytes((repo / "examples/Adder" / name).read_bytes())
    (source / "defaults.yaml").write_text("seed: 42\n")
    (source / "knobs.yaml").write_text('runtime_options: {ut_run_seed: "$(ref: defaults.yaml::seed)"}\n')
    (source / "launch.yaml").write_text(manifest)
    root = server._add_launch_root(str(source))
    response = client.post("/api/launch/apply-yaml", json={"root_id": root["id"], "path": "launch.yaml"})
    assert response.status_code == 200, response.text
    data = response.json()
    roles = {"Adder.v": "main_verilog", "README.md": "requirement", "knobs.yaml": "config", "defaults.yaml": "config"}
    assert data["source_categories"] == roles
    fields = dict(data["fields"], source_root=root["id"], source_path=data["source_path"],
                  source_files=json.dumps(data["source_files"]), source_categories=json.dumps(roles),
                  workflow_settings=json.dumps({"runtime_options.agent_model_enabled": False}),
                  launch_options=json.dumps(dict(loop=False, exit_on_completion=False, tui=False, mcp_server=False)))
    preview = client.post("/api/launch/preview", json=fields)
    assert preview.status_code == 200, preview.text
    assert preview.json()["effective"]["agent_model_enabled"] is False
    start = client.post("/api/launch/start", data=fields)
    assert start.status_code == 200, start.text
    task = start.json()["task"]
    workspace = finish_preparation(server, task)
    config = server._get_task(task["task_id"])["waiting_request"]["config"]
    resolved = resolve_task_configuration(str(workspace), "Adder", config_file=config, applications=["toffee-ut:ut"])
    assert resolved.cfg.runtime_options.ut_run_seed == 42
    detail = client.get("/api/task/" + task["task_id"], params={"include_logs": False, "include_launch": True})
    summary = detail.json()["task"]["launch_summary"]
    assert summary["config"] == "knobs.yaml"
    assert {item["path"]: item["category"] for item in summary["files"]} == roles

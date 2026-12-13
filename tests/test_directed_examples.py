"""Exercise the example configurations through their real framework entry points."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ucagent import VerifyAgent
from ucagent.runtime.host import RuntimeHost
from ucagent.util.workspace_cleanup import clean_project

ROOT = Path(__file__).resolve().parents[1]


def test_mini_workflow_assembly(tmp_path, monkeypatch):
    """Resolve both stages, register the example tools, and exercise each Markdown gate."""
    example = ROOT / 'examples/MiniWorkflow'
    monkeypatch.syspath_prepend(str(example))
    shutil.copytree(example / 'Calculator', tmp_path / 'Calculator')
    agent = VerifyAgent(str(tmp_path), 'Calculator', None, config_file=str(example / 'mini.yaml'),
                        guide_doc_path=[str(example / 'guide_doc')], no_embed_tools=True, no_history=True,
                        cfg_override=[{'common.agent.backend.key_name': 'blank'},
                                      {'common.agent.langfuse.enable': False}])
    host = RuntimeHost(agent)
    host.start()
    try:
        assert {'CountWords', 'ExtractSections'} <= {tool.name for tool in agent.test_tools}
        first, second = agent.stage_manager.stages
        for stage, suffix in ((first, 'analysis'), (second, 'documentation')):
            checker, = [c for c in stage.checker if type(c).__name__ == 'MarkdownFormatChecker']
            document = tmp_path / f'documents/Calculator_{suffix}.md'
            document.parent.mkdir(exist_ok=True)
            document.write_text('first\nsecond\\nthird')
            ok, result = checker.do_check()
            assert not ok and result['line'] == 2
            document.write_text('first\nsecond\nthird')
            assert checker.do_check()[0]
    finally:
        host.request_shutdown()
        assert host.wait(3)['instance'] == 'closed'


@pytest.fixture
def isolated_make(monkeypatch):
    """Keep parent Make jobs and exported overrides out of the example subprocesses."""
    for key in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS', 'MAKEOVERRIDES', 'BASELINE', 'WORKSPACE',
                'WORKFLOW_WORKSPACE', 'MCP_SERVER_PORT'):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize('custom', [False, True])
def test_increment_projects(tmp_path, monkeypatch, isolated_make, custom):
    """Prepare both revisions, reject overwrites, and clean only the selected project."""
    example = tmp_path / 'examples/IncrementTest'
    shutil.copytree(ROOT / 'examples/IncrementTest', example, ignore=shutil.ignore_patterns('output', 'workspace'))
    shutil.copytree(ROOT / 'examples/Adder', example.parent / 'Adder', ignore=shutil.ignore_patterns('output', 'workspace'))
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join([str(ROOT), os.environ.get('PYTHONPATH', '')]))
    standard = tmp_path / 'workspace/Adder'
    standard.mkdir(parents=True)
    (standard / 'keep').write_text('standard project')
    baseline, changed = tmp_path / 'workspace/Adder_baseline', tmp_path / 'workspace/Adder_changed'
    command = ['make', '-j1', '-C', str(example), f'PYTHON={sys.executable}', 'UCAGENT=true']
    if custom:
        baseline, changed = tmp_path / 'custom baseline', tmp_path / 'custom changed'
        command.extend([f'BASELINE={baseline}', f'WORKSPACE={changed}'])
    for action in ('baseline', 'prepare', 'verify'):
        subprocess.run([*command, action], check=True, timeout=45)
    assert (baseline / 'Adder/Adder.v').read_bytes() == (ROOT / 'examples/Adder/Adder.v').read_bytes()
    assert (changed / 'Adder/Adder.v').read_bytes() == (example / 'Adder_new.v').read_bytes()
    (baseline / 'result').write_text('saved state')
    subprocess.run([*command, 'resume_baseline'], check=True, timeout=20)
    assert (baseline / 'result').read_text() == 'saved state'
    (baseline / 'Adder/README.md').write_text('local spec')
    (changed / 'Adder/Adder.v').write_text('local edits')
    for action in ('baseline', 'resume_baseline', 'prepare', 'verify'):
        assert subprocess.run([*command, action], timeout=20).returncode != 0
    assert (baseline / 'Adder/README.md').read_text() == 'local spec'
    assert (changed / 'Adder/Adder.v').read_text() == 'local edits'
    assert clean_project(changed) and baseline.exists()
    assert clean_project(baseline)
    assert (standard / 'keep').read_text() == 'standard project'


@pytest.mark.parametrize('override', ['WORKSPACE=', 'BASELINE=', 'WORKSPACE=.', 'WORKSPACE=/',
                                      'WORKSPACE=original', 'WORKSPACE=original/sub', 'WORKSPACE=link/sub',
                                      'WORKSPACE=../Adder/sub', 'BASELINE=.git/sub',
                                      'BASELINE=../../workspace/Adder', 'WORKSPACE=../../workspace/Adder/sub'])
def test_increment_rejects_unsafe_paths(tmp_path, isolated_make, override):
    """Fail before preparing anything in a shared, nested or redirected directory."""
    example = tmp_path / 'examples/IncrementTest'
    example.mkdir(parents=True)
    for name in ('Makefile', 'workspace.py'):
        shutil.copyfile(ROOT / 'examples/IncrementTest' / name, example / name)
    (example / 'link').symlink_to(tmp_path, target_is_directory=True)
    result = subprocess.run(['make', 'prepare', f'PYTHON={sys.executable}', 'BASELINE=original',
                             'WORKSPACE=changed', override], cwd=example,
                            text=True, capture_output=True, timeout=15)
    assert result.returncode != 0 and 'Traceback' not in result.stderr
    assert not (tmp_path / 'sub').exists() and not (example / 'changed').exists()
    assert not (tmp_path / 'workspace').exists()


@pytest.mark.parametrize('custom', [False, True])
def test_generated_workflow_launches(tmp_path, isolated_make, monkeypatch, custom):
    """Make must resolve child workspaces in the selected directory and keep streams distinct from MCP."""
    from examples.workflow_builder.tools.workflow_builder.core import generate_makefile
    from ucagent.interfaces.cli.arguments import get_args

    (tmp_path / 'Makefile').write_text(generate_makefile({'workflow': {'name': 'demo'}}))
    workspace = tmp_path / 'other' if custom else tmp_path
    if custom:
        monkeypatch.setenv('WORKFLOW_WORKSPACE', str(workspace))
        monkeypatch.setenv('MCP_SERVER_PORT', '5012')
    for target in ('run', 'run_inc', 'run_tui', 'run_inc_tui', 'smoke'):
        result = subprocess.run(['make', '-n', '-C', str(tmp_path), target, 'UCAGENT=ucagent',
                                 'PYTHON=python3', 'RUN_MSG=test', 'TARGET=task', 'SMOKE_TARGET=task'],
                                check=True, capture_output=True, text=True, timeout=10)
        launch, = [line.split('ucagent ', 1)[1] for line in result.stdout.replace('\\\n', '').splitlines()
                   if 'ucagent ' in line and '--config' in line]
        argv = shlex.split(launch.split(';', 1)[0].split('2>&1', 1)[0])
        assert argv[:2] == [str(workspace), 'task']
        args = get_args(argv)
        assert args.stream_output and not args.mcp_server
        assert args.mcp_server_port == (5012 if custom else -1)


@pytest.mark.parametrize('backend,argument', [('verilator', '+verilator+seed+23'),
                                               ('vcs', '+ntb_random_seed=23'), ('uvs', None)])
def test_native_seed_declaration(tmp_path, monkeypatch, backend, argument):
    """Declare only a seed supplied to the native constructor; unseeded runs stay undeclared."""
    pytest.importorskip('toffee')
    from examples.ToffeeUT import fixtures

    (tmp_path / 'workspace.json').write_text('{"duts": ["Adder"]}')
    monkeypatch.setattr(fixtures, '__file__', str(tmp_path / 'conftest.py'))
    constructor = Mock(SIMULATOR=backend)
    monkeypatch.setattr(fixtures, 'import_module', Mock(return_value=SimpleNamespace(DUTAdder=constructor)))
    request = SimpleNamespace(config=Mock(), node=SimpleNamespace(user_properties=[]))
    request.config.getoption.return_value = 23
    fixture = fixtures.native_dut.__wrapped__(request, Mock(), lambda cls, *args: args)
    try:
        assert next(fixture) is constructor.return_value
        constructor.assert_called_once_with(*([argument] if argument else []))
        assert request.node.user_properties == ([('toffee_ut_seed', 23)] if argument else [])
    finally:
        fixture.close()
    constructor.return_value.Finish.assert_called_once_with()

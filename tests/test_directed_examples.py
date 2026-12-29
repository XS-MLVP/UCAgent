"""Exercise the example configurations through their real framework entry points."""

import json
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
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.runtime.host import RuntimeHost
from ucagent.util.workspace_cleanup import clean_workspace

ROOT = Path(__file__).resolve().parents[1]


def test_mini_workflow_assembly(tmp_path, monkeypatch):
    """Check the rendered reading requirements and actionable document diagnostics."""
    example = ROOT / 'examples/MiniWorkflow'
    monkeypatch.syspath_prepend(str(example))
    shutil.copytree(example / 'Calculator', tmp_path / 'Calculator')
    agent = VerifyAgent(str(tmp_path), 'Calculator', None, config_file=str(example / 'mini.yaml'),
                        guide_doc_path=[str(example / 'guide_doc')], no_embed_tools=True, no_history=True,
                        cfg_override=[{'common.agent.backend.key_name': 'langchain'},
                                      {'common.agent.langfuse.enable': False}])
    host = RuntimeHost(agent)
    host.start()
    try:
        assert {'CountWords', 'ExtractSections'} <= {tool.name for tool in agent.test_tools}
        first, second = agent.stage_manager.stages
        manager = agent.stage_manager
        read = agent.get_tool_by_name('ReadTextFile')
        read.invoke({'path': 'guide_doc/project_analysis_guide.md'})
        failure = manager.check(0)['failure_summary']
        assert failure['error_code'] == 'REFERENCE_FILES_UNREAD'
        assert failure['observed']['unread_files'] == ['Calculator/README.md']
        read.invoke({'path': 'Calculator/README.md'})
        failure = manager.check(0)['failure_summary']
        assert failure['error_code'] == 'WORD_COUNT_INPUT_MISSING'
        assert failure['artifact'] == 'documents/Calculator_analysis.md'
        for stage, suffix in ((first, 'analysis'), (second, 'documentation')):
            checker, = [c for c in stage.checker if type(c).__name__ == 'MarkdownFormatChecker']
            document = tmp_path / f'documents/Calculator_{suffix}.md'
            document.parent.mkdir(exist_ok=True)
            document.write_text('first\nsecond\\nthird')
            ok, result = checker.do_check()
            assert not ok and result['location'] == f'documents/Calculator_{suffix}.md:2'
            assert result['error_code'] == 'MARKDOWN_ESCAPED_NEWLINE'
            document.write_text('first\nsecond\nthird')
            assert checker.do_check()[0]
        failure = manager.check(0)['failure_summary']
        assert failure['error_code'] == 'WORD_COUNT_BELOW_MINIMUM'
        assert failure['observed']['counted_units'] == 3
        (tmp_path / 'documents/Calculator_analysis.md').write_text('word ' * 500)
        assert manager.check(0)['check_pass']
        inputs = tmp_path / 'Calculator'
        inputs.rename(tmp_path / 'saved')
        failure = manager.check(0)['failure_summary']
        assert failure['error_code'] == 'REQUIRED_INPUT_UNAVAILABLE'
        assert failure['artifact'] == 'Calculator/README.md'
        (tmp_path / 'saved').rename(inputs)
        read.invoke({'path': 'Calculator/README.md'})
        manager.set_current_stage_journal('Reviewed the README and prepared the analysis.')
        manager.complete(0)
        assert manager.get_current_stage() is second
        read.invoke({'path': 'documents/Calculator_analysis.md'})
        read.invoke({'path': 'guide_doc/documentation_template.md'})
        document = tmp_path / 'documents/Calculator_documentation.md'
        template = (example / 'guide_doc/documentation_template.md').read_text()
        canonical = template.split('```markdown\n', 1)[1].split('```', 1)[0]
        headings = [line for line in canonical.splitlines() if line.startswith('## ')]
        assert len(headings) == 4
        path = {'file_path': 'documents/Calculator_documentation.md'}
        extract = agent.get_tool_by_name('ExtractSections')
        for replacement in (headings[0][:-1], f'```markdown\n\n{headings[0]}\n\n```', headings[1]):
            document.write_text(canonical.replace(headings[0], replacement))
            assert headings[0] not in extract.invoke(path)
            failure = manager.check(1)['failure_summary']
            assert failure['error_code'] == 'REQUIRED_SECTIONS_INVALID'
        document.write_text(canonical)
        extracted = extract.invoke(path)
        assert all(heading in extracted for heading in headings)
        assert 'Calculator_documentation.md' in agent.get_tool_by_name('CountWords').invoke(path)
        assert manager.check(1)['check_pass']
        for invalid in (str(document), '../outside.md'):
            assert headings[0] not in extract.invoke({'file_path': invalid})
    finally:
        host.request_shutdown()
        assert host.wait(3)['instance'] == 'closed'


def test_custom_checker_stage(tmp_path, monkeypatch):
    """Exercise the documented CustomChecker through stage validation and file tools."""
    example = ROOT / 'examples/CustomChecker'
    monkeypatch.syspath_prepend(str(example))
    agent = VerifyAgent(str(tmp_path), 'fish', None, config_file=str(example / 'joke.yaml'),
                        no_embed_tools=True, no_history=True,
                        cfg_override=[{'common.agent.backend.key_name': 'langchain'},
                                      {'common.agent.langfuse.enable': False}])
    host = RuntimeHost(agent)
    host.start()
    try:
        manager = agent.stage_manager
        write = agent.get_tool_by_name('EditTextFile')
        assert manager.check(0)['failure_summary']['error_code'] == 'JOKE_UNREADABLE'
        for content, code in [('Fish', 'JOKE_CHARACTER_MISSING'), ('Jimmy', 'JOKE_LENGTH'),
                              ('Jimmy' + 'x' * 196, 'JOKE_LENGTH')]:
            write.invoke({'path': 'joke.md', 'content': content})
            failure = manager.check(0)['failure_summary']
            assert failure['error_code'] == code and failure['artifact'] == 'joke.md'
            assert failure['next_action']
        for length in (100, 200):
            write.invoke({'path': 'joke.md', 'content': 'JIMMY ' + 'x' * (length - 6)})
            assert manager.check(0)['check_pass']
        manager.set_current_stage_journal('Verified the example stage and its length boundaries.')
        assert manager.complete(0)['complete']
    finally:
        host.request_shutdown()
        assert host.wait(3)['instance'] == 'closed'


def test_gencov_checks_the_task_workspace_from_another_directory(tmp_path, monkeypatch):
    """Exercise the rendered checker command with a separate launch directory and custom output."""
    example = ROOT / 'examples/Gencov/GenCov'
    workspace = tmp_path / 'task'
    (workspace / 'IFU/gencov').mkdir(parents=True)
    (workspace / 'IFU/spec').mkdir()
    shutil.copy(example / 'check_tp_consistency.py', workspace / 'IFU/gencov')
    (workspace / 'IFU/spec/IFU_verification_plan.hvp').write_text('feature CK-SAMPLE')
    monkeypatch.chdir(tmp_path)
    agent = VerifyAgent(str(workspace), 'IFU', 'checks', config_file=str(example / 'gencov.yaml'),
                        no_embed_tools=True, no_history=True,
                        cfg_override=[{'common.agent.backend.key_name': 'langchain'},
                                      {'common.agent.langfuse.enable': False}])
    try:
        stage = next(s for s in agent.stage_manager.stages if s.name == 'consistency_check')
        checker, = [c for c in stage.checker if type(c).__name__ == 'BashScriptChecker']
        coverage = workspace / 'checks/IFU_fcov.sv'
        coverage.parent.mkdir(exist_ok=True)
        coverage.write_text('// CK-OTHER')
        assert not checker.do_check()[0]
        assert 'CK-SAMPLE' in (coverage.parent / 'tp_consistency_report.md').read_text()
        coverage.write_text('// CK-SAMPLE')
        assert checker.do_check()[0]
    finally:
        agent._startup_cleanup.close()


def test_custom_tool_local_and_mcp():
    """The checked-in no-argument tool must work locally and over MCP."""
    import asyncio
    from examples.CustomTools.my_tools import MyCustomTool

    tool = MyCustomTool()
    expected = 'MyCustomTool has been executed successfully.'
    assert tool.invoke({}) == expected
    converted = to_mcp_tool(tool)
    assert converted.parameters['properties'] == {}
    assert asyncio.run(converted.fn()) == expected


@pytest.fixture
def isolated_make(monkeypatch):
    """Keep parent Make jobs and exported overrides out of the example subprocesses."""
    for key in ('MAKEFLAGS', 'MFLAGS', 'GNUMAKEFLAGS', 'MAKEOVERRIDES', 'BASELINE', 'WORKSPACE',
                'PROJECT_ROOT',
                'WORKFLOW_WORKSPACE', 'MCP_SERVER_PORT'):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize('custom', [False, True])
def test_increment_projects(tmp_path, monkeypatch, isolated_make, custom):
    """Prepare both revisions, reject overwrites, and clean only the selected project."""
    example = tmp_path / 'examples/IncrementTest'
    shutil.copytree(ROOT / 'examples/IncrementTest', example, ignore=shutil.ignore_patterns('output', 'workspace'))
    shutil.copytree(ROOT / 'examples/Adder', example.parent / 'Adder', ignore=shutil.ignore_patterns('output', 'workspace'))
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join([str(ROOT), os.environ.get('PYTHONPATH', '')]))
    standard = tmp_path / 'workspace/task-99@Adder@toffee-ut@ut'
    standard.mkdir(parents=True)
    (standard / 'keep').write_text('standard project')
    project_root = tmp_path / 'workspace/increment-test'
    runner = tmp_path / 'client.py'
    runner.write_text("""
from pathlib import Path
import sys
from ucagent.interfaces.cli.arguments import get_args
from ucagent.core.plugins import resolve_application_selection
from ucagent.runtime.task_workspaces import prepare_new_task
args = get_args()
if args.source:
    _, (_, workflow) = resolve_application_selection(args.applications)
    prepare_new_task(workspace_root=args.workspace, source=args.source, dut=args.dut,
                     workflow_ref='toffee-ut:ut', workflow=workflow, task_name=args.task_name)
else:
    assert Path(args.workspace, '.ucagent/workspace.json').is_file()
""")
    command = ['make', '-j1', '-C', str(example), f'PYTHON={sys.executable}', f'UCAGENT={sys.executable} "{runner}"']
    if custom:
        project_root = tmp_path / 'custom root'
    command.append(f'PROJECT_ROOT={project_root}')
    for action in ('baseline', 'verify'):
        subprocess.run([*command, action], check=True, timeout=45)
    baseline = next(project_root.glob('task-*@Adder@toffee-ut@ut@baseline'))
    changed = next(project_root.glob('task-*@Adder@toffee-ut@ut@changed'))
    assert (baseline / 'Adder/Adder.v').read_bytes() == (ROOT / 'examples/Adder/Adder.v').read_bytes()
    assert (changed / 'Adder/Adder.v').read_bytes() == (example / 'Adder_new.v').read_bytes()
    (baseline / 'result').write_text('saved state')
    subprocess.run([*command, 'resume_baseline'], check=True, timeout=20)
    assert (baseline / 'result').read_text() == 'saved state'
    (baseline / 'Adder/README.md').write_text('local spec')
    (changed / 'Adder/Adder.v').write_text('local edits')
    for action in ('baseline', 'resume_baseline', 'verify'):
        assert subprocess.run([*command, action], timeout=20).returncode != 0
    assert (baseline / 'Adder/README.md').read_text() == 'local spec'
    assert (changed / 'Adder/Adder.v').read_text() == 'local edits'
    assert clean_workspace(changed) and baseline.exists()
    assert clean_workspace(baseline)
    assert (standard / 'keep').read_text() == 'standard project'


@pytest.mark.parametrize('override', ['PROJECT_ROOT=', 'PROJECT_ROOT=.', 'PROJECT_ROOT=/',
                                      'PROJECT_ROOT=original', 'PROJECT_ROOT=original/sub', 'PROJECT_ROOT=link/sub',
                                      'PROJECT_ROOT=../Adder/sub', 'PROJECT_ROOT=.git/sub'])
def test_increment_rejects_unsafe_paths(tmp_path, isolated_make, override):
    """Fail before preparing anything in a shared, nested or redirected directory."""
    example = tmp_path / 'examples/IncrementTest'
    example.mkdir(parents=True)
    for name in ('Makefile', 'workspace.py'):
        shutil.copyfile(ROOT / 'examples/IncrementTest' / name, example / name)
    (example / 'link').symlink_to(tmp_path, target_is_directory=True)
    result = subprocess.run(['make', 'verify', f'PYTHON={sys.executable}', override], cwd=example,
                            text=True, capture_output=True, timeout=15)
    assert result.returncode != 0 and 'Traceback' not in result.stderr
    assert not (tmp_path / 'sub').exists() and not (example / 'changed').exists()
    assert not (tmp_path / 'workspace').exists()


def test_builder_starts_and_creates_a_sibling_candidate(tmp_path, isolated_make, monkeypatch):
    """Start with Make's actual output scope and build the candidate without pre-creating its root."""
    import yaml

    example = ROOT / 'examples/workflow_builder'
    monkeypatch.delenv('OUT', raising=False)
    monkeypatch.setenv('UCAGENT_WORKSPACE', str(tmp_path))
    monkeypatch.chdir(tmp_path)
    recipe = subprocess.check_output(['make', '-n', '-C', str(example), 'run', 'LOCAL_CONFIG=/dev/null',
                                      f'UCAGENT_HOME={ROOT}', f'WS={tmp_path}'], text=True, timeout=10)
    output, = [shlex.split(line.rstrip("\\ "))[1] for line in recipe.splitlines() if line.strip().startswith('--output ')]
    shutil.copytree(example / 'wfgen', tmp_path / 'wfgen')
    agent = VerifyAgent(str(tmp_path), 'workflow', output, config_file=str(example / 'config.yaml'),
                        guide_doc_path=[str(example / 'guide_doc')], no_embed_tools=True,
                        cfg_override=[{'common.agent.backend.key_name': 'langchain'},
                                      {'common.agent.langfuse.enable': False}])
    try:
        assert (tmp_path / '.ucagent/history/wfgen/workflow_build_schema.yaml').is_file()
        assert not (tmp_path / 'workflow').exists()
        stages = {stage.name: stage for stage in agent.stage_manager.stages}
        assert "base_dir='.'" in str(stages['build_initial_template'].task())
        design_stage = stages['design_complete_runtime_configs']
        spec_path = 'workflow/.workflow/workflow_spec.yaml'
        assert spec_path in design_stage.reference_file_patterns
        spec = yaml.safe_load((example / 'tools/workflow_builder/test_data/workflow_build.yaml').read_text())
        spec['root'] = {'path': 'workflow', 'overwrite': False}
        (tmp_path / 'wfgen/workflow_build.yaml').write_text(yaml.safe_dump(spec, allow_unicode=True))
        tool = agent.get_tool_by_name('WorkflowBuilder')
        args = {'build_config_path': 'wfgen/workflow_build.yaml'}
        assert 'WorkflowBuilder completed' in tool.invoke(args)
        assert (tmp_path / 'workflow/config.yaml').is_file()
        design_stage.refresh_reference_files()
        assert spec_path in design_stage.reference_files
        from examples.workflow_builder.tools.workflow_builder.uc_checkers import validate_runtime_contract

        candidate = tmp_path / 'workflow'
        passed, report = validate_runtime_contract(candidate)
        assert not passed  # The initial skeleton still lacks the incremental workflow.
        assert not (candidate / 'config/inc.yaml').exists()
        assert report['runtime_input_errors'] == []
        makefile = candidate / 'Makefile'
        makefile.write_text(makefile.read_text().replace('--root "$(WORKFLOW_WORKSPACE)"', '--root elsewhere', 1))
        passed, report = validate_runtime_contract(candidate)
        assert not passed
        assert [error.split(':')[0] for error in report['runtime_input_errors']] == ['run']
        assert 'PATH-004' in tool.invoke({**args, 'base_dir': '.'})
    finally:
        agent._startup_cleanup.close()


def test_builder_sessions_use_the_requested_business_workspace(tmp_path, isolated_make, monkeypatch):
    """Run the inner Make commands from the session directory with different local defaults."""
    for name in ('WS', 'WFB_WORKSPACE', 'INPUT_DIR', 'WORKFLOW_BUILDER_HOME'):
        monkeypatch.delenv(name, raising=False)
    workspace = tmp_path / 'business/workspace'
    workspace.mkdir(parents=True)
    (tmp_path / 'Makefile').write_text(
        'WS ?= /other/workspace\nWFB_WORKSPACE ?= $(WS)\nINPUT_DIR ?= $(abspath $(WS)/../input)\n'
        'run run_cli run_inc run_eval:\n\t@echo "$@ $(WS) $(WFB_WORKSPACE) $(INPUT_DIR) $(MCP_SERVER_PORT)"\n')
    for target, inner in [('session', 'run'), ('session_cli', 'run_cli'),
                          ('session_inc', 'run_inc'), ('session_eval', 'run_eval')]:
        inputs = tmp_path / 'custom' if target == 'session_cli' else workspace.parent / 'input'
        args = ['make', '-n', '-C', str(ROOT / 'examples/workflow_builder'), target, 'LOCAL_CONFIG=/dev/null',
                f'WORKFLOW_BUILDER_HOME={tmp_path}', f'WS={workspace}', 'MCP_SERVER_PORT=-1']
        if target == 'session_cli':
            args.append(f'INPUT_DIR={inputs}')
        recipe = subprocess.check_output(args, text=True, timeout=10)
        command, = [shlex.split(line)[-2] for line in recipe.splitlines()
                    if line.startswith('tmux send-keys ') and 'make -f ' in line]
        result = subprocess.check_output(shlex.split(command), cwd=workspace, text=True, timeout=10)
        assert result.strip() == f'{inner} {workspace} {workspace} {inputs} -1'


@pytest.mark.parametrize('custom', [False, True])
def test_generated_workflow_launches(tmp_path, isolated_make, monkeypatch, custom):
    """Make must resolve child workspaces in the selected directory and keep streams distinct from MCP."""
    from examples.workflow_builder.tools.workflow_builder.core import generate_makefile
    from ucagent.interfaces.cli.arguments import get_args

    (tmp_path / 'Makefile').write_text(generate_makefile({
        'workflow': {'name': 'demo'},
        'runtime_contract': {'required_input': [{'path': 'README', 'type': 'file'}]},
    }))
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
        if target in ("run", "run_inc", "smoke"):
            assert "ucagent.interfaces.cli.automatic" in result.stdout and argv.pop(0) == "--"
        assert argv[:4] == ['run', str(workspace), '--root', str(workspace)]
        assert argv[argv.index('--dut') + 1] == 'task'
        assert json.loads(argv[argv.index('--prepare') + 1]) == {'project_layout': True}
        args = get_args(argv)
        assert args.stream_output and args.mcp in (None, "off")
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


def test_replay_checks_target_before_creating_controller_state(tmp_path, monkeypatch):
    """A misplaced replay must leave unrelated directories untouched."""
    from examples.ToffeeUT import run

    monkeypatch.setattr(sys, "argv", ["run", "Mux", "--workspace", str(tmp_path), "--replay", "tests/test_mux.py::test_select[0]"])
    with pytest.raises(SystemExit) as error:
        run.main()
    assert error.value.code == 2
    assert not list(tmp_path.iterdir())


def test_replay_is_bound_to_exact_node_and_existing_build(tmp_path, monkeypatch, capsys):
    """Use the prepared task and current run evidence, never a partial selector or a different simulator."""
    import json
    from examples.ToffeeUT import run
    from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity

    run.load_plugin("toffee-ut")
    from toffee_ut.simulation import pytest_runner
    from toffee_ut.workspace import layout

    task, path = allocate_task_workspace(tmp_path, "Mux", "toffee-ut:ut")
    write_workspace_identity(path, "single", "Mux", prepared=True, task_id=task, workflow="toffee-ut:ut")
    project = path / "ut_project"
    (project / "results/run").mkdir(parents=True)
    node = "tests/test_mux.py::test_select[0]"
    cases = project / "results/run/cases.json"
    cases.write_text(json.dumps({"collection": [node]}))
    current = Mock(side_effect=lambda *args, **kwargs: print("Checking evidence"))
    run_tests = Mock(return_value={"ok": True, "run": "results/run", "tests": {"PASS": 1}})
    monkeypatch.setattr(layout, "project_layout", lambda *_: {"root": project})
    monkeypatch.setattr(pytest_runner, "current_run", current)
    monkeypatch.setattr(pytest_runner, "run_tests", run_tests)
    argv = ["run", "Mux", "--workspace", str(path), "--replay", node]
    monkeypatch.setattr(sys, "argv", argv)
    capsys.readouterr()
    assert run.main() == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["nodes"] == [node]
    assert "Checking evidence" in output.err
    current.assert_called_once_with(path, "ut_project", "Mux", nodeid=node)
    run_tests.assert_called_once_with(path, "Mux", targets=[node])
    cases.write_text(json.dumps({"collection": [node, node.replace("[0]", "[1]")]}))
    with pytest.raises(ValueError, match="exactly"):
        run.main()
    monkeypatch.setattr(sys, "argv", [*argv, "--simulator", "vcs"])
    with pytest.raises(SystemExit) as error:
        run.main()
    assert error.value.code == 2
    assert run_tests.call_count == 2


def test_gencov_requires_nonempty_reference_labels(tmp_path):
    script = ROOT / "examples/Gencov/GenCov/check_tp_consistency.py"
    hvp, cov = tmp_path / "x.hvp", tmp_path / "x.sv"
    for plan, actual, status in [("", "", 2), ("no labels", "no labels", 2), ("CK-A", "", 1),
                                 ("CK-A", "CK-A CK-B", 1), ("CK-A", "CK-A", 0)]:
        hvp.write_text(plan)
        cov.write_text(actual)
        result = subprocess.run([sys.executable, str(script), "--hvp", str(hvp), "--cov", str(cov)],
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == status, result.stdout + result.stderr


def test_gencov_every_launch_checks_prepared_inputs(tmp_path, isolated_make):
    """Missing, inconsistent or stale inputs cannot be accepted or silently replaced."""
    source = ROOT / "examples/Gencov"
    for folder in ("GenCov", "IFU"):
        shutil.copytree(source / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(source / "Makefile", tmp_path)

    def make(target="prepare_IFU"):
        return subprocess.run(["make", target, f"PYTHON={sys.executable}", "CMD=true"], cwd=tmp_path,
                              capture_output=True, text=True, timeout=15)

    plan, = (tmp_path / "IFU/hvp").glob("*.hvp")
    other, = (tmp_path / "IFU/spec").glob("*.hvp")
    original = plan.read_bytes()
    plan.rename(tmp_path / "saved")
    other.rename(tmp_path / "other")
    assert make().returncode and not (tmp_path / "output/IFU").exists()
    plan.write_bytes(original)
    other.write_text("CK-CONFLICT")
    assert make().returncode
    other.write_bytes(original)
    result = make()
    assert not result.returncode, result.stdout + result.stderr
    prepared = tmp_path / "output/IFU"
    copied = prepared / "spec/IFU_verification_plan.hvp"
    plan.write_text("CK-NEW")
    other.write_text("CK-NEW")
    assert make().returncode and copied.read_bytes() == original
    plan.write_bytes(original)
    other.write_bytes(original)
    for path in (copied, prepared / "gencov/skeletons/fcov.sv",
                 prepared / "rtl/bosc_Ifu.sv", prepared / "gencov/check_tp_consistency.py"):
        saved = path.rename(tmp_path / "moved")
        for target in ("prepare_IFU", "gencov_IFU", "gencov_mcp_IFU"):
            assert make(target).returncode and not path.exists()
        saved.rename(path)
    assert not make().returncode

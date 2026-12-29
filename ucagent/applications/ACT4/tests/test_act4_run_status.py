"""Verify read-only reporting, process ownership, and distinct validation scopes."""

import json
import hashlib
import os
from pathlib import Path

import pytest
import yaml

from ucagent_act4.run_config import main as launch
from ucagent.util.config import Config
from ucagent_act4.run_status import GenerationActivity, read_status
from ucagent_act4.xiangshan_bundle import sha256


def test_status_never_initializes_workspace(tmp_path):
    """A status query on an empty workspace creates no runtime state."""
    with pytest.raises(FileNotFoundError):
        read_status(tmp_path)
    assert not list(tmp_path.iterdir())


def test_status_reads_only_current_authenticated_review_progress(tmp_path):
    """Suppress old phases and modified progress counts even when their files still exist."""
    runtime = tmp_path / '.ucagent'
    runtime.mkdir()
    (runtime / 'act4-run.yaml').write_text(yaml.safe_dump({'act4_run': {'suite': 'H', 'output': 'out', 'workspace': str(tmp_path)}}))
    review_dir = 'out/intermediate/H/review'
    review = tmp_path / review_dir
    review.mkdir(parents=True)
    progress = {'phase': 'final', 'total': 7, 'fresh': 2, 'reused': 1, 'remaining': 4}
    record = review / 'progress-final.json'
    record.write_text(json.dumps(progress))
    info = {'stage_index': 4, 'stages_info': {'4': {'is_completed': False, 'task': {'title': '05-review_repair-review'}}},
            'stage_data': {f'act4_review:{review_dir}:H': {'progress-final': hashlib.sha256(json.dumps(progress, sort_keys=True).encode()).hexdigest()}}}
    checkpoint = runtime / 'ucagent_info.json'
    checkpoint.write_text(json.dumps(info))
    assert read_status(tmp_path)['review_progress'] == progress
    record.write_text(json.dumps({**progress, 'remaining': 0}))
    assert read_status(tmp_path)['review_progress'] is None
    record.write_text(json.dumps(progress))
    info['stages_info']['4']['task']['title'] = '06-verify_completed_capabilities-check'
    checkpoint.write_text(json.dumps(info))
    assert read_status(tmp_path)['review_progress'] is None


def test_launch_lock_and_last_formal_validation(tmp_path, monkeypatch):
    """Inspect a live run without starting a second writer or trusting diagnostic successes."""
    source = tmp_path / "run.yaml"
    workspace = tmp_path / "run"
    source.write_text(yaml.safe_dump({"schema_version": 1, "suite": "H", "workspace": "run", "workflow": "privileged-suite-generation"}))

    def active(command, **kwargs):
        """Simulate a running child while retaining the real lock and official snapshots."""
        assert kwargs["pass_fds"] and read_status(workspace)["process"] == "running"
        assert read_status(workspace)['activity']['loop'] == 'unknown'
        assert read_status(workspace)['attention_reason'] is None
        hook = GenerationActivity()
        assert hook.runtime_activity_sink(Config({}), workspace) is None
        task = Path(command[1])
        sink = hook.runtime_activity_sink(Config({'act4_run': {'workspace': str(task)}}), task)
        sink({'service': 'ready', 'loop': 'failed', 'reason': 'rate_limited', 'last_activity_at': 42, 'check': None})
        assert read_status(workspace)['activity']['reason'] == 'rate_limited'
        assert read_status(workspace)['attention_reason'] == 'loop_failed'
        with pytest.raises(SystemExit):
            launch([str(source)])
        return 0

    monkeypatch.setattr("ucagent_act4.run_config.subprocess.call", active)
    assert launch([str(source)]) == 0
    run_root = workspace
    workspace = run_root / "task-1@H@act4@privileged-suite-generation"
    assert read_status(run_root) == read_status(workspace)
    runtime = workspace / ".ucagent"
    (runtime / "ucagent_info.json").write_text(json.dumps({"stage_index": 1, "stages_info": {"1": {"task": {"title": "build"}, "is_completed": False}}}))
    (runtime / "last_validation.json").write_text(json.dumps({"operation": "Complete", "stage_index": 1, "passed": False, "diagnostic": {"owner": "assets"}}))
    reports = workspace / "act4_assets/intermediate/H/reports"
    build = workspace / "riscv-arch-test/work_itgen_H/rv32"
    build.mkdir(parents=True)
    (build / "summary.log").write_text('priv/H/shared.log RVCP-SUMMARY: TEST PASSED - Test File "shared.S"\n')
    checks = {"source_selection": {"selected_sources": ["/tests/priv/H/shared.S"], "xlen": 32, "build_root": str(build)}, "complete_reference_runs": 1}
    for directory in ("act4_test_asset_check", "unofficial-diagnostics"):
        (reports / directory).mkdir(parents=True)
        (reports / directory / "test-assets.json").write_text(json.dumps({"configs": {"rv32": {"status": "complete", "checks": checks}}}))
    status = read_status(workspace)
    assert status["process"] == "stopped" and not status["all_completed"]
    assert read_status(run_root) == status and status["workspace"] == str(workspace)
    assert status["last_validation"]["operation"] == "Complete" and status["current_blocker"]["owner"] == "assets"
    assert status["configs"]["rv32"]["runner_pass_summaries"] == 1
    assert status["reported_sail_coverage"] is None
    later = reports / "native-selection/test-assets.json"
    later.parent.mkdir()
    later.write_text(json.dumps({"configs": {"rv32": {"status": "failed", "checks": {"source_selection": None}}}}))
    os.utime(reports / "act4_test_asset_check/test-assets.json", (1, 1))
    (runtime / "last_validation.json").write_text(json.dumps({"stage_index": 0, "passed": False, "diagnostic": {"owner": "assets"}}))
    status = read_status(workspace)
    assert status["current_blocker"] is None and status["configs"]["rv32"]["last_gate"] == "native-selection"
    assert status["configs"]["rv32"]["gate_status"] == "failed" and status["configs"]["rv32"]["runner_pass_summaries"] is None
    (runtime / "act4-run.lock").unlink()
    assert read_status(workspace)["process"] == "unknown"


@pytest.mark.parametrize('loop,check,completed,event_index,expected', [
    ('succeeded', None, False, 8, 'validation_failed'),
    ('succeeded', None, False, 7, 'loop_incomplete'),
    ('cancelled', None, False, 8, 'loop_cancelled'),
    ('succeeded', 'Check', False, 8, None),
    ('failed', 'Complete', False, 8, None),
    ('running', None, False, 8, None),
    ('queued', None, False, 8, None),
    ('succeeded', None, True, 8, None),
])
def test_attention_distinguishes_terminal_loop_from_completion(tmp_path, monkeypatch, loop, check, completed, event_index, expected):
    """A live service does not imply model activity, and an old rejection is not a current failure."""
    source = tmp_path / 'run.yaml'
    source.write_text(yaml.safe_dump({'schema_version': 1, 'suite': 'I', 'workspace': 'run',
                                      'workflow': 'unprivileged-suite-generation'}))

    def active(command, **kwargs):
        """Publish operational and formal state independently under the real launcher lock."""
        task = Path(command[1])
        runtime = task / '.ucagent'
        info = {'stage_index': 8, 'all_completed': completed, 'stages_info': {'8': {'is_completed': completed}}}
        (runtime / 'ucagent_info.json').write_text(json.dumps(info))
        event = {'operation': 'Complete', 'stage_index': event_index, 'passed': False, 'diagnostic': {'error_code': 'assets'}}
        (runtime / 'last_validation.json').write_text(json.dumps(event))
        sink = GenerationActivity().runtime_activity_sink(Config({'act4_run': {'workspace': str(task)}}), task)
        sink({'service': 'ready', 'loop': loop, 'check': check})
        status = read_status(task)
        assert status['attention_reason'] == expected and status['activity']['loop'] == loop
        assert status['current_blocker'] == (event['diagnostic'] if event_index == 8 else None)
        return 0

    monkeypatch.setattr('ucagent_act4.run_config.subprocess.call', active)
    assert launch([str(source)]) == 0
    assert read_status(tmp_path / 'run')['attention_reason'] is None


def test_status_rejects_escaping_workspace_state(tmp_path):
    """Never follow a generated workspace link to operator files."""
    (tmp_path / ".ucagent").symlink_to(tmp_path.parent)
    with pytest.raises(ValueError, match="Symlink"):
        read_status(tmp_path)


def test_stage_completion_is_independent_of_accepted_scope_and_runner_counts(tmp_path):
    """Never infer fixed findings or a nonzero run from unauthenticated or stale reports."""
    runtime = tmp_path / ".ucagent"
    runtime.mkdir()
    (runtime / "act4-run.yaml").write_text(yaml.safe_dump({"act4_run": {"output": "out", "suite": "H", "workspace": str(tmp_path)}}))
    root = tmp_path / "out/intermediate/H"
    native, review = root / "native-validation", root / "review"
    native.mkdir(parents=True)
    review.mkdir()
    accepted, receipt, log = review / "final-accepted.json", native / "receipt.json", native / "run_0.log"
    log.write_text("RESULT: All 34 tests passed.\n")
    receipt.write_text(json.dumps({'basis': {'audit_snapshot': 'audit'}, "results": [{"name": "build_0", "status": "passed", "argv": ["make", "CONFIG_FILES=config/target"]},
        {"name": "run_0", "status": "passed", "log": log.name, "sha256": sha256(log)}]}))
    accepted.write_text(json.dumps({'audit_snapshot': 'audit', "findings": [{"id": "F1", "status": "deferred", "blocker": {"stop_reason": "external_dependency"}},
        {"id": "F2", "status": "not_fixed", "blocker": {"stop_reason": "unfinished_work"}}]}))
    info = {"all_completed": True, "stage_data": {"act4_review:out/intermediate/H/review:H": {'audit_snapshot': 'audit', "final_snapshot": sha256(accepted)},
        f"act4_native_validation:{native}": sha256(receipt)}}
    (runtime / "ucagent_info.json").write_text(json.dumps(info))
    status = read_status(tmp_path)
    assert status["all_completed"] and status["finding_outcome"] == {"finding_scope": "partial", "fixed": 0, "local_pending": ["F2"], "external_pending": ["F1"]}
    assert status["configs"]["config/target"]["native_tests_passed"] == 34
    info['stage_data']['act4_review:out/intermediate/H/review:H']['audit_snapshot'] = 'new'
    (runtime / 'ucagent_info.json').write_text(json.dumps(info))
    status = read_status(tmp_path)
    assert status['finding_outcome'] is None and not status['configs']
    info['stage_data']['act4_review:out/intermediate/H/review:H']['audit_snapshot'] = 'audit'
    (runtime / 'ucagent_info.json').write_text(json.dumps(info))
    log.write_text("RESULT: All 999 tests passed.\n")
    accepted.write_text('{"findings": []}')
    status = read_status(tmp_path)
    assert status["finding_outcome"] is None and not status["configs"]


def test_status_separates_measured_failed_and_stale_coverage(tmp_path):
    """Only authenticated, intact native evidence can publish per-configuration measurements."""
    runtime = tmp_path / '.ucagent'
    runtime.mkdir()
    (runtime / 'act4-run.yaml').write_text(yaml.safe_dump({'act4_run': {'output': 'out', 'suite': 'Example', 'workspace': str(tmp_path)}}))
    native = tmp_path / 'out/intermediate/Example/native-validation'
    native.mkdir(parents=True)
    database = native / 'coverage_1-0-Example.dat'
    database.write_bytes(b'measurement')
    groups = {database.name: {'example::Example_cg': {'hit': 2, 'total': 6}}}
    receipt = native / 'receipt.json'
    receipt.write_text(json.dumps({'basis': {'audit_snapshot': 'audit'}, 'results': [
        {'name': 'coverage_0', 'config': 'rv64', 'status': 'failed', 'log': 'coverage_0.log'},
        {'name': 'coverage_1', 'config': 'rv32', 'status': 'passed', 'outputs': {database.name: sha256(database)}, 'groups_by_database': groups}]}))
    assert not read_status(tmp_path)['configs']
    (runtime / 'ucagent_info.json').write_text(json.dumps({'stage_data': {f'act4_native_validation:{native}': sha256(receipt),
        'act4_review:out/intermediate/Example/review:Example': {'audit_snapshot': 'audit'}}}))
    configs = read_status(tmp_path)['configs']
    assert configs['rv64']['native_coverage']['status'] == 'failed'
    assert configs['rv32']['native_coverage']['groups_by_database'] == groups
    database.unlink()
    assert read_status(tmp_path)['configs']['rv32']['native_coverage']['status'] == 'invalid_evidence'

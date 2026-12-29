"""Read generation status without launching processes, creating files or replaying evidence."""

import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import re

import yaml
from ucagent.util.functions import save_json_file

from .finding_acceptance import finding_outcome
from .run_config import bound_task
from .xiangshan_bundle import safe_path, sha256


class GenerationActivity:
    """Publish the task service's read-only operational view for an ACT4 launch."""

    def runtime_activity_sink(self, cfg, workspace):
        """Publish only the owning generation instance's operational status, never checker evidence."""
        if not cfg.has_attr('act4_run') or cfg.get_value('act4_run.workspace') != str(Path(workspace).resolve()):
            return None
        path = safe_path(Path(workspace), '.ucagent/act4-activity.json')
        return lambda activity: save_json_file(str(path), activity)


def read_status(workspace: Path) -> dict:
    """Distinguish launcher liveness, official validation decisions and scoped evidence."""
    workspace = workspace.resolve(strict=True)
    workspace = bound_task(workspace) or workspace
    runtime = safe_path(workspace, ".ucagent")
    config = yaml.safe_load(safe_path(runtime, "act4-run.yaml").read_bytes())["act4_run"]
    if Path(config["workspace"]).resolve() != workspace:
        raise ValueError("Run snapshot does not belong to this workspace")
    lock = safe_path(runtime, "act4-run.lock")
    process = "unknown"
    if lock.is_file():
        with lock.open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                process = "stopped"
            except BlockingIOError:
                process = "running"
    checkpoint = safe_path(runtime, "ucagent_info.json")
    info = json.loads(checkpoint.read_bytes()) if checkpoint.is_file() else {}
    stages = info.get("stages_info", {})
    index = info.get("stage_index")
    stage = stages.get(str(index), {})
    event_path = safe_path(runtime, "last_validation.json")
    event = json.loads(event_path.read_bytes()) if event_path.is_file() else None
    current_failure = event and index is not None and event.get("stage_index") == index and event.get("passed") is False
    result = {"workspace": str(workspace), "suite": config["suite"], "process": process, "all_completed": info.get("all_completed", False),
              "completed": sum(item["is_completed"] for item in stages.values()), "total": len(stages),
              "stage": stage.get("task", {}).get("title"), "last_validation": event,
              "current_blocker": event.get("diagnostic") if current_failure else None, "attention_reason": None,
              "configs": {}}
    activity_file = safe_path(runtime, 'act4-activity.json')
    activity = json.loads(activity_file.read_bytes()) if activity_file.is_file() else {}
    if process != 'running':
        activity.update(service=process, loop='stopped' if process == 'stopped' else 'unknown', check=None,
                        next_action='Mission completed.' if result['all_completed'] else 'Verify ownership, then resume the same run configuration.')
    activity['last_activity_at'] = max(activity.get('last_activity_at') or 0, (event or {}).get('time') or 0, info.get('time_end') or 0) or None
    result['activity'] = {'service': 'unknown', 'loop': 'unknown', 'check': None, 'last_activity_at': None,
                          'reason': None, 'operation_id': None, 'next_action': 'No live execution snapshot yet; inspect the task service.', **activity}
    if process == 'running' and not result['all_completed'] and not activity.get('check'):
        loop = activity.get('loop')
        if loop in {'failed', 'cancelled'}:
            result['attention_reason'] = f'loop_{loop}'
        elif loop == 'succeeded' and activity.get('service') == 'ready' and stage.get('is_completed') is False:
            result['attention_reason'] = 'validation_failed' if current_failure else 'loop_incomplete'
    reports = safe_path(workspace, f"{config['output']}/intermediate/{config['suite']}/reports")
    data = info.get("stage_data", {})
    review_dir = f"{config['output']}/intermediate/{config['suite']}/review"
    review = safe_path(workspace, f"{review_dir}/final-accepted.json")
    result["finding_outcome"] = None
    state = data.get(f"act4_review:{review_dir}:{config['suite']}", {})
    trusted = state.get("final_snapshot")
    result['review_progress'] = None
    for stage_name, phase in (('review_audit', 'audit'), ('review_repair', 'final')):
        if stage_name not in (result['stage'] or ''):
            continue
        progress_path = safe_path(workspace, f'{review_dir}/progress-{phase}.json')
        if progress_path.is_file() and state.get(f'progress-{phase}'):
            progress = json.loads(progress_path.read_bytes())
            if hashlib.sha256(json.dumps(progress, sort_keys=True).encode()).hexdigest() == state[f'progress-{phase}']:
                result['review_progress'] = {key: progress[key] for key in ('phase', 'total', 'fresh', 'reused', 'remaining')}
    audit = state.get('audit_snapshot')
    if audit and trusted and review.is_file() and sha256(review) == trusted:
        final = json.loads(review.read_bytes())
        if final.get('audit_snapshot') == audit:
            result["finding_outcome"] = finding_outcome(final['findings'])
    paths = [safe_path(reports, f"{directory}/test-assets.json") for directory in ("native-selection", "act4_test_asset_check", "contribution-test-assets")]
    for path in sorted((path for path in paths if path.is_file()), key=lambda path: path.stat().st_mtime_ns):
        report = json.loads(path.read_bytes())
        for name, item in report.get("configs", {}).items():
            checks = item["checks"]
            selection = checks.get("source_selection") or {}
            entry = result["configs"].setdefault(name, {})
            entry.update(last_gate=path.parent.name, gate_status=item["status"], xlen=selection.get("xlen"),
                         selected=len(selection["selected_sources"]) if selection else None, complete_signature_chains=checks.get("complete_reference_runs"))
            entry["runner_pass_summaries"] = None
            if selection:
                build = Path(selection["build_root"]).relative_to(workspace / "riscv-arch-test" / f"work_itgen_{config['suite']}")
                summary = safe_path(workspace, f"riscv-arch-test/work_itgen_{config['suite']}/{build}/summary.log")
                if summary.is_file():
                    lines = {line.strip() for line in summary.read_text(errors="replace").splitlines()}
                    entries = {tuple(line.split(maxsplit=1)) for line in lines}
                    entry["runner_pass_summaries"] = sum((f"priv/{config['suite']}/{Path(source).stem}.log", f'RVCP-SUMMARY: TEST PASSED - Test File "{Path(source).name}"') in entries for source in selection["selected_sources"])
    validation = safe_path(reports, f"{config['suite']}_validation_state.yaml")
    native = safe_path(reports.parent, "native-validation")
    receipt = safe_path(native, "receipt.json")
    if audit and receipt.is_file() and data.get(f"act4_native_validation:{native}") == sha256(receipt):
        validation_data = json.loads(receipt.read_bytes())
        jobs = {job['name']: job for job in validation_data['results']} if validation_data.get('basis', {}).get('audit_snapshot') == audit else {}
        for name, job in jobs.items():
            if name.startswith('coverage_') and job.get('config'):
                entry = result['configs'].setdefault(job['config'], {})
                outputs = job.get('outputs', {})
                intact = all((path := safe_path(native, filename)).is_file() and sha256(path) == digest for filename, digest in outputs.items())
                measured = bool(job.get('groups_by_database')) and bool(outputs) and intact
                entry['native_coverage'] = {'status': ('measured' if measured else 'invalid_evidence') if job['status'] == 'passed' else job['status'],
                                            'groups_by_database': job['groups_by_database'] if job['status'] == 'passed' and measured else {},
                                            'reason': job.get('reason'), 'log': job.get('log')}
            if not name.startswith("build_") or job["status"] != "passed":
                continue
            target = next((arg.split("=", 1)[1] for arg in job["argv"] if arg.startswith("CONFIG_FILES=")), None)
            run = jobs.get(name.replace("build_", "run_", 1), {})
            if target and run.get("status") == "passed":
                log = safe_path(native, run["log"])
                if log.is_file() and sha256(log) == run["sha256"]:
                    counts = re.findall(r"(?m)^\s*RESULT: All ([1-9][0-9]*) tests? passed\.\s*$", log.read_text(errors="replace"))
                    if len(counts) == 1:
                        result["configs"].setdefault(target, {})["native_tests_passed"] = int(counts[0])
    reported = yaml.safe_load(validation.read_bytes()) if validation.is_file() else {}
    result["reported_sail_coverage"] = (reported or {}).get("sail_coverage", {}).get("passed")
    result['reported_source_contribution_ready'] = (reported or {}).get('contribution_ready')
    return result


def main(argv=None) -> int:
    """Print machine-readable status; missing or malformed snapshots are not successful runs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(read_status(args.workspace), ensure_ascii=False, indent=2))
    except (OSError, TypeError, KeyError, ValueError, AttributeError, yaml.YAMLError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

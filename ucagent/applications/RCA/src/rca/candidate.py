"""Operator-only private candidate builds. Never edit or publish a historical CASE."""

from rca.run_records import has_junit, reference as run_reference
import json
from pathlib import Path

from rca.case_review import _bound_plan
from toffee_ut.workspace.paths import direct_path, local_path, write_once
from rca.case_review import (
    UnfinishedExecution,
    _candidate,
    _control,
    _inspect,
    execute_review,
    verify_execution,
)
from rca.case_review import prepare_review
from rca.run_records import archived_run, runtime_info

from .evidence_workflows import bind_plan, checked, checked_audit, root_selectors
from .validation import fingerprint
from .validation.attempts import validate
from .validation.native import CandidatePlan, ValidationPlan, outcomes, trial_contract, trial_inputs


def _pin(path, data):
    """Write once. A different candidate must not overwrite an earlier validation."""
    direct_path(path.parent).mkdir(parents=True, exist_ok=True)
    try:
        write_once(direct_path(path), json.dumps(data, indent=2, ensure_ascii=False).encode())
    except FileExistsError:
        if json.loads(path.read_bytes()) != data:
            raise ValueError("Validation plan already exists with different inputs. Choose another task_id.")


def _build(root, replay, pinned, timeout):
    """Only an unfinished, unpinned build can be retried in the same trial."""
    if pinned or any(_control(root, "fix").glob("*.json")):
        try:
            return verify_execution(root, "fix", baseline=replay)
        except UnfinishedExecution:
            if pinned:
                raise
    return execute_review(root, "fix", timeout=timeout, baseline=replay)


def _selection(path):
    selected = ValidationPlan.model_validate_json(path.read_bytes())
    return selected.model_dump(exclude={"patch_sha256", "candidate_run_signature"})


def _admit(workspace, project, dut, request, facts, triggers, original):
    if original["runtime"] != runtime_info() or not original["full_selection"] or not has_junit(original):
        raise ValueError("Independent trials require the complete current signed baseline and JUnit")
    run = archived_run(workspace, project, original["run"])
    if run_reference(run["record"]) != run_reference(original):
        raise ValueError("Original run changed before admission")
    nodes = run["cases"]["cases"]
    spec = dict(
        project=project,
        dut=dut,
        nodes=nodes,
        seed=original["seed"],
        extra_inputs=original["extra_inputs"],
        line_coverage_required=original["line_coverage_required"],
        lemma_cards=original.get("lemma_cards", {}),
    )
    summary, _ = _inspect(workspace, workspace, spec, original["run"], full=True)
    baseline = outcomes(summary, nodes, triggers + request.controls)
    if not all(baseline[n]["status"] == "passed" for n in request.controls) or not all(
        baseline[n]["status"] == "failure" and baseline[n]["detail"] == facts[k]["first_failure"]
        for k, n in zip(request.triggers, triggers, strict=True)
    ):
        raise ValueError("Unstable original control or trigger")
    if request.review_id:
        path = direct_path(workspace / project / "results/bug-review" / request.review_id)
        audit = checked_audit(workspace, project, dut, path)
        if (
            audit["schema"] < 5
            or audit["status"] == "incomplete_sources"
            or root_selectors(audit, request.root_id, run_reference(original)) != set(request.triggers)
            or not all(v.items() <= audit["cases"][k].items() for k, v in facts.items())
        ):
            raise ValueError("Independent review does not bind the complete original trigger set")
    return run["cases"]["collection"]


def candidate(workspace, project, dut, name, action="check", *, authorize=False, timeout=3600):
    """Check admission, freeze inputs, build once, then verify the ordinary four signed phases."""
    if action not in {"check", "prepare", "build", "validate", "verify"}:
        raise ValueError("Unknown candidate action")
    if action not in {"check", "verify"} and authorize is not True:
        raise ValueError("Private candidate work requires --authorize-fix")
    if type(timeout) is not int or not 1 <= timeout <= 14400:
        raise ValueError("Use a timeout from 1 to 14400 seconds")
    workspace = Path(workspace).resolve()
    path = direct_path(local_path(workspace, name))
    if path.suffix != ".json" or ".ucagent" in path.parts:
        raise ValueError("Select a workspace-relative candidate JSON plan")
    request = CandidatePlan.model_validate_json(path.read_bytes())
    if request.admission != "independent":
        raise ValueError("Select admission=independent for the private candidate workflow")
    facts, triggers, node, original, issue, replay, _, root = trial_inputs(workspace, project, dut, request)
    contract = trial_contract(request, facts, triggers)
    suite = _admit(workspace, project, dut, request, facts, triggers, original)
    results = direct_path(local_path(workspace, project) / "results")
    target = direct_path(results / "rca-candidates" / (request.task_id + ".json"))
    if target.exists():
        if not root.exists() or _selection(target) != request.model_dump():
            raise ValueError("Independent candidate does not match the signed pre-edit selection")
    elif (results / "repair-validation" / request.task_id).exists() or any(
        f != root for f in root.parent.parent.glob("*/" + root.name)
    ):
        raise ValueError("This task_id is already in use by a different candidate")
    response = dict(
        task_id=request.task_id,
        admission=request.admission,
        original=run_reference(original),
        replay_binding=contract["replay_binding"],
        suite_size=len(suite),
        seed=original["seed"],
        probe_only=request.probe_only,
        triggers=triggers,
        controls=request.controls,
        historical_decisions={k: v["verdict"] for k, v in facts.items()},
    )
    if action == "check" or (action == "prepare" and not root.exists()):
        report = direct_path(local_path(workspace, facts[request.candidate_case]["report"]))
        prepare_review(
            workspace,
            project,
            dut,
            [report],
            root,
            "fix",
            managed=True,
            require_build=True,
            expected=(run_reference(original), node, issue["report_sha256"]),
            preflight=action == "check",
            validation_contract=contract,
        )
        if action == "check" and not root.exists():
            return dict(response, status="eligible")
    plan = _bound_plan(root, original, issue, node, "fix")
    if plan.get("validation_contract") != dict(contract, suite=suite, runtime=original["runtime"]):
        raise ValueError("Independent candidate does not match the signed pre-edit selection")
    if action == "check":
        return dict(response, status="eligible")
    if action == "prepare":
        return dict(
            response,
            status="prepared",
            allowed_rtl=request.allowed_rtl,
            candidate_directory=(root / "candidate").relative_to(workspace).as_posix(),
        )
    relative = target.relative_to(workspace).as_posix()
    if action == "build":
        _, changes, _, _ = _candidate(root, plan)
        if not changes.keys() <= set(request.allowed_rtl):
            raise ValueError("Change outside authorized RTL scope")
        execution = _build(root, None, target.exists(), timeout)
        validation = ValidationPlan(
            **request.model_dump(),
            patch_sha256=execution["patch_sha256"],
            candidate_run_signature=execution["run_signature"],
        )
        _pin(target, validation.model_dump())

    def resolve():
        if _selection(target) != request.model_dump():
            raise ValueError("Validation plan differs from the candidate selection")
        return bind_plan(workspace, project, dut, relative, "validate-fix")

    folder, native, token = resolve()
    response.update(
        validation_plan=relative,
        patch_sha256=native.binding["patch_sha256"],
        candidate_run_signature=native.binding["candidate_signature"],
    )
    if action == "build":
        return dict(response, status="built", changed_rtl=native.binding["changed_rtl"])

    def rebind():
        dest, live, current = resolve()
        if current != token or folder != dest:
            raise ValueError("Trial changed during validation")
        return live

    if action == "validate":
        validate(native, folder, rebind=rebind, timeout=timeout)
    record = checked(workspace, project, dut, folder, native)
    report = folder / record["start"]["attempt"] / "report"
    return dict(
        response,
        status=record["status"],
        confirmation_eligible=record["confirmation_eligible"],
        evidence=fingerprint(record),
        report=report.relative_to(workspace).as_posix(),
        phases={k: v["signature"] for k, v in record["runs"].items()},
    )


def register_case(workspace, project, dut, name, *, authorize=False):
    """Prepare a fresh official fix workspace and register its full validation scope before editing."""
    if authorize is not True:
        raise ValueError("CASE preparation requires explicit --authorize-fix")
    workspace = Path(workspace).resolve(strict=True)
    path = direct_path(local_path(workspace, name))
    request = CandidatePlan.model_validate_json(path.read_bytes())
    if request.admission != "case":
        raise ValueError("Use candidate for an independent selection")
    facts, triggers, node, original, issue, _, fixed, root = trial_inputs(workspace, project, dut, request)
    if (
        fixed
        or root.exists()
        or (workspace / project / "results/repair-validation" / request.task_id).exists()
    ):
        raise ValueError("Cannot retroactively register a published or started CASE")
    suite = _admit(workspace, project, dut, request, facts, triggers, original)
    contract = dict(
        root_id=request.root_id,
        triggers=triggers,
        controls=request.controls,
        allowed_rtl=request.allowed_rtl,
        probe_only=request.probe_only,
    )
    report = direct_path(local_path(workspace, facts[request.candidate_case]["report"]))
    prepare_review(
        workspace,
        project,
        dut,
        [report],
        root,
        "fix",
        managed=True,
        require_build=True,
        expected=(run_reference(original), node, issue["report_sha256"]),
        preflight=False,
        validation_contract=contract,
    )
    expected = dict(contract, suite=suite, runtime=original["runtime"])
    if _bound_plan(root, original, issue, node, "fix")["validation_contract"] != expected:
        raise ValueError("The pre-edit CASE contract changed during preparation")
    return dict(
        status="prepared",
        task_id=request.task_id,
        scope=fingerprint(expected),
        candidate_directory=(root / "candidate").relative_to(workspace).as_posix(),
    )

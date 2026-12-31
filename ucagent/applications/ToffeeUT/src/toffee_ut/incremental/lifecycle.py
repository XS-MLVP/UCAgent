"""4-stage generic Diff-Driven incremental UT lifecycle (zero CrossVerify coupling)."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import shutil

from pydantic import Field
from ucagent import PreparationOptions

from ..cross.evidence import export_cross_evidence, inspect_verified_build, publish_input_snapshot
from ..simulation.build_receipts import identities_match_run, selected_wrapper
from ..simulation.pytest_runner import current_run
from ..workspace.launch_inputs import DOCUMENT_SUFFIXES, RTL_SUFFIXES
from ..workspace.layout import project_layout
from ..workspace.paths import digest, direct_path, local_path, write_json
from ..workspace.project_setup import check_layout, inspect_inputs
from ..workspace.spec_sources import capture_source_documents, record_source_documents
from ..workspace.testbench_analysis import weak_assertion_cases
from .contracts import DiffReport, ImpactPlan, IncrementalAssessment
from .diff_engine import EXTRA_SPEC_PATH, compute_diff_report
from .guards import (
    check_changed_rtl_line_coverage,
    check_contract_guard,
    check_env_guard,
    check_test_ast_guard,
    verify_confirmed_requirement,
    verify_deviation_waveform,
)

PROJECT = "ut_project"
INPUT_BUNDLES = {
    "inputs/baseline": "Accepted baseline ut_project bundle from a prior toffee-ut:ut or toffee-ut:incremental execution",
}
OPTIONAL_INPUTS = {
    EXTRA_SPEC_PATH: "Optional additional Markdown specification or verification supplement from any upstream workflow",
}
NON_PORTABLE_TOP_DIRS = frozenset({"dut", "results", ".pytest_cache", "__pycache__", ".ucagent"})
NON_PORTABLE_FILES = frozenset({
    ".bundle_manifest.json",
    "docs/diff-report.json",
    "docs/impact-plan.json",
    "docs/incremental-assessment.json",
    "docs/incremental-result.json",
    "docs/cross-evidence.json",
})


class IncrementalPreparation(PreparationOptions):
    """Optional overrides when launching a generic Diff-Driven incremental UT."""

    parameter_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Optional Verilog parameter overrides to record in diff-report.json.",
    )
    rtl_defines: list[str] = Field(
        default_factory=list,
        description="Optional preprocessor macro overrides (NAME or NAME=VAL) passable to BuildToffeeDUT.",
    )
    changed_rtl_line_coverage_min_pct: float = Field(
        default=80.0,
        ge=0.0,
        le=100.0,
        description="Minimum line coverage percentage required on newly added/modified RTL lines when RTL changes "
                    "and native line coverage is collected (0 disables the changed-line gate).",
    )
    export_cross_evidence: bool = Field(
        default=True,
        description="Refresh <OUT>/docs/cross-evidence.json at final publication alongside results/input_snapshot/.",
    )


def incremental_document_selectors(workspace: Path, dut: str) -> list[str]:
    """Return workspace-relative document selectors aligned with ToffeeUT's inspect_inputs / RunToffee."""
    workspace = Path(workspace).resolve()
    selectors: list[str] = []
    if (workspace / dut).is_dir():
        selectors.append(dut)
    extra = workspace / EXTRA_SPEC_PATH
    if extra.is_file() and not extra.is_symlink():
        selectors.append(EXTRA_SPEC_PATH)
    return selectors


def _load_prep(workspace: Path) -> IncrementalPreparation:
    path = workspace / ".ucagent/toffee-incremental.json"
    if path.is_file():
        return IncrementalPreparation.model_validate_json(path.read_bytes())
    return IncrementalPreparation()


def stage_incremental_sources(ctx):
    """Stage the current/latest DUT RTL and documents into <workspace>/<DUT>/ without copying old binaries."""
    source = ctx.source
    dut_sub = source / ctx.dut_name
    src_root = dut_sub if dut_sub.is_dir() else source
    dst_root = ctx.workspace / ctx.dut_name
    dst_root.mkdir(parents=True, exist_ok=True)
    copied = 0
    for path in sorted(src_root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(src_root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if rel.parts[0] in ("ut_project", "inputs", "baseline"):
            continue
        ctx.copy(path, dst_root / rel)
        copied += 1
    if not copied:
        raise ValueError(f"No current DUT files found in {source} for {ctx.dut_name}")
    if isinstance(ctx.options, IncrementalPreparation):
        write_json(direct_path(ctx.workspace / ".ucagent/toffee-incremental.json"), ctx.options.model_dump())


def _refresh_inventory(workspace: Path, dut: str, project: str = PROJECT) -> dict:
    """Record current RTL and document digests using ToffeeUT's inspect_inputs so RunToffee agrees identically."""
    proj_root = local_path(workspace, project, allow_root=True)
    layout = project_layout(workspace, dut, project)
    selectors = incremental_document_selectors(workspace, dut)
    inventory = inspect_inputs(workspace, dut, project, documents=selectors or None, layout=layout)
    write_json(proj_root / "results/input_inventory.json", inventory)
    docs = capture_source_documents(workspace, dut, project, documents=selectors or None, inventory=inventory)
    record_source_documents(workspace, dut, project, docs)
    return inventory


def materialize_working_project(workspace: Path, dut: str, project: str = PROJECT) -> Path:
    """Initialize writable <project>/ from read-only inputs/baseline/ using blacklist exclusion.

    Preserves all ToffeeUT verification infrastructure (coverage.py, model/, agent/, env/, tests/,
    testbenches/, docs/spec/, etc.) while excluding compiled dut/, historical results/, caches,
    and prior incremental metadata.
    """
    workspace = Path(workspace).resolve()
    baseline_root = direct_path(local_path(workspace, "inputs/baseline"))
    proj_root = local_path(workspace, project, allow_root=True)
    marker = proj_root / "results/.incremental_materialized"
    if marker.is_file():
        return proj_root

    for folder in ("env", "dut", "tests", "docs", "results"):
        (proj_root / folder).mkdir(parents=True, exist_ok=True)

    for item in sorted(baseline_root.rglob("*")):
        if not item.is_file() or item.is_symlink():
            continue
        rel = item.relative_to(baseline_root)
        rel_posix = rel.as_posix()
        if rel.parts[0] in NON_PORTABLE_TOP_DIRS:
            continue
        if "__pycache__" in rel.parts or item.suffix in (".pyc", ".pyo"):
            continue
        if rel_posix in NON_PORTABLE_FILES:
            continue
        dst = proj_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item, dst)
        dst.chmod(0o644)

    check_layout(proj_root)
    _refresh_inventory(workspace, dut, project=project)
    marker.write_text("ok\n", encoding="utf-8")
    return proj_root


def _publish_diff_report(workspace: Path, dut: str, project: str = PROJECT) -> tuple[DiffReport, str]:
    prep = _load_prep(workspace)
    report = compute_diff_report(
        workspace,
        dut,
        parameter_overrides=prep.parameter_overrides,
        rtl_defines=prep.rtl_defines,
    )
    path = direct_path(local_path(workspace, f"{project}/docs/diff-report.json"))
    write_json(path, report.model_dump())
    return report, sha256(path.read_bytes()).hexdigest()


def run_diff_and_impact(
    workspace: Path,
    dut: str,
    *,
    project: str = PROJECT,
    is_complete: bool = False,
) -> tuple[bool, dict]:
    """Stage 1: materialize working copy, compute diff-report.json, and validate impact-plan.json."""
    workspace = Path(workspace).resolve()
    materialize_working_project(workspace, dut, project=project)
    report, report_sha = _publish_diff_report(workspace, dut, project=project)

    plan_path = local_path(workspace, f"{project}/docs/impact-plan.json")
    if not plan_path.is_file():
        return False, {
            "error_code": "UT_INCREMENTAL_IMPACT_PLAN_MISSING",
            "error": f"Published {project}/docs/diff-report.json; write {project}/docs/impact-plan.json before proceeding.",
            "next_action": f"Read {project}/docs/diff-report.json and write {project}/docs/impact-plan.json per guide_doc/ut_cross.md.",
            "diff_report": f"{project}/docs/diff-report.json",
            "diff_report_sha256": report_sha,
            "has_any_change": report.has_any_change,
        }

    impact = ImpactPlan.model_validate_json(direct_path(plan_path).read_bytes())
    if impact.diff_report_sha256 != report_sha:
        raise ValueError(
            f"impact-plan.json diff_report_sha256 ({impact.diff_report_sha256}) disagrees with current "
            f"diff-report.json ({report_sha})"
        )
    if impact.no_change_justified and report.has_any_change:
        raise ValueError("diff-report.json shows real changes; no_change_justified cannot be true")
    if report.has_any_change and not impact.planned_test_changes:
        raise ValueError("diff-report.json shows changes; declare at least one entry in planned_test_changes")
    return True, {
        "artifact": f"{project}/docs/diff-report.json",
        "diff_report_sha256": report_sha,
        "has_rtl_changes": report.has_rtl_changes,
        "has_authoritative_doc_changes": report.has_authoritative_doc_changes,
        "has_supplement_doc_changes": report.has_supplement_doc_changes,
        "planned_test_changes": len(impact.planned_test_changes),
    }


def _load_diff_and_impact(workspace: Path, dut: str, project: str = PROJECT) -> tuple[DiffReport, str, ImpactPlan]:
    report, report_sha = _publish_diff_report(workspace, dut, project=project)
    impact = ImpactPlan.model_validate_json(
        direct_path(local_path(workspace, f"{project}/docs/impact-plan.json")).read_bytes()
    )
    if impact.diff_report_sha256 != report_sha:
        raise ValueError("Inputs changed after impact-plan.json was written; re-run diff_and_impact.")
    return report, report_sha, impact


def run_update_contracts(workspace: Path, dut: str, *, project: str = PROJECT) -> dict:
    """Stage 2: audit incremental docs/spec/ updates against read-only inputs/baseline/docs/spec/."""
    workspace = Path(workspace).resolve()
    report, _, impact = _load_diff_and_impact(workspace, dut, project=project)
    guard_summary = check_contract_guard(workspace, project, dut, report, impact)
    layout = project_layout(workspace, dut, project)
    return {
        "artifact": f"{project}/{layout['design_spec']}",
        **guard_summary,
    }


def run_implement_and_verify(workspace: Path, dut: str, *, project: str = PROJECT) -> dict:
    """Stage 3: verify build, AST/helper & env guards, weak assertions, full+replay, and changed-RTL line coverage."""
    workspace = Path(workspace).resolve()
    prep = _load_prep(workspace)
    report, _, impact = _load_diff_and_impact(workspace, dut, project=project)
    check_contract_guard(workspace, project, dut, report, impact)
    env_delta = check_env_guard(workspace, project, dut, report, impact)
    ast_delta = check_test_ast_guard(workspace, project, dut, report, impact)

    if not report.has_any_change and impact.no_change_justified:
        return {"status": "no_change", "env_delta": env_delta, "ast_delta": ast_delta, "executed_target_nodes": []}

    build = inspect_verified_build(workspace, project, dut)
    full = current_run(workspace, project, dut, full=True, seed=report.baseline_seed)
    replay = current_run(workspace, project, dut, seed=report.baseline_seed)
    full_cases = full["cases"]["cases"]

    baseline_pass_set = set(report.baseline_passing_nodes)
    baseline_fail_set = set(report.baseline_failing_nodes)
    baseline_all = baseline_pass_set | baseline_fail_set

    added_nodes = sorted(set(full_cases) - baseline_all)
    modified_funcs = set(ast_delta["modified_test_functions"])
    modified_nodes = sorted(
        node for node in set(full_cases) & baseline_all if node.split("[", 1)[0] in modified_funcs
    )
    target_nodes = sorted(set(added_nodes) | set(modified_nodes))
    if report.protection_policy.require_new_or_updated_tests and not target_nodes:
        raise ValueError("Changes exist in diff-report.json; add or update at least one test case")

    # Check regression on baseline passing nodes
    declared_mod = {i.target.split("[", 1)[0] for i in impact.planned_test_changes if i.action in ("modify", "remove")}
    pass_to_fail = []
    for orig in report.baseline_passing_nodes:
        orig_func = orig.split("[", 1)[0]
        if orig not in full_cases:
            if not report.protection_policy.allow_modify_existing_passing_tests or (
                orig_func not in declared_mod and orig.split("::", 1)[0] not in declared_mod
            ):
                raise ValueError(f"Original passing test disappeared without authorization: {orig}")
            continue
        if full_cases[orig]["status"] != "PASS":
            if not report.protection_policy.allow_modify_existing_passing_tests:
                raise ValueError(f"Original passing test regressed: {orig}")
            pass_to_fail.append(orig)

    fail_to_pass = []
    for orig in report.baseline_failing_nodes:
        if orig not in full_cases:
            if not report.protection_policy.allow_modify_existing_passing_tests:
                raise ValueError(f"Original failing test disappeared (preserve existing failures): {orig}")
            continue
        if full_cases[orig]["status"] == "PASS":
            if not (report.has_rtl_changes or report.has_authoritative_doc_changes or report.has_parameter_overrides):
                raise ValueError(f"Original failing test {orig} turned PASS without RTL/spec change")
            fail_to_pass.append(orig)

    if replay["record"]["order"] <= full["record"]["order"] or replay["record"]["full_selection"]:
        raise ValueError(f"Replay target node(s) after full regression: RunToffee(targets={target_nodes!r}, seed={report.baseline_seed})")
    replay_cases = replay["cases"]["cases"]
    if sorted(replay_cases) != target_nodes:
        raise ValueError(f"Targeted replay must execute exactly {target_nodes!r}, got {sorted(replay_cases)!r}")

    weak = weak_assertion_cases(workspace, project, target_nodes, blocking_only=True, include_selftest=False)
    layout = project_layout(workspace, dut, project)
    wrapper = selected_wrapper(layout)
    proj_root = local_path(workspace, project, allow_root=True)
    runs_summary = []
    per_node_statuses: dict[str, list[str]] = {n: [] for n in target_nodes}

    for kind, checked in (("full", full), ("replay", replay)):
        run_id = checked["record"]["run"]
        node_records = {}
        for node in target_nodes:
            case = checked["cases"]["cases"][node]
            if case.get("selftest"):
                raise ValueError(f"{node}: incremental tests must exercise the real DUT, not selftest")
            if not identities_match_run(case.get("native_duts"), checked, wrapper):
                raise ValueError(f"{node}: run {run_id} did not bind to verified native DUT build")
            status = case["status"]
            if status == "PASS" and node in weak:
                raise ValueError(f"{node}: blocked by ToffeeUT weak-assertion guard ({weak[node][0]['reason']})")
            per_node_statuses[node].append(status)
            waves = {}
            for wf in case.get("waveforms") or []:
                rel = wf.get("path")
                if isinstance(rel, str) and rel.startswith(run_id + "/"):
                    wf_path = direct_path(local_path(proj_root, rel))
                    if wf_path.is_file():
                        waves[rel] = digest(wf_path)
            node_records[node] = {
                "status": status,
                "waveforms": waves,
                "comparisons": case.get("phases", {}).get("call", {}).get("comparisons", {}),
            }
        runs_summary.append({
            "kind": kind,
            "run": run_id,
            "order": checked["record"]["order"],
            "returncode": checked["record"]["returncode"],
            "nodes": node_records,
        })

    for node, pair in per_node_statuses.items():
        if pair[0] != pair[1]:
            raise ValueError(f"{node}: nondeterministic outcome between full ({pair[0]}) and replay ({pair[1]})")

    current_line_pct = None
    current_func_pct = None
    try:
        from ..simulation.native_coverage import coverage_data

        cov = coverage_data(workspace, project, dut, full)
        line_block = cov.get("line") if isinstance(cov, dict) else None
        if isinstance(line_block, dict) and isinstance(line_block.get("coverage"), (int, float)) and not isinstance(line_block.get("coverage"), bool):
            current_line_pct = round(float(line_block["coverage"]), 4)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass

    changed_rtl_cov = check_changed_rtl_line_coverage(
        workspace,
        project,
        dut,
        report,
        full,
        min_pct=prep.changed_rtl_line_coverage_min_pct,
    )

    for art in (full.get("manifest") or {}).get("artifacts") or ():
        if not isinstance(art, dict) or not art.get("path"):
            continue
        kind = art.get("kind")
        raw_p = Path(art["path"])
        p = raw_p if raw_p.is_absolute() else (proj_root / raw_p)
        if kind == "functional" and current_func_pct is None and p.is_file():
            try:
                fc = json.loads(p.read_bytes())
                val = fc.get("coverage")
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    current_func_pct = round(float(val), 4)
            except (OSError, ValueError):
                pass
        elif kind == "native_summary" and current_line_pct is None and p.is_file():
            try:
                ns = json.loads(p.read_bytes())
                for key in ("coverage", "line_rate", "line_pct", "percent"):
                    val = ns.get(key)
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        current_line_pct = round(float(val), 4)
                        break
            except (OSError, ValueError):
                pass

    line_delta = (
        round(current_line_pct - report.baseline_line_coverage_pct, 4)
        if current_line_pct is not None and report.baseline_line_coverage_pct is not None
        else None
    )
    func_delta = (
        round(current_func_pct - report.baseline_functional_coverage_pct, 4)
        if current_func_pct is not None and report.baseline_functional_coverage_pct is not None
        else None
    )

    return {
        "build": build.model_dump(),
        "env_delta": env_delta,
        "ast_delta": ast_delta,
        "added_nodes": added_nodes,
        "modified_nodes": modified_nodes,
        "executed_target_nodes": target_nodes,
        "pass_to_fail": pass_to_fail,
        "fail_to_pass": fail_to_pass,
        "coverage_delta": {
            "baseline_line_coverage_pct": report.baseline_line_coverage_pct,
            "current_line_coverage_pct": current_line_pct,
            "line_coverage_delta_pct": line_delta,
            "baseline_functional_coverage_pct": report.baseline_functional_coverage_pct,
            "current_functional_coverage_pct": current_func_pct,
            "functional_coverage_delta_pct": func_delta,
            "changed_rtl_line_coverage": changed_rtl_cov,
        },
        "runs": runs_summary,
    }


def run_triage_and_publish(workspace: Path, dut: str, *, project: str = PROJECT) -> dict:
    """Stage 4: audit assessment, verify confirmed requirement & FST deviation, and publish new baseline."""
    workspace = Path(workspace).resolve()
    report, report_sha, impact = _load_diff_and_impact(workspace, dut, project=project)
    verified = run_implement_and_verify(workspace, dut, project=project)
    proj_root = local_path(workspace, project, allow_root=True)

    assessment = IncrementalAssessment.model_validate_json(
        direct_path(local_path(workspace, f"{project}/docs/incremental-assessment.json")).read_bytes()
    )
    if assessment.diff_report_sha256 != report_sha:
        raise ValueError("incremental-assessment.json diff_report_sha256 disagrees with current diff-report.json")

    target_nodes = verified["executed_target_nodes"]
    if sorted(assessment.executed_target_nodes) != target_nodes:
        raise ValueError(f"incremental-assessment.json executed_target_nodes must match {target_nodes!r}")

    confirmed_req = None
    verified_dev = None
    if not report.has_any_change and impact.no_change_justified:
        if assessment.verdict != "no_change":
            raise ValueError("No changes detected; verdict must be 'no_change'")
    else:
        full_nodes = verified["runs"][0]["nodes"]
        any_target_fail = any(row["status"] != "PASS" for row in full_nodes.values())
        any_regression = bool(verified["pass_to_fail"])
        if not any_target_fail and not any_regression:
            if assessment.verdict not in ("no_violation_observed", "candidate_rtl_fix", "spec_ambiguity", "inconclusive"):
                raise ValueError(f"All executed cases passed; verdict cannot be {assessment.verdict!r}")
            if assessment.verdict == "candidate_rtl_fix" and not verified["fail_to_pass"]:
                raise ValueError("candidate_rtl_fix requires at least one baseline failing node turning PASS")
            if assessment.verdict == "spec_ambiguity" and not assessment.remaining_questions:
                raise ValueError(
                    "spec_ambiguity on passing characterization tests requires non-empty remaining_questions explaining the ambiguity"
                )
        else:
            if assessment.verdict in ("no_violation_observed", "no_change", "candidate_rtl_fix"):
                raise ValueError("One or more tests failed; triage the failure honestly")

        for item in assessment.item_verdicts:
            unknown = [n for n in item.nodes if n not in full_nodes]
            if unknown:
                raise ValueError(f"item_verdicts[{item.ref!r}] references non-target node(s): {unknown}")
            item_any_fail = any(full_nodes[n]["status"] != "PASS" for n in item.nodes)
            if not item_any_fail:
                if item.verdict not in ("no_violation_observed", "candidate_rtl_fix", "spec_ambiguity", "inconclusive"):
                    raise ValueError(f"item_verdicts[{item.ref!r}]: all nodes passed; verdict cannot be {item.verdict!r}")
                if item.verdict == "spec_ambiguity" and not item.summary.strip():
                    raise ValueError(
                        f"item_verdicts[{item.ref!r}]: spec_ambiguity on passing characterization tests requires a non-empty summary"
                    )
            elif item.verdict in ("no_violation_observed", "candidate_rtl_fix"):
                raise ValueError(f"item_verdicts[{item.ref!r}]: one or more nodes failed; verdict cannot be {item.verdict!r}")

        if assessment.verdict == "confirmed_rtl_defect":
            confirmed_req = verify_confirmed_requirement(
                workspace, project, dut, assessment.independent_requirement, report
            )
        if assessment.first_deviation is not None:
            dev = assessment.first_deviation
            valid_runs = {r["run"]: r["nodes"] for r in verified["runs"]}
            if dev.run not in valid_runs or dev.nodeid not in valid_runs[dev.run]:
                raise ValueError("first_deviation must reference one of the recorded runs and executed target nodes")
            if valid_runs[dev.run][dev.nodeid]["status"] == "PASS":
                raise ValueError(f"first_deviation cites {dev.nodeid}, which passed")
            verified_dev = verify_deviation_waveform(proj_root, valid_runs[dev.run][dev.nodeid]["waveforms"], dev)

    # Refresh self-contained input snapshot and optional cross-evidence so this workspace is a valid next baseline!
    publish_input_snapshot(workspace, project, dut)
    prep = _load_prep(workspace)
    cross_ev_path = None
    if prep.export_cross_evidence and verified.get("runs"):
        export_cross_evidence(workspace, project, dut, seed=report.baseline_seed)
        cross_ev_path = f"{project}/docs/cross-evidence.json"

    extra_spec_sha256 = next(
        (d.current_sha256 for d in report.doc_diffs if d.path == EXTRA_SPEC_PATH),
        None,
    )
    result = {
        "schema_version": 3,
        "dut": dut,
        "project": project,
        "diff_report_sha256": report_sha,
        "extra_spec_sha256": extra_spec_sha256,
        "seed": report.baseline_seed,
        "has_rtl_changes": report.has_rtl_changes,
        "has_authoritative_doc_changes": report.has_authoritative_doc_changes,
        "has_supplement_doc_changes": report.has_supplement_doc_changes,
        "parameter_overrides": report.parameter_overrides,
        "delta_summary": {
            "env_delta": verified.get("env_delta", {}),
            "ast_delta": verified["ast_delta"],
            "added_nodes": verified.get("added_nodes", []),
            "modified_nodes": verified.get("modified_nodes", []),
            "pass_to_fail": verified.get("pass_to_fail", []),
            "fail_to_pass": verified.get("fail_to_pass", []),
            "coverage_delta": verified.get("coverage_delta", {}),
        },
        "build": verified.get("build"),
        "runs": verified.get("runs", []),
        "assessment": assessment.model_dump(),
        "confirmed_requirement": confirmed_req,
        "verified_first_deviation": verified_dev,
        "verdict": assessment.verdict,
        "next_baseline_ready": True,
        "cross_evidence_artifact": cross_ev_path,
        "configuration_reachability": "unresolved",
    }
    write_json(direct_path(local_path(workspace, f"{project}/docs/incremental-result.json")), result)
    return result

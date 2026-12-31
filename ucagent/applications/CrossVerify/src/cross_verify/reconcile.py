"""Deterministic post-audit reconciliation for incremental UT, Formal strong-invariant proofs, and minimal IT checklists."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import yaml

from ucagent.core.plugins import load_plugin
from ucagent.util.persistence import atomic_json

from .audit import merge_supplements  # re-exported for multi-pair consolidation

__all__ = ["audit_formal_records", "merge_supplements", "reconcile_audit"]


def _resolve_incremental_file(path: Path) -> tuple[Path, Path | None]:
    """Return (incremental_result_json, bundle_root_or_none)."""
    path = Path(path).resolve()
    if path.is_file():
        root = path.parent.parent if path.parent.name == "docs" else None
        return path, root
    for candidate in (path / "docs/incremental-result.json", path / "ut_project/docs/incremental-result.json"):
        if candidate.is_file():
            return candidate, candidate.parent.parent
    raise FileNotFoundError(f"Could not find docs/incremental-result.json under {path}")


def _audit_incremental_result(
    result_path: Path,
    bundle_root: Path | None,
    audit_doc: dict[str, Any],
    explicit_side: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Verify an accepted toffee-ut:incremental result binds to this audit's exact per-target supplement."""
    load_plugin("toffee-ut", check_dependencies=False)
    from toffee_ut.incremental.contracts import DiffReport, IncrementalAssessment
    from toffee_ut.incremental.diff_engine import EXTRA_SPEC_PATH
    from toffee_ut.simulation.pytest_runner import archived_run

    raw_result = result_path.read_bytes()
    result = json.loads(raw_result)
    if not isinstance(result, dict):
        raise ValueError(f"{result_path}: incremental-result.json must be a JSON object")

    dut = result.get("dut")
    supplements = audit_doc.get("supplements") or {}
    extra_sha = result.get("extra_spec_sha256")

    if extra_sha is None and bundle_root is not None and (bundle_root / "docs/diff-report.json").is_file():
        raw_diff = (bundle_root / "docs/diff-report.json").read_bytes()
        if result.get("diff_report_sha256") != sha256(raw_diff).hexdigest():
            raise ValueError("incremental-result.json diff_report_sha256 disagrees with docs/diff-report.json")
        diff_report = DiffReport.model_validate_json(raw_diff)
        extra_sha = next((d.current_sha256 for d in diff_report.doc_diffs if d.path == EXTRA_SPEC_PATH), None)

    if explicit_side is not None:
        if explicit_side not in supplements:
            raise ValueError(f"Unknown target side {explicit_side!r}; expected 'peer_a' or 'peer_b'")
        side = explicit_side
    else:
        matched_sides = [
            s for s, meta in supplements.items()
            if meta.get("target_dut") == dut and meta.get("finding_ids")
            and (extra_sha is None or meta.get("sha256") == extra_sha)
        ]
        if len(matched_sides) != 1:
            raise ValueError(
                f"Cannot uniquely match incremental result for DUT {dut!r} (extra_spec_sha256={extra_sha!r}) "
                f"to a dispatchable supplement in audit.json"
            )
        side = matched_sides[0]

    meta = supplements[side]
    if dut != meta["target_dut"]:
        raise ValueError(f"{side}: incremental result DUT {dut!r} differs from expected {meta['target_dut']!r}")
    if not meta.get("finding_ids"):
        raise ValueError(f"{side}: audit.json has no dispatchable findings for {meta['target_dut']!r}")
    if not extra_sha or extra_sha != meta["sha256"]:
        raise ValueError(
            f"{side}: incremental result extra_spec_sha256 {extra_sha!r} does not match "
            f"supplement {meta['path']} ({meta['sha256']!r})"
        )

    assessment = IncrementalAssessment.model_validate(result.get("assessment"))
    runs = result.get("runs")
    if not isinstance(runs, list) or len(runs) != 2 or [r.get("kind") for r in runs] != ["full", "replay"]:
        raise ValueError(f"{side}: incremental result must record full regression followed by targeted replay")

    if runs[1].get("order", 0) <= runs[0].get("order", 0):
        raise ValueError(f"{side}: replay run must execute strictly after full regression")

    full_nodes = runs[0].get("nodes") or {}
    replay_nodes = runs[1].get("nodes") or {}
    full_statuses = {n: row.get("status") for n, row in full_nodes.items()}
    replay_statuses = {n: row.get("status") for n, row in replay_nodes.items()}
    if full_statuses != replay_statuses or sorted(full_statuses) != sorted(assessment.executed_target_nodes):
        raise ValueError(f"{side}: full/replay target node outcomes disagree with assessment.executed_target_nodes")

    any_fail = any(status != "PASS" for status in full_statuses.values())
    if not any_fail and assessment.verdict not in ("no_violation_observed", "candidate_rtl_fix", "spec_ambiguity", "inconclusive"):
        raise ValueError(f"{side}: all executed target cases passed; verdict {assessment.verdict!r} is inconsistent")
    if any_fail and assessment.verdict in ("no_violation_observed", "no_change", "candidate_rtl_fix"):
        raise ValueError(f"{side}: executed target cases failed; cannot report {assessment.verdict!r}")

    item_verdicts: dict[str, dict[str, Any]] = {}
    for iv in assessment.item_verdicts:
        missing_nodes = [n for n in iv.nodes if n not in full_statuses]
        if missing_nodes:
            raise ValueError(f"{side}: item_verdicts[{iv.ref!r}] cites non-executed nodes {missing_nodes}")
        iv_any_fail = any(full_statuses[n] != "PASS" for n in iv.nodes)
        if not iv_any_fail and iv.verdict not in ("no_violation_observed", "candidate_rtl_fix", "spec_ambiguity", "inconclusive"):
            raise ValueError(f"{side}: item_verdicts[{iv.ref!r}] nodes all passed; verdict {iv.verdict!r} is inconsistent")
        if iv_any_fail and iv.verdict in ("no_violation_observed", "candidate_rtl_fix"):
            raise ValueError(f"{side}: item_verdicts[{iv.ref!r}] has failing nodes; cannot report {iv.verdict!r}")
        item_verdicts[iv.ref] = iv.model_dump()

    archive_verified = False
    if bundle_root is not None:
        all_archived = all(
            (bundle_root / row["run"] / fname).is_file()
            for row in runs
            for fname in ("receipt.json", "cases.json", "manifest.json")
        )
        if all_archived:
            for row in runs:
                run_id = row["run"]
                with TemporaryDirectory() as tmp:
                    dst = Path(tmp) / "ut_project" / run_id
                    dst.mkdir(parents=True)
                    for fname in ("receipt.json", "cases.json", "manifest.json"):
                        (dst / fname).write_bytes((bundle_root / run_id / fname).read_bytes())
                    checked = archived_run(tmp, "ut_project", run_id, current=False, historical=True)
                if checked["record"]["dut"] != dut:
                    raise ValueError(f"{side}/{row['kind']}: archived run DUT differs from {dut!r}")
                if checked["record"]["full_selection"] is not (row["kind"] == "full"):
                    raise ValueError(f"{side}/{row['kind']}: unexpected archived full_selection")
            archive_verified = True

    return side, {
        "target_side": side,
        "target_dut": dut,
        "target_instance": meta["target_instance"],
        "covered_finding_ids": list(meta["finding_ids"]),
        "supplement_path": meta["path"],
        "supplement_sha256": meta["sha256"],
        "result_sha256": sha256(raw_result).hexdigest(),
        "diff_report_sha256": result.get("diff_report_sha256"),
        "archive_verified": archive_verified,
        "local_defect_status": assessment.verdict,
        "item_verdicts": item_verdicts,
        "configuration_reachability": "unresolved",
        "executed_target_nodes": assessment.executed_target_nodes,
        "node_statuses": full_statuses,
        "confirmed_requirement": result.get("confirmed_requirement"),
        "verified_first_deviation": result.get("verified_first_deviation"),
        "delta_summary": result.get("delta_summary"),
        "next_baseline_ready": bool(result.get("next_baseline_ready")),
    }


def audit_formal_records(
    formal_path: Path,
    selected_entry: dict[str, Any],
    formal_property: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Audit a Formal records YAML under strict non-over-constraint RQ2 exclusion rules."""
    formal_path = Path(formal_path).resolve()
    if formal_path.is_dir():
        rec_path = next(
            (p for p in (formal_path / ".formal_records.yaml", formal_path / "formal_records.yaml") if p.is_file()),
            None,
        )
        if rec_path is None:
            raise ValueError(f"Missing formal_records.yaml / .formal_records.yaml under {formal_path}")
    else:
        rec_path = formal_path
        if not rec_path.is_file():
            raise FileNotFoundError(f"Formal records file does not exist: {rec_path}")

    raw = rec_path.read_bytes()
    data = yaml.safe_load(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Formal records file must be a YAML mapping")

    run_results = data.get("run_results") or data.get("properties") or {}
    props: dict[str, dict[str, Any]] = {}
    if isinstance(run_results, dict):
        for name, row in run_results.items():
            if isinstance(row, dict):
                props[str(name)] = row
    elif isinstance(run_results, list):
        for row in run_results:
            if isinstance(row, dict) and row.get("name"):
                props[str(row["name"])] = row

    if not props:
        return "unresolved", {
            "records_sha256": sha256(raw).hexdigest(),
            "property": formal_property,
            "reason": "No formal property results recorded; keeping reachability unresolved.",
            "root_cause_closed": False,
        }

    if formal_property is None:
        if len(props) != 1:
            raise ValueError(f"Multiple formal properties present; specify formal_property from {sorted(props)}")
        prop_name = next(iter(props))
    else:
        if formal_property not in props:
            raise ValueError(f"Formal property {formal_property!r} not found; available: {sorted(props)}")
        prop_name = formal_property

    row = props[prop_name]
    status = str(row.get("status", "")).upper()
    vacuous = bool(row.get("vacuous", False)) or status == "TRIVIALLY_TRUE"
    assumptions = row.get("assumptions") or data.get("assumptions") or []
    unverified_assumptions = [
        a for a in assumptions
        if not isinstance(a, dict) or a.get("verified_basis") not in ("constant_tie", "structural", "none")
    ]

    if status != "PROVEN":
        reachability = "unresolved"
        reason = f"Formal property {prop_name!r} has status={status!r} (not PROVEN); never exclude without full proof."
    elif vacuous:
        reachability = "unresolved"
        reason = f"Formal property {prop_name!r} is vacuous/TRIVIALLY_TRUE; rejected as over-constrained."
    elif unverified_assumptions:
        reachability = "unresolved"
        reason = (
            f"Formal property {prop_name!r} relies on {len(unverified_assumptions)} unverified external "
            f"input assumption(s); refusing false exclusion."
        )
    else:
        reachability = "excluded_in_target_config"
        reason = (
            f"Formal property {prop_name!r} is PROVEN without vacuity or unverified external assumptions; "
            f"scoped exclusion applies only to {selected_entry['target_instance']} under this exact configuration."
        )

    return reachability, {
        "records_sha256": sha256(raw).hexdigest(),
        "property": prop_name,
        "status": status,
        "vacuous": vacuous,
        "unverified_assumption_count": len(unverified_assumptions),
        "reason": reason,
        "root_cause_closed": False,
    }


def reconcile_audit(
    audit_path: Path,
    *,
    incremental_results: dict[str, Path] | list[Path] | None = None,
    formal_records: dict[str, tuple[Path, str | None]] | None = None,
) -> dict[str, Any]:
    """Deterministically reconcile audit.json with accepted incremental UT and/or Formal results.

    Keeps local_defect_status, peer_observation_status, and configuration_reachability strictly separate,
    enforces Formal anti-over-constraint rules, and emits a prioritized minimal_it_checklist.
    """
    audit_path = Path(audit_path).resolve()
    raw_audit = audit_path.read_bytes()
    audit_doc = json.loads(raw_audit)
    if not isinstance(audit_doc, dict) or "findings" not in audit_doc:
        raise ValueError(f"{audit_path}: must be a verified cross-verify:audit output/audit.json")

    by_id = {item["finding_id"]: item for item in audit_doc["findings"]}
    checklist: list[dict[str, Any]] = [
        {
            "finding_id": item["finding_id"],
            "category": item.get("category"),
            "priority": "high_structural_defect" if item.get("category") == "top_structural_defect" else "standard_it",
            "title": item.get("title"),
            **item["integration_item"],
        }
        for item in audit_doc["findings"]
        if item.get("integration_item")
    ]

    incremental_audits: dict[str, dict[str, Any]] = {}
    if isinstance(incremental_results, dict):
        items = list(incremental_results.items())
    elif incremental_results:
        items = [(None, p) for p in incremental_results]
    else:
        items = []

    for explicit_side, inc_path in items:
        res_file, bundle_root = _resolve_incremental_file(inc_path)
        side, audited = _audit_incremental_result(res_file, bundle_root, audit_doc, explicit_side=explicit_side)
        if side in incremental_audits:
            raise ValueError(f"Duplicate incremental result provided for {side}")
        incremental_audits[side] = audited
        for fid in audited["covered_finding_ids"]:
            item = by_id[fid]
            req = item["verification_request"]
            item_verdict = (audited.get("item_verdicts") or {}).get(fid, {}).get("verdict") or audited["local_defect_status"]
            checklist.append({
                "finding_id": fid,
                "category": item.get("category"),
                "priority": "incremental_joint_check",
                "title": item.get("title"),
                "instances": [req["target_instance"], req["peer_instance"]],
                "preconditions": f"Verified local verdict={item_verdict} on {req['target_instance']}.",
                "trigger_sequence": req["stimulus_plan"],
                "observed_signals": [
                    f"{e['source_instance']}.{e['source_port']}->{e['target_instance']}.{e['target_port']}"
                    for e in item.get("verified_links") or []
                ] or [req["target_instance"]],
                "pass_criteria": f"Check joint reachability in top {audit_doc['top']} and confirm oracle: {req['expected_oracle']}",
            })

    formal_audits: dict[str, dict[str, Any]] = {}
    for fid, (fpath, fprop) in (formal_records or {}).items():
        if fid not in by_id:
            raise ValueError(f"Unknown finding_id {fid!r} in formal_records")
        entry = by_id[fid]
        reachability, faudit = audit_formal_records(fpath, entry, formal_property=fprop)
        formal_audits[fid] = {"configuration_reachability": reachability, **faudit}
        if reachability != "excluded_in_target_config":
            checklist.append({
                "finding_id": fid,
                "category": entry.get("category"),
                "priority": "standard_it",
                "title": entry.get("title"),
                "instances": [entry["target_instance"], entry["peer_instance"]],
                "preconditions": faudit["reason"],
                "trigger_sequence": entry["stimulus_plan"],
                "observed_signals": [entry["target_instance"]],
                "pass_criteria": entry["expected_oracle"],
            })

    static_exclusions = [
        {
            "finding_id": item["finding_id"],
            "target_instance": item["target_instance"],
            "static_tie_proof": item["static_tie_proof"],
            "configuration_reachability": "excluded_in_target_config",
            "root_cause_closed": False,
        }
        for item in audit_doc["findings"]
        if item.get("static_tie_proof") is not None
    ]

    finding_statuses = []
    for item in audit_doc["findings"]:
        fid = item["finding_id"]
        side = item["target_side"]
        inc = incremental_audits.get(side) if fid in (incremental_audits.get(side, {}).get("covered_finding_ids") or ()) else None
        frm = formal_audits.get(fid)
        if frm is not None:
            reachability = frm["configuration_reachability"]
        elif item.get("static_tie_proof") is not None:
            reachability = "excluded_in_target_config"
        else:
            reachability = "unresolved"
        if inc is not None:
            per_item = (inc.get("item_verdicts") or {}).get(fid)
            if per_item is not None:
                local_status = per_item["verdict"]
                granularity = "per_finding"
            elif len(inc.get("covered_finding_ids") or ()) == 1:
                local_status = inc["local_defect_status"]
                granularity = "single_finding"
            else:
                local_status = inc["local_defect_status"]
                granularity = "task_level_shared"
        else:
            local_status = "unchanged_from_baseline"
            granularity = "not_executed"
        finding_statuses.append({
            "finding_id": fid,
            "title": item["title"],
            "category": item["category"],
            "target_side": side,
            "target_dut": item["target_dut"],
            "target_instance": item["target_instance"],
            "recommended_action": item["recommended_action"],
            "local_defect_status": local_status,
            "verdict_granularity": granularity,
            "peer_observation_status": "verified_dynamic_or_static_citations",
            "configuration_reachability": reachability,
        })

    priority_rank = {"high_structural_defect": 0, "incremental_joint_check": 1, "standard_it": 2}
    checklist.sort(key=lambda row: priority_rank.get(row.get("priority", "standard_it"), 2))

    return {
        "schema_version": 3,
        "top": audit_doc["top"],
        "pair_id": audit_doc["pair"]["pair_id"],
        "audit_sha256": sha256(raw_audit).hexdigest(),
        "pillar_summary": audit_doc.get("pillar_summary", {}),
        "top_structural_defects": audit_doc.get("top_structural_defects", []),
        "incremental_audits": incremental_audits,
        "formal_audits": formal_audits,
        "static_exclusions": static_exclusions,
        "finding_statuses": finding_statuses,
        "minimal_it_checklist": checklist,
    }


def main():
    parser = argparse.ArgumentParser(description="Deterministically reconcile CrossVerify audit with incremental UT / Formal results.")
    parser.add_argument("--audit", type=Path, required=True, help="Path to cross-verify:audit output/audit.json")
    parser.add_argument(
        "--incremental",
        type=Path,
        action="append",
        default=[],
        help="Path to accepted toffee-ut:incremental bundle dir or docs/incremental-result.json (repeatable)",
    )
    parser.add_argument(
        "--formal",
        action="append",
        default=[],
        help="Formal record mapping in format FINDING_ID=PATH[:PROPERTY] (repeatable)",
    )
    parser.add_argument("--output", type=Path, default=None, help="Optional output path for reconciliation.json")
    args = parser.parse_args()

    formal_map: dict[str, tuple[Path, str | None]] = {}
    for entry in args.formal:
        if "=" not in entry:
            raise ValueError(f"Invalid --formal argument {entry!r}; expected FINDING_ID=PATH[:PROPERTY]")
        fid, rhs = entry.split("=", 1)
        if ":" in rhs:
            fpath_s, prop = rhs.rsplit(":", 1)
            formal_map[fid] = (Path(fpath_s), prop or None)
        else:
            formal_map[fid] = (Path(rhs), None)

    report = reconcile_audit(
        args.audit,
        incremental_results=args.incremental or None,
        formal_records=formal_map or None,
    )
    if args.output is not None:
        atomic_json(args.output, report)
        print(f"Wrote reconciliation report to {args.output}")
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

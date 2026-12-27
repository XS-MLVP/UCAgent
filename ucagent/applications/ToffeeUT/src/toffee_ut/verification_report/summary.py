"""Compute the project verification verdict and publish it from the recorded run evidence."""

from collections import Counter
import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..failure_review.report_index import case_id, rca_hypotheses, scan_current_issues
from ..simulation.build_receipts import matches_native_build, native_build_records, selected_wrapper
from ..simulation.pytest_runner import archived_run, current_case_runs, current_run
from ..workspace.layout import project_layout
from ..workspace.paths import file_revision, local_path
from ..workspace.specifications import (
    active_hazard_ids, cell_hazards, checked_contracts, compared_cells, contract_check_targets, contracts,
    coverage_targets, epistemic_ledger, matrix_cells, read_spec, read_spec_ledger, resolve_checkpoints,
    verification_plan,
)
from ..workspace.testbench_analysis import checkpoint_links, non_verifying_cases, weak_assertion_cases
from .rendering import (SUMMARY_JSON, machine_summary, render_report_template, render_summary,
                        summary_block_slice, validate_report)


def native_build_identity(builds, identities):
    """Identify builds matching the node's registrations, or the whole manifest when passed None."""
    selected = set()
    for build in builds:
        if not (build.get('name') and build.get('build_id') and build.get('files')):
            continue
        if identities is not None and not any(matches_native_build(item, build, build['name']) for item in identities):
            continue
        selected.add((build['name'], build['build_id'], tuple(sorted(build['files'].items()))))
    return selected


def targeted_conflicts(workspace, dut, project, checked):
    """Find current recorded targeted failures contradicted by a same-source full PASS."""
    full = checked["record"]
    cases = checked["cases"]["cases"]
    full_builds = native_build_records(checked['manifest'])
    if not full_builds or not full.get('source_after'):
        return []
    conflicts = []
    for targeted, nodes in current_case_runs(workspace, project, dut, seed=full['seed']):
        record = targeted["record"]
        if record["run"] == full["run"] or record.get("seed") != full.get("seed"):
            continue
        if record.get("source_after") != full.get("source_after"):
            continue
        if targeted['published'] <= full['order']:
            continue
        target_builds = native_build_records(targeted['manifest'])
        targeted_cases = targeted["cases"]["cases"]
        for node in nodes:
            case = targeted_cases[node]
            full_case = cases.get(node)
            if full_case and full_case.get("status") == "PASS" and case.get("status") in {
                    "FAIL", "ERROR", "XPASS", "INCOMPLETE"}:
                baseline = native_build_identity(full_builds, full_case.get('native_duts') or ())
                # A setup error may predate per-node registration; it can contradict the full only
                # when the targeted manifest itself binds exactly the baseline node's build set.
                observed = native_build_identity(target_builds, case.get('native_duts') or None)
                if not baseline or observed != baseline:
                    continue
                conflicts.append({"nodeid": node, "run": record["run"], "order": record["order"],
                                  "status": case["status"], "full_run": full["run"],
                                  "full_order": full["order"], "full_status": full_case["status"],
                                  "seed": record["seed"]})
    return sorted(conflicts, key=lambda row: (row["nodeid"], row["run"]))


def unverified_refutations(workspace, dut, project, candidates, requirements, scenarios):
    """Require a comparison and a current native PASS for the specific discriminating scenario."""
    runs, missing = {}, []
    wrapper = selected_wrapper(project_layout(workspace, dut, project))
    for row in candidates:
        run, nodes, requirement = row.get('run'), row.get('nodeids'), row.get('requirement')
        scenario, evidence = row.get('scenario'), row.get('evidence')
        # A verdict repeated as prose does not describe what was observed.
        words = set(re.findall(r'[^\W_]+', evidence.casefold())) if isinstance(evidence, str) else set()
        if (not words.difference({'ok', 'pass', 'passed', 'fail', 'failed', 'ruled', 'out', 'success',
                                  '通过', '失败', '成功', '已通过', '已排除', '测试通过', '验证通过'})
                or not isinstance(requirement, str) or requirements.get(requirement, {}).get('basis') != 'confirmed'
                or not isinstance(scenario, str) or scenarios.get(scenario, {}).get('status') != 'active'
                or scenarios[scenario]['requirement'] != requirement
                or not isinstance(run, str) or not isinstance(nodes, list) or not nodes
                or not all(isinstance(node, str) for node in nodes) or len(set(nodes)) != len(nodes)):
            missing.append(row.get('id'))
            continue
        # A targeted experiment is valid too, provided its recorded inputs are still current.
        if run not in runs:
            try:
                runs[run] = archived_run(workspace, project, run)
            except (ValueError, OSError, KeyError, TypeError):
                runs[run] = None
        checked = runs[run]
        if not checked or checked['record']['dut'] != dut:
            missing.append(row.get('id'))
            continue
        builds = native_build_records(checked['manifest'])
        for node in nodes:
            case = checked['cases']['cases'].get(node)
            if (not case or case['selftest'] or case['status'] != 'PASS'
                    or scenario not in case['scenarios']
                    or not any(matches_native_build(identity, build, wrapper)
                               for identity in case['native_duts'] for build in builds)):
                missing.append(row.get('id'))
                break
        else:
            if non_verifying_cases(workspace, project, nodes) or weak_assertion_cases(
                workspace, project, nodes, blocking_only=True
            ):
                missing.append(row.get('id'))
    return missing


def delivery_data(workspace, dut, project, *, line_coverage_required=None, thresholds=None, seed=None):
    """Compute verdict, unproved scope and classified failures without changing raw results."""
    root, requirements = contracts(workspace, dut, project)
    scenarios = verification_plan(root, dut, requirements)
    checked = current_run(workspace, project, dut, full=True, seed=seed)
    cases = checked["cases"]["cases"]
    functional = {node: row for node, row in cases.items() if not row["selftest"]}
    problems, missing = [], []
    vacuous = non_verifying_cases(workspace, project, functional)
    if vacuous:
        problems.append("non_verifying_tests")
    weak_blocking = weak_assertion_cases(workspace, project, set(functional) - set(vacuous), blocking_only=True)
    if weak_blocking:
        problems.append("weak_assertions")
    weak_all = weak_assertion_cases(workspace, project, functional, blocking_only=False)
    assertion_warnings = {
        node: [item for item in items if not item["blocking"]][:6]
        for node, items in weak_all.items()
    }
    assertion_warnings = {node: items for node, items in assertion_warnings.items() if items}
    if not checked["record"]["full_selection"]:
        problems.append("partial_selection")
    scenario_results = {}
    for scenario, row in scenarios.items():
        matches = [node for node, case in functional.items() if scenario in case["scenarios"]
                   and case["phases"].get("call", {}).get("outcome") in {"passed", "failed"}]
        scenario_results[scenario] = {"scope": row["status"], "nodeids": matches,
                                      "outcomes": dict(Counter(functional[node]["status"] for node in matches))}
        if row["status"] == "active" and not matches:
            missing.append(scenario)
    unknown_tags = sorted({tag for case in functional.values() for tag in case["scenarios"]} - set(scenarios))
    if unknown_tags:
        raise ValueError(f"已执行用例引用了验证规格中未声明的场景：{unknown_tags[:12]}；请先补全场景或修正用例标签。")
    unproved = [key for key, row in requirements.items() if row["basis"] != "confirmed"]
    allowed_freedom = [key for key, row in requirements.items()
                       if row["basis"] == "confirmed" and row.get("epistemic") == "allowed-freedom"]
    excluded = [key for key, row in scenarios.items() if row["status"] != "active"]
    conflicts = targeted_conflicts(workspace, dut, project, checked)
    static_file = root / f"docs/reviews/{dut}-static-review.md"
    if static_file.is_file():
        static_review = read_spec(static_file, "static_review", dut)
        static_candidates = [{"id": row.get("id"), "status": row.get("status"), "source": row.get("source")}
                             for row in static_review.get("candidates", [])]
        # A static RTL claim alone cannot establish a current measured failure or a clean result.
        candidates = static_review.get('candidates', [])
        refutations = [row for row in candidates if row.get('status') == 'ruled-out']
        unresolved = unverified_refutations(workspace, dut, project, refutations, requirements, scenarios) if refutations else []
        excluded.extend(f"static:{row.get('id')}" for row in candidates
                        if row.get('status') != 'ruled-out' or row.get('id') in unresolved)
    else:
        static_candidates = []
        problems.append("static_review_missing")
    native_builds = native_build_records(checked["manifest"])
    layout = project_layout(workspace, dut, project)
    wrapper = selected_wrapper(layout)
    native_missing = [node for node, case in functional.items()
                      if case["phases"].get("call", {}).get("outcome") in {"passed", "failed"}
                      and not any(matches_native_build(identity, build, wrapper)
                                  for identity in case["native_duts"] for build in native_builds)]
    if native_missing or not functional:
        problems.append("missing_per_case_native_registration")
    design = read_spec(root / layout['design_spec'], 'design', dut)
    plan = read_spec(root / layout['verification_spec'], 'verification', dut)
    checkpoint_rows, _ = resolve_checkpoints(design, plan)
    matrix = matrix_cells(root, dut, scenarios, design, plan=plan)
    hazard_defs = design.get("hazards") if isinstance(design.get("hazards"), list) else []
    hazard_ids = active_hazard_ids(design)
    ck_by_id = {point['id']: point for point in checkpoint_rows}
    checkpoints = {point['id']: {'requirement': point['requirement'], 'comparison': point['comparison'],
                                 'cells': [], 'coverage': []} for point in checkpoint_rows}
    for row in matrix.values():
        row['comparisons'] = {}
        point = checkpoints[row['checkpoint']]
        point['group'] = row['group']
        point['cells'].append(row['id'])
    contract_targets = contract_check_targets(design, requirements=requirements, matrix=matrix)
    contract_results = {key: {'kind': meta['kind'], 'required': meta['required'], 'results': {}}
                        for key, meta in contract_targets.items()}
    unmapped = {}
    for node in functional.keys() - set(native_missing) - set(vacuous) - set(weak_blocking):
        case = functional[node]
        comparisons = compared_cells(matrix, case)
        for key, result in comparisons.items():
            matrix[key]['comparisons'][node] = 'UNCERTAIN' if case['status'] == 'UNCERTAIN' else result
        for key, result in checked_contracts(contract_targets, case).items():
            contract_results[key]['results'][node] = 'UNCERTAIN' if case['status'] == 'UNCERTAIN' else result
        # A failed assertion outside ut_check warrants review, not a fabricated cell failure.
        if (case['status'] == 'FAIL' and case['phases'].get('call', {}).get('outcome') == 'failed'
                and 'FAIL' not in comparisons.values()):
            for scenario in case['scenarios']:
                unmapped.setdefault(scenario, set()).add(node)
    contract_check_gaps = []
    for key, entry in sorted(contract_results.items()):
        values = entry['results'].values()
        verdict = next((v for v in ('FAIL', 'UNCERTAIN', 'PASS') if v in values), 'MISSING')
        entry['status'] = verdict
        if verdict == 'FAIL' or (entry['required'] and verdict in {'MISSING', 'UNCERTAIN'}):
            contract_check_gaps.append({'id': key, 'kind': entry['kind'], 'status': verdict})
    matrix_gaps = []
    for row in matrix.values():
        if (row['status'] == 'gap' and scenarios[row['scenario']]['status'] == 'active') or (
                row['status'] == 'planned' and not row['comparisons']):
            reason = row['reason'] if row['status'] == 'gap' else '缺少本轮原生 DUT 的 ut_check 比较'
            matrix_gaps.append({'id': row['id'], 'checkpoint': row['checkpoint'], 'scenario': row['scenario'], 'status': row['status'],
                                'outcome': row['outcome'][:300], 'reason': reason[:600]})
    if not native_builds:
        problems.append("missing_native_build_evidence")
    from ..simulation.native_coverage import coverage_artifact_revision, coverage_data
    if line_coverage_required is None:
        line_coverage_required = checked['record']['line_coverage_required']
    native_coverage = coverage_data(workspace, project, dut, checked, thresholds=thresholds,
                                    line_coverage_required=line_coverage_required)
    for artifact in checked["manifest"].get("artifacts", ()):
        if artifact["kind"] == "native_summary":
            coverage_artifact_revision(root.resolve() / checked["record"]["run"], artifact, checked["record"])
            native_coverage.setdefault("native_summaries", []).append({"build": artifact["build"]["build_id"],
                "simulator": artifact["build"]["simulator"], "path": artifact["path"], "metrics": artifact["metrics"]})
    native_coverage["required"] = line_coverage_required
    if native_coverage["required"]:
        if native_coverage["line"]["state"] != "collected" or native_coverage["line"]["missing_builds"]:
            problems.append("native_line_coverage_not_collected")
        if native_coverage['review'].get('issue_kind') == 'run_required':
            problems.append('native_line_coverage_run_required')
        elif native_coverage["review"]["state"] != "complete":
            problems.append("native_line_coverage_review_" + native_coverage["review"]["state"])
    functional_coverage = {"groups": [], "covered": False, "state": "missing_report"}
    missing_coverage = coverage_targets(matrix, requirements)
    missing_hazards = set()
    if hazard_ids:
        for row in matrix.values():
            if row['status'] != 'planned':
                continue
            reqs = {row['requirement']}
            if row.get('scenario_requirement'):
                reqs.add(row['scenario_requirement'])
            if any(requirements[req]['basis'] == 'confirmed' for req in reqs):
                missing_hazards.update(cell_hazards(row, scenarios.get(row['scenario']),
                                                    ck_by_id.get(row['checkpoint']), hazard_ids))
    unknown = set()
    functional_artifacts = [row for row in checked["manifest"].get("artifacts", []) if row["kind"] == "functional"]
    if functional_artifacts:
        from toffee import CoverageDatabase

        run = checked["record"]["run"]
        if len(functional_artifacts) != 1:
            raise ValueError(f"{run}/manifest.json 必须且只能标识一个功能覆盖率数据库，当前登记了 "
                             f"{len(functional_artifacts)} 个；请修正本次运行的 manifest 产物。")
        path, _, revision = coverage_artifact_revision(root.resolve() / run, functional_artifacts[0], checked["record"])
        try:
            report = CoverageDatabase.read_json(path).report()
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"无法读取功能覆盖率数据：{path}；原始读取错误：{error}") from error
        if file_revision(path) != revision:
            raise ValueError(f"读取功能覆盖率期间文件发生了变化，登记摘要与当前内容不一致：{path}；"
                             "请确认没有并发改写后重新汇总。")
        # Toffee owns the coverage scores. A link describes a measurement, never a comparison.
        for group in report["groups"]:
            for kind in ('points', 'crosses'):
                stats = {item['name']: item for item in group[kind]}
                for definition in group['schema'][kind]:
                    if not definition['weight']:
                        continue
                    item = stats[definition['name']]
                    for key, bucket in checkpoint_links(definition.get('description', '')):
                        if key in hazard_ids:
                            hit = item['samples'] > 0 and item['coverage'] > 0
                            if bucket is not None:
                                hit = hit and bucket not in item.get('excluded_bins', {}) and any(
                                    b['name'] == bucket and b['kind'] == 'normal' and item['counts'][bucket] >= b['at_least']
                                    for b in definition.get('bins', ()))
                            if hit:
                                missing_hazards.discard(key)
                            continue
                        if key not in checkpoints:
                            unknown.add(key)
                            continue
                        hit = item['samples'] > 0 and item['coverage'] > 0
                        if bucket is not None:
                            hit = hit and bucket not in item.get('excluded_bins', {}) and any(
                                b['name'] == bucket and b['kind'] == 'normal' and item['counts'][bucket] >= b['at_least']
                                for b in definition.get('bins', ()))
                        checkpoints[key]['coverage'].append({'instance': group['instance'], 'item': item['name'],
                                                             'kind': kind, 'bin': bucket, 'hit': hit})
                        if hit:
                            missing_coverage.discard(key)
        declared_groups = checked["manifest"].get("functional_groups")
        if not report["groups"]:
            state = "empty_report"
        elif type(declared_groups) is not int or declared_groups != len(report["groups"]):
            state = "group_count_mismatch"
        elif any(not group['collection_complete'] or group['has_illegal'] for group in report['groups']):
            state = "invalid_collection"
        elif missing_coverage or missing_hazards or unknown:
            state = "missing_checkpoints"
        else:
            state = "complete" if report["covered"] else "unmet_goals"
        functional_coverage = {"covered": state == "complete", "state": state, "coverage": report["coverage"],
                               "missing_checkpoints": sorted(missing_coverage),
                               "missing_hazards": sorted(missing_hazards),
                               "unknown_checkpoints": sorted(unknown),
                               "report": next((row['path'] for row in checked['manifest']['artifacts']
                                               if row['kind'] == 'html'), str(path)),
                               "manifest_groups": declared_groups,
                               "groups": [{key: group[key] for key in ("instance", "samples", "coverage", "goal",
                                                                      "covered", "has_illegal", "collection_complete")}
                                          for group in report["groups"]]}
    outcomes = Counter(case["status"] for case in cases.values())
    failures = [node for node, case in cases.items() if case["status"] in {"FAIL", "ERROR", "XPASS", "INCOMPLETE"}]
    issues, issue_problems = scan_current_issues(workspace, dut, project, checked, requirements)
    reports, rca_cases = {}, set()
    for issue in issues:
        node = issue['nodeids'][0]
        if (issue['state'] == 'open' and 'report_sha256' in issue and node in functional
                and functional[node]['status'] == 'FAIL'):
            reports[node] = case_id(issue['path'])
            if issue['classification'] in ('rtl', 'unconfirmed'):
                rca_cases.add(reports[node])
    # Count each planned obligation once across parametrizations. A later PASS cannot erase a FAIL.
    totals = Counter()
    for key, point in checkpoints.items():
        rows = [matrix[cell] for cell in point['cells']]
        planned = [row for row in rows if row['status'] == 'planned']
        review_nodes = sorted({node for row in planned for node in unmapped.get(row['scenario'], ())})
        results = Counter()
        for row in planned:
            values = row['comparisons'].values()
            result = next((v for v in ('FAIL', 'UNCERTAIN', 'PASS') if v in values), 'MISSING')
            results[result] += 1
        totals.update(results)
        if results['FAIL']:
            verdict = 'FAIL'
        elif all(row['status'] in {'na', 'out-of-domain'} for row in rows):
            verdict = 'EXCLUDED'
        elif requirements[point['requirement']]['basis'] != 'confirmed' or results['UNCERTAIN']:
            verdict = 'UNCERTAIN'
        elif review_nodes or results['MISSING'] or any(row['status'] == 'gap' for row in rows) or key in missing_coverage:
            verdict = 'INCOMPLETE'
        else:
            verdict = 'PASS'
        failed_cases = {reports[node] for row in planned for node, result in row['comparisons'].items()
                        if result == 'FAIL' and node in reports}
        point.update(status=verdict, planned=len(planned), compared=len(planned) - results['MISSING'],
                     results=dict(results), cases=sorted(failed_cases), unmapped_failures=review_nodes)
    count = sum(totals.values())
    compared = count - totals['MISSING']
    progress = {'groups': len(design['behavior_groups']), 'functions': len(requirements), 'checkpoints': len(checkpoints),
                'checkpoint_results': dict(Counter(p['status'] for p in checkpoints.values())),
                'planned': count, 'compared': compared, 'cell_results': dict(totals),
                'percent': round(100 * compared / count, 2) if count else None}
    classified = {node for issue in issues if issue["state"] == "open" for node in issue["nodeids"]}
    unclassified = sorted(set(failures) - classified)
    if failures or any(gap['status'] == 'FAIL' for gap in contract_check_gaps):
        status = "FAIL"
    elif (problems or missing or unproved or excluded or matrix_gaps or contract_check_gaps or conflicts or issue_problems
          or not functional_coverage["covered"]
          or any(outcomes[key] for key in ("UNCERTAIN", "SKIP", "XFAIL"))):
        status = "INCOMPLETE"
    else:
        status = "PASS"
    record = checked["record"]
    rca, rca_warnings = rca_hypotheses(root, dut, record['run'], rca_cases)
    for hypothesis in rca.values():
        related = set(hypothesis['related_cases'])
        hypothesis['failed_checks'] = sorted(key for key, point in checkpoints.items()
                                             if related.intersection(point['cases']))
    source_map = record.get("source_after")
    provenance_builds = []
    for build in native_builds:
        # Preserve auxiliary devices in provenance without crediting a same-class foreign wrapper.
        expected = wrapper if build['name'] == wrapper['class'] else build['name']
        identities = {tuple(sorted(identity.items()))
                      for case in cases.values() for identity in case["native_duts"]
                      if matches_native_build(identity, build, expected)}
        provenance_builds.append({
            "name": build["name"], "build_id": build["build_id"], "file_count": len(build["files"]),
            "native_duts": [dict(fields) for fields in sorted(identities, key=repr)],
        })
    provenance = {"project_root": str(root.resolve()), "workspace_root": str(Path(workspace).resolve()),
                  "runtime": record.get("runtime"), "selection": record.get("selection"),
                  "returncode": record.get("returncode"),
                  "source_identity": None if source_map is None else {
                      "files": len(source_map), "sha256": hashlib.sha256(json.dumps(
                          source_map, sort_keys=True, separators=(",", ":")).encode()).hexdigest()},
                  "native_builds": provenance_builds,
                   "raw_artifacts": sorted({f"{record['run']}/{name}" for name in
                       {*record.get("files", {}), *record.get("attachments", ()), "receipt.json", "manifest.json", "cases.json"}})}
    external_ledger = read_spec_ledger(root, dut)
    ledger = epistemic_ledger(requirements)
    tier_summary = {}
    for scenario_id, row in scenarios.items():
        tier = row.get("tier")
        if tier:
            entry = tier_summary.setdefault(tier, {"scenarios": 0, "cells": 0, "PASS": 0, "FAIL": 0, "MISSING": 0})
            entry["scenarios"] += 1
    for cell in matrix.values():
        tier = scenarios[cell["scenario"]].get("tier")
        if tier and cell["status"] == "planned":
            values = cell["comparisons"].values()
            result = next((v for v in ("FAIL", "UNCERTAIN", "PASS") if v in values), "MISSING")
            tier_summary[tier]["cells"] += 1
            if result in ("PASS", "FAIL", "MISSING"):
                tier_summary[tier][result] += 1
    operation_summary = []
    if isinstance(design.get("operations"), list) and design["operations"]:
        for op in design["operations"]:
            if not isinstance(op, dict) or not isinstance(op.get("id"), str):
                continue
            op_id = op["id"]
            linked_cells = [cid for cid, crow in matrix.items() if op_id in (crow.get("operations") or ())]
            operation_summary.append({"id": op_id, "api": op.get("api"), "cells": len(linked_cells)})
    hazard_summary = []
    if hazard_defs:
        for hz in hazard_defs:
            if not isinstance(hz, dict) or not isinstance(hz.get("id"), str):
                continue
            hz_id = hz["id"]
            linked_cells = [cid for cid, crow in matrix.items()
                            if hz_id in cell_hazards(crow, scenarios.get(crow["scenario"]), ck_by_id.get(crow["checkpoint"]))]
            hazard_summary.append({"id": hz_id, "status": hz.get("status", "active"), "cells": len(linked_cells)})
    return {"status": status, "run": checked["record"]["run"], "tests": dict(outcomes),
            "full_selection": checked["record"]["full_selection"], "problems": problems,
            "missing_scenarios": missing, "unconfirmed_requirements": unproved,
            "allowed_freedom_requirements": allowed_freedom,
            "epistemic_ledger": ledger,
            "spec_ledger": external_ledger,
            "tier_summary": tier_summary,
            "operation_summary": operation_summary,
            "hazard_summary": hazard_summary,
            "contract_checks": contract_results,
            "contract_check_gaps": contract_check_gaps,
            "assertion_warnings": assertion_warnings,
             "scope_exclusions": excluded, "static_candidates": static_candidates, "unregistered_cases": native_missing,
             "unclassified_failures": unclassified, "failing_nodes": failures, "issues": issues,
             "matrix": matrix, "checkpoints": checkpoints, "progress": progress,
             "checkpoints_for_review": sorted(key for key, point in checkpoints.items() if point['unmapped_failures']),
             "rca": rca, "rca_warnings": rca_warnings,
            "issue_problems": issue_problems, "matrix_gaps": matrix_gaps, "targeted_conflicts": conflicts,
             "scenarios": scenario_results, "functional_coverage": functional_coverage,
             "native_coverage": native_coverage,
            "requested_seed": checked["record"]["seed"],
            "coverage_artifacts": [row["path"] for row in checked["manifest"].get("artifacts", [])
                                    if row["kind"] in {"html", "vendor_html", "functional", "native_summary"}],
             "case_counts": {label: {"total": len(rows), "outcomes": dict(Counter(row["status"] for row in rows))}
                             for label, rows in (("all", list(cases.values())), ("functional", list(functional.values())),
                                                  ("selftest", [row for row in cases.values() if row["selftest"]]))},
             "case_details": cases, "provenance": provenance,
             "contracts": {"design_path": layout["design_spec"], "verification_path": layout["verification_spec"],
                            "requirements": requirements, "scenarios": scenarios}}


def summarize(workspace, dut, project, *, line_coverage_required=None, thresholds=None, seed=None):
    """Publish the full machine projection and update only the owned block in the human report."""
    data = delivery_data(workspace, dut, project, line_coverage_required=line_coverage_required, thresholds=thresholds, seed=seed)
    path = local_path(workspace, (Path(project) / "docs/Report.md").as_posix())
    machine = local_path(workspace, (Path(project) / SUMMARY_JSON).as_posix())
    block = render_summary(data).encode("utf-8")
    # Byte slicing preserves user content, including CRLF and final whitespace.
    if path.is_symlink() or machine.is_symlink():
        raise ValueError("docs/Report.md 或 docs/delivery-summary.json 是符号链接，拒绝通过链接发布交付文件。")
    original = path.read_bytes() if path.exists() else render_report_template(dut).encode("utf-8")
    bounds = summary_block_slice(original)
    if bounds is None:
        text = original + b"\n\n" + block + b"\n"
    else:
        text = original[:bounds.start] + block + original[bounds.stop:]
    validate_report(text, dut, expected_summary=block)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish complete files, machine evidence first. An interrupted or stale pair
    # cannot pass final; replacing the names also avoids writing through hardlinks.
    for target, content in ((machine, machine_summary(data)), (path, text)):
        with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            staged = Path(tmp.name)
            try:
                tmp.write(content)
                tmp.close()
                if target.is_file():
                    staged.chmod(target.stat().st_mode & 0o777)
                staged.replace(target)
            finally:
                staged.unlink(missing_ok=True)
    return data

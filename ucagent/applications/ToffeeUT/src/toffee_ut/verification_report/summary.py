"""Compute the project verification verdict and publish it from the recorded run evidence."""

from collections import Counter
import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..failure_review.report_index import case_id, rca_hypotheses, scan_current_issues
from ..simulation.build_receipts import matches_native_build, native_build_records, selected_wrapper
from ..simulation.functional_coverage import functional_artifact, functional_verdict, load_functional_snapshot
from ..simulation.pytest_runner import archived_run, current_case_runs, current_run
from ..workspace.layout import project_layout
from ..workspace.paths import local_path
from ..workspace.source_review import specification_inventory, specification_sources
from ..workspace.specifications import (
    cell_hazards, checked_contracts, compared_cells, contract_check_targets, epistemic_ledger,
    read_spec, read_spec_ledger, verification_scope,
)
from ..workspace.testbench_analysis import non_verifying_cases, weak_assertion_cases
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


def unverified_refutations(workspace, dut, project, candidates, requirements, scenarios, *, lemma_catalog=None):
    """Require a comparison and a current native PASS for the specific discriminating scenario."""
    from ..lemmas import verified_cards

    runs, missing = {}, []
    scope = None
    wrapper = selected_wrapper(project_layout(workspace, dut, project))
    for row in candidates:
        run, nodes, requirement = row.get('run'), row.get('nodeids'), row.get('requirement')
        scenario, evidence = row.get('scenario'), row.get('evidence')
        # A verdict repeated as prose does not describe what was observed.
        words = set(re.findall(r'[^\W_]+', evidence.casefold())) if isinstance(evidence, str) else set()
        if (not words.difference({'ok', 'pass', 'passed', 'fail', 'failed', 'ruled', 'out', 'success',
                                  '通过', '失败', '成功', '已通过', '已排除', '测试通过', '验证通过'})
                or not isinstance(scenario, str) or scenarios.get(scenario, {}).get('status') != 'active'
                or ('requirement' in row) == ('checkpoint' in row)
                or not isinstance(run, str) or not isinstance(nodes, list) or not nodes
                or not all(isinstance(node, str) for node in nodes) or len(set(nodes)) != len(nodes)):
            missing.append(row.get('id'))
            continue
        if 'checkpoint' in row:
            scope = scope or verification_scope(workspace, dut, project, valid_lemma_ids=lemma_catalog)
            key = row['checkpoint']
            if not isinstance(key, str) or not scope.checkpoints.get(key, {}).get('lemma'):
                missing.append(row.get('id'))
                continue
        elif (not isinstance(requirement, str) or requirements.get(requirement, {}).get('basis') != 'confirmed'
              or scenarios[scenario].get('requirement') != requirement):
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
        if 'checkpoint' in row:
            verified_cards(scope.design, checked['record'], lemma_catalog)
        for node in nodes:
            case = checked['cases']['cases'].get(node)
            if (not case or case['selftest'] or case['status'] != 'PASS'
                    or scenario not in case['scenarios']
                    or not any(matches_native_build(identity, build, wrapper)
                               for identity in case['native_duts'] for build in builds)):
                missing.append(row.get('id'))
                break
            if 'checkpoint' in row and not any(
                    scope.matrix[cell]['scenario'] == scenario and scope.matrix[cell]['checkpoint'] == key
                    for cell in compared_cells(scope.matrix, case)):
                missing.append(row.get('id'))
                break
        else:
            if non_verifying_cases(workspace, project, nodes) or weak_assertion_cases(
                workspace, project, {node: checked['cases']['cases'][node] for node in nodes}
            ):
                missing.append(row.get('id'))
    return missing


def delivery_data(workspace, dut, project, *, line_coverage_required=None, thresholds=None, seed=None,
                  documents=None, rtl_dirs=None, document_mode=None, lemma_catalog=None):
    """Compute verdict, unproved scope and classified failures without changing raw results."""
    from ..lemmas import verified_cards

    scope = verification_scope(workspace, dut, project, valid_lemma_ids=lemma_catalog)
    layout, design, requirements, scenarios, ck_by_id, matrix = scope
    root = layout['root']
    checked = current_run(workspace, project, dut, full=True, seed=seed)
    cards = verified_cards(design, checked['record'], lemma_catalog)
    cases = checked["cases"]["cases"]
    functional = {node: row for node, row in cases.items() if not row["selftest"]}
    problems, missing = [], []
    vacuous = non_verifying_cases(workspace, project, functional)
    if vacuous:
        problems.append("non_verifying_tests")
    weak_all = weak_assertion_cases(workspace, project, functional, blocking_only=False)
    weak_blocking = {node: [item for item in items if item['blocking']] for node, items in weak_all.items()
                     if node not in vacuous and any(item['blocking'] for item in items)}
    if weak_blocking:
        problems.append("weak_assertions")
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
        unresolved = unverified_refutations(workspace, dut, project, refutations, requirements, scenarios,
                                            lemma_catalog=lemma_catalog) if refutations else []
        excluded.extend(f"static:{row.get('id')}" for row in candidates
                        if row.get('status') != 'ruled-out' or row.get('id') in unresolved)
    else:
        static_candidates = []
        problems.append("static_review_missing")
    native_builds = native_build_records(checked["manifest"])
    wrapper = selected_wrapper(layout)
    native_missing = [node for node, case in functional.items()
                      if case["phases"].get("call", {}).get("outcome") in {"passed", "failed"}
                      and not any(matches_native_build(identity, build, wrapper)
                                  for identity in case["native_duts"] for build in native_builds)]
    if native_missing or not functional:
        problems.append("missing_per_case_native_registration")
    inventory, inventory_error = specification_inventory(workspace, project, dut, documents=documents,
                                                       rtl_dirs=rtl_dirs, document_mode=document_mode)
    if inventory_error:
        specification_issues = [inventory_error]
    else:
        sources, specification_issues = specification_sources(workspace, layout, dut, inventory,
                                                             design, requirements, ck_by_id.values())
        # A no-document workflow can disclose residuals, but cannot certify an out-of-inventory citation.
        if sources.get('unmapped_confirmed_source_count'):
            specification_issues.append(dict(
                error_code='UT_INPUT_SELECTION_CHANGED', artifact='results/input_inventory.json',
                error='已确认要求引用的独立资料不在本轮原始输入清单中，无法核实其依据。',
                next_action="核对 ut_documents 并调用 UTProject(action='inspect')，或将无独立依据的要求改为 inferred/open。",
                observed={'unmapped_confirmed_sources': sources['unmapped_confirmed_sources'],
                          'unmapped_confirmed_source_count': sources['unmapped_confirmed_source_count']}))
    # A bad citation affects its own FC and cross-FC comparisons. A missing map invalidates the scope.
    invalid_sources = {issue.get('observed', {}).get('requirement') for issue in specification_issues}
    if specification_issues:
        problems.extend(dict.fromkeys(issue['error_code'] for issue in specification_issues))
    hazard_defs = design.get("hazards") if isinstance(design.get("hazards"), list) else []
    checkpoints = {}
    for key, point in ck_by_id.items():
        entry = checkpoints[key] = {'requirement': point.get('requirement'), 'group': None,
                                    'comparison': point.get('comparison'), 'cells': [], 'coverage': []}
        if 'lemma' in point:
            entry.update(lemma=point['lemma'], target=point['target'])
        if point.get('status') == 'deferred':
            entry.update(status='DEFERRED', layer=point['layer'], reason=point['reason'], planned=0,
                         compared=0, results={}, cases=[], unmapped_failures=[])
    for row in matrix.values():
        row['comparisons'] = {}
        point = checkpoints[row['checkpoint']]
        point['group'] = row['group']
        point['cells'].append(row['id'])
    contract_targets = contract_check_targets(design, requirements=requirements, matrix=matrix)
    contract_results = {key: {'kind': meta['kind'], 'required': meta['required'], 'results': {}}
                        for key, meta in contract_targets.items()}
    unmapped = {}
    for node in functional.keys() - set(native_missing) - set(vacuous):
        case = functional[node]
        if node in weak_blocking and case['status'] != 'FAIL':
            continue
        comparisons = compared_cells(matrix, case)
        for key, result in comparisons.items():
            if node in weak_blocking and result != 'FAIL':
                continue
            matrix[key]['comparisons'][node] = 'UNCERTAIN' if case['status'] == 'UNCERTAIN' else result
        for key, result in checked_contracts(contract_targets, case).items():
            if node in weak_blocking and result != 'FAIL':
                continue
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
    functional_report = functional_artifact(workspace, project, dut, checked)
    declared_groups = checked['manifest'].get('functional_groups')
    snapshot = None
    if functional_report:
        path, _, revision, nodes = functional_report
        snapshot = load_functional_snapshot(path, revision, nodes)
        for key, point in checkpoints.items():
            point['coverage'] = snapshot['links'].get(key, [])
    functional_coverage = {'groups': [], **functional_verdict(snapshot, declared_groups, scope)}
    if snapshot:
        functional_coverage.update(
            coverage=snapshot['coverage'], manifest_groups=declared_groups,
            report=next((row['path'] for row in checked['manifest']['artifacts'] if row['kind'] == 'html'), str(path)),
            groups=[{key: group[key] for key in ('instance', 'samples', 'coverage', 'goal', 'covered',
                                                   'case_goals_met', 'has_illegal', 'collection_complete')} for group in snapshot['groups']])
    missing_coverage = set(functional_coverage['missing_checkpoints'])
    missing_hazards = set(functional_coverage['missing_hazards'])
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
    tier_summary = {}
    for scenario in scenarios.values():
        if tier := scenario.get('tier'):
            entry = tier_summary.setdefault(tier, {'scenarios': 0, 'cells': 0, 'PASS': 0, 'FAIL': 0,
                                                   'UNCERTAIN': 0, 'MISSING': 0})
            entry['scenarios'] += 1
    totals = Counter()
    for key, point in checkpoints.items():
        if point.get('status') == 'DEFERRED':
            continue
        rows = [matrix[cell] for cell in point['cells']]
        planned = [row for row in rows if row['status'] == 'planned']
        review_nodes = sorted({node for row in planned for node in unmapped.get(row['scenario'], ())})
        results = Counter()
        for row in planned:
            values = row['comparisons'].values()
            result = next((v for v in ('FAIL', 'UNCERTAIN', 'PASS') if v in values), 'MISSING')
            results[result] += 1
            if tier := scenarios[row['scenario']].get('tier'):
                tier_summary[tier]['cells'] += 1
                tier_summary[tier][result] += 1
        totals.update(results)
        if results['FAIL']:
            verdict = 'FAIL'
        elif all(row['status'] in {'na', 'out-of-domain'} for row in rows):
            verdict = 'EXCLUDED'
        elif point.get('lemma') and results['MISSING']:
            verdict = 'MISSING'
        elif not point.get('lemma') and (None in invalid_sources or point['requirement'] in invalid_sources
                                         or any(row['scenario_requirement'] in invalid_sources for row in planned)):
            verdict = 'INCOMPLETE'
        elif results['UNCERTAIN'] or (not point.get('lemma') and requirements[point['requirement']]['basis'] != 'confirmed'):
            verdict = 'UNCERTAIN'
        elif (review_nodes or results['MISSING'] or any(row['status'] == 'gap' for row in rows) or key in missing_coverage
              or any(cell_hazards(row, scenarios[row['scenario']], ck_by_id[key], missing_hazards) for row in planned)):
            verdict = 'INCOMPLETE'
        else:
            verdict = 'PASS'
        failed_cases = {reports[node] for row in planned for node, result in row['comparisons'].items()
                        if result == 'FAIL' and node in reports}
        point.update(status=verdict, planned=len(planned), compared=len(planned) - results['MISSING'],
                     results=dict(results), cases=sorted(failed_cases), unmapped_failures=review_nodes)
    # Reuse only checks credited by the current full run. A disposition is never a result.
    lemma_results = {}
    for row in design.get('lemma_dispositions') or ():
        key = row['id']
        result = lemma_results[key] = {'disposition': row['status'], 'evidence': row.get('evidence')}
        if row['status'] != 'APPLIES':
            result['status'] = row['status']
            continue
        linked = {ck: point for ck, point in checkpoints.items() if point.get('lemma') == key}
        states = {ck: point['status'] for ck, point in linked.items()}
        nodes = {n for point in linked.values() for cell in point['cells'] for n in matrix[cell]['comparisons']}
        result.update(card=cards[key], checkpoints=states, nodeids=sorted(nodes),
                      targets={target: [ck for ck in linked if linked[ck]['target'] == target] for target in row['targets']},
                      cases=sorted({case for point in linked.values() for case in point['cases']}),
                      status=next((s for s in ('FAIL', 'MISSING', 'INCOMPLETE', 'UNCERTAIN', 'DEFERRED')
                                   if s in states.values()), 'PASS'))
    count = sum(totals.values())
    compared = count - totals['MISSING']
    progress = {'groups': len(design['behavior_groups']), 'functions': len(requirements), 'checkpoints': len(checkpoints),
                'lemma_instances': sum('lemma' in p for p in checkpoints.values()),
                'lemma_results': dict(Counter(r['status'] for r in lemma_results.values())),
                'checkpoint_results': dict(Counter(p['status'] for p in checkpoints.values())),
                'planned': count, 'compared': compared, 'cell_results': dict(totals),
                'percent': round(100 * compared / count, 2) if count else None}
    classified = {node for issue in issues if issue["state"] == "open" for node in issue["nodeids"]}
    unclassified = sorted(set(failures) - classified)
    if failures or any(gap['status'] == 'FAIL' for gap in contract_check_gaps):
        status = "FAIL"
    elif (problems or missing or unproved or excluded or matrix_gaps or contract_check_gaps or conflicts or issue_problems
          or any(r['disposition'] == 'APPLIES' and r['status'] != 'PASS' for r in lemma_results.values())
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
            "specification_issues": specification_issues,
            "missing_scenarios": missing, "unconfirmed_requirements": unproved,
            "allowed_freedom_requirements": allowed_freedom,
            "epistemic_ledger": ledger,
            "spec_ledger": external_ledger,
            "tier_summary": tier_summary,
            "operation_summary": operation_summary,
            "hazard_summary": hazard_summary,
            "lemma_results": lemma_results,
             "contract_checks": contract_results,
             "contract_check_gaps": contract_check_gaps,
             "weak_assertions": weak_blocking,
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


def summarize(workspace, dut, project, *, line_coverage_required=None, thresholds=None, seed=None,
              documents=None, rtl_dirs=None, document_mode=None, lemma_catalog=None):
    """Publish the full machine projection and update only the owned block in the human report."""
    data = delivery_data(workspace, dut, project, line_coverage_required=line_coverage_required,
                         thresholds=thresholds, seed=seed, documents=documents, rtl_dirs=rtl_dirs, document_mode=document_mode,
                         lemma_catalog=lemma_catalog)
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

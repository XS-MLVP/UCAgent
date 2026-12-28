"""Verify bounded, cached, provenance-free functional coverage inspection in CoverageInfo."""

import json
from pathlib import Path

import pytest

from toffee_ut.simulation import functional_coverage as fc
from toffee_ut.tools import CoverageInfo
from toffee_ut.workspace.paths import digest
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config


def _attach_functional_report(checked_evidence, report, *, manifest_groups=None):
    """Write a functional-coverage.json artifact and register it in the run manifest."""
    manifest = checked_evidence["manifest"]
    run_dir = Path(manifest["artifacts"][0]["path"]).parent.parent
    fc_path = run_dir / "functional-coverage.json"
    fc_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    manifest["artifacts"] = [row for row in manifest["artifacts"] if row["kind"] != "functional"]
    manifest["artifacts"].append({
        "kind": "functional",
        "path": str(fc_path),
        "size": fc_path.stat().st_size,
        "sha256": digest(fc_path),
    })
    manifest["functional_groups"] = len(report["groups"]) if manifest_groups is None else manifest_groups
    checked_evidence["record"].get("coverage_revisions", {}).pop("functional-coverage.json", None)
    return fc_path


def _sample_report(functional_report):
    """Generate a sealed Toffee report with excluded, diagnostic, illegal and paged cross bins."""
    from toffee import Bin, CoverGroupDef, CoverPointDef, CrossDef

    mode = CoverPointDef('mode', {'r': Bin.values(0)}, description='[C1] operation mode')
    met = CoverGroupDef('mode', (mode,)).instantiate('unit.met', capture=False)
    met.sample({'mode': 0})
    illegal = 'x' * 300
    op = CoverPointDef('op', {'hit_bin': Bin.values(0), 'miss_bin': Bin.values(1, at_least=2),
                              'excl_bin': Bin.values(2), 'bad': Bin.illegal(Bin.values(2, illegal))},
                       description='[CK-OP] opcode coverage')
    diag = CoverPointDef('diag', {'unused': Bin.values(1)}, weight=0)
    state = CoverPointDef('state', {f'b{i}': Bin.values(i) for i in range(15)}, weight=0)
    cross = CrossDef('op_x_state', ('op', 'state'), include=tuple(('hit_bin', f'b{i}') for i in range(15)),
                     description='[HZ-CONC] concurrency cross')
    gaps = CoverGroupDef('checks', (op, diag, state), crosses=(cross,)).instantiate(
        'unit.gaps', capture=False, illegal_policy='record', run_metadata={'detail': 'p' * 5000})
    for value in (0, 1, illegal):
        gaps.sample({'op': value, 'diag': 0, 'state': 0})
    return functional_report([met, gaps])


def test_functional_groups_points_bins_strip_provenance_and_paginate(project, checked_evidence, monkeypatch, functional_report):
    """CoverageInfo exposes bounded functional views without provenance blobs."""
    _attach_functional_report(checked_evidence, _sample_report(functional_report))
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    assert to_mcp_tool(tool).parameters["additionalProperties"] is False

    # Groups view defaults to unmet groups only; invalid_collection reflects illegal_hits.
    groups_unmet = tool._run(metric="functional", view="groups")
    assert groups_unmet["ok"] and groups_unmet["state"] == "invalid_collection"
    assert groups_unmet["groups_total"] == 2 and groups_unmet["unmet_groups_total"] == 1
    assert [g["instance"] for g in groups_unmet["groups"]] == ["unit.gaps"]
    assert groups_unmet["groups"][0]["illegal_hits_total"] == 1
    assert len(groups_unmet["groups"][0]["illegal_hits"][0]["value"]) < 200
    assert "provenance" not in json.dumps(groups_unmet) and "origins" not in json.dumps(groups_unmet)

    # only_unmet=False returns all groups with pagination.
    g_page = tool._run(metric="functional", view="groups", only_unmet=False, offset=0, limit=1)
    assert g_page["matched_total"] == 2 and g_page["next_offset"] == 1
    assert [g["instance"] for g in g_page["groups"]] == ["unit.met"]

    # Points view omits weight=0 diagnostic items when only_unmet=True and bounds inline unhit_bins.
    pts = tool._run(metric="functional", view="points", group="unit.gaps")
    assert pts["ok"] and [i["name"] for i in pts["items"]] == ["op", "op_x_state"]
    op_item, cross_item = pts["items"]
    assert op_item["unhit_bins_total"] == 1 and op_item["excluded_bins_count"] == 1
    assert op_item["illegal_bins_hit"] == 1 and op_item["unhit_bins"][0]["bin"] == "miss_bin"
    assert cross_item["unhit_bins_total"] == 14 and cross_item["unhit_bins_truncated"] is True
    assert len(cross_item["unhit_bins"]) == 10
    assert "provenance" not in json.dumps(pts)

    # Bins view paginates every unhit bin of a large cross losslessly.
    b1 = tool._run(metric="functional", view="bins", group="unit.gaps", item="op_x_state", offset=0, limit=8)
    b2 = tool._run(metric="functional", view="bins", group="unit.gaps", item="op_x_state", offset=8, limit=8)
    assert b1["matched_total"] == 14 and b1["next_offset"] == 8
    assert b2["matched_total"] == 14 and b2["next_offset"] is None
    assert len(b1["bins"]) + len(b2["bins"]) == 14
    assert all(row["status"] == "unhit" for row in b1["bins"] + b2["bins"])

    # Including met/excluded bins via only_unmet=False exposes the excluded bin too.
    op_bins = tool._run(metric="functional", view="bins", group="unit.gaps", item="op", only_unmet=False)
    statuses = {row["bin"]: row["status"] for row in op_bins["bins"]}
    assert statuses == {"hit_bin": "hit", "miss_bin": "unhit", "excl_bin": "excluded", "bad": "illegal_hit"}


@pytest.mark.parametrize('group_goal, point_goal, fault, state, unmet_points', [
    (50, 50, None, 'complete', 0), (50, 100, None, 'unmet_goals', 1),
    (100, 50, None, 'unmet_goals', 0), (100, 100, None, 'unmet_goals', 1),
    (50, 50, 'illegal', 'invalid_collection', 1), (50, 50, 'incomplete', 'invalid_collection', 0),
])
def test_real_goals_are_independent_of_bin_paging(project, checked_evidence, monkeypatch, functional_report,
                                                group_goal, point_goal, fault, state, unmet_points):
    """Toffee owns target decisions; a legal residual bin remains inspectable at any goal."""
    from toffee import Bin, CoverGroupDef, CoverPointDef
    from toffee_ut.verification_report.summary import delivery_data

    definitions = {'idle': Bin.values(0), 'busy': Bin.values(1), 'bad': Bin.illegal(Bin.values(2))}
    point = CoverPointDef('op', definitions, goal=point_goal, description='[C1]')
    diag = CoverPointDef('debug', {'ignored': Bin.values(1)}, weight=0)
    group = CoverGroupDef('bus', (point, diag), goal=group_goal).instantiate('bus0', capture=False, illegal_policy='record')
    group.sample({'op': 0, 'debug': 0})
    if fault == 'illegal':
        group.sample({'op': 2, 'debug': 0})
    elif fault == 'incomplete':
        group._collection_complete = False
    _attach_functional_report(checked_evidence, functional_report([group]))
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    summary = delivery_data(project, 'Block', 'ut_project')['functional_coverage']
    page = tool._run(metric='functional', view='groups')
    assert page['state'] == summary['state'] == state
    assert page['covered'] == summary['covered'] == group.covered
    assert page['unmet_groups_total'] == page['matched_total'] == int(not group.covered)
    assert tool._run(metric='functional', view='points')['matched_total'] == unmet_points
    all_groups = tool._run(metric='functional', view='groups', only_unmet=False)['groups']
    assert all_groups[0]['points_unmet'] == unmet_points and all_groups[0]['unhit_bins_total'] == 1
    bins = tool._run(metric='functional', view='bins', item='op')['bins']
    expected = {'busy': 'unhit', **({'bad': 'illegal_hit'} if fault == 'illegal' else {})}
    assert {b['bin']: b['status'] for b in bins} == expected


@pytest.mark.parametrize('description, expected_missing, unknown', [
    ('[C1=busy]', ['C1'], []), ('[C1=idle]', [], []), ('[C1]', [], []),
    ('[C10]', ['C1'], ['C10']), ('', ['C1'], []), ('[C1, UNKNOWN]', [], ['UNKNOWN']),
])
def test_all_functional_views_require_actual_planned_hits(project, checked_evidence, monkeypatch, functional_report,
                                                         description, expected_missing, unknown):
    """A met group goal cannot waive a specified bin, a missing CK or an unknown link."""
    from toffee import Bin, CoverGroupDef, CoverPointDef
    from toffee_ut.verification_report.summary import delivery_data

    point = CoverPointDef('op', {'idle': Bin.values(0), 'busy': Bin.values(1, at_least=2)},
                          goal=50, description=description)
    group = CoverGroupDef('bus', (point,), goal=50).instantiate('bus0', capture=False)
    group.sample({'op': 0})
    group.sample({'op': 1})
    assert group.covered
    _attach_functional_report(checked_evidence, functional_report([group]))
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    data = delivery_data(project, 'Block', 'ut_project')
    met = not (expected_missing or unknown)
    assert data['status'] == ('PASS' if met else 'INCOMPLETE')
    for view in ('groups', 'points', 'bins'):
        page = tool.invoke({'metric': 'functional', 'view': view, 'offset': 5, 'limit': 1})
        assert page['ok'] and page['covered'] == data['functional_coverage']['covered'] == met
        assert page['state'] == data['functional_coverage']['state']
        assert page['missing_checkpoints'] == expected_missing and page['unknown_checkpoints'] == unknown
        assert page['unmet_groups_total'] == 0 and page['matched_total'] == int(view == 'bins')


def test_cached_measurements_cannot_hide_new_hazard_or_approve_a_partial_run(
        project, checked_evidence, monkeypatch, contract_writer, functional_report):
    """The scope is evaluated independently of cached bin pages and historical views."""
    from toffee import Bin, CoverGroupDef, CoverPointDef, CrossDef
    from toffee_ut.workspace.specifications import read_spec
    from toffee_ut.verification_report.summary import delivery_data

    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    assert tool._run(metric='functional')['covered']
    root = project / 'ut_project/docs/spec'
    path = root / 'design/Block.md'
    design = read_spec(path, 'design', 'Block')
    design['hazards'] = [{'id': 'HZ-1', 'requirements': ['R1'], 'rule': 'reset wins'}]
    design['checkpoints'][0]['hazards'] = ['HZ-1']
    contract_writer(path, design)
    data = delivery_data(project, 'Block', 'ut_project')
    page = tool._run(metric='functional', view='groups', group='not-present')
    assert page['state'] == data['functional_coverage']['state'] == 'missing_checkpoints'
    assert not page['covered'] and page['missing_hazards'] == ['HZ-1'] and page['missing_hazards_total'] == 1
    assert data['checkpoints']['C1']['status'] == 'INCOMPLETE'
    points = (CoverPointDef('op', {'idle': Bin.values(0)}, description='[C1]'),
              CoverPointDef('reset', {'asserted': Bin.values(1)}))
    cross = CrossDef('pair', ('op', 'reset'), description='[HZ-1]', at_least=2, goal=0)
    group = CoverGroupDef('bus', points, crosses=(cross,), goal=50).instantiate('bus0', capture=False)
    for met in (False, True):
        group.sample({'op': 0, 'reset': 1})
        assert group.covered
        _attach_functional_report(checked_evidence, functional_report([group]))
        page = tool._run(metric='functional', view='bins', item='op')
        data = delivery_data(project, 'Block', 'ut_project')
        assert page['covered'] == data['functional_coverage']['covered'] == met
        assert page['missing_hazards'] == ([] if met else ['HZ-1'])
        assert data['checkpoints']['C1']['status'] == ('PASS' if met else 'INCOMPLETE')
    checked_evidence['record']['full_selection'] = False
    monkeypatch.setattr('toffee_ut.tools.coverage_info.archived_run', lambda *a, **kw: checked_evidence)
    partial = tool._run(metric='functional', view='groups', run=checked_evidence['record']['run'], only_unmet=False)
    assert partial['ok'] and not partial['covered'] and partial['state'] == 'partial_selection'
    assert partial['groups'][0]['covered']


def test_hazard_needs_a_plan_even_when_its_bin_was_hit(
        project, checked_evidence, monkeypatch, contract_writer, functional_report):
    """A complete tagged database cannot substitute for a missing active Hazard disposition."""
    from toffee import Bin, CoverGroupDef, CoverPointDef
    from toffee_ut.checkers.project_audit import StageCheckContext, audit_project
    from toffee_ut.checkers.rules.coverage_model import coverage_batch_items
    from toffee_ut.verification_report.summary import summarize
    from toffee_ut.workspace.specifications import read_spec

    path = project / 'ut_project/docs/spec/design/Block.md'
    design = read_spec(path, 'design', 'Block')
    design['hazards'] = [{'id': 'HZ-1', 'requirements': ['R1'], 'rule': 'reset wins'},
                         {'id': 'HZ-2', 'requirements': ['R1'], 'rule': 'unused', 'status': 'na', 'reason': 'not present'}]
    point = CoverPointDef('op', {'reset': Bin.values(0)}, description='[C1, HZ-1]')
    group = CoverGroupDef('bus', (point,)).instantiate('bus0', capture=False)
    group.sample({'op': 0})
    _attach_functional_report(checked_evidence, functional_report([group]))
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    for linked in (False, True):
        if linked:
            design['checkpoints'][0]['hazards'] = ['HZ-1']
        contract_writer(path, design)
        ctx = StageCheckContext(str(project), 'ut_project', 'Block', 'final',
                                enabled_stages=frozenset({'record_and_report_bugs'}))
        missing = [] if linked else ['HZ-1']
        assert audit_project(project, 'Block', phase='refine')['ok'] is linked
        assert coverage_batch_items(ctx, model={'checkpoints': {'C1', 'HZ-1'}})['missing_hazards'] == missing
        data = summarize(project, 'Block', 'ut_project')
        page = tool.invoke({'metric': 'functional'})
        assert page['covered'] is linked and page['missing_hazards'] == missing
        assert data['status'] == ('PASS' if linked else 'INCOMPLETE')
        assert ctx.check()['ok'] is linked


@pytest.mark.parametrize('workers', [1, 2])
def test_import_samples_cannot_satisfy_a_bin_across_workers(project, workers):
    """Real worker imports and per-node deltas must not add up to a mandatory hit."""
    from toffee_ut.simulation.pytest_runner import run_tests
    from toffee_ut.verification_report.summary import delivery_data

    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text('''from toffee import Bin, CoverGroupDef, CoverPointDef
import pytest
point = CoverPointDef('op', {'idle': Bin.values(0, at_least=2), 'busy': Bin.values(1, at_least=2)},
                      description='[C1=busy]', goal=50)
group = CoverGroupDef('bus', (point,), goal=50).instantiate('bus0')
group.sample({'op': 1})

@pytest.mark.scenario('S1')
@pytest.mark.parametrize('obs', [0, 0])
def test_value(obs, ut_check):
    group.sample({'op': obs})
    ut_check('M1', expected=0, actual=obs)
''')
    run = run_tests(project, 'Block', workers=workers, line_coverage_required=False, waveforms=False)
    assert run['ok'] and run['tests'] == {'PASS': 2}, run
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    summary = delivery_data(project, 'Block', 'ut_project')['functional_coverage']
    for view in ('groups', 'points', 'bins'):
        page = tool.invoke({'metric': 'functional', 'view': view, 'only_unmet': False})
        assert page['state'] == summary['state'] == 'missing_checkpoints'
        assert page['missing_checkpoints'] == ['C1'] and not page['covered']
    by_bin = {b['bin']: b for b in page['bins']}
    assert by_bin['idle']['case_count'] == 2 and by_bin['idle']['status'] == 'hit'
    assert by_bin['busy']['count'] == workers and by_bin['busy']['case_count'] == 0
    assert by_bin['busy']['status'] == ('unattributed' if workers == 2 else 'unhit')


@pytest.mark.parametrize('group_goal,point_goal,expected', [
    (50, 50, 'complete'), (50, 100, 'unattributed_hits'), (100, 50, 'unattributed_hits'),
])
def test_only_measured_case_deltas_can_meet_goals(project, checked_evidence, monkeypatch, functional_report,
                                                 group_goal, point_goal, expected):
    """A partial contribution cannot borrow the remaining hits from unrelated or self-test nodes."""
    from toffee import Bin, CoverGroupDef, CoverPointDef
    from toffee_ut.checkers.rules.coverage_model import functional_coverage_blocker
    from toffee_ut.verification_report.rendering import render_summary
    from toffee_ut.verification_report.summary import delivery_data

    point = CoverPointDef('op', {'idle': Bin.values(0), 'busy': Bin.values(1, at_least=2)},
                          description='[C1]', goal=point_goal)
    group = CoverGroupDef('bus', (point,), goal=group_goal).instantiate('bus0', capture=False)
    for value in (0, 1, 1):
        group.sample({'op': value})
    report = functional_report([group])
    busy = next(hit for hit in report['test_cases'][0]['hits'] if hit[3] == 'busy')
    busy[4] = 1
    other = report['test_cases'][0]['nodeid'] + '[other]'
    report['test_cases'].append({'nodeid': other, 'hits': [busy]})
    _attach_functional_report(checked_evidence, report)
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    cases = checked_evidence['cases']['cases']
    for selftest in (None, True, False):
        if selftest is not None:
            cases[other] = {**next(iter(cases.values())), 'selftest': selftest}
        page = tool.invoke({'metric': 'functional', 'view': 'bins'})
        data = delivery_data(project, 'Block', 'ut_project')
        summary = data['functional_coverage']
        assert page['state'] == summary['state'] == ('complete' if selftest is False else expected)
        assert page['coverage'] == 100 and page['matched_total'] == int(selftest is not False)
        if page['state'] == 'unattributed_hits':
            issue = functional_coverage_blocker(data, 'ut_project', 'final')
            assert 'case_count' in issue['next_action'] and issue['observed']['unmet_total'] == 1
            assert '功能用例的命中不足以达标的覆盖组' in render_summary(data)
    report.pop('test_cases')
    _attach_functional_report(checked_evidence, report)
    assert tool.invoke({'metric': 'functional'})['missing_checkpoints'] == ['C1']


@pytest.mark.parametrize('damage', ['duplicate', 'overcount', 'boolean'])
def test_invalid_per_node_hits_cannot_inflate_the_database(project, checked_evidence, monkeypatch, damage):
    """Reject inconsistent attribution even if the group itself was sealed correctly."""
    from toffee_ut.verification_report.summary import delivery_data

    artifact, = (a for a in checked_evidence['manifest']['artifacts'] if a['kind'] == 'functional')
    report = json.loads(Path(artifact['path']).read_bytes())
    case, = report['test_cases']
    if damage == 'duplicate':
        report['test_cases'].append(case)
    else:
        case['hits'][0][-1] = 2 if damage == 'overcount' else True
    _attach_functional_report(checked_evidence, report)
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    assert tool.invoke({'metric': 'functional'})['error_code'] == 'UT_COVERAGE_INVALID'
    with pytest.raises(ValueError, match='命中|重复'):
        delivery_data(project, 'Block', 'ut_project')


def test_only_published_full_with_a_valid_plan_can_claim_complete(project, checked_evidence, monkeypatch, publish_full):
    """An archived run may match all inputs even after a new full was published."""
    record = checked_evidence['record']
    publish_full(record)
    monkeypatch.setattr('toffee_ut.tools.coverage_info.archived_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    args = {'metric': 'functional', 'run': record['run'], 'view': 'groups', 'only_unmet': False}
    assert tool.invoke(args)['covered']
    plan = project / 'ut_project/docs/spec/verification/Block.md'
    content = plan.read_bytes()
    plan.unlink()
    unverified = tool.invoke(args)
    assert unverified['ok'] and unverified['state'] == 'unverified_plan' and not unverified['covered']
    assert unverified['groups'][0]['covered'] and 'Block.md' in unverified['plan_error']
    plan.write_bytes(content)
    publish_full({**record, 'run': 'results/later'})
    archived = tool.invoke(args)
    assert archived['comparison_baseline'] and archived['state'] == 'comparison_only' and not archived['covered']
    assert archived['groups'][0]['covered']


@pytest.mark.parametrize('count', [None, True, 2])
def test_paging_and_summary_reject_invalid_manifest_counts(project, checked_evidence, monkeypatch, count):
    """An invalid group count cannot authorize a complete page over an otherwise covered report."""
    from toffee_ut.verification_report.summary import delivery_data

    checked_evidence['manifest']['functional_groups'] = count
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    page = tool._run(metric='functional', view='groups')
    summary = delivery_data(project, 'Block', 'ut_project')['functional_coverage']
    assert page['state'] == summary['state'] == 'group_count_mismatch'
    assert not page['covered'] and not summary['covered']


def test_tool_and_delivery_reject_a_changed_toffee_snapshot(project, checked_evidence, monkeypatch, functional_report):
    """A new artifact hash does not validate edited fields inside a sealed coverage group."""
    from toffee_ut.verification_report.summary import delivery_data

    report = _sample_report(functional_report)
    report['groups'][0]['samples'] += 1
    _attach_functional_report(checked_evidence, report)
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    result = tool._run(metric='functional', view='groups')
    assert not result['ok'] and result['error_code'] == 'UT_COVERAGE_INVALID'
    with pytest.raises(ValueError, match='无法读取功能覆盖率数据'):
        delivery_data(project, 'Block', 'ut_project')


def test_functional_snapshot_cache_reuses_and_invalidates(project, checked_evidence, monkeypatch, functional_report):
    """Repeated functional pages reuse the parsed snapshot until the artifact revision changes."""
    report = _sample_report(functional_report)
    _attach_functional_report(checked_evidence, report)
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: checked_evidence)

    calls = 0
    real_load = fc.load_functional_snapshot

    def counting_load(path, revision, nodes):
        """Count snapshot loads across pages of the same receipt."""
        nonlocal calls
        calls += 1
        return real_load(path, revision, nodes)

    monkeypatch.setattr("toffee_ut.tools.coverage_info.load_functional_snapshot", counting_load)
    tool = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    assert tool._run(metric="functional", view="groups")["ok"]
    assert tool._run(metric="functional", view="points", group="unit.gaps")["ok"]
    assert tool._run(metric="functional", view="bins", group="unit.gaps", item="op_x_state")["ok"]
    assert calls == 1

    # Rewrite report and manifest digest; cache must invalidate and re-parse.
    report["coverage"] = 100.0
    report["covered"] = True
    report["groups"].pop()
    _attach_functional_report(checked_evidence, report)
    updated = tool._run(metric="functional", view="groups", only_unmet=False)
    assert calls == 2 and updated["covered"] is True and updated["coverage"] == 100.0


def test_functional_missing_report_and_argument_validation(project, checked_evidence, monkeypatch):
    """Missing reports return state=missing_report and invalid cross-mode args fail cleanly."""
    checked_evidence["manifest"]["artifacts"] = [
        row for row in checked_evidence["manifest"]["artifacts"] if row["kind"] != "functional"
    ]
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))

    missing = tool._run(metric="functional", view="groups")
    assert missing["ok"] and missing["state"] == "missing_report" and missing["groups"] == []

    for bad_args in (
        {"metric": "functional", "view": "delta", "run": "results/r1"},
        {"metric": "functional", "build": "b1"},
        {"metric": "functional", "source": "a.sv"},
        {"metric": "functional", "line": 1},
        {"metric": "line", "view": "bins"},
        {"metric": "line", "group": "g1"},
        {"metric": "line", "item": "p1"},
        {"metric": "line", "only_unmet": False},
    ):
        result = tool._run(**bad_args)
        assert not result["ok"] and result["error_code"] == "UT_COVERAGE_INVALID"

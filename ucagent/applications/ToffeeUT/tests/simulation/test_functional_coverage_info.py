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


def _sample_report():
    """Generate a sealed Toffee report with excluded, diagnostic, illegal and paged cross bins."""
    from toffee import Bin, CoverGroupDef, CoverPointDef, CoverageDatabase, CrossDef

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
    return CoverageDatabase([met, gaps]).report()


def test_functional_groups_points_bins_strip_provenance_and_paginate(project, checked_evidence, monkeypatch):
    """CoverageInfo exposes bounded functional views without provenance blobs."""
    _attach_functional_report(checked_evidence, _sample_report())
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
def test_real_goals_are_independent_of_bin_paging(project, checked_evidence, monkeypatch,
                                                group_goal, point_goal, fault, state, unmet_points):
    """Toffee owns target decisions; a legal residual bin remains inspectable at any goal."""
    from toffee import Bin, CoverGroupDef, CoverPointDef, CoverageDatabase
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
    artifact, = (a for a in checked_evidence['manifest']['artifacts'] if a['kind'] == 'functional')
    path = Path(artifact['path'])
    CoverageDatabase([group]).write_json(path)
    artifact['sha256'] = digest(path)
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


def test_tool_and_delivery_reject_a_changed_toffee_snapshot(project, checked_evidence, monkeypatch):
    """A new artifact hash does not validate edited fields inside a sealed coverage group."""
    from toffee_ut.verification_report.summary import delivery_data

    report = _sample_report()
    report['groups'][0]['samples'] += 1
    _attach_functional_report(checked_evidence, report)
    monkeypatch.setattr('toffee_ut.tools.coverage_info.current_run', lambda *a, **kw: checked_evidence)
    tool = CoverageInfo(workspace=str(project), project='ut_project', dut='Block', cfg=Config({}))
    result = tool._run(metric='functional', view='groups')
    assert not result['ok'] and result['error_code'] == 'UT_COVERAGE_INVALID'
    with pytest.raises(ValueError, match='无法读取功能覆盖率数据'):
        delivery_data(project, 'Block', 'ut_project')


def test_functional_snapshot_cache_reuses_and_invalidates(project, checked_evidence, monkeypatch):
    """Repeated functional pages reuse the parsed snapshot until the artifact revision changes."""
    report = _sample_report()
    _attach_functional_report(checked_evidence, report)
    monkeypatch.setattr("toffee_ut.tools.coverage_info.current_run", lambda *args, **kwargs: checked_evidence)

    calls = 0
    real_load = fc.load_functional_snapshot

    def counting_load(path, revision):
        nonlocal calls
        calls += 1
        return real_load(path, revision)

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

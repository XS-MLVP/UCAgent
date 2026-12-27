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
    """Construct a synthetic xreactor-functional-coverage report with bulky provenance."""
    fat_provenance = {"samples": [f"entry-{i}-" + "p" * 120 for i in range(40)]}
    many_bins = [
        {"id": f'["a","b{i}"]', "label": f"a × b{i}", "kind": "normal", "at_least": 1}
        for i in range(15)
    ]
    many_counts = {f'["a","b{i}"]': (1 if i == 0 else 0) for i in range(15)}
    return {
        "format": "xreactor-functional-coverage",
        "version": 2,
        "coverage": 50.0,
        "covered": False,
        "groups": [
            {
                "instance": "unit.met",
                "samples": 4,
                "gated": 0,
                "coverage": 100.0,
                "goal": 100.0,
                "covered": True,
                "goal_met": True,
                "has_illegal": False,
                "collection_complete": True,
                "illegal_hits": [],
                "origins": fat_provenance,
                "schema": {
                    "points": [
                        {
                            "name": "mode",
                            "weight": 1,
                            "goal": 100.0,
                            "description": "[CK-MODE] operation mode",
                            "bins": [{"name": "r", "kind": "normal", "at_least": 1}],
                        }
                    ],
                    "crosses": [],
                },
                "points": [
                    {
                        "name": "mode",
                        "samples": 4,
                        "gated": 0,
                        "ignored": 0,
                        "unmatched": 0,
                        "unknown": 0,
                        "counts": {"r": 4},
                        "excluded_bins": {},
                        "provenance": fat_provenance,
                        "coverage": 100.0,
                        "goal": 100.0,
                        "goal_met": True,
                    }
                ],
                "crosses": [],
            },
            {
                "instance": "unit.gaps",
                "samples": 2,
                "gated": 1,
                "coverage": 25.0,
                "goal": 100.0,
                "covered": False,
                "goal_met": False,
                "has_illegal": True,
                "collection_complete": True,
                "illegal_hits": [{"item": "op", "bin": "bad", "value": "x" * 300}],
                "origins": fat_provenance,
                "schema": {
                    "points": [
                        {
                            "name": "op",
                            "weight": 1,
                            "goal": 100.0,
                            "description": "[CK-OP] opcode coverage",
                            "bins": [
                                {"name": "hit_bin", "kind": "normal", "at_least": 1},
                                {"name": "miss_bin", "kind": "normal", "at_least": 2},
                                {"name": "excl_bin", "kind": "normal", "at_least": 1},
                                {"name": "bad", "kind": "illegal", "at_least": 1},
                            ],
                        },
                        {
                            "name": "diag",
                            "weight": 0,
                            "goal": 100.0,
                            "description": "diagnostic only",
                            "bins": [{"name": "unused", "kind": "normal", "at_least": 1}],
                        },
                    ],
                    "crosses": [
                        {
                            "name": "op_x_state",
                            "weight": 1,
                            "goal": 100.0,
                            "description": "[HZ-CONC] concurrency cross",
                        }
                    ],
                },
                "points": [
                    {
                        "name": "op",
                        "samples": 2,
                        "gated": 1,
                        "ignored": 0,
                        "unmatched": 0,
                        "unknown": 0,
                        "counts": {"hit_bin": 1, "miss_bin": 1, "excl_bin": 0, "bad": 1},
                        "excluded_bins": {"excl_bin": "unreachable"},
                        "provenance": fat_provenance,
                        "coverage": 50.0,
                        "goal": 100.0,
                        "goal_met": False,
                    },
                    {
                        "name": "diag",
                        "samples": 0,
                        "gated": 0,
                        "ignored": 0,
                        "unmatched": 0,
                        "unknown": 0,
                        "counts": {"unused": 0},
                        "excluded_bins": {},
                        "provenance": fat_provenance,
                        "coverage": 0.0,
                        "goal": 100.0,
                        "goal_met": True,
                    },
                ],
                "crosses": [
                    {
                        "name": "op_x_state",
                        "samples": 1,
                        "gated": 0,
                        "ignored": 0,
                        "unmatched": 0,
                        "unknown": 0,
                        "counts": many_counts,
                        "bins": many_bins,
                        "provenance": fat_provenance,
                        "coverage": 6.67,
                        "goal": 100.0,
                        "goal_met": False,
                    }
                ],
            },
        ],
    }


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


def test_functional_snapshot_cache_reuses_and_invalidates(project, checked_evidence, monkeypatch):
    """Repeated functional pages reuse the parsed snapshot until the artifact revision changes."""
    report = _sample_report()
    fc_path = _attach_functional_report(checked_evidence, report)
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
    report["groups"][1]["has_illegal"] = False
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

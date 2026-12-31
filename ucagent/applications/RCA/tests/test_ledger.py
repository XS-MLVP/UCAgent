"""The auditor accepts a complete pinned export and derives decisions from individual ballot facts."""

from hashlib import sha256
import json

import pytest
from ucagent import Config, WorkspacePreparation
from rca.ledger import audit, prepare_audit, configure_audit, AuditChecker
from rca.review import publish
from rca.trial import digest


def batch(n):
    case = dict(
        section="D1",
        origin="1" * 64,
        members={
            "x": dict(
                atom="1",
                votes=dict(a="rtl", b="rtl", c="open"),
                reassessment=[
                    dict(obligation="allowed", test="valid"),
                    dict(obligation="violated", test="valid"),
                ],
            ),
            "y": dict(atom="2", votes=dict(a="open", b=None, c=None), reassessment=[None, None]),
        },
        gaps=["no_quorum", "invalid_evidence", "unresolved_part"],
        citations=dict(a="verified", b="verified", c="blocked"),
        actions=[dict(tool="picker", difference=True)],
    )
    axes = {k: "same" for k in ("driver", "obligation", "trigger", "consumer")}
    return dict(
        dut="Ready",
        number=n,
        reports={"D1": "9" * 64},
        families={"stall": {"D1": ["1", "2"]}},
        groups=[dict(members=["x", "y"], comparison=[axes, dict(axes, driver="different")])],
        packets=[case],
    )


def archive(directory, rows):
    batches = {}
    for data in rows:
        raw = (json.dumps(data) + "\n").encode()
        key = sha256(raw).hexdigest()
        (directory / "records").mkdir(parents=True, exist_ok=True)
        (directory / "records" / (key + ".json")).write_bytes(raw)
        batches[f"{data['number']}/Ready"] = key
    publish(
        directory / "archive.json",
        dict(format="rca-ledger-v1", anchor="a" * 64, rounds=len(rows), units=["Ready"], batches=batches),
    )
    return digest(directory / "archive.json")


def test_historical_audit_on_three_complete_rounds_is_pinned_and_read_only(tmp_path):
    src = tmp_path / "raw"
    pin = archive(src, [batch(n) for n in (1, 2, 3)])
    (src / "unrelated.md").write_text("no access")
    work = tmp_path / "work"
    prepare_audit(WorkspacePreparation(src, work, "Study", None, lambda _: None, lambda: None, None))
    assert not (work / "unrelated.md").exists()
    actual = audit(work, "Study", expected=pin)
    assert actual["totals"]["occurrences"] == 6 and actual["totals"]["low_quorum"] == 3
    assert actual["totals"]["review_citation_gap"] == 3
    assert actual["totals"]["reassessment_conflict"] == 3
    assert actual["totals"]["alignment_unresolved"] == 3
    assert actual["stability"]["mean_jaccard"] == {"sections": 1, "families": 1}
    assert not actual["engineering_approval"]
    cfg = Config({"runtime_options": {"agent_mode": "multi", "rca_archive_sha256": pin}})
    configure_audit(cfg, dict(WORKSPACE=str(work), OUT="rca_output"))
    gate = AuditChecker("Study", cfg=cfg)
    gate.set_workspace(str(work))
    assert gate.do_check(is_complete=False)[0] and not (work / "rca_output/summary.json").exists()
    assert gate.do_check(is_complete=True)[0]
    assert json.loads((work / "rca_output/summary.json").read_bytes())["totals"] == actual["totals"]
    with pytest.raises(ValueError, match="digest"):
        audit(work, "Study", expected="f" * 64)
    with pytest.raises(ValueError):
        audit(work, "Study")
    path = next((work / "records").glob("*.json"))
    path.write_bytes(path.read_bytes() + b" ")
    assert not gate.do_check()[0]
    assert digest(src / "archive.json") == pin


@pytest.mark.parametrize(
    "change", ["role", "omit", "overlap", "fraud", "trigger", "empty", "family", "recheck", "duplicate"]
)
def test_content_validation_even_with_a_fresh_pin(tmp_path, change):
    row = batch(1)
    packet = row["packets"][0]
    group = row["groups"][0]
    if change == "role":
        del packet["citations"]["a"]
    elif change == "omit":
        group["members"].remove("x")
    elif change == "overlap":
        row["groups"].append(dict(members=["y"]))
    elif change == "fraud":
        group["gap"] = "not_run"
    elif change == "trigger":
        packet["gaps"].remove("no_quorum")
    elif change == "empty":
        row["reports"]["D2"] = "2" * 64
    elif change == "family":
        row["families"]["second"] = {"D1": ["1"]}
    elif change == "recheck":
        del packet["members"]["y"]["reassessment"]
    else:
        row["packets"].append(packet)
    pin = archive(tmp_path, [row])
    with pytest.raises(ValueError):
        audit(tmp_path, "Study", expected=pin)


@pytest.mark.parametrize("numbers", [[2], [1, 2], [1, 1, 3], [1, 3, 4]])
def test_missing_or_repeated_round_never_counts_as_a_study(tmp_path, numbers):
    pin = archive(tmp_path, [batch(n) for n in numbers])
    with pytest.raises(ValueError):
        audit(tmp_path, "Study", expected=pin)

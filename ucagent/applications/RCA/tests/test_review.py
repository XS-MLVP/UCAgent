"""Exercise the public workflow hooks and citation gates without a model or a simulator."""

import json
from pathlib import Path
from shutil import copytree

import pytest

from ucagent import WorkspacePreparation
from rca.plugin import get_plugin
from rca.review import ROLES, ReviewChecker


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/ready"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def prepare(source, workspace, selected=None):
    workflow = next(w for w in get_plugin().workflows if w.name == "review")
    ctx = WorkspacePreparation(
        source, workspace, "Ready", None, lambda _: None, lambda: None, None, selected_paths=selected
    )
    workflow.prepare_workspace(ctx)


@pytest.fixture
def packet(tmp_path):
    source = tmp_path / "original"
    copytree(EXAMPLE, source)
    write(source / "rca_output/design.json", {"old": "previous verdict"})
    (source / "unlisted.md").write_text("not part of the case")
    workspace = tmp_path / "work"
    prepare(source, workspace)
    assert not (workspace / "rca_output").exists()
    assert not (workspace / "unlisted.md").exists()
    assert (source / "rca_output/design.json").read_bytes() == b'{"old": "previous verdict"}'
    return workspace


def opinions(packet):
    version = json.loads((packet / "packet.json").read_bytes())["packet"]
    rows = {}
    for role in ROLES:
        findings = {}
        for axis, path, line in (
            ("driver", "Ready.sv", 4),
            ("trigger", "stimulus.txt", 3),
            ("obligation", "contract.md", 1),
        ):
            name = "evidence/" + path
            quote = (packet / name).read_text().splitlines()[line - 1].strip()
            findings[axis] = dict(
                state={"driver": "explains", "obligation": "forbids", "trigger": "shown"}[axis],
                basis="Cited premise",
                refs=[dict(path=name, line=line, quote=quote)],
            )
        findings["consumer"] = dict(state="unknown", basis="Consumer not supplied", refs=[])
        rows[role] = dict(
            packet=version, role=role, findings=findings, counterexample="A later mask could suppress it"
        )
    return rows


def check(packet, rows, *, complete=True):
    for key, row in rows.items():
        write(packet / f"rca_output/{key}.json", row)
    gate = ReviewChecker("Ready")
    gate.set_workspace(str(packet))
    return gate.do_check(is_complete=complete)


def test_default_workflow_binds_copies_and_never_upgrades_a_report(packet):
    plugin = get_plugin()
    assert (plugin.name, plugin.default_workflow_name) == ("rca", "review")
    assert not (packet / "evidence/Ready.sv").samefile(packet.parent / "original/evidence/Ready.sv")
    rows = opinions(packet)
    path = packet / "rca_output/summary.json"
    assert check(packet, rows, complete=False)[0] and not path.exists()
    ok, result = check(packet, rows)
    assert ok and result == json.loads(path.read_bytes())
    assert result["agreement"]["consumer"] == "unknown"
    assert result["agreement"]["obligation"] == "forbids"
    assert result["disposition"] == "unresolved"
    assert result["reproduction"] == "not_verified" and result["repair"] == "not_tested"
    before = path.read_bytes()
    assert check(packet, rows)[0]
    rows["design"]["counterexample"] = "Another alternative"
    assert not check(packet, rows)[0]
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "change",
    [
        "reused",
        "omitted",
        "extra",
        "wrong_case",
        "bad_line",
        "bool_line",
        "fake_quote",
        "wrong_kind",
        "empty",
        "altered",
        "bad_ref",
        "unlisted",
    ],
)
def test_invalid_evidence_does_not_publish(packet, change):
    rows = opinions(packet)
    entry = rows["counter"]
    finding = entry["findings"]["obligation"]
    ref = finding["refs"][0]
    if change == "reused":
        entry["role"] = "design"
    elif change == "omitted":
        del rows["test"]
    elif change == "extra":
        entry["confirmed"] = True
    elif change == "wrong_case":
        entry["packet"] = "different"
    elif change == "bad_line":
        ref["line"] = 999
    elif change == "bool_line":
        ref["line"] = True
    elif change == "fake_quote":
        ref["quote"] = "not the cited text"
    elif change == "wrong_kind":
        finding["refs"] = entry["findings"]["driver"]["refs"]
    elif change == "empty":
        finding["basis"] = "   "
    elif change == "altered":
        (packet / ref["path"]).write_text("replaced")
    elif change == "bad_ref":
        finding["refs"].append(ref)
    elif change == "unlisted":
        ref["path"] = "../unlisted.md"
    ok, diagnostic = check(packet, rows)
    assert not ok and diagnostic["error_code"] == "RCA_INVALID_REVIEW"
    assert not (packet / "rca_output/summary.json").exists()


def test_disagreement_and_counterevidence_are_preserved(packet):
    rows = opinions(packet)
    rows["counter"]["findings"]["driver"]["state"] = "rules_out"
    ok, finding = check(packet, rows, complete=False)
    assert ok and finding["agreement"]["driver"] == "disputed"
    for row in rows.values():
        row["findings"]["driver"]["state"] = "rules_out"
    assert check(packet, rows)[1]["disposition"] == "counterevidence"


@pytest.mark.parametrize(
    "fault", ["link", "traversal", "duplicate", "wrong_dut", "selection", "no_rtl", "alias"]
)
def test_reject_bad_packet_before_dispatch(tmp_path, fault):
    source = tmp_path / "original"
    copytree(EXAMPLE, source)
    case = source / "case.json"
    selected = None
    data = json.loads(case.read_bytes())
    if fault == "link":
        (source / "evidence/alias.md").symlink_to(case)
        data["sources"]["evidence/alias.md"] = "consumer"
    elif fault == "traversal":
        data["sources"]["evidence/../case.json"] = "rtl"
    elif fault == "wrong_dut":
        data["dut"] = "Other"
    elif fault == "selection":
        selected = ("case.json", "evidence/Ready.sv")
    elif fault == "no_rtl":
        del data["sources"]["evidence/Ready.sv"]
    elif fault == "alias":
        (source / "evidence/contract.md").write_bytes((source / "evidence/Ready.sv").read_bytes())
    write(case, data)
    if fault == "duplicate":
        case.write_text('{"dut":"First",' + case.read_text()[1:])
    with pytest.raises(ValueError):
        prepare(source, tmp_path / "work", selected)


def test_requirement_polarity_is_explicit(packet):
    rows = opinions(packet)
    for row in rows.values():
        row["findings"]["obligation"]["state"] = "permits"
    ok, finding = check(packet, rows, complete=False)
    assert ok and finding["disposition"] == "counterevidence"
    rows["test"]["findings"]["obligation"]["state"] = "contradicted"
    assert not check(packet, rows)[0]


def test_unanimous_support_never_certifies_a_repair(tmp_path):
    source = tmp_path / "original"
    copytree(EXAMPLE, source)
    case = json.loads((source / "case.json").read_text())
    path = "evidence/Client.sv"
    case["sources"][path] = "consumer"
    line = "assign start = response;"
    (source / path).write_text(line)
    write(source / "case.json", case)
    root = tmp_path / "selected"
    prepare(source, root)
    rows = opinions(root)
    for opinion in rows.values():
        opinion["findings"]["consumer"] = dict(
            state="reachable", basis="Used directly", refs=[dict(path=path, line=1, quote=line)]
        )
    ok, report = check(root, rows)
    assert ok and report["disposition"] == "candidate_for_engineering_review"
    assert report["repair"] == "not_tested" and report["reproduction"] == "not_verified"


def test_new_preparation_never_reuses_prior_outputs(packet):
    write(packet / "rca_output/existing.json", {"immutable": True})
    before = (packet / "rca_output/existing.json").read_bytes()
    with pytest.raises(ValueError, match="fresh task"):
        prepare(EXAMPLE, packet)
    assert (packet / "rca_output/existing.json").read_bytes() == before


def test_workflow_settings_do_not_pin_execution_or_retry_limits(packet):
    from ucagent import Config

    configured = dict(backend={"key_name": "independent-provider"}, openai={"model_name": "operator-model"})
    cfg = Config(
        dict(
            runtime_options={"agent_mode": "multi"},
            multi={
                "sub": {"profiles": {"design": {"agent": configured}}},
                "super": {"delegation": {"limits": {"task_max_attempts": 4}, "max_parallel_subs": 1}},
            },
        )
    )
    hook = get_plugin().workflows[0].template_context_factory
    hook(cfg, {"WORKSPACE": str(packet), "DUT": "Ready", "OUT": "rca_output"})
    assert cfg.get_value("multi.sub.profiles.design.agent").as_dict() == configured
    assert cfg.get_value("multi.super.delegation.limits.task_max_attempts") == 4
    assert cfg.get_value("multi.super.delegation.max_parallel_subs") == 1
    assert not cfg.get_value("multi.sub.profiles.test.agent")
    assert not cfg.get_value("multi.sub.profiles.counter.agent")
    with pytest.raises(ValueError, match="multi"):
        hook(Config({"runtime_options": {"agent_mode": "single"}}), {})


def test_failure_feedback_never_echoes_another_roles_text(packet):
    rows = opinions(packet)
    rows["test"]["tone of private opinion"] = "private evidence"
    ok, diagnostic = check(packet, rows)
    assert not ok
    assert "private" not in str(diagnostic)


def test_missing_rtl_anchor_and_replaced_index_fail_closed(packet):
    rows = opinions(packet)
    rows["test"]["findings"]["driver"] = dict(state="unknown", basis="no support", refs=[])
    assert not check(packet, rows)[0]
    write(packet / "packet.json", {"packet": "changed"})
    assert not check(packet, opinions(packet))[0]

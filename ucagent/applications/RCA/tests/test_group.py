"""The same copy can support two claims without allowing cross-report substitutions."""

from copy import deepcopy
import json
from shutil import copytree

import pytest
from ucagent import WorkspacePreparation
from rca.group import PROFILES, assess_group, prepare_group
from test_review import EXAMPLE, write


def make_reports(src):
    for label in ("one", "two"):
        copytree(EXAMPLE, src / label)
        path = src / label / "case.json"
        case = json.loads(path.read_bytes())
        if label == "two":
            case["claim"] = "The response signal can assert without a preceding handshake."
        case["sources"]["evidence/consumer.sv"] = "consumer"
        (src / label / "evidence/consumer.sv").write_text("assign consume = response;\n")
        write(path, case)
        write(src / label / "rca_output/old.json", {"previous": "not part of this task"})
    write(src / "group.json", dict(dut="Ready", members=["one", "two"]))


@pytest.fixture
def compared(tmp_path):
    src, root = tmp_path / "src", tmp_path / "work"
    make_reports(src)
    prepare_group(WorkspacePreparation(src, root, "Ready", None, lambda _: None, lambda: None, None))
    assert len(list((root / "evidence").iterdir())) == 4
    assert not (root / "one").exists()
    sources = json.loads((root / "catalog.json").read_bytes())["reports"]["one"]["sources"]
    lookup = {v: k for k, v in sources.items()}
    findings = {}
    for axis, kind, line in [
        ("driver", "rtl", 4),
        ("obligation", "requirement", 2),
        ("trigger", "observation", 3),
        ("consumer", "consumer", 1),
    ]:
        path = lookup[kind]
        ref = dict(path=path, line=line, quote=(root / path).read_text().splitlines()[line - 1].strip())
        findings[axis] = dict(state="same", basis="Common anchor", refs={"one": [ref], "two": [ref]})
    packet = json.loads((root / "packet.json").read_bytes())["packet"]
    for role in PROFILES:
        row = dict(
            role=role,
            packet=packet,
            groups=[dict(members=["one", "two"], counterexample="Falsify", findings=findings)],
        )
        write(root / f"rca_output/{role}.json", row)
    return root


def test_group_retains_disagreements(compared):
    assert assess_group(compared, "Ready")["candidate_groups"] == [["one", "two"]]
    path = compared / "rca_output/skeptic.json"
    row = json.loads(path.read_bytes())
    row["groups"][0]["findings"]["consumer"]["state"] = "unknown"
    write(path, row)
    assert assess_group(compared, "Ready")["unresolved"] == ["one", "two"]
    separate = []
    for key in ("one", "two"):
        cluster = deepcopy(row["groups"][0])
        cluster["members"] = [key]
        for finding in cluster["findings"].values():
            finding["refs"] = {key: finding["refs"][key]}
        separate.append(cluster)
    write(path, dict(row, groups=separate))
    assert not assess_group(compared, "Ready")["candidate_groups"]


@pytest.mark.parametrize("bad", ["duplicate", "missing", "citation", "changed", "kind", "no_anchor"])
def test_incomplete_partition_or_unsupported_merge_fails(compared, bad):
    path = compared / "rca_output/skeptic.json"
    row = json.loads(path.read_bytes())
    cluster = row["groups"][0]
    refs = cluster["findings"]["driver"]["refs"]
    if bad == "duplicate":
        cluster["members"].append("two")
    elif bad == "missing":
        del refs["two"]
    elif bad == "citation":
        refs["two"][0]["quote"] = "invalid"
    elif bad == "changed":
        (compared / refs["two"][0]["path"]).write_text("substitution")
    elif bad == "kind":
        refs["two"] = cluster["findings"]["trigger"]["refs"]["two"]
    else:
        ref = refs["two"][0]
        ref.update(line=2, quote=(compared / ref["path"]).read_text().splitlines()[1].strip())
    write(path, row)
    with pytest.raises(ValueError):
        assess_group(compared, "Ready")


def test_checker_does_not_publish_before_completion(compared):
    from rca.group import GroupChecker

    gate = GroupChecker("Ready")
    assert gate.do_check.__doc__
    gate.set_workspace(str(compared))
    assert gate.do_check(is_complete=False)[0]
    assert not (compared / "rca_output/summary.json").exists()
    assert gate.do_check(is_complete=True)[0]
    assert (compared / "rca_output/summary.json").is_file()

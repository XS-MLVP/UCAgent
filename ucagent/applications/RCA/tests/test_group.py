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


def test_inquiry_collects_once_and_isolates_comparison_inputs(tmp_path):
    from ucagent import Config
    from rca.inquiry import prepare_inquiry, configure_inquiry, supplement

    src, root = tmp_path / "src", tmp_path / "work"
    make_reports(src)
    prepare_inquiry(WorkspacePreparation(src, root, "Ready", None, lambda _: None, lambda: None, None))
    (unit,) = list((root / "inputs/Ready").glob("*.sv"))
    assert not unit.samefile(src / "one/evidence/Ready.sv")
    assert sum(unit.samefile(p) for p in (root / "evidence").iterdir()) == 1
    cfg = Config(
        dict(
            runtime_options=dict(agent_mode="multi"),
            multi=dict(
                super=dict(delegation={}),
                sub=dict(profiles={"collector": {"agent": {"backend": {"key_name": "selected"}}}}),
            ),
        )
    )
    configure_inquiry(cfg, dict(DUT="Ready", OUT="ut_project", WORKSPACE=str(root)))
    stages = cfg.get_value("multi.super.delegation.isolated_stages").as_dict()
    assert list(stages) == ["group"]
    assert "supplement.json" in stages["group"]["inputs"]
    assert set(stages["group"]["contracts"]) == {"analyst", "skeptic"}
    assert not any("rca_output" in name for name in stages["group"]["inputs"])
    tools = cfg.get_value("multi.sub.profiles.collector.allowed_tools")
    assert "RTL2SpecCommand" in tools and "RunToffee" not in tools and "EditTextFile" not in tools
    assert cfg.get_value("multi.sub.profiles.collector.agent.backend.key_name") == "selected"
    with pytest.raises(ValueError, match="Acquire"):
        supplement(root, "Ready")


def test_group_cannot_substitute_an_unbound_active_supplement(compared):
    with pytest.raises(ValueError, match="role"):
        assess_group(compared, "Ready", supplement="a" * 64)
    for role in PROFILES:
        path = compared / f"rca_output/{role}.json"
        row = json.loads(path.read_bytes())
        write(path, dict(row, supplement="a" * 64))
    assert assess_group(compared, "Ready", supplement="a" * 64)["candidate_groups"] == [["one", "two"]]
    with pytest.raises(ValueError):
        assess_group(compared, "Ready")


def test_shared_source_root_has_one_authoritative_copy(tmp_path):
    src, root = tmp_path / "cases", tmp_path / "work"
    copytree(EXAMPLE / "evidence", src / "evidence")
    for label in ("raw", "symptom"):
        row = json.loads((EXAMPLE / "case.json").read_bytes())
        write(src / label / "case.json", dict(row, claim=label))
    write(src / "group.json", dict(dut="Ready", members=["raw", "symptom"], shared_evidence=True))
    prepare_group(WorkspacePreparation(src, root, "Ready", None, lambda _: None, lambda: None, None))
    assert len(list((root / "evidence").iterdir())) == 3
    assert not (src / "raw/evidence").exists()
    rows = json.loads((root / "catalog.json").read_bytes())["reports"]
    assert rows["raw"]["sources"] == rows["symptom"]["sources"]


def test_compilation_stages_registered_dependencies_without_promoting_headers(tmp_path):
    from rca.inquiry import prepare_inquiry
    from rca.extract import check_compilation, prepare_extract
    from rca.review import snapshot, load_case

    src = tmp_path / "src"
    make_reports(src)
    files = {
        "Helper.sv": "module Helper; endmodule",
        "Flags.svh": "`define ONE 1",
        "Wire.v": "module Wire; endmodule",
    }
    for label in ["one", "two"]:
        packet = src / label / "case.json"
        case = json.loads(packet.read_bytes())
        for name, body in files.items():
            local = "evidence/" + name
            (src / label / local).write_text(body)
            case["sources"][local] = "dependency"
        write(packet, case)
    for hook, base, name in ((prepare_extract, src / "one", "single"), (prepare_inquiry, src, "group")):
        root = tmp_path / name
        hook(WorkspacePreparation(base, root, "Ready", None, lambda _: None, lambda: None, None))
        staged = root / "inputs/Ready"
        config = json.loads((staged / "rtl2spec.json").read_bytes())
        assert config["files"] == ["Helper.sv", "Ready.sv", "Wire.v"]
        assert (staged / "Flags.svh").read_text() == files["Flags.svh"]
        case, version = load_case(src / "one", "Ready")
        record, _ = snapshot(src / "one", case, version)
        inputs = {name: "evidence/" + name for name in [*files, "Ready.sv"]}
        check_compilation(root, "Ready", inputs, record["sha256"])
        write(staged / "rtl2spec.json", dict(config, defines={"EXTRA": "1"}))
        with pytest.raises(ValueError, match="options"):
            check_compilation(root, "Ready", inputs, record["sha256"])
    case = json.loads((src / "one/case.json").read_bytes())
    case["sources"]["evidence/Ready.sv"] = "dependency"
    write(src / "one/case.json", case)
    with pytest.raises(ValueError, match="at least one RTL"):
        load_case(src / "one", "Ready")


def test_compilation_dependency_never_anchors_a_driver():
    from rca.review import Citation, check_refs

    name = "evidence/Adapter.sv"
    text = "assign response = pending;"
    reference = Citation(path=name, line=1, quote=text)
    with pytest.raises(ValueError, match="cite rtl"):
        check_refs([reference], {name: [text]}, {name: "dependency"}, "driver", "analyst", True)


@pytest.mark.parametrize("mode", ["outside", "repeated", "unlisted", "mismatch"])
def test_retry_explains_the_bad_coordinate_without_disclosing_an_opinion(mode):
    from rca.review import Citation, check_refs

    path = "evidence/source1.txt"
    ref = Citation(path=path, line=1, quote="L42 exact line")
    cases = {
        "outside": ([ref.model_copy(update=dict(line=42))], "exceeds the file length"),
        "repeated": ([ref, ref], "cited twice"),
        "unlisted": ([ref.model_copy(update=dict(path="unregistered-private-input"))], "selected evidence"),
        "mismatch": ([ref.model_copy(update=dict(quote="private-opinion"))], "excerpt prefix"),
    }
    refs, reason = cases[mode]
    with pytest.raises(ValueError, match=reason) as failure:
        check_refs(refs, {path: [ref.quote]}, {path: "rtl"}, "driver", "analyst", True)
    assert "private" not in str(failure.value)
    assert ref.quote not in str(failure.value)
    if mode != "unlisted":
        assert path in str(failure.value)

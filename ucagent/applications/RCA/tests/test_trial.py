"""Test selection and acceptance policy with tiny fixtures. No hardware is simulated here."""

import pytest

from ucagent import Config, WorkspacePreparation
from rca.challenge import compare, assess_challenge, prepare_challenge
from rca.extract import prepare_extract
from rca.handoff import export
from rca.plugin import get_plugin
from rca.proposal import assess_proposal, forecast, prepare_proposal, read_json
from rca.review import publish
from rca.trial import configure_trial, digest, prepare_trial
from test_review import EXAMPLE, write


def context(src, dest):
    return WorkspacePreparation(src, dest, "Ready", None, lambda _: None, lambda: None, None)


TARGET = "tests/test_ready.py::test_stall"
CONTROL = "tests/test_ready.py::test_idle"
OTHER = "tests/test_ready.py::test_busy"
TOP = "Ready_RTL/Ready.sv"
TEXT = """module Ready(input logic clk, valid, ready, output logic response);
logic pending;
always_ff @(posedge clk)
  pending <= valid;
assign response = pending;
endmodule
"""


def test_registered_workflows(tmp_path):
    import yaml

    plugin = get_plugin()
    workflows = {w.name for w in plugin.workflows}
    assert {
        "review",
        "group",
        "extract",
        "trial",
        "propose",
        "challenge",
        "investigate",
        "analyze",
        "audit",
    } == workflows
    assert plugin.default_workflow_name == "review"
    checkers = {cls.__name__: cls for cls in plugin.checkers}
    for w in plugin.workflows:
        for stage in yaml.safe_load(w.config_file.read_text())["stage"]:
            for check in stage["checker"]:
                cls = checkers[check["clss"]]
                assert cls("Ready").do_check.__doc__
            # Summary is published only on Complete, never a prerequisite for Check.
            assert not any(f.endswith("summary.json") for f in stage.get("output_files", []))
    dst = tmp_path / "extract"
    prepare_extract(context(EXAMPLE, dst))
    assert (dst / "inputs/Ready/Ready.sv").read_bytes() == (EXAMPLE / "evidence/Ready.sv").read_bytes()
    assert not (dst / "evidence/stimulus.txt").exists()
    with pytest.raises(ValueError):
        prepare_extract(context(EXAMPLE, dst))


@pytest.fixture
def source(tmp_path):
    src = tmp_path / "source"
    records = {
        TOP: TEXT,
        "ut_project/workspace.json": "{}",
        "specification.md": "Respond only after acceptance.\n",
        "ut_project/tests/test_ready.py": "def test_stall(): pass\n",
    }
    for name, data in records.items():
        path = src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    trial = dict(
        dut="Ready",
        question="Spurious response?",
        files=list(records),
        source=TOP,
        dependencies=[],
        seed=7,
        target=TARGET,
        related=[OTHER],
        controls=[CONTROL],
        scope="TOP.Ready",
        clock="clk",
        cycle=1,
        signal="response",
        witness="pending",
    )
    write(src / "trial.json", trial)
    write(src / "ut_project/results/past.json", {"prior": True})
    write(src / "ut_project/dut/package.json", {"prior": True})
    return src


def test_trial_stages_only_selected_sources_and_registers_recipe(source, tmp_path):
    root = tmp_path / "job"
    prepare_trial(context(source, root))
    for name in ("env", "dut", "results"):
        directory = root / "ut_project" / name
        assert directory.is_dir() and not list(directory.iterdir())
    cfg = Config(dict(runtime_options={}))
    setup = dict(DUT="Ready", OUT="ut_project", WORKSPACE=str(root))
    configure_trial(cfg, setup)
    assert cfg.get_value("runtime_options.ut_run_seed") == 7
    assert cfg.get_value("runtime_options.ut_target_nodes") == [TARGET, OTHER, CONTROL]
    assert cfg.get_value("runtime_options.ut_native_build_recipe.source_file") == TOP
    assert cfg.get_value("runtime_options.ut_preserve_runs") is True
    assert cfg.get_value("runtime_options.ut_require_waveforms") is True
    assert cfg.get_value("runtime_options.ut_record_observations") is True
    with pytest.raises(ValueError, match="Conflicting"):
        configure_trial(Config(dict(runtime_options=dict(ut_run_seed=8))), setup)
    with pytest.raises(ValueError):
        prepare_trial(context(source, root))
    assert (source / "ut_project/results/past.json").is_file()


@pytest.mark.parametrize("bad", ["duplicate", "self", "prior", "seed", "link", "other", "control"])
def test_trial_rejects_incomplete_or_aliased_source(source, bad, tmp_path):
    doc = read_json(source, "trial.json")
    if bad == "duplicate":
        doc["files"].append(TOP)
    if bad == "self":
        doc["witness"] = doc["signal"]
    if bad == "prior":
        doc["files"].append("ut_project/results/past.json")
    if bad == "seed":
        doc["seed"] = True
    if bad == "link":
        (source / "ut_project/tests/alias.py").symlink_to(source / TOP)
        doc["files"].append("ut_project/tests/alias.py")
    if bad == "other":
        doc["files"].remove(TOP)
    if bad == "control":
        doc["controls"] = [TARGET]
    write(source / "trial.json", doc)
    with pytest.raises((ValueError, OSError)):
        prepare_trial(context(source, tmp_path / "fresh"))


def sample_run(output="1", internal="1"):
    cases = {
        n: dict(
            status="FAIL" if n == OTHER or n == TARGET and output == "1" else "PASS",
            selftest=False,
            first="issue-" + n,
            location=["test_ready.py", "1"],
        )
        for n in (TARGET, OTHER, CONTROL)
    }
    waves = {
        n: dict(
            inputs="same",
            outputs="same",
            other_outputs="same",
            sample={"response": output, "pending": internal},
            response="0" + output + "1",
            internal="0" + internal + "1",
        )
        for n in (TARGET,)
    }
    for name in (CONTROL, OTHER):
        waves[name] = dict(inputs="unchanged", outputs="unchanged", other_outputs="unchanged")
    return dict(dut="Ready", runtime="shared", full=dict(cases=cases), waves=waves)


@pytest.fixture
def proposal(tmp_path, source, monkeypatch):
    runs = {source: sample_run()}
    monkeypatch.setattr("rca.handoff.assess_trial", lambda root, dut: runs[root])
    publish(source / "rca_output/summary.json", runs[source])
    export(source, tmp_path / "handoff")
    root = tmp_path / "forecast"
    prepare_proposal(context(tmp_path / "handoff", root))
    row = dict(
        role="plan",
        packet=read_json(root, "packet.json")["packet"],
        candidates=[
            dict(
                id="A",
                line=4,
                driver="pending",
                rhs="valid & ready",
                hypothesis="accept",
                falsifier="No sample change",
                output=0,
                internal=0,
                recover=[],
            ),
            dict(
                id="B",
                line=5,
                driver="response",
                rhs="pending & ready",
                hypothesis="output",
                falsifier="No internal contrast",
                output=0,
                internal=1,
                recover=[],
            ),
        ],
    )
    write(root / "rca_output/plan.json", row)
    publish(root / "frozen.json", forecast(root, "Ready"))
    (root / "rca_output/edit_a.sv").write_text("pending <= valid & ready;\n")
    (root / "rca_output/edit_b.sv").write_text("assign response = pending & ready;\n")
    publish(root / "rca_output/summary.json", assess_proposal(root, "Ready"))
    return root, runs


@pytest.mark.parametrize(
    "bad", ["line", "constant", "no_op", "drop", "invent", "feedback", "same", "mutated", "late", "spoof"]
)
def test_candidate_gates(proposal, bad):
    root, _ = proposal
    plan = read_json(root, "rca_output/plan.json")
    a, b = plan["candidates"]
    if bad == "line":
        a["line"] = 3
    if bad == "constant":
        a["rhs"] = "valid & ~valid"
    if bad == "no_op":
        a["rhs"] = "valid | (valid & ready)"
    if bad == "drop":
        a["rhs"] = "ready"
    if bad == "invent":
        a["rhs"] = "valid & unknown_wire"
    if bad == "feedback":
        a["rhs"] = "valid & pending"
    if bad == "same":
        b["internal"] = 0
    if bad == "mutated":
        (root / "rca_output/edit_a.sv").write_text("pending <= valid | ready;")
    if bad == "late":
        a["hypothesis"] = "after inspection"
    if bad == "spoof":
        a["recover"] = [CONTROL]
    write(root / "rca_output/plan.json", plan)
    with pytest.raises(ValueError):
        assess_proposal(root, "Ready")


@pytest.fixture
def measured(source, proposal, tmp_path):
    root, runs = proposal
    outputs = tmp_path / "probes"
    export(source, outputs, proposal=root)
    after = {key: outputs / key for key in "AB"}
    assert (source / TOP).read_text() == TEXT
    assert (after["A"] / TOP).read_text() == TEXT.replace("<= valid;", "<= valid & ready;")
    assert (after["B"] / TOP).read_text() == TEXT.replace("= pending;", "= pending & ready;")
    for label, job in after.items():
        runs[job] = sample_run("0", "0" if label == "A" else "1")
        publish(job / "rca_output/summary.json", runs[job])
    output = tmp_path / "observations"
    export(source, output, proposal=root, after=after)
    return output, after


def test_blind_challenge_requires_two_positive_votes_and_original_samples(measured, tmp_path):
    src, _ = measured
    job = tmp_path / "challenge"
    prepare_challenge(context(src, job))
    ref = dict(path="specification.md", line=1, quote="Respond only after acceptance.")
    for role in ("counter", "mechanism"):
        results = {
            key: dict(
                decision="support",
                reason="because",
                alternative="competing",
                next_check="recheck",
                output="0",
                internal="0" if key == "A" else "1",
                requirement=[ref],
            )
            for key in "AB"
        }
        write(
            job / f"rca_output/{role}.json",
            dict(role=role, packet=digest(src / "comparison.json"), findings=results),
        )
    report = assess_challenge(job, "Ready")
    assert report["variants"]["A"]["disposition"] == "mechanism_supported"
    assert report["variants"]["B"]["disposition"] == "symptom_masked"
    assert report["engineering_approval"] is False
    name = "rca_output/counter.json"
    row = read_json(job, name)
    row["findings"]["A"]["decision"] = "challenge"
    write(job / name, row)
    assert assess_challenge(job, "Ready")["variants"]["A"]["disposition"] == "inconclusive"
    row["findings"]["A"]["internal"] = "1"
    write(job / name, row)
    with pytest.raises(ValueError, match="target sample"):
        assess_challenge(job, "Ready")


def test_fresh_export_rejects_crossed_candidates_or_modified_tests(measured, source, proposal, tmp_path):
    _, after = measured
    root, _ = proposal
    with pytest.raises(ValueError, match="unregistered"):
        export(source, tmp_path / "wrong", proposal=root, after=dict(A=after["B"], B=after["A"]))
    (after["B"] / "ut_project/tests/test_ready.py").write_text("pass")
    with pytest.raises(ValueError, match="unregistered"):
        export(source, tmp_path / "changed", proposal=root, after=after)
    with pytest.raises(ValueError, match="separate"):
        export(source, source / "bad")


@pytest.mark.parametrize(
    "change,expected",
    [
        ("inputs", "invalid_experiment"),
        ("lost", "symptom_masked"),
        ("control", "inconclusive"),
        ("first", "inconclusive"),
        ("regression", "regression_detected"),
        ("missing", "reject"),
    ],
)
def test_ordinary_pass_cannot_bypass_counterevidence(measured, change, expected):
    data = read_json(measured[0], "comparison.json")
    variant = data["variants"]["A"]
    if change == "control":
        variant["waves"][CONTROL]["outputs"] = "different"
    if change == "inputs":
        variant["waves"][TARGET]["inputs"] = "changed"
    if change == "first":
        variant["cases"][OTHER]["first"] = "moved"
    if change == "lost":
        variant["waves"][TARGET]["response"] = "000"
    if change == "regression":
        variant["cases"][CONTROL]["status"] = "FAIL"
    if change == "missing":
        del variant["cases"][OTHER]
        with pytest.raises(ValueError):
            compare(data, "A")
        return
    assert compare(data, "A")["measured"] == expected


def test_native_editor_views_are_separate(proposal):
    from rca.proposal import configure_proposal

    root, _ = proposal
    cfg = Config(
        dict(
            runtime_options=dict(agent_mode="multi"),
            multi=dict(super=dict(delegation={}), sub=dict(profiles={})),
        )
    )
    configure_proposal(cfg, dict(DUT="Ready", OUT="rca_output", WORKSPACE=str(root)))
    stages = cfg.get_value("multi.super.delegation.isolated_stages").as_dict()
    rules = cfg.get_value("multi.super.delegation.task_contracts").as_dict()
    assert stages["predict"]["contracts"] == ["plan"]
    assert not any("rca_output" in name for name in stages["predict"]["inputs"])
    assert set(stages["edit"]["inputs"]) == {"design.sv", "rca_output/plan.json", "frozen.json"}
    assert stages["edit"]["contracts"] == ["edit_a", "edit_b"]
    for role in ("edit_a", "edit_b"):
        assert rules[role]["allowed_profiles"] == [role]
        assert rules[role]["rules"][0]["path"] == f"rca_output/{role}.sv"


def test_workflow_has_no_runtime_or_provider_internals():
    """Provider verification is an optional public API, never a scheduler dependency."""
    import ast
    from rca import plugin
    from pathlib import Path

    for path in Path(plugin.__file__).parent.glob("*.py"):
        tree = ast.parse(path.read_bytes())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and not node.level:
                modules = [node.module]
            elif isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            else:
                continue
            for name in modules:
                assert name.split(".")[0] not in {"sqlite3", "psutil", "subprocess"}
                if name == "ucagent.core.plugins":
                    assert [entry.name for entry in node.names] == ["load_plugin"]
                    continue
                if name.split(".")[0] in {"toffee_ut", "rtl2spec", "ucagent"}:
                    assert "." not in name


def test_group_feedback_counts_physical_nodes_and_rejects_unlinked_evidence(source, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from rca.handoff import feedback
    from rca.trial import inventory

    trial, hashes = inventory(source, "Ready")
    members = ["dynamic", "static", "different"]
    compare = {"candidate_groups": [members], "unresolved": []}
    catalog = SimpleNamespace(
        reports={key: SimpleNamespace(sources={"top": "rtl"}) for key in members}, sha256={"top": hashes[TOP]}
    )
    monkeypatch.setattr("rca.handoff.verified", lambda *a: (compare, "hash"))
    monkeypatch.setattr("rca.handoff.group_inventory", lambda *a: (catalog, None, None))
    data = dict(
        variants={
            "A": dict(disposition="mechanism_supported", changes={TARGET: "recovered", OTHER: "unchanged"})
        }
    )
    mapping = dict(dynamic=TARGET, static=TARGET, different=OTHER)
    facts = feedback(tmp_path, trial, hashes, data, mapping)
    assert facts["by_node"][TARGET] == ["dynamic", "static"]
    assert facts["groups"][0]["independent_nodes"] == 2
    assert facts["groups"][0]["outcomes"]["A"] == "divergent"
    with pytest.raises(ValueError):
        feedback(tmp_path, trial, hashes, data, dict(mapping, extra=None))
    catalog.sha256["top"] = "another"
    with pytest.raises(ValueError):
        feedback(tmp_path, trial, hashes, data, mapping)


def test_registered_handshake_protects_real_transfers_but_allows_two_stalls(measured):
    data = read_json(measured[0], "comparison.json")
    data["brief"]["handshake"] = ["valid", "ready"]
    old = data["waves"][TARGET]
    new = data["variants"]["A"]["waves"][TARGET]
    old["handshake"] = new["handshake"] = {"valid": "011", "ready": "000"}
    new["response"] = "000"
    assert compare(data, "A")["measured"] == "mechanism_supported"
    old["handshake"]["ready"] = "001"
    assert compare(data, "A")["lost_responses"] == [2]
    assert compare(data, "A")["measured"] == "symptom_masked"


def test_staged_sources_reject_additional_fixture_and_foreign_link(source, tmp_path):
    from rca.trial import staged_inventory

    root = tmp_path / "job"
    prepare_trial(context(source, root))
    mixed = root / "ut_project/tests/conftest.py"
    mixed.write_text("import pytest")
    with pytest.raises(ValueError, match="Unregistered"):
        staged_inventory(root, "Ready")
    mixed.unlink()
    mixed.symlink_to(source / "ut_project/tests/test_ready.py")
    with pytest.raises(ValueError, match="link"):
        staged_inventory(root, "Ready")


def test_closure_replays_all_producers_and_does_not_grant_engineering_approval(
    measured, proposal, source, tmp_path
):
    packet, after = measured
    plan, _ = proposal
    challenge = tmp_path / "challenge"
    prepare_challenge(context(packet, challenge))
    row = dict(
        reason="Check delay",
        alternative="Output gating",
        next_check="Add backpressure",
        decision="unknown",
        output="0",
        requirement=[],
    )
    for role in ("counter", "mechanism"):
        write(
            challenge / f"rca_output/{role}.json",
            dict(
                packet=digest(packet / "comparison.json"),
                role=role,
                findings={"A": dict(row, internal="0"), "B": dict(row, internal="1")},
            ),
        )
    publish(challenge / "rca_output/summary.json", assess_challenge(challenge, "Ready"))
    dest = tmp_path / "final"
    export(source, dest, proposal=plan, after=after, challenge=challenge)
    summary = read_json(dest, "closure.json")
    assert summary["scope"] == "local_counterfactual_only"
    assert summary["variants"]["A"]["disposition"] == "inconclusive"
    assert summary["engineering_approval"] is False
    previous = digest(dest / "closure.json")
    with pytest.raises(FileExistsError):
        export(source, dest, proposal=plan, after=after, challenge=challenge)
    write(challenge / "rca_output/summary.json", dict(summary, engineering_approval=True))
    with pytest.raises(ValueError, match="does not replay"):
        export(source, tmp_path / "forged", proposal=plan, after=after, challenge=challenge)
    assert not (tmp_path / "forged/closure.json").exists()
    assert digest(dest / "closure.json") == previous


def test_final_reconciliation_rechecks_even_unchanged_bad_cycles():
    from rca.handoff import reconcile

    def run(bits):
        return dict(waves={TARGET: dict(response=bits, handshake=dict(valid="1111", ready="0100"))})

    roles = {"variants": {k: dict(disposition="mechanism_supported") for k in "ABCD"}}
    report = reconcile(
        roles, run("0111"), dict(A=run("0100"), B=run("0101"), C=run("0000"), D=run("01x0")), TARGET
    )
    assert report["transactions"]["baseline"]["unexpected"] == [2, 3]
    assert report["transactions"]["A"]["accepted"] == 1
    assert report["transactions"]["B"]["unexpected"] == [3]
    assert report["transactions"]["C"]["missing"] == [1]
    assert report["transactions"]["D"]["unknown"] == [2]
    assert report["variants"]["A"]["disposition"] == "mechanism_supported"
    assert all(report["variants"][k]["disposition"] == "inconclusive" for k in "BCD")
    assert roles["variants"]["B"]["disposition"] == "mechanism_supported"


def test_no_relabeling_rtl_as_a_requirement(source, tmp_path):
    (source / "specification.md").write_text(TEXT)
    with pytest.raises(ValueError, match="obligation"):
        prepare_trial(context(source, tmp_path / "no-spec"))

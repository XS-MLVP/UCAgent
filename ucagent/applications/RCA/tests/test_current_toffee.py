"""Native receipt bindings must never acquire synthetic Toffee signatures."""

from copy import deepcopy
import pytest
from rca.case_review import _baseline
from rca.run_records import checked_junit, has_junit, reference


def test_no_fabricated_signature_or_unbound_execution():
    native = {"schema_version": 3, "run": "results/example"}
    assert len(reference(native)) == 64 and "signature" not in native
    with pytest.raises(ValueError):
        reference(dict(native, signature="0" * 64))
    with pytest.raises(ValueError):
        _baseline({"status": "PASS"})
    assert _baseline(("workspace", "run", "case")) == ("workspace", "run", "case")


def test_native_junit_attachment_is_bound_and_rechecked(tmp_path):
    record = dict(schema_version=3, files={}, run="results/run", returncode=0, attachments=["junit.xml"])
    cases = {"cases": {"tests/test_demo.py::test_ready": {"status": "PASS", "phases": {}}}}
    path = tmp_path / "results/run/junit.xml"
    path.parent.mkdir(parents=True)
    xml = (
        '<testsuite tests="1"><testcase classname="tests.test_demo" name="test_ready"></testcase></testsuite>'
    )
    path.write_text(xml)
    digest = checked_junit(tmp_path, record, cases)
    assert has_junit(record) and len(digest) == 64 and not record["files"]
    assert not has_junit(dict(record, schema_version=2))
    path.write_text(xml.replace("</testcase>", "<failure/></testcase>"))
    with pytest.raises(ValueError):
        checked_junit(tmp_path, record, cases)
    path.write_text(xml + " ")
    assert checked_junit(tmp_path, record, cases) != digest
    with pytest.raises(ValueError, match="inventory"):
        checked_junit(tmp_path, dict(record, files={"junit.xml": digest}), cases)
    bad = deepcopy(record)
    bad["attachments"] = []
    with pytest.raises(ValueError):
        checked_junit(tmp_path, bad, cases)


def test_no_missing_deferred_native_imports():
    import ast
    from importlib import import_module
    from pathlib import Path
    import rca

    modules = set()
    for file in Path(rca.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("toffee_ut."):
                modules.update((node.module, item.name) for item in node.names)
    assert modules
    for name, attribute in sorted(modules):
        assert hasattr(import_module(name), attribute), (name, attribute)


def test_compare_published_native_execution_not_temporary_paths():
    from rca.case_review import _execution

    facts = dict(
        statuses={"n": "PASS"},
        failures={"n": ""},
        phases={"n": {}},
        native_bound={"n": True},
        native_seeds={"n": 37},
        seed=37,
        baseline_run="results/original",
        patch_sha256="a" * 64,
    )
    accepted = dict(**facts, run="results/new", build={"id": "one", "sha256": "b" * 64})
    observed = dict(
        **facts,
        run="attempts/fix/work/ut_project/results/new",
        build_receipt={"path": "build/receipt.json", "sha256": "b" * 64},
    )
    reference = _execution(accepted)["run_signature"]
    assert _execution(observed)["run_signature"] == reference
    for k, v in (
        ("run", "results/other"),
        ("baseline_run", "results/else"),
        ("patch_sha256", "e" * 64),
        ("seed", 38),
        ("build_receipt", {"sha256": "d" * 64}),
    ):
        assert _execution(dict(observed, **{k: v}))["run_signature"] != reference


def test_no_posthoc_case_authorization(tmp_path, monkeypatch):
    from rca import candidate
    import json

    cfg = dict(
        admission="case",
        task_id="job",
        root_id="bug",
        candidate_case="case",
        triggers=["case"],
        controls=["test"],
        allowed_rtl=["Core.sv"],
    )
    (tmp_path / "plan.json").write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match="authorize"):
        candidate.register_case(tmp_path, "ut_project", "Core", "plan.json")
    monkeypatch.setattr(
        candidate, "trial_inputs", lambda *_: ({}, ["node"], "node", {}, {}, {}, None, tmp_path)
    )
    with pytest.raises(ValueError, match="retroactively"):
        candidate.register_case(tmp_path, "ut_project", "Core", "plan.json", authorize=True)


def test_registered_case_scope_binds_failures_and_files():
    from rca.case_review import require_selection

    c = dict(root_id="r", probe_only=True, triggers=["n"], controls=["c"], allowed_rtl=["Core.sv"])
    plan = dict(nodes={"n": {}}, rtl_inputs={"Core.sv": "hash"})
    run = dict(
        record={"full_selection": True}, cases=dict(cases={"n": {"status": "FAIL"}, "c": {"status": "PASS"}})
    )
    require_selection(c, plan, run)
    for k, v in (
        ("triggers", ["c"]),
        ("controls", ["c", "c"]),
        ("allowed_rtl", ["other.sv"]),
        ("probe_only", 0),
    ):
        with pytest.raises(ValueError):
            require_selection(dict(c, **{k: v}), plan, run)

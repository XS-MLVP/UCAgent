"""Check the public regression provider with synthetic digital transitions and failure records."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from toffee_ut import evidence
from toffee_ut.waveforms.signals import Signal
from toffee_ut.workspace.paths import file_revision


def synthetic_capture(monkeypatch, tmp_path, *, widths=None):
    path = tmp_path / "probe.fst"
    path.write_bytes(b"identity only")
    values = {
        "clk": ("Input", [(0, 0), (1, 1), (2, 0), (3, 1)]),
        "req": ("Input", [(0, 1), (1, 0), (3, 1)]),
        "ready": ("Output", [(0, 1), (2, 0)]),
        "out": ("Output", [(0, 0), (1, 1), (3, 0)]),
        "pending": ("Implicit", [(0, 0), (1, 1)]),
        "child.flag": ("Implicit", [(0, 0), (3, 1)]),
    }

    @contextmanager
    def capture(*args, **kwargs):
        declarations = [
            Signal(
                "TOP.Block." + name,
                (widths or {}).get(name, 1),
                SimpleNamespace(direction=direction, history=rows),
            )
            for name, (direction, rows) in values.items()
        ]
        yield 0, 3, declarations, lambda handle, *_: handle.history

    monkeypatch.setattr(evidence, "open_capture", capture)
    monkeypatch.setattr(evidence, "_selected_waveform", lambda *args: "probe.fst")
    monkeypatch.setattr(evidence, "waveform_revision", lambda *args: (path, file_revision(path)))

    def sample(selected):
        return evidence._trace(
            tmp_path,
            "ut_project",
            "Block",
            dict(record={}),
            "tests/t.py::test_x",
            "TOP.Block",
            "clk",
            "out",
            "pending",
            1,
            ("req", "ready"),
            selected,
            True,
        )[0]

    return values, sample


def test_additional_pins_stay_aligned_to_the_top_clock(monkeypatch, tmp_path):
    values, sample = synthetic_capture(monkeypatch, tmp_path)
    row = sample(["out", "child.flag"])
    assert row["edges"] == 2 and row["time"] == 3
    assert row["pins"]["child.flag"] == {"pre_edge": ["0", "0"], "post_edge": ["0", "1"]}
    assert row["pins"]["out"] == {"pre_edge": ["0", "1"], "post_edge": ["1", "0"]}
    assert row["handshake"] == {"valid": "10", "ready": "10"}
    assert len(row["edge_inputs"]) == len(row["edge_other_outputs"]) == 2
    values["req"][1][0] = (0, 0)
    changed = sample(["out"])
    assert row["edge_inputs"][0] != changed["edge_inputs"][0]
    assert row["edge_inputs"][1] == changed["edge_inputs"][1]
    assert row["edge_other_outputs"] == changed["edge_other_outputs"]
    with pytest.raises(ValueError, match="Missing selected"):
        sample(["no_such_signal"])


@pytest.mark.parametrize("kind", ["TimeoutError", "KeyError"])
def test_only_registered_non_target_failures_may_be_recorded_as_diagnostics(monkeypatch, tmp_path, kind):
    node = "tests/test_block.py::test_extra"

    def make(value):
        return dict(outcome=value)

    phases = dict(
        setup=make("passed"),
        call=dict(outcome="failed", failure=f"E   {kind}: delayed\ntests/test_block.py:7: {kind}"),
        teardown=make("passed"),
    )
    row = dict(status="FAIL", phases=phases, selftest=False, native_duts=[{}], declared_native_seed=23)
    layout = dict(dut="Block", tests=["tests"], root=tmp_path / "ut_project")
    checked = dict(
        record=dict(
            dut="Block",
            full_selection=True,
            seed=23,
            returncode=1,
            selection=dict(targets=["tests"], keyword="", markers=""),
        ),
        cases=dict(cases={node: row}, requested_seed=23, deselected=[]),
        manifest={},
    )
    monkeypatch.setattr(evidence, "selected_wrapper", lambda *_: {"class": "DUTBlock", "source": "file"})
    monkeypatch.setattr(evidence, "package_files", lambda *_: {})
    monkeypatch.setattr(evidence, "native_build_records", lambda *_: [])
    monkeypatch.setattr(evidence, "native_binding", lambda *a, **k: True)
    with pytest.raises(ValueError, match="assertion"):
        evidence._cases(checked, layout, 23, None)
    diagnostic = evidence._cases(checked, layout, 23, None, [node])[node]
    assert diagnostic["diagnostic"] == kind and diagnostic["status"] == "FAIL"
    phases["teardown"]["outcome"] = "failed"
    with pytest.raises(ValueError, match="functional"):
        evidence._cases(checked, layout, 23, None, [node])
    with pytest.raises(ValueError, match="Invalid native regression selection"):
        evidence.verify_native_regression(
            tmp_path,
            "Block",
            recipe={},
            seed=23,
            targets=[node],
            scope="TOP.Block",
            clock="clk",
            output="out",
            witness="pending",
            cycle=7,
            diagnostic_nodes=[node],
        )


def test_reject_vector_protection(monkeypatch, tmp_path):
    _, sample = synthetic_capture(monkeypatch, tmp_path, widths={"child.flag": 2})
    with pytest.raises(ValueError, match="single bit"):
        sample(["child.flag"])


def test_public_run_discovery_distinguishes_absence_and_invalid_attempts(tmp_path):
    from toffee_ut import has_native_run
    from toffee_ut.simulation.run_state import edit_run_state

    results = tmp_path / "ut_project/results"
    results.mkdir(parents=True)
    assert not has_native_run(tmp_path, "Block")
    with edit_run_state(tmp_path, "ut_project", "Block") as state:
        state.update(sequence=1, latest=dict(run="results/first", order=1, status="failed"))
    assert has_native_run(tmp_path, "Block")
    assert not has_native_run(tmp_path, "Other")
    (results / "Block-runs.json").write_text("{}")
    with pytest.raises(ValueError, match="Invalid DUT run index"):
        has_native_run(tmp_path, "Block")
    with pytest.raises(ValueError):
        has_native_run(tmp_path, "Block", project="..")


def test_full_and_targeted_runtime_must_match(tmp_path, monkeypatch):
    node = "tests/t.py::test_probe"
    state = dict(
        full=dict(run="results/full", order=1, status="complete"),
        latest=dict(run="results/delta", order=2, status="complete"),
        delta={"7:" + node: dict(run="results/delta")},
    )
    layout = {"root": tmp_path / "ut_project"}
    monkeypatch.setattr(evidence, "project_layout", lambda *args: layout)
    monkeypatch.setattr(evidence, "registered_build_options", lambda *args: {})
    monkeypatch.setattr(evidence, "validate_package_receipts", lambda *args, **kwargs: dict(receipts=[{}]))
    monkeypatch.setattr(evidence, "read_run_state", lambda *args: state)
    monkeypatch.setattr(evidence, "_cases", lambda *args: {node: dict(status="PASS")})
    monkeypatch.setattr(evidence, "_trace", lambda *args, **kwargs: ({}, {"path": "sample.fst"}))
    monkeypatch.setattr(evidence, "digest", lambda path: "h")

    def archived(root, project, run):
        return dict(record=dict(order=1 if run == "results/full" else 2, runtime={"version": run}))

    monkeypatch.setattr(evidence, "archived_run", archived)
    with pytest.raises(ValueError, match="runtime identities differ"):
        evidence.verify_native_regression(
            tmp_path,
            "Block",
            recipe=dict(top="Block", source_file="Block_RTL/Block.sv", simulator="verilator"),
            seed=7,
            targets=[node],
            scope="TOP.Block",
            clock="clk",
            output="out",
            witness="pending",
            cycle=1,
            require_observation=False,
        )


def test_qualification_is_explicit_and_never_changes_raw_counts():
    signals = {k: SimpleNamespace(signal=SimpleNamespace(width=1)) for k in ("data", "valid", "reset")}
    setup = dict(reset="reset", qualifiers={"data": "valid"})

    def record(value, valid, reset, options=setup):
        rows = {"post_edge": [dict(time=5, values=dict(data=value, valid=valid, reset=reset))]}
        return evidence._survey(
            rows, {"reset"}, {"data", "valid"}, signals, options, dict(inputs=reset, outputs=value, edges=1)
        )

    a, b = record("0", "0", "0"), record("1", "0", "0")
    assert a["outputs"] != b["outputs"] and a["qualified"] == b["qualified"]
    assert a["outside_reset"] != b["outside_reset"]
    for valid in ("1", "x", "z"):
        assert record("0", valid, "0")["qualified"] != record("1", valid, "0")["qualified"]
    a, b = record("0", "1", "1"), record("1", "1", "1")
    assert a["outside_reset"] == b["outside_reset"] and a["outputs"] != b["outputs"]
    for opts in (
        dict(reset="valid"),
        dict(qualifiers={"valid": "valid"}),
        dict(qualifiers={"data": "hidden"}),
    ):
        with pytest.raises(ValueError):
            record("0", "1", "1", opts)


def test_missing_recording_names_the_failed_selection_and_recovery(monkeypatch, tmp_path):
    def missing(*args):
        raise ValueError("No waveforms")

    monkeypatch.setattr(evidence, "_selected_waveform", missing)
    with pytest.raises(ValueError, match="results/full.*waveforms=true.*targeted.*WaveInfo.*test_x"):
        evidence._trace(
            tmp_path,
            "ut_project",
            "Block",
            {"record": {"run": "results/full"}},
            "tests/t.py::test_x",
            "TOP.Block",
            "clk",
            "out",
            "pending",
            1,
            None,
            [],
            False,
        )

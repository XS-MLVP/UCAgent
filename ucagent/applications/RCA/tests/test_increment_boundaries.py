import shutil
import pytest

from rca.campaign import registered, stage
from rca.increments import export
from rca.intervention.contract import write
from rca.plugin import preserve_runs


def staged(tmp_path):
    src = tmp_path / "source"
    for name, text in {
        "Core_RTL/Core.sv": "module Core; endmodule",
        "ut_project/results/old/trace.fst": "original",
        "reports/report.md": "### Issue\nA",
    }.items():
        file = src / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    root = tmp_path / "run"
    stage(src, root, "Core", [src / "reports/report.md"], seed=37)
    job = root / "1/Core"
    task = job / "work/task-1@Core@rca@review"
    shutil.copytree(job / "prepared", task)
    (task / "rca_output/split.json").write_text("{}")
    return src, root, job, task


def test_only_new_evidence_is_exported(tmp_path):
    src, root, job, task = staged(tmp_path)
    registered(root)
    foo = task / "ut_project/results/new/trace.fst"
    foo.parent.mkdir()
    foo.write_bytes(b"second")
    accepted = export(job)
    assert accepted["count"] == 2
    assert export(job, verify=True) == accepted
    with pytest.raises(FileExistsError):
        export(job)
    with pytest.raises(FileExistsError):
        stage(src, root, "Core", [src / "reports/report.md"], seed=37)
    assert not (job / "increment/files/Core_RTL").exists()
    assert (src / "ut_project/results/old/trace.fst").read_text() == "original"
    foo.write_bytes(b"replacement")
    with pytest.raises(ValueError):
        export(job, verify=True)
    assert (job / "increment/files/ut_project/results/new/trace.fst").read_bytes() == b"second"


@pytest.mark.parametrize("operation", ["delete", "replace", "redirect", "new"])
def test_old_run_tree_is_protected(tmp_path, operation):
    src, root, job, task = staged(tmp_path)
    target = src / "ut_project/results/old/trace.fst"
    if operation == "delete":
        target.unlink()
    elif operation == "replace":
        target.write_text("altered")
    elif operation == "redirect":
        target.unlink()
        target.symlink_to(task / "rca_output/split.json")
    else:
        target.with_name("new").write_text("unexpected")
    with pytest.raises(ValueError):
        registered(root)


def test_broken_or_changed_inputs_are_never_incremental(tmp_path):
    _, root, job, task = staged(tmp_path)
    (task / "Core_RTL/Core.sv").write_text("changed")
    with pytest.raises(ValueError, match="overwritten"):
        export(job)
    assert not (job / "increment").exists()
    bad = root / "alias"
    bad.symlink_to(job)
    with pytest.raises(ValueError):
        write(bad / "file.json", {})
    assert not (job / "file.json").exists()


def test_protection_must_be_explicitly_enabled():
    class Config:
        def __init__(self, v):
            self.v = v

        def get_value(self, key, default):
            assert key == "runtime_options.ut_preserve_runs"
            return self.v

    assert preserve_runs(Config(True), {}) == {}
    for bad in (False, 1, "true", None):
        with pytest.raises(ValueError):
            preserve_runs(Config(bad), {})


def test_rtl2spec_reads_only_a_local_copy(tmp_path):
    src, _, job, _ = staged(tmp_path)
    view = job / "prepared/inputs/Core"
    original = src / "Core_RTL/Core.sv"
    assert (view / "rtl2spec.json").is_file()
    assert (view / "Core.sv").samefile(job / "prepared/Core_RTL/Core.sv")
    assert not (view / "Core.sv").samefile(original)
    assert (view / "Core.sv").read_bytes() == original.read_bytes()

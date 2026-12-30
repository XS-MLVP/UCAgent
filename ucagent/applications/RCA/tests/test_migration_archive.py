from hashlib import sha256
import json

import pytest

from rca.claim_review import material, online
from rca.claim_review.full_review import partition, sections
from rca.claim_review.receipts import legacy_finding
from rca.claim_review.delegated import seal


def test_multiple_files_preserve_source_lines(tmp_path):
    docs = tmp_path / "reports"
    docs.mkdir()
    (docs / "a.md").write_text("## report\n### first\nclaim\n## ignored\nend")
    (docs / "b.md").write_text("### second")
    (docs / "b_static_notes.md").write_text(" - <BG-STATIC-01>\nA\n - <BG-STATIC-02>")
    records = dict(sections(tmp_path))
    assert list(records) == ["D01", "D02", "S01", "S02"]
    assert records["D01"] == dict(file="a.md", first=2, last=3, text="### first\nclaim")
    assert records["S02"]["first"] == 3


def test_single_atom_split_across_tests():
    nodes = [f"t{i}" for i in range(8)]
    parts = [dict(claim="one", tests=list(range(1,9)), signals=[], terms=[]),
             dict(claim="two", tests=[], signals=[], terms=[])]
    bundles = partition(parts, nodes, lambda a,t: (b"x"*len(t), {}), limit=2)
    assert [i for i, *_ in bundles] == [[0]]*4 + [[1]]
    assert [n for _,ts,*_ in bundles for n in ts] == nodes
    assert bundles[-1][1] == []


@pytest.mark.parametrize("index", [False, 0, 2, -1, "1"])
def test_invalid_test_indices(index):
    with pytest.raises(ValueError):
        partition([dict(claim="claim", tests=[index], terms=[], signals=[])], ["t"], None)


@pytest.mark.parametrize("status,count,error,changed,ok", [
    ("PASS", 1, "unknown file format", False, True),
    ("FAIL", 1, "unknown file format", False, False),
    ("PASS", 2, "unknown file format", False, False),
    ("PASS", 1, "wrong module", False, False),
    ("PASS", 1, "unknown file format", True, False),
])
def test_source_only_fallback(tmp_path, monkeypatch, status, count, error, changed, ok):
    case = dict(status=status, waveforms=[{"path":"x.fst"}]*count)
    run = dict(record={}, cases=dict(cases={"node":case}))
    def source(*args, waveforms):
        if waveforms:
            raise RuntimeError(error)
        return {"source":"test"}
    revisions = iter(["first", "changed" if changed else "first"])
    monkeypatch.setattr(material, "native_context", source)
    monkeypatch.setattr(material, "waveform_revision", lambda *_: next(revisions))
    if ok:
        value = material.context(tmp_path, "Demo", run, "node")
        assert "wave_gap" in value and "clock_data" not in value
    else:
        with pytest.raises((RuntimeError,ValueError)):
            material.context(tmp_path, "Demo", run, "node")


def test_no_retry_of_accepted_result(tmp_path, monkeypatch):
    calls = []
    def call(path,prompt):
        calls.append(path)
        seal(path/"receipt.json", dict(completed=True,output="msg",prompt=sha256(prompt.encode()).hexdigest()))
    monkeypatch.setattr(online, "verify_run", lambda *_: {"verdict":"open"})
    for _ in range(2):
        online.invoke(tmp_path, "request", call, lambda v:v, ballot=True)
    assert len(calls) == 1
    with pytest.raises(ValueError, match="Altered"):
        online.invoke(tmp_path,"request",call,lambda v:{"verdict":"rtl"},ballot=True)


def test_transport_denial_is_terminal(tmp_path):
    def call(path, prompt):
        seal(path/"receipt.json",dict(status=401))
    with pytest.raises(PermissionError):
        online.invoke(tmp_path, "request", call, None)
    assert not (tmp_path/"2").exists() and not (tmp_path/"sealed.json").exists()


def test_old_eligibility_preserves_part_gaps():
    op = dict(spec_refs=["S1L2"], rtl_refs=[], test_refs=[], verdict="test", transactions=[],
              parts=[dict(i=1,verdict="rtl",refs=["S1L1"])], layers=dict(layer_refs=["S1L3"]))
    out = legacy_finding(op, dict(references={"S1":{"lines":[1]}}))
    assert out["gaps"] == ["bad_ref:S1L2", "test_issue_unsubstantiated","part_support:1","bad_ref:S1L3"]
    assert json.loads(json.dumps(out))["opinion"] == op


def test_resume_incomplete_preserves_first_qualified_attempt(tmp_path, monkeypatch):
    seal(tmp_path / "1/request.json", {"input": "interrupted"})
    monkeypatch.setattr(online, "verify_run", lambda *_: {"verdict": "open"})
    def reply(path, prompt):
        seal(path / "receipt.json", dict(completed=True, output="x", prompt=prompt))
    for _ in range(2):
        online.invoke(tmp_path, "request", reply, lambda x: x, ballot=True)
    assert (tmp_path / "incomplete-1.json").exists()
    assert (tmp_path / "1/request.json").exists()
    assert not (tmp_path / "3").exists()
    target = tmp_path / "result.json"
    target.chmod(0o600)
    target.write_text(json.dumps(dict(online.read(target), dir="3")))
    with pytest.raises(ValueError, match="Altered selection"):
        online.invoke(tmp_path, "request", reply, lambda x: x, ballot=True)


@pytest.mark.parametrize("lost", ["sealed.json", "artifact", "input", "sub"])
def test_completed_batch_never_calls_again(tmp_path, monkeypatch, lost):
    def delegated(run, jobs, execute, **kwargs):
        row = dict(digest=execute("one", "profile", "prompt"), sub="a"*32, profile="profile")
        seal(run / "inputs/one.txt", b"prompt")
        seal(run / "out/one.json", row)
        seal(run / "verified.json", {"one": row})
        return {"one": row}
    def reply(path, prompt):
        seal(path / "receipt.json", dict(completed=True, output="x", prompt=prompt))
    monkeypatch.setattr(online, "verify_managed", lambda *_: None)
    monkeypatch.setattr(online, "verify_run", lambda *_: {})
    req = {"one": ("profile", "prompt", tmp_path, lambda x: x)}
    root = tmp_path / "delegation/abc"
    with pytest.raises(ValueError, match="missing historical batch"):
        online.batch(tmp_path, "abc", req, reply)
    run = root / ("a"*32)
    rows = delegated(run, {}, lambda *_: online.invoke(tmp_path,"prompt",reply,lambda x:x))
    seal(root/"complete.json",dict(stage="abc",run=run.name,rows=rows))
    online.batch(tmp_path,"abc",req,lambda *_:pytest.fail("redraw"))
    path = root / "complete.json"
    run = root / online.read(path)["run"]
    if lost == "sub":
        body = online.read(path)
        body["rows"]["one"]["sub"] = "b"*32
        path.chmod(0o600)
        path.write_text(json.dumps(body))
    else:
        {"sealed.json": tmp_path/"sealed.json", "artifact": run/"out/one.json",
         "input": run/"inputs/one.txt"}[lost].unlink()
    with pytest.raises((ValueError, FileNotFoundError)):
        online.batch(tmp_path, "abc", req, lambda *_: pytest.fail("redraw"))

"""Isolated transport fixtures exercise verification only. They are not online runs."""
from hashlib import sha256
from types import SimpleNamespace

import pytest

from rca.claim_review import receipts as r
from rca.claim_review import online
from rca.evidence_workflows import check_panel


def digest(raw):
    return sha256(raw).hexdigest()


def save(p, obj):
    p.parent.mkdir(exist_ok=True, parents=True)
    data = r.canonical(obj).encode()
    p.write_bytes(data)
    return digest(data)


@pytest.fixture(autouse=True)
def pinned_fixture(monkeypatch):
    context = ["system", "skills", "<environment_context>\n  <cwd>/review</cwd>"]
    monkeypatch.setattr(r, "CONTEXT", tuple(digest(s.encode()) for s in context))
    monkeypatch.setattr(r, "TOOLS", digest(r.canonical([dict(name="message_user")]).encode()))


def transport(folder, prompt, op, name="x", change=None):
    def message(role, text):
        return dict(type="message", role=role, content=[dict(type="input_text", text=text)])
    req = dict(model="deepseek-flash", reasoning={"effort": "max"}, tools=[dict(name="message_user")],
               client_metadata=dict(thread_id=name, session_id=name), prompt_cache_key=name,
               input=[message("developer", "system"), message("developer", "skills"),
                      message("user", "<environment_context>\n  <cwd>/review</cwd>"), message("user", prompt)])
    events = [dict(type="thread.started", thread_id=name),
              dict(type="item.completed", item=dict(type="agent_message", text=r.canonical(op))),
              dict(type="turn.completed")]
    meta = dict(sessions=[name], response_id="resp-" + name, model="deepseek-flash", reported_model="deepseek-flash",
                backend="codex", process="bwrap --unshare-all", effort="max", returned_effort="max",
                prompt=digest(prompt.encode()), output=digest(r.canonical(op).encode()), completed=True, status=200,
                exit_code=0, calls=0, finals=1)
    if change:
        change(req, events, meta)
    meta["request"] = save(folder / "request.json", req)
    save(folder / "events.json", events)
    return save(folder / "receipt.json", meta)


@pytest.mark.parametrize("change", [
    lambda q, e, m: q["input"][0]["content"][0].update(text="prior answer"),
    lambda q, e, m: q["input"][2]["content"][0].update(text="<environment_context>\n  <cwd>/review</cwd>answers"),
    lambda q, e, m: q["client_metadata"].update(thread_id="other"),
    lambda q, e, m: q.update(prompt_cache_key="other"),
    lambda q, e, m: q.update(instructions="prior answer"),
    lambda q, e, m: q["tools"][0].update(description="prior answer"),
    lambda q, e, m: q.update(previous_response_id="old"),
    lambda q, e, m: q.update(conversation="old"),
    lambda q, e, m: q.update(store=True),
    lambda q, e, m: q.update(tools=[dict(name="shell")]),
    lambda q, e, m: q["input"][-1]["content"][0].update(text="other"),
    lambda q, e, m: e.append(dict(type="item.completed", item=dict(type="command_execution"))),
    lambda q, e, m: e.pop(),
    lambda q, e, m: m.update(completed=False),
    lambda q, e, m: m.update(reported_model="different"),
    lambda q, e, m: m.update(returned_effort="low"),
    lambda q, e, m: m.update(output="wrong"),
    lambda q, e, m: m.update(sessions=["other"]),
    lambda q, e, m: m.update(calls=1),
])
def test_transport_rejects_inconsistent_fields(tmp_path, change):
    h = transport(tmp_path, "same", {}, change=change)
    with pytest.raises(ValueError):
        r.verify_run(tmp_path, h, "same", set())


def test_unique_session_and_input(tmp_path):
    h = transport(tmp_path, "same", {})
    seen = set()
    assert r.verify_run(tmp_path, h, "same", seen) == {}
    for prompt, ledger in [("other", set()), ("same", seen)]:
        with pytest.raises(ValueError):
            r.verify_run(tmp_path, h, prompt, ledger)


def drop_stream(req, events, meta):
    events[1:] = [dict(type="turn.failed")]
    meta.update(completed=False, finals=0, exit_code=1)
    del meta["output"]


@pytest.mark.parametrize("ballot", [True, False])
def test_transport_recovery_preserves_first_answer(tmp_path, monkeypatch, ballot):
    for i in range(1, 7):
        transport(tmp_path / str(i), "same", {}, str(i), drop_stream)
    monkeypatch.setattr(online.time, "sleep", lambda _: pytest.fail("sleep on history"))
    def reply(path, prompt):
        assert path.name == "7"
        transport(path, prompt, {"result": "open"}, path.name)
    accepted = online.invoke(tmp_path, "same", reply, dict, ballot=ballot)
    assert accepted == online.invoke(tmp_path, "same", None, dict, ballot=ballot, readonly=True)
    transport(tmp_path / "2", "same", {"result": "test"}, "2")
    with pytest.raises(ValueError, match="Altered selection"):
        online.invoke(tmp_path, "same", None, dict, ballot=ballot, readonly=True)


@pytest.mark.parametrize("change", [
    lambda q, e, m: m.update(status=400),
    lambda q, e, m: m.update(calls=1),
    lambda q, e, m: m.update(reported_model="other"),
    lambda q, e, m: m.update(returned_effort="low"),
    lambda q, e, m: m.update(finals=1),
    lambda q, e, m: e.append(dict(type="turn.completed")),
    lambda q, e, m: q["input"][-1]["content"][0].update(text="other"),
])
def test_unsafe_failure_cannot_extend_budget(tmp_path, change):
    def invalid(q, e, m):
        drop_stream(q, e, m)
        change(q, e, m)
    transport(tmp_path / "1", "same", {}, change=invalid)
    with pytest.raises(ValueError):
        online.invoke(tmp_path, "same", lambda *_: pytest.fail("redraw"), dict, ballot=True)


@pytest.mark.parametrize("ballot,limit", [(True, 4), (False, 5)])
def test_retry_budgets_are_independent(tmp_path, monkeypatch, ballot, limit):
    monkeypatch.setattr(online.time, "sleep", lambda _: None)
    def reject(value):
        raise ValueError("malformed")
    for failure, count in [(drop_stream, r.TRANSPORT_RETRIES + 1), (None, limit)]:
        folder = tmp_path / str(count)
        def reply(path, prompt):
            transport(path, prompt, {}, path.name, failure)
        with pytest.raises(RuntimeError, match="Missing qualified"):
            online.invoke(folder, "same", reply, reject, ballot=ballot)
        assert len(list(folder.glob("*/receipt.json"))) == count


def make(folder, roles):
    packet = dict(unit="Demo", native=[], run_signature="sig", sources={
        "R1": dict(text="R1L1 driver", digest=digest(b"driver")), "S1": dict(text="S1L1 rule", digest=digest(b"rule"))},
        allegation="report", focus=["claim"])
    raw = r.canonical(packet).encode()
    h = digest(raw)
    save(folder / "inputs" / (h + ".json"), packet)
    save(folder / "catalog.json", [dict(dut="Demo", nodes=[], packet=h, count=1, item="D01")])
    locks, third, opinions = {}, {}, []
    for role in roles:
        op = dict(driver="pin", mechanism="established", contract="unspecified", verdict="open",
                  transactions=[], test_refs=[], spec_refs=["S1L1"], rtl_refs=["R1L1"],
                  layers=dict(intent="unresolved", intent_basis="missing", path="unverified", path_basis="none",
                              condition="fire", layer_refs=[]),
                  parts=[dict(i=1, verdict="rtl", reason="scope", refs=["S1L1", "R1L1"])],
                  **dict.fromkeys(["expectation", "observation", "scope", "interface", "cause", "challenge"], "x"))
        vote = dict(gaps=[], opinion=op)
        opinions.append(vote)
        path = folder / "reviews" / role / h
        receipt = transport(path / "1", r.prompt_for(role, raw), op, role)
        (third if role == "c" else locks)[role + "/" + h] = save(
            path / "result.json", dict(receipt=receipt, finding=vote, dir="1"))
    save(folder / "primary.lock.json", locks)
    save(folder / "resolution.lock.json", third)
    save(folder / "sealed.json", [dict(item="D01", packet=h, parts=["open"], verdict="open", opinions=opinions)])
    return h


def test_missing_c(tmp_path):
    make(tmp_path, "ab")
    with pytest.raises(ValueError, match="Incomplete ABC"):
        r.verify_panel(tmp_path)
    assert r.verify_panel(tmp_path, legacy=True)["policy"] == "historical"


def blocked(folder, prompt, name):
    transport(folder, prompt, {}, name)
    meta = online.read(folder / "receipt.json")
    meta.pop("output")
    meta.update(calls=1, finals=0, exit_code=1, tools=["message_user"],
                stderr="unsupported call: exec_command")
    save(folder / "receipt.json", meta)
    save(folder / "events.json", [
        dict(type="thread.started", thread_id=name),
        dict(type="item.completed", item=dict(type="error")), dict(type="turn.started"),
        dict(type="item.completed", item=dict(type="tool_call", id="item_1", tool="exec_command")),
        dict(type="error"), dict(type="turn.failed", error=dict(message="request timed out")),
    ])
    return meta


def test_blocked_review_is_never_a_vote(tmp_path):
    blocked(tmp_path / "1", "old", "one")
    prompt = r.REVIEW_GUARD + "old"
    online.invoke(tmp_path, prompt, lambda p, t: transport(p, t, {}, "two"), dict)
    assert online.read(tmp_path / "sealed.json")["attempt"] == 2
    online.invoke(tmp_path, prompt, None, dict, readonly=True)
    with pytest.raises(ValueError):
        online.invoke(tmp_path, prompt, None, dict, ballot=True)
    with pytest.raises(ValueError):
        online.invoke(tmp_path, r.REVIEW_GUARD + "changed", None, dict, readonly=True)


@pytest.mark.parametrize("change", [dict(output="x"), dict(finals=1), dict(reported_model="other"),
                                    dict(returned_effort="high"), dict(stderr=""), dict(calls=2)])
def test_reject_unproven_block(tmp_path, change):
    meta = blocked(tmp_path, "task", "one")
    with pytest.raises(ValueError):
        r.verify_blocked_review(tmp_path, {**meta, **change}, r.REVIEW_GUARD + "task")


def test_blocked_review_consumes_normal_budget(tmp_path):
    with pytest.raises(RuntimeError, match="Missing qualified"):
        online.invoke(tmp_path, r.REVIEW_GUARD + "task", lambda p, t: blocked(p, t, p.name), dict)
    assert len(list(tmp_path.glob("*/receipt.json"))) == 5


def test_first_recovered_alignment_binds_surplus_attempts(tmp_path):
    folder = tmp_path / "alignment/group_1/reviewer"
    for i in range(1, 4):
        transport(folder / str(i), "task", {"i": i}, str(i))
    online.invoke(folder, "task", None, dict)
    selected = online.read(folder / "sealed.json")
    assert selected["attempt"] == 1 and set(selected["unselected"]) == {"2", "3"}
    online.invoke(folder, "task", None, dict, readonly=True)
    transport(folder / "2", "task", {"i": 4}, "2")
    with pytest.raises(ValueError):
        online.invoke(folder, "task", None, dict, readonly=True)


def test_independent_tally_and_binding(tmp_path):
    folder = tmp_path / "panel"
    h = make(folder, "abc")
    report = r.verify_panel(folder)
    row, = report["items"]
    assert row["legacy"] == ["open"] and row["parts"][0]["result"] == "rtl"
    manifest = dict(binding="token", folder="panel", inputs=report["inputs"],
                    obligations={"ob": [dict(packet=h, i=1, claim="claim")]})
    files = {"spec": b"rule", "demo.sv": b"driver", "report.md": b"report\nother"}
    for path, data in files.items():
        (tmp_path / path).write_bytes(data)
    binding = dict(spec_path="spec", spec_line=1, sources=["report.md#1"], cases=[])
    facts = dict(dut="Demo", files={k: dict(sha256=digest(v)) for k,v in files.items()},
                 plan=dict(bindings={"ob": binding}, documents=["report.md"], rtl=["demo.sv"]))
    assert r.verify_binding(tmp_path, facts, manifest, "token") == report
    for field, changed in (("spec_line",2), ("sources",["report.md#2"]), ("sources",["report.md#1","report.md#2"])):
        old = binding[field]
        binding[field] = changed
        with pytest.raises(ValueError):
            r.verify_binding(tmp_path, facts, manifest, "token")
        binding[field] = old
    (tmp_path / "spec").write_bytes(b"rewritten")
    with pytest.raises(ValueError, match="Changed bound source"):
        r.verify_binding(tmp_path, facts, manifest, "token")
    (tmp_path / "spec").write_bytes(files["spec"])
    for key, value in (("inputs", "x"), ("binding", "other"), ("obligations", {})):
        with pytest.raises(ValueError):
            r.verify_binding(tmp_path, facts, {**manifest, key: value}, "token")
    facts["plan"]["bindings"]["ob"]["cases"] = ["case"]
    facts["cases"] = {"case": dict(original_signature="other", nodeid="t")}
    with pytest.raises(ValueError, match="signed CASE"):
        r.verify_binding(tmp_path, facts, manifest, "token")


def test_missing_managed_binding(tmp_path):
    cfg = SimpleNamespace(get_value={"runtime_options.agent_mode": "multi"}.get)
    with pytest.raises(ValueError, match="Missing operator"):
        check_panel(tmp_path, {}, cfg)


def test_changed_manifest_rejected_before_verification(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    pinned = save(manifest, {"binding": "original"})
    cfg = SimpleNamespace(get_value={"runtime_options.agent_mode": "multi",
                                     "runtime_options.ut_panel_binding": manifest.name,
                                     "runtime_options.ut_panel_digest": pinned,
                                     "runtime_options.ut_evidence_binding": "token"}.get)
    calls = []
    monkeypatch.setattr(r, "verify_binding", lambda w, v, m, t: calls.append((m, t)))
    check_panel(tmp_path, {}, cfg)
    assert calls == [({"binding": "original"}, "token")]
    save(manifest, {"binding": "replacement"})
    with pytest.raises(ValueError, match="manifest changed"):
        check_panel(tmp_path, {}, cfg)
    assert len(calls) == 1


@pytest.mark.parametrize("path", ["../manifest.json", ".ucagent/manifest.json", "record.txt"])
def test_manifest_path_is_local(tmp_path, path):
    from rca.evidence_workflows import panel_bytes
    with pytest.raises(ValueError):
        panel_bytes(tmp_path, path)

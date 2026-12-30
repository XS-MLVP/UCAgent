import pytest

from rca.intervention.compare import adjudicate, group_impact, observation
from rca.intervention.contract import FIELDS, freeze, patch, write
from rca.validation import failure_outcome


def test_minimal(tmp_path):
    for root in ("a", "b"):
        top = tmp_path / root / "D_RTL/D.sv"
        top.parent.mkdir(parents=True)
        top.write_text("module D(input x, y, output z);\n  assign z = x;\nendmodule\n")
        (top.parents[1] / "test.py").write_text("assert True")
    original = top.read_text()
    choice = dict(line=2, driver="z", condition="x & y")

    def check():
        return patch(tmp_path / "a", tmp_path / "b", choice, "D")

    for expr in ["x", "1", "0", "1'b0", "x; assert(y)", "x /* y */", "x & undefined", "`include"]:
        choice["condition"] = expr
        top.write_text(original.replace("= x;", f"= {expr};"))
        with pytest.raises(ValueError):
            check()
    for expr in ["x ^ x", "x | ~x", "(x & y) | (x & ~y)", "y", "x | z", "x()", "x(x)", "x &"]:
        choice["condition"] = expr
        top.write_text(original.replace("= x;", f"= {expr};"))
        with pytest.raises(ValueError):
            check()
    choice["condition"] = "x & y"
    top.write_text(original.replace("= x;", "= x | y;"))
    with pytest.raises(ValueError, match="differs from prediction"):
        check()
    top.write_text(original.replace("= x;", "= x & y;"))
    assert "+  assign z = x & y;" in check()
    choice["line"] = 1
    with pytest.raises(ValueError):
        check()
    choice["line"] = 2
    (top.parents[1] / "test.py").write_text("pass")
    with pytest.raises(ValueError):
        check()


def test_prediction(tmp_path):
    a = dict(
        id="A", line=5, expected=0, witness_expected=0, other_failures="unchanged", **{k: k for k in FIELDS}
    )
    b = dict(a, id="B", hypothesis="another", line=6, witness_expected=1)
    scope = dict(schema=dict(candidates=[a]), probe_only=True, before=1)
    plan = dict(candidates=[a, b])
    path = tmp_path / "plan"
    write(path, freeze(scope, plan, {}))
    with pytest.raises(FileExistsError):
        write(path, plan)
    for changes in [
        dict(line=5),
        dict(expected=1),
        dict(expected=False),
        dict(falsifier=""),
        dict(witness_expected=3),
        dict(witness_expected=0),
        dict(hypothesis=a["hypothesis"]),
    ]:
        with pytest.raises(ValueError):
            freeze(scope, dict(candidates=[a, dict(b, **changes)]), {})
    with pytest.raises(ValueError):
        freeze(dict(scope, probe_only=False), plan, {})


def failed(line, exc="AssertionError"):
    return failure_outcome([[exc + ": bad"], ["t.py", str(line)], []], f"t.py:{line}: {exc}")


PASS = dict(status="passed", detail="", role="native")


def run(status, witness, *, output=0, control=PASS, stimulus="same"):
    cases = dict(t=dict(status, role="native"), c=control, u=dict(failed(4), role="native"))
    waves = dict(
        t=dict(inputs=stimulus, outputs=output, sample=dict(q=output, reg=witness)),
        c=dict(inputs="1", outputs="1"),
    )
    return dict(
        environment="env", full=dict(cases=cases, waves=waves), targeted=dict(cases=cases, waves=waves)
    )


def compare(new):
    scope = dict(
        probe_only=True,
        target="t",
        controls=["c"],
        signal="q",
        witness="reg",
        witness_before=1,
        failures=dict(t=[["AssertionError: bad"], ["t.py", "1"], []], u=[]),
    )
    choice = dict(id="A", expected=0, witness_expected=0, other_failures="unchanged")
    return observation(scope, choice, run(failed(1), 1, output=1), new)


def test_no_probe_admission():
    row = compare(run(PASS, 0))
    assert row["outcome"] == "mechanism_supported" and not row["confirmation_eligible"]
    assert not any(stage["confirmation_eligible"] for stage in row["stages"].values())
    assert row["validation"] != "regression_confirmed"
    assert all(stage["status"] != "regression_confirmed" for stage in row["stages"].values())
    assert compare(run(PASS, 1))["outcome"] == "symptom_masked"
    assert compare(run(PASS, None))["outcome"] == "invalid_experiment"
    assert compare(run(PASS, 0, stimulus="changed"))["outcome"] == "invalid_experiment"
    assert compare(run(failed(1), 0, output=1))["outcome"] == "mechanism_refuted"
    assert compare(run(failed(1), 1, output=1))["outcome"] == "inconclusive"
    with pytest.raises(ValueError):
        compare(dict(run(PASS, 0), environment="other"))
    missing = run(PASS, 0)
    del missing["full"]["cases"]["c"]
    with pytest.raises(ValueError):
        compare(missing)


def test_regression_and_migration():
    row = compare(run(PASS, 0, control=dict(failed(2), role="native")))
    assert row["outcome"] == "regression_detected"
    assert row["stages"]["full"]["control_regressions"] == ["c"]
    moved = compare(run(failed(2, "TimeoutError"), 0))
    assert moved["matrix"]["t"] == "moved_to_timeout" and moved["outcome"] == "inconclusive"


def test_challenge():
    rows = [dict(compare(run(PASS, 0)), id=k, patch_sha256=k) for k in "AB"]
    review = dict(
        reviews=[
            dict(
                id=k,
                patch_sha256=k,
                verdict="alternative",
                evidence="line",
                counterexample="other",
                limitations="open",
            )
            for k in "AB"
        ]
    )
    assert adjudicate(rows, review, ["p"], "q")[0]["reviewed_outcome"] == "inconclusive"
    with pytest.raises(ValueError):
        adjudicate(rows, review, ["p"], "p")
    review["reviews"][1]["patch_sha256"] = "A"
    with pytest.raises(ValueError):
        adjudicate(rows, review, ["p"], "q")


def test_shared_report_is_one_failure():
    archive = dict(
        panel=dict(items=[dict(item=k, parts=[{}]) for k in "AB"]),
        roots=[dict(members={"A-1": "rtl", "B-1": "rtl"}, status="open")],
        alignment={},
        investigation={},
        runs=dict(rows={"t": {}, "u": {}}),
    )
    catalog = dict(members={k + "-1": dict(nodes=["t"]) for k in "AB"})
    rows = [dict(id="A", matrix=dict(t="recovered", u="recovered"), reviewed_outcome="mechanism_supported")]
    (group,) = group_impact(archive, catalog, rows)
    assert group["grouping_review"] == "single_failure"
    catalog["members"]["B-1"]["nodes"] = ["u"]
    (group,) = group_impact(archive, catalog, rows)
    assert group["grouping_review"] == "review_shared_mechanism" and group["root_status"] == "open"


def test_history_keeps_invalid_payload_differences():
    from rca.intervention.native import historical_difference
    from rca.validation import fingerprint

    def trace(valid=0, bits=0, stimulus=0):
        delta = dict(
            reset=[[0, 1], [1, 0]],
            port_resp_valid=[[0, valid]],
            port_resp_bits_data=[[0, bits]],
            request=[[0, stimulus]],
        )
        body = dict(
            schema=1,
            times=[1, 3],
            edges=2,
            start=0,
            scope="D",
            clock="clock",
            wave_sha256="x",
            widths={k: 1 for k in delta},
            io_delta=delta,
            directions={k: ("Output" if k.startswith("port") else "Input") for k in delta},
        )
        return dict(body, context_sha256=fingerprint(body))

    assert historical_difference(trace(), trace())["exact"]
    assert historical_difference(trace(), trace(bits=1))["differences"]["invalid_payload"]
    with pytest.raises(ValueError):
        historical_difference(trace(valid=1), trace(valid=1, bits=1))
    with pytest.raises(ValueError):
        historical_difference(trace(), trace(stimulus=1))


def test_native_readback(tmp_path):
    import json
    from hashlib import sha256
    from rca.intervention.native import session

    task = tmp_path / "work/task-1@D"
    write(
        task / ".ucagent/runtime_config.json", dict(launch_context=dict(workflow_ref="rca-inquiry:predict"))
    )
    for k, v in [("start", 1), ("end", 2), ("run.exit", 0)]:
        write(tmp_path / k, v)
    events = [
        dict(type="session_meta", payload=dict(id="x", cwd=str(task), model_provider="ucagent")),
        dict(
            type="turn_context",
            payload=dict(model="deepseek-flash", effort="max", cwd=str(task), turn_id="t"),
        ),
    ]
    (tmp_path / "run.log").write_text("done")
    output = task / "evidence/plan.json"
    output.parent.mkdir()
    output.write_text("{}")
    info = f"SHA256: {sha256(b'').hexdigest()} -> {sha256(b'{}').hexdigest()}"
    for name, args, answer in [
        ("ReadTextFile", dict(path="claim.json"), "{}"),
        ("EditTextFile", dict(path="evidence/plan.json", content="{}"), info),
        ("Complete", {}, "complete: true\ncheck_pass: true\n"),
    ]:
        events.extend(
            [
                dict(
                    type="response_item",
                    payload=dict(
                        type="function_call",
                        name=name,
                        call_id=name,
                        namespace="mcp__ucagent_sample",
                        arguments=json.dumps(args),
                    ),
                ),
                dict(
                    type="response_item",
                    payload=dict(type="function_call_output", call_id=name, output=answer),
                ),
            ]
        )
    events.extend(
        [
            dict(
                type="token_usage_record",
                payload=dict(
                    thread_id="x",
                    session_id="x",
                    turn_id="t",
                    response_id="r",
                    model="deepseek-flash",
                    thread_token_usage=dict(total_tokens=7),
                ),
            ),
            dict(
                type="event_msg",
                payload=dict(type="token_count", info=dict(total_token_usage=dict(total_tokens=7))),
            ),
            dict(type="event_msg", payload=dict(type="task_complete")),
        ]
    )
    events[0]["timestamp"] = "1970-01-01T00:00:01+00:00"
    events[-1]["timestamp"] = "1970-01-01T00:00:02+00:00"
    log = tmp_path / "codex/sessions/rollout-x.jsonl"
    log.parent.mkdir(parents=True)

    def check():
        log.write_text("".join(json.dumps(e) + "\n" for e in events))
        return session(tmp_path, "predict")

    assert check()[1]["session"] == "x"
    (tmp_path / "run.log").write_text("unexpected status 403 Forbidden")
    with pytest.raises(ValueError, match="403"):
        check()
    (tmp_path / "run.log").write_text("done")
    output.write_text('{"changed":true}')
    with pytest.raises(ValueError, match="reproduce"):
        check()
    output.write_text("{}")
    for event, key, value in [
        (events[-1], "timestamp", "1970-01-01T00:00:04+00:00"),
        (events[-1]["payload"], "type", "turn_aborted"),
        (events[-4]["payload"], "output", "complete: false"),
        (events[-3]["payload"], "model", "different"),
        (events[-3]["payload"], "thread_id", "other"),
        (events[-3]["payload"], "thread_token_usage", dict(total_tokens=0)),
        (events[5]["payload"], "output", "ok"),
        (events[4]["payload"], "arguments", '{"path":"wrong"}'),
    ]:
        initial = event[key]
        event[key] = value
        with pytest.raises(ValueError):
            check()
        event[key] = initial
    events[1]["payload"]["effort"] = "high"
    with pytest.raises(ValueError):
        check()
    events[1]["payload"]["effort"] = "max"
    events[2]["payload"]["namespace"] = "other"
    with pytest.raises(ValueError):
        check()
    events[2]["payload"]["namespace"] = "mcp__ucagent_sample"
    events.pop(-4)
    with pytest.raises(ValueError):
        check()

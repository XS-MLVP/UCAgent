"""Audit completed official Master/Super/Sub tasks and file-bound evidence.
No manager, model backend or business tool is started by this module.
"""

from ..runtime import receipt_context
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import re

from .archive import digest, read, require
from .contract import inventory, write
from .group_index import STAGES, previous_group, rebuild
from .reporting import verify_model_usage
from ..claim_review.active import resolution
from ..validation import fingerprint


def events(log, task):
    data = [json.loads(line) for line in log.read_text().splitlines()]
    (meta,) = [r["payload"] for r in data if r["type"] == "session_meta"]
    require(meta["id"] in log.name and meta["cwd"] == str(task), "Detached session")
    verify_model_usage(data, meta)
    calls, results = {}, {}
    prompts = []
    for event in data:
        x = event["payload"]
        kind = x.get("type")
        if kind == "message" and x.get("role") == "user":
            raw = "".join(v.get("text", "") for v in x["content"])
            if raw.startswith("[System]"):
                prompts.append(raw)
        if kind == "function_call":
            require(
                x.get("namespace", "").startswith("mcp__ucagent_") and x["call_id"] not in calls,
                "Unregistered caller",
            )
            calls[x["call_id"]] = dict(tool=x["name"], args=json.loads(x["arguments"]), at=event["timestamp"])
        if kind == "function_call_output":
            require(x["call_id"] in calls and x["call_id"] not in results, "Detached response")
            output = x["output"]
            results[x["call_id"]] = (
                output if isinstance(output, str) else "".join(v["text"] for v in output[1:])
            )
        require(kind not in ("custom_tool_call", "local_shell_call"), "Out-of-band tool")
    require(set(calls) == set(results) and prompts, "Incomplete tool history")
    joined = [(v["tool"], v["args"], results[k]) for k, v in calls.items()]
    usage = [x["payload"]["thread_token_usage"] for x in data if x["type"] == "token_usage_record"][-1]
    summary = dict(
        id=meta["id"],
        log=digest(log),
        model="deepseek-flash",
        effort="max",
        prompt_chars=[len(x) for x in prompts],
        usage=usage,
        start=data[0]["timestamp"],
        end=data[-1]["timestamp"],
        tools=dict(Counter(v[0] for v in joined)),
        reads=[
            args["path"] for name, args, resp in joined if name == "ReadTextFile" and "[ERROR]" not in resp
        ],
        terminal_events=[
            v["payload"]["type"]
            for v in data
            if v["type"] == "event_msg"
            and v["payload"].get("type") in ("task_complete", "turn_aborted", "error")
        ],
    )
    require(
        max(summary["prompt_chars"]) < 1048576
        and not any('"clock_data":' in p or '"io_delta":' in p for p in prompts),
        "Inline evidence payload or oversized request",
    )
    return summary, joined


def parse_reply(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {}


def detect_tools(calls):
    rows = []
    for tool, args, raw in calls:
        reply = parse_reply(raw)
        entry = dict(tool=tool)
        if tool in ("SearchText", "ReadTextFile", "GetFileInfo", "PathList", "FindFiles"):
            entry["path"] = args.get("path", args.get("directory", ""))
        if tool in ("EditTextFile", "ReplaceStringInFile"):
            entry["path"] = args.get("path")
        if tool in (
            "RunToffee",
            "WaveInfo",
            "UTProject",
            "RTL2SpecCommand",
            "ReadDVSpec",
            "ReviewUTCase",
            "CoverageInfo",
        ):
            entry.update(
                request=args,
                ok=reply.get("ok"),
                run=reply.get("run"),
                error_code=reply.get("error_code"),
                samples=len(reply.get("timeline", [])),
            )
        if "truncated…" in raw:
            entry["truncated"] = True
        if raw.startswith(("[ERROR]", "Error executing tool")):
            entry["error"] = raw[:180]
        rows.append(entry)
    return rows


def tool_access(role, report, calls, task):
    from ..indexed import check

    name = f"rca_output/{role}.json"
    require({"claim.json", "evidence/map.tsv"} <= set(report["reads"]), "Missing input or index read")
    edits = [(i, a, t) for i, (tool, a, t) in enumerate(calls) if tool == "EditTextFile"]
    require(edits and all(a.get("path") == name for _, a, t in edits), "Unexpected write scope")
    require(digest(task / name) in edits[-1][2], "Detached final edit")
    acceptance = check(task, role)
    passed = [
        i
        for i, (tool, _, raw) in enumerate(calls)
        if tool == "Check" and parse_reply(raw).get("check_pass") is True
    ]
    require(passed and passed[-1] > edits[-1][0], "Missing post-write check")
    inputs = set(report["reads"])
    if role == "investigate":
        require("rca_output/panel.json" in inputs, "Initial hypotheses were not handed off")
    if role in ("counter", "merge"):
        require("rca_output/investigate.json" in inputs, "Missing investigative evidence")
        forbidden = {
            "rca_output/panel.json",
            "rca_output/" + ("counter" if role == "merge" else "merge") + ".json",
        }
        require(not forbidden.intersection(inputs), "Review is not independent")
        for op, a, out in calls:
            if op == "SearchText":
                require(not any(path + ":" in out for path in forbidden), "Prior opinion read by search")
    require(
        calls[-1][0] == "SubmitTaskResult" and parse_reply(calls[-1][2]).get("submitted") is True,
        "No accepted SubmitTaskResult",
    )
    report.update(
        check=acceptance, artifact=name, artifact_sha256=digest(task / name), tool_events=detect_tools(calls)
    )


def numeric_reply(task, dut, row, args, body):
    """Verify serialized reply boundaries with the archived FST. No MCP invocation or execution."""
    from toffee_ut.waveforms.query import read_waveform_capture
    from toffee_ut.simulation.waveform import WaveArgs

    run = row["run"]
    path = task / "ut_project" / row["path"]
    require(
        args["test_case_name"] == row["node"]
        and args.get("run") in (None, run)
        and digest(path) == row["waveform"],
        "Window does not belong to recorded DUT",
    )
    # This is the same offline decoder used by the application's evidence checker.
    values = read_waveform_capture(path, WaveArgs.model_validate(args), cache_metadata=False)
    require("timeline" in values, "Catalog does not contain a numeric window")
    replay = dict(
        ok=True,
        dut=dut,
        project="ut_project",
        run=run,
        waveform=row["path"],
        test_case_name=row["node"],
        **values,
        nodeid=row["node"],
    )
    if args.get("at_time") is not None:
        found = re.search(r'"observation_id":\s*"([^"]+)"', body)
        require(found, "Unbound WaveInfo cursor")
        replay.update(observation_id=found[1], at_time=args["at_time"])
    marker = re.search(r"…(\d+) chars truncated…", body)
    if marker:
        left, right = body[: marker.start()], body[marker.end() :]
        text = json.dumps(replay, ensure_ascii=False, indent=2)
        require(
            text.startswith(left)
            and text.endswith(right)
            and len(text) == len(left) + len(right) + int(marker[1]),
            "Clipped response not reproducible",
        )
    else:
        require(parse_reply(body) == replay, "Changed numeric window")
    require(digest(path) == row["waveform"], "Waveform changed during replay")
    return replay, bool(marker)


def validate_dynamics(task, calls):
    """Attribute only new, committed, run-bound DUT evidence; count catalogs separately."""
    from toffee_ut.simulation.pytest_runner import archived_run
    from toffee_ut.simulation.build_receipts import (
        identities_match_run,
        selected_wrapper,
    )
    from toffee_ut.workspace.layout import project_layout
    from .native import capture

    runtime = receipt_context(task)
    dut = runtime["DUT"]
    layout = project_layout(task, dut)
    attempts = []
    physical = {}
    observations = []
    for name, args, body in calls:
        if name not in (
            "RunToffee",
            "UTProject",
            "WaveInfo",
            "RTL2SpecCommand",
            "ReviewUTCase",
            "CoverageInfo",
        ):
            continue
        response = parse_reply(body)
        attempts.append(dict(tool=name, ok=response.get("ok") is True, error=response.get("error_code")))
        if name == "UTProject":
            require(args["action"] == "runs", "Unexpected project mutation")
        if name == "RunToffee":
            require(len(args["targets"]) == 1 and not args.get("refresh"), "Unregistered full run")
            if not response.get("ok"):
                continue
            path = response["run"]
            verified = archived_run(task, "ut_project", path)
            rec = verified["record"]
            (node,) = args["targets"]
            case = verified["cases"]["cases"][node]
            require(
                not rec["full_selection"]
                and rec["selection"]["targets"] == [node]
                and case["declared_native_seed"] == rec["seed"] == runtime["runtime_options"]["ut_run_seed"]
                and not case["selftest"]
                and len(case["native_duts"]) == 1
                and identities_match_run(case["native_duts"], verified, selected_wrapper(layout)),
                "DUT identity, case or seed drift",
            )
            require(response["tests"] == {case["status"]: 1}, "Outcome drift")
            relative, ctx = capture(task, dut, verified, node)
            physical[path] = dict(
                run=path,
                node=node,
                status=case["status"],
                seed=rec["seed"],
                receipt=digest(task / "ut_project" / path / "receipt.json"),
                path=relative,
                waveform=ctx["wave_sha256"],
                cycles=ctx["edges"],
            )
        if name == "WaveInfo" and '"timeline":' in body and args.get("signal_groups"):
            selected_run = args.get("run") or next(reversed(physical))
            record = physical[selected_run]
            response, clipped = numeric_reply(task, dut, record, args, body)
            attempts[-1].update(ok=True, replayed=True, clipped=clipped)
            require(
                record["node"] == response["test_case_name"]
                and record["path"] == response["waveform"]
                and args["test_case_name"] == record["node"],
                "Different WaveInfo observation",
            )
            require(
                response["begin_time"] == args["begin_time"] and response["end_time"] == args["end_time"],
                "Unbound signal window",
            )
            values = response["timeline"]
            require(
                values and all(args["begin_time"] <= r["time"] < args["end_time"] for r in values),
                "Outside window",
            )
            observations.append(
                dict(
                    run=response["run"],
                    signals=response["signal_groups"],
                    model_view_clipped=clipped,
                    full_source="verified_fst",
                    begin=response["begin_time"],
                    end=response["end_time"],
                    timeline=values,
                )
            )
    require(
        {p.parent.name for p in (task / "ut_project/results").glob("*/receipt.json")}
        == {Path(name).name for name in physical},
        "Unattributed execution",
    )
    for row in physical.values():
        f = task / "ut_project" / row["path"]
        require(digest(f) == row["waveform"], "Wave drift")
    return dict(calls=attempts, runs=physical, numeric_windows=observations)


def cited_rows(role, value, members):
    """Return deterministic locators, not model-provided quotations or provenance."""

    def links():
        if role == "panel":
            for member, item in value["parts"].items():
                yield "panel", member, item["refs"]
        elif role == "investigate":
            for member, cites in value["refs"].items():
                yield "investigate", member, cites
        else:
            for axis, field in value["axes"].items():
                for member, cites in field["refs"].items():
                    yield axis, member, cites

    rows = []
    for axis, member, refs in links():
        material = members[member]
        for ref in refs:
            body = material["lines"].get(ref)
            require(body and body.strip(), f"Missing {member}/{ref}")
            rows.append(
                dict(
                    scope=axis,
                    member=member,
                    packet=material["packet"],
                    ref=ref,
                    line_sha256=sha256(body.encode()).hexdigest(),
                )
            )
    return rows


def verify(job, work):
    (task,) = (job / "work").glob("task-*@*")
    cfg = receipt_context(task)
    info = read(task / ".ucagent/ucagent_info.json")
    require(
        read(job / "run.exit") == 0
        and info["all_completed"] is True
        and cfg["runtime_options"]["agent_mode"] == "multi"
        and cfg["launch_context"]["workflow_ref"] in {"rca:group", "rca-native:group"},
        "Workflow not accepted",
    )
    inputs = read(job / "input.json")
    require(
        inputs == inventory(job / "prepared") and all(digest(task / k) == h for k, h in inputs.items()),
        "Changed read-only material",
    )
    prior = read(job / "origin.json")
    group, originals, members, legacy = previous_group(work, prior["group"])
    require(
        legacy == prior["legacy"]
        and fingerprint(group) == prior["group_sha256"]
        and rebuild(task) == originals
        and digest(work / "inputs.lock") == prior["source_lock"],
        "Changed group or packet",
    )
    registry = read(task / "claim.json")
    require(set(registry["members"]) == set(members), "Different scope")
    sessions = {}
    for f in (job / "codex/sessions").rglob("*.jsonl"):
        summary, calls = events(f, task)
        require(summary["id"] not in sessions, "Session alias")
        sessions[summary["id"]] = (summary, calls)
    session_home = task / ".ucagent/sessions"
    (supervisor,) = session_home.glob("*/super/session.json")
    manager, commands = sessions[read(supervisor)["session_id"]]
    # Only a native accepted plan can identify a stage task. Rejected proposals
    # cannot be converted into credits by a file appearing in the output folder.
    assignments = {}
    for name, params, reply in commands:
        if name != "SubAgentTool":
            continue
        require(
            params["scope"] == "stage" and len(params["tasks"]) == 1 and params.get("planning_token"),
            "Native stage delegation required",
        )
        (spec,) = params["tasks"]
        profile = spec["profile"]
        require(profile in STAGES, "Unregistered role")
        plan_id = params["plan_id"]
        plan = parse_reply(reply).get("plans", {}).get(plan_id)
        if not plan and "truncated…" not in reply:
            continue
        require(plan_id in reply and profile in reply, "Missing delegated plan")
        assignments[profile] = dict(
            plan_id=plan_id,
            profile=profile,
            inputs=spec["inputs"],
            outputs=spec["outputs"],
            instruction=spec["instruction"],
        )
    require(set(assignments) == set(STAGES), "Incomplete native plan")
    roles = {}
    for index, role in enumerate(STAGES, 1):
        key = f"stage-{index:03d}-{role}-sub-001"
        (file,) = (supervisor.parent.parent / key).glob("*/session.json")
        summary, calls = sessions[read(file)["session_id"]]
        require(assignments[role]["outputs"] == [f"rca_output/{role}.json"], "Plan output mismatch")
        tool_access(role, summary, calls, task)
        if role == "investigate":
            dynamics = validate_dynamics(task, calls)
        roles[role] = summary
    require(len({manager["id"], *(r["id"] for r in roles.values())}) == 5, "Repeated session")
    results = {r: read(task / f"rca_output/{r}.json") for r in STAGES}
    for key, v in roles.items():
        v["bound_refs"] = cited_rows(key, results[key], members)
        require(len(v["bound_refs"]) == v["check"]["references"], "Call and provenance disagree")
    pair = [results["counter"], results["merge"]]
    axes = {k: [v["axes"][k]["match"] for v in pair] for k in registry["axes"]}
    comparison = resolution(*(dict(v, binding=fingerprint(registry)) for v in pair))
    manager["tool_events"] = detect_tools(commands)
    usage = Counter()
    for summary in [manager, *roles.values()]:
        usage.update(summary["usage"])
    return dict(
        workflow=cfg["launch_context"]["workflow_ref"],
        prior=prior,
        stages=roles,
        supervisor=manager,
        plans=assignments,
        actual=results,
        axes=axes,
        status=comparison,
        observation=dynamics,
        usage=dict(usage),
        scope="increment_only",
        confirmation_eligible=False,
        prior_decision_unchanged=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = verify(args.job.resolve(), args.source.resolve())
    out = args.job / "independent-review.json"
    if not args.verify:
        write(out, result)
    require(read(out) == result, "Changed group audit")
    print(result["axes"], result["status"])

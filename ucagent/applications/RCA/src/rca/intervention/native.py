"""Read existing UCAgent tasks only. Never execute tools from a model response."""

from ..runtime import receipt_context
from datetime import datetime
from pathlib import Path
import json
import re

from ..delta import inventory
from ..validation import fingerprint
from .archive import digest, read, require
from .signals import selected, hdl, extend, registered_selection

REGISTRATION = "ut_project/results/input_inventory.json"


def check_inventory(original, current, inputs, dut):
    """An isolated UTProject inspection may rebind only the candidate's registered top."""
    top = f"{dut}_RTL/{dut}.sv"
    registered = original["rtl"]
    require(
        top in registered and original["dut"] == dut and original["project"] == "ut_project",
        "Different registered DUT",
    )
    require(
        all(inputs.get(k) == v for k, v in registered.items() if k != top), "Changed registered dependency"
    )
    require(
        all(inputs.get(k) == v for k, v in original["documents"].items()), "Changed registered specification"
    )
    expected = dict(original, rtl={**registered, top: inputs[top]})
    require(current == expected, "UTProject changed more than the registered RTL")


def _check_write(task, job, mode, calls, outputs):
    """Bind the only accepted write to the actual tool arguments and returned digests."""
    tool = "ReplaceStringInFile" if mode == "edit" else "EditTextFile"
    target = {"predict": "evidence/plan.json", "challenge": "evidence/review.json"}.get(mode)
    if mode == "edit":
        dut = read(job / "prepared/claim.json")["dut"]
        target = f"candidate/{dut}.sv"
    changes = [(args, outputs[k]) for k, (name, args) in calls.items() if name == tool]
    require(changes and (mode == "edit" or len(changes) == 1), "Expected one native write")
    args, response = changes[-1]
    if changes[:-1]:
        # The native stale-read precondition is checked before writing. Require a
        # byte-identical request apart from the corrected digest, never a second edit.
        initial = digest(job / "prepared" / target)

        def intent(req):
            return {k: v for k, v in req.items() if k != "expected_sha256"}

        for rejected, reply in changes[:-1]:
            old_sha = rejected.get("expected_sha256", "")
            require(
                re.fullmatch(r"[0-9a-f]{64}", old_sha)
                and old_sha != initial
                and args.get("expected_sha256") == initial
                and intent(rejected) == intent(args)
                and reply.strip()
                == f"[ERROR] File {target} changed after it was read. Expected SHA256 {old_sha}, current SHA256 {initial}. Read it again and retry.",
                "More than one write or unverified rejected attempt",
            )
    require(args.get("path") == target and "[ERROR]" not in response, "Wrong native write")
    current = (task / target).read_bytes()
    if mode == "edit":
        source = job / "prepared" / target
        old, new = args["old_string"].encode(), args["new_string"].encode()
        prior = source.read_bytes()
        require(
            old
            and prior.count(old) == 1
            and prior.replace(old, new) == current
            and args.get("expected_sha256", digest(source)) == digest(source),
            "Native replacement does not reproduce RTL",
        )
        before = digest(source)
    else:
        require(
            not (job / "prepared" / target).exists() and args["content"].encode() == current,
            "Native write does not reproduce artifact",
        )
        from hashlib import sha256

        before = sha256(b"").hexdigest()
    require(f"SHA256: {before} -> {digest(task / target)}" in response, "Native write receipt mismatch")


def complete_tool_output(task, name, args, short):
    """Use the native event only when Codex clipped the same call's serialized response."""
    marker = re.search(r"…(\d+) chars truncated…", short)
    if marker is None or name not in ("RunToffee", "UTProject", "BuildToffeeDUT"):
        return short
    (log,) = (task / ".ucagent/sessions").glob("*/single/stdout.log")
    matches = []
    for line in log.read_text().splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        item = event.get("item", {})
        if (
            event["type"] == "item.completed"
            and item.get("status") == "completed"
            and item.get("tool") == name
            and item.get("arguments") == args
        ):
            body = "".join(v["text"] for v in item["result"]["content"])
            left, right = short[: marker.start()], short[marker.end() :]
            if (
                body.startswith(left)
                and body.endswith(right)
                and len(body) == len(left) + len(right) + int(marker[1])
            ):
                matches.append(body)
    require(len(matches) == 1, "No unique binding for clipped native result")
    return matches[0]


def executed_requests(physical, failed):
    """Distinguish one rejected RunToffee timeout from a real run, which must remain visible."""
    accepted = []
    for i, (tool, args, reply) in enumerate(physical):
        if tool == "RunToffee" and reply.startswith("Error executing tool RunToffee:"):
            timeout = args.get("timeout")
            require(
                type(timeout) is int
                and timeout > 3600
                and "1 validation error for RunToffeeArguments\ntimeout\n" in reply
                and f"[type=less_than_equal, input_value={timeout}, input_type=int]" in reply
                and "less than or equal to 3600" in reply
                and i + 1 < len(physical),
                "Unverified run rejection",
            )
            next_tool, corrected, _ = physical[i + 1]
            require(
                next_tool == tool
                and 0 <= corrected.get("timeout", 0) <= 3600
                and {k: v for k, v in args.items() if k != "timeout"}
                == {k: v for k, v in corrected.items() if k != "timeout"},
                "Run selection changed following rejection",
            )
            failed.append(tool)
        else:
            accepted.append((tool, args, reply))
    return accepted


def session(job, mode):
    from .termination import termination

    status = termination(job)
    (task,) = (job / "work").glob("task-*@*")
    cfg = receipt_context(task)
    require(
        cfg["launch_context"]["workflow_ref"] in {"rca:" + mode, "rca-inquiry:" + mode}
        and (type(status["exit_code"]) is int and status["exit_code"] == 0 or "worker_completion" in status),
        "Incomplete task",
    )
    (log,) = (job / "codex/sessions").rglob("*.jsonl")
    events = [json.loads(line) for line in log.read_text().splitlines()]
    (meta,) = [e["payload"] for e in events if e["type"] == "session_meta"]
    start, end = status["start"], status["end"]
    finished = [
        e["payload"]
        for e in events
        if e["type"] == "event_msg" and e["payload"].get("type") in ("task_complete", "turn_aborted", "error")
    ]
    require(
        len(finished) == 1
        and finished[0]["type"] == "task_complete"
        and not finished[0].get("error")
        and type(start) is int
        and type(end) is int
        and start
        <= datetime.fromisoformat(events[0]["timestamp"]).timestamp()
        <= datetime.fromisoformat(events[-1]["timestamp"]).timestamp()
        < end + 1,
        "Aborted, failed or mistimed model session",
    )
    require(meta.get("id") and meta["id"] in log.name and not log.is_symlink(), "Session identity mismatch")
    from .reuse import check_transport

    check_transport(job, task)
    from .reporting import verify_model_usage

    verify_model_usage(events, meta)
    require(meta["cwd"] == str(task), "Wrong native workspace")
    calls, outputs, usage, namespaces = {}, {}, {}, set()
    for event in events:
        x = event["payload"]
        kind = x.get("type")
        if kind == "function_call":
            require(
                event["type"] == "response_item"
                and x.get("namespace", "").startswith("mcp__ucagent_")
                and x["call_id"] not in calls,
                "Unexpected tool or reused call",
            )
            namespaces.add(x["namespace"])
            calls[x["call_id"]] = (x["name"], json.loads(x["arguments"]))
        elif kind == "function_call_output":
            require(x["call_id"] in calls and x["call_id"] not in outputs, "Unpaired tool output")
            raw = x["output"]
            rendered = raw if isinstance(raw, str) else "\n".join(v["text"] for v in raw[1:])
            name, args = calls[x["call_id"]]
            outputs[x["call_id"]] = complete_tool_output(task, name, args, rendered)
        elif kind in ("custom_tool_call", "local_shell_call"):
            raise ValueError("Out-of-band edit or shell")
        elif kind == "token_count" and x.get("info"):
            usage = x["info"]["total_token_usage"]
    names = [name for name, _ in calls.values()]
    allowed = {
        "CurrentTips",
        "Check",
        "Complete",
        "SetCurrentStageJournal",
        "ReadTextFile",
        "SearchText",
        "PathList",
        "FindFiles",
        "GetFileInfo",
    }
    allowed.update(
        {
            "trial": {"UTProject", "BuildToffeeDUT", "RunToffee", "WaveInfo", "CoverageInfo"},
            "replay": {"UTProject", "RunToffee", "WaveInfo", "CoverageInfo"},
            "reproduce": {"RunToffee", "WaveInfo", "ReadDVSpec", "CoverageInfo", "UTProject"},
            "edit": {"ReplaceStringInFile"},
            "challenge": {"EditTextFile"},
            "predict": {"EditTextFile"},
        }[mode]
    )
    require(set(names) <= allowed, "Tool outside workflow")
    failed = [calls[k][0] for k, v in outputs.items() if "[ERROR]" in v or "check_pass: false" in v]
    require(
        len(namespaces) == 1
        and calls.keys() == outputs.keys()
        and names
        and names[-1] == "Complete"
        and any(
            name == "ReadTextFile" and args.get("path") == "claim.json" and "[ERROR]" not in outputs[k]
            for k, (name, args) in calls.items()
        ),
        "Missing native calls",
    )
    complete = outputs[next(reversed(calls))]
    require(
        re.search(r"(?m)^complete: true\s*$", complete) and "check_pass: true" in complete,
        "Incomplete native stage",
    )
    if mode == "reproduce":
        require(
            all(args.get("action") == "runs" for name, args in calls.values() if name == "UTProject"),
            "Only the read-only runs query is allowed in a window cross-check",
        )
        physical = [(name, args, outputs[k]) for k, (name, args) in calls.items() if name == "RunToffee"]
        plan = read(job / "prepared/claim.json")
        require(
            len(physical) == 1
            and "WaveInfo" in names
            and physical[0][1].get("targets") == plan["targets"]
            and physical[0][1].get("seed", plan["seed"]) == plan["seed"]
            and not physical[0][1].get("refresh"),
            "Expected one exact-node run with WaveInfo",
        )
    elif mode in ("trial", "replay"):
        inspections = [(args, outputs[k]) for k, (name, args) in calls.items() if name == "UTProject"]
        if inspections:
            require(
                len(inspections) == 1
                and inspections[0][0].get("action") == "inspect"
                and "RunToffee" in names
                and names.index("UTProject") < names.index("RunToffee")
                and json.loads(inspections[0][1]) == {"ok": True, **read(task / REGISTRATION)},
                "Unexpected project operation or registration reply",
            )
        physical = [
            (name, args, outputs[k])
            for k, (name, args) in calls.items()
            if name in ("BuildToffeeDUT", "RunToffee")
        ]
        physical = executed_requests(physical, failed)
        prefix = ["BuildToffeeDUT"] if mode == "trial" else []
        require(
            [x[0] for x in physical] == [*prefix, "RunToffee", "RunToffee"],
            "Expected registered build policy and exactly one full and one targeted run",
        )
    else:
        if mode == "challenge":
            claim = read(job / "prepared/claim.json")
            if "review_index" in claim:
                expected = {"A.patch.diff", "B.patch.diff", *(x["$evidence"] for x in claim["observations"])}
                opened = {
                    v.get("path")
                    for key, (method, v) in calls.items()
                    if method == "ReadTextFile" and v.get("count", -1) != 0 and "[ERROR]" not in outputs[key]
                }
                require(expected <= opened, "Missing indexed review evidence read")
        _check_write(task, job, mode, calls, outputs)
        physical = []
    returned = [json.loads(x[2]) for x in physical]
    require(all(v["ok"] is True and not v.get("pruned_runs") for v in returned), "Failed or pruned run")
    if returned and mode != "reproduce":
        full, targeted = returned[-2:]
        require(
            full["full_selection"] is True
            and targeted["full_selection"] is False
            and full["run"] == full["full_run"] == targeted["full_run"]
            and full["run"] != targeted["run"]
            and (mode == "replay" or returned[0]["returncode"] == 0),
            "Wrong full or targeted MCP response",
        )
        selection = read(job / "prepared/claim.json")
        for (_, args, _), targets in zip(physical[-2:], ([], selection["targets"]), strict=True):
            actual = args.get("targets") or []
            require(
                (actual == targets or not targets and actual == ["tests"])
                and args.get("seed") in (None, selection["seed"])
                and args.get("waveforms", True) is True
                and not any(args.get(k) for k in ("refresh", "keyword", "markers", "coverage_batch")),
                "Wrong MCP run arguments",
            )
    return (
        task,
        dict(
            failed_calls=failed,
            native_runs=[v["run"] for v in returned[-2:]],
            native_package=returned[0]["package_files"] if mode == "trial" else {},
            session=meta["id"],
            model="deepseek-flash",
            effort="max",
            calls=names,
            log=digest(log),
            tokens=usage,
            start=start,
            end=end,
            **({"worker_completion": status["worker_completion"]} if "worker_completion" in status else {}),
        ),
        returned,
    )


def artifact(job, mode, relative):
    task, proof, _ = session(job, mode)
    before, after = inventory(job / "prepared"), inventory(task)
    require(
        before == read(job / "input.json")
        and after.keys() == before.keys() | {relative}
        and all(after.get(k) == v for k, v in before.items() if k != relative)
        and after[relative] != before.get(relative),
        "Unexpected edit or unchanged output",
    )
    return task / relative, dict(proof, inputs=before, output=after[relative])


def capture(task, dut, run, node, *, allow_static=False, extra_signal=None):
    from toffee_ut.simulation.waveform import (
        WaveArgs,
        _selected_waveform,
        waveform_revision,
    )
    from ..claim_review.wave_context import read_wave_context

    relative = _selected_waveform(task, "ut_project", dut, run, WaveArgs(test_case_name=node))
    path, revision = waveform_revision(task / "ut_project", run["record"], relative)
    try:
        ctx = read_wave_context(path, dut)
        if extra_signal:
            ctx = extend(ctx, read_wave_context(path, dut, signals=[extra_signal]))
    except ValueError as exc:
        if not allow_static or str(exc) != "No observed rising edges in the requested window":
            raise
        ctx = dict(edges=0, wave_sha256=digest(path))
    require(
        waveform_revision(task / "ut_project", run["record"], relative) == (path, revision),
        "Trace changed while reading",
    )
    return relative, ctx


def trace(task, dut, run, node, claim, *, allow_static=False):
    from ..claim_review.wave_context import decode_wave_context
    from ..validation import fingerprint

    extra = (
        claim["witness"]
        if node == claim["target"] and claim.get("protocol", {}).get("extra_witness")
        else None
    )
    relative, ctx = capture(task, dut, run, node, allow_static=allow_static, extra_signal=extra)
    if not ctx["edges"]:
        return dict(path=relative, sha256=ctx["wave_sha256"], cycles=0)
    rows = decode_wave_context(ctx)["rows"]

    def projection(direction):
        keys = sorted(k for k, v in ctx["directions"].items() if v == direction)
        require(keys, "Missing I/O direction")
        return fingerprint(
            [keys, [[r["time"], *[r[p][k] for p in ("before", "settled") for k in keys]] for r in rows]]
        )

    sample = {}
    if node == claim["target"] and claim["cycle"] < len(rows):
        values = rows[claim["cycle"]][claim["phase"]]
        sample = {k: values.get(k) for k in (claim["signal"], claim["witness"])}
    prefix = {}
    if node == claim["target"] and claim.get("protocol"):
        # Permit a passing assertion to execute the previously unreachable test tail.
        pins = sorted(k for k, d in ctx["directions"].items() if d == "Input")
        prefix["edge_inputs"] = [
            fingerprint([r["time"], pins, [[r[p][k] for k in pins] for p in ("before", "settled")]])
            for r in rows
        ]
    return dict(
        **prefix,
        path=relative,
        sha256=ctx["wave_sha256"],
        inputs=projection("Input"),
        outputs=projection("Output"),
        sample=sample,
        cycles=len(rows),
        rows=fingerprint(rows),
    )


def trial(job, original, inputs, claim):
    from toffee_ut.simulation.build_receipts import (
        identities_match_run,
        selected_wrapper,
        validate_package_receipts,
    )
    from toffee_ut.simulation.pytest_runner import archived_run, run_result
    from toffee_ut.workspace.layout import project_layout
    from rca.case_review import first_failure
    from ..validation import failure_outcome, fingerprint

    adopted = (job / "inherited-build.json").is_file()
    task, proof, returned = session(job, "replay" if adopted else "trial")
    cfg = receipt_context(task)
    options = cfg["runtime_options"]
    dut, seed = claim["dut"], claim["seed"]
    project = task / "ut_project"
    layout = project_layout(task, dut)
    expected = read(original / "archive.json")["runs"]
    targets = selected(claim)
    selection = registered_selection(claim)
    require(
        read(job / "prepared/claim.json") == selection
        and read(task / "claim.json") == selection
        and cfg["DUT"] == dut
        and options["ut_run_seed"] == seed
        and options["ut_workers"] == 1,
        "Unexpected trial selection",
    )
    source = inventory(inputs)
    previous = read(job / "prepared" / REGISTRATION)
    revised = read(task / REGISTRATION)
    check_inventory(previous, revised, source, dut)
    inspected = "UTProject" in proof["calls"]
    require(previous == revised or inspected, "Unregistered candidate input inventory")
    if (job / "input.json").exists():
        require(inventory(job / "prepared") == read(job / "input.json"), "Prepared input manifest drift")
    for root in (job / "prepared", task):
        package = root / "ut_project/dut"
        require(package.is_dir() and not package.is_symlink(), "Missing or linked DUT root")
        if adopted or root == task:
            require({f.name for f in package.iterdir() if f.name != "__pycache__"} == {dut}, "Unexpected DUT")
        else:
            require(not inventory(package), "Pre-existing DUT")
    for root in (job / "prepared", task):
        static = {
            k: v
            for k, v in inventory(root, exclude=root / "ut_project/dut").items()
            if k != "claim.json"
            and (not k.startswith(("ut_project/results/", "ut_project/dut/")) or k in source)
        }
        expected_static = dict(source)
        if inspected and root == task:
            expected_static[REGISTRATION] = digest(task / REGISTRATION)
        require(static == expected_static, "Trial inputs changed")
    recipe = read(job / "options.json")["ut_native_build_recipe"]
    require(
        read(job / "options.json") == dict(ut_native_build_recipe=recipe, ut_run_seed=seed)
        and options.get("ut_native_build_recipe") == (None if adopted else recipe),
        "Recipe drift",
    )
    require(recipe["jobs"] == 1 and recipe["top"] == dut, "Unexpected build options")
    if adopted:
        from .reuse import recheck

        build, built = recheck(job, task, inputs, recipe, layout)
        require(
            build["upstream"]["proof"]["end"] <= proof["start"]
            and build["upstream"]["proof"]["session"] != proof["session"],
            "Unfinished or reused build task",
        )
    else:
        build = validate_package_receipts(
            task, layout, expected_options={k: v for k, v in recipe.items() if k != "build_timeout"}
        )
        (receipt,) = build["receipts"]
        built = read(project / receipt["path"])
        require(recipe.get("build_timeout", built["timeout"]) == built["timeout"], "Build budget mismatch")
        require(
            built == returned[0] and built["package_files"] == proof["native_package"], "MCP build mismatch"
        )
    require(
        built["inputs"] == hdl(source),
        "Incomplete or substituted RTL closure",
    )
    output = dict(proof=proof, build=build, package=built["package_files"], inputs=source)
    if inspected:
        output["registration"] = dict(
            before=source[REGISTRATION], after=digest(task / REGISTRATION), rtl=revised["rtl"]
        )
    runs = sorted((read(f) for f in (project / "results").glob("*/receipt.json")), key=lambda r: r["order"])
    require([r["run"] for r in runs] == proof["native_runs"], "MCP run mismatch")
    require(
        len(runs) == 2
        and [r["full_selection"] for r in runs] == [True, False]
        and runs[0]["runtime"] == runs[1]["runtime"]
        and runs[0]["source_after"] == runs[1]["source_after"]
        and runs[0]["order"] < runs[1]["order"],
        "Unexpected run history",
    )
    output["environment"] = dict(
        runtime=runs[0]["runtime"],
        seed=seed,
        options=built["options"],
        tests={k: v for k, v in source.items() if k not in hdl(source)},
    )
    for key, record, reply in zip(("full", "targeted"), runs, returned[-2:], strict=True):
        run = archived_run(task, "ut_project", record["run"])
        cases = run["cases"]["cases"]
        state = dict(full_run=runs[0]["run"], delta_count=0 if key == "full" else len(cases))
        rendered = run_result(project, run, state, **({"pruned_runs": 0} if key == "full" else {}))
        # RunToffee changes its follow-up instructions on targeted runs, not the observations.
        require(
            {k: v for k, v in reply.items() if k != "next_action"}
            == {k: v for k, v in rendered.items() if k != "next_action"},
            "MCP execution detail mismatch",
        )
        require(
            record["schema_version"] == 3
            and record["dut"] == dut
            and type(record["seed"]) is int
            and record["seed"] == seed
            and not record["selection"]["keyword"]
            and not record["selection"]["markers"]
            and record["selection"]["targets"] == (["tests"] if key == "full" else targets)
            and set(cases) == (set(expected["suite"]) if key == "full" else set(targets)),
            "Collection or seed drift",
        )
        rows = {}
        for n, case in cases.items():
            phases = case["phases"]
            require(
                case["status"] in ("PASS", "FAIL")
                and phases["call"]["outcome"] == ("passed" if case["status"] == "PASS" else "failed")
                and all(phases[p]["outcome"] == "passed" for p in ("setup", "teardown")),
                "Harness failure",
            )
            from ..validation import trusted_helper

            companions = [v for v in case["native_duts"] if v["class"] == "MockDUT"]
            real = [v for v in case["native_duts"] if v["class"] != "MockDUT"]
            helper = None
            if companions:
                (origin,) = companions
                path = Path(origin["source"]).relative_to(project).as_posix()
                helper = {"class": "MockDUT", "source": path, "sha256": source.get("ut_project/" + path)}
                require(trusted_helper(helper) and n not in targets, "Untrusted helper or non-native control")
            role = "selftest" if case["selftest"] else ("mixed_helper" if companions else "native")
            if role != "selftest":
                require(
                    type(case["declared_native_seed"]) is int
                    and case["declared_native_seed"] == seed
                    and real
                    and all(
                        identities_match_run([identity], run, selected_wrapper(layout)) for identity in real
                    ),
                    f"Unbound DUT {n}",
                )
            else:
                require(n not in targets, "Non-native selection")
            if case["status"] == "FAIL":
                raw = phases["call"]["failure"]
                row = failure_outcome(first_failure(raw), raw)
                require(row["detail"], "Missing first failure")
            else:
                row = dict(status="passed", detail="")
            rows[n] = dict(row, role=role)
            if helper:
                rows[n]["helper"] = helper
        required = list(targets)
        if key == "full":
            required.extend(n for n in expected["rows"] if n not in targets)
        waves = {n: trace(task, dut, run, n, claim) for n in required}
        output[key] = dict(
            run=record["run"],
            receipt=digest(project / record["run"] / "receipt.json"),
            cases=rows,
            waves=waves,
        )
    for n in targets:
        a, b = output["full"], output["targeted"]
        require(
            a["cases"][n] == b["cases"][n] and a["waves"][n]["rows"] == b["waves"][n]["rows"],
            f"Full/targeted drift {n}",
        )
    if inputs == original / "inputs":
        output["historical"] = {}
        scope = qualify_baseline(original, claim, output, expected)
        signals = read(original / "signals.json")
        for n, status in expected["suite"].items():
            case = output["full"]["cases"][n]
            require(
                case["status"] == {"PASS": "passed", "FAIL": "failure"}[status], "Historical status drift"
            )
            if status == "FAIL":
                require(
                    case["detail"] == fingerprint(expected["rows"][n]["full"]["first"])
                    or (scope is not None and n in scope["other_diagnostics"]),
                    f"Historical first failure drift {n}",
                )
                from ..claim_review.wave_context import read_wave_context

                new = read_wave_context(project / output["full"]["waves"][n]["path"], dut)
                old = signals[n]
                policy = claim.get("protocol", {})
                if policy.get("extra_witness") and n == claim["target"]:
                    current = read_wave_context(
                        project / output["full"]["waves"][n]["path"], dut, signals=[claim["witness"]]
                    )
                    old = extend(old, read(original.parent / "witness.json")["contexts"]["replay"])
                    new = extend(new, current)
                output["historical"][n] = historical_difference(
                    old,
                    new,
                    focused=bool(policy),
                    outside_target=n != claim["target"],
                    scoped_payloads=scope["target_payloads"] if scope and n == claim["target"] else (),
                )
        if claim.get("protocol"):
            drift = [n for n, x in output["historical"].items() if "outside_target_drift" in x["differences"]]
            output["historical_scope"] = dict(
                grade="target_only" if drift else "all_failures",
                non_equivalent=drift,
                current_comparison="strict",
            )
            if scope:
                changes = output["historical"][claim["target"]]["differences"]
                require(
                    set(changes.get("outside_registered_signals", {})) == set(scope["target_payloads"]),
                    "Unobserved target discrepancy",
                )
                output["historical_scope"].update(grade="registered_signals_only", qualification=scope)
    return output


def qualify_baseline(original, claim, output, expected):
    """Bind an explicitly scoped, new-version reproduction to the *observed* run.
    Never use this as a waiver for a changed trigger, an input or a post-edit trial.
    """
    note = original.parent / "historical-scope.json"
    if not note.exists():
        return None
    doc = read(note)
    require(
        claim.get("protocol", {}).get("focused") is True
        and doc["historical"] == expected["original"]
        and doc["target"] == claim["target"]
        and doc["baseline_receipts"] == {k: output[k]["receipt"] for k in ("full", "targeted")}
        and doc["reason"].strip(),
        "Different registered historical comparison",
    )
    protected = {
        claim["signal"],
        claim["witness"],
        *claim["protocol"].get("additional_pins", []),
        *(e["signal"] for e in claim["protocol"].get("protected", [])),
    }
    require(
        not protected.intersection(doc["target_payloads"])
        and all("_bits_" in k and not k.endswith("_valid") for k in doc["target_payloads"]),
        "A required signal cannot be de-scoped",
    )
    for node, change in doc["other_diagnostics"].items():
        require(node != claim["target"] and node in expected["rows"], "Cannot de-scope the original trigger")
        before = expected["rows"][node]["full"]["first"]
        current = change["current"]
        require(
            before == change["original"]
            and before[1] == current[1]
            and before[0][0] == current[0][0]
            and output["full"]["cases"][node]["detail"] == fingerprint(current),
            "The original assertion or failure diagnostic changed",
        )
    return doc


def historical_difference(old, new, *, focused=False, outside_target=False, scoped_payloads=()):
    """Separate reset and invalid payload differences from functional trace drift."""
    from ..claim_review.wave_context import decode_wave_context

    require(
        all(old[k] == new[k] for k in ("times", "widths", "directions", "clock", "start")),
        "Historical trace layout drift",
    )
    a, b = [decode_wave_context(ctx)["rows"] for ctx in (old, new)]
    reset = True
    differences = {}
    for x, y in zip(a, b, strict=True):
        for phase in ("before", "settled"):
            u, v = x[phase], y[phase]
            initial = x["cycle"] == 0 and phase == "before"
            if not initial and u.get("reset") == v.get("reset") == 0:
                reset = False
            for key in u:
                if u[key] == v[key]:
                    continue
                match = re.fullmatch(r"(.+_resp)_bits_.+", key)
                if focused:
                    match = re.fullmatch(r"(.+)_bits_.+", key)
                valid = match[1] + "_valid" if match else None
                if initial:
                    reason = "initial"
                elif reset and u.get("reset") == v.get("reset") == 1 and old["directions"][key] != "Input":
                    reason = "reset"
                elif valid and u.get(valid) == v.get(valid) == 0 and old["directions"][key] == "Output":
                    reason = "invalid_payload"
                elif (
                    focused
                    and valid
                    and u.get(valid) == v.get(valid) == 0
                    and old["directions"][key] == "Implicit"
                ):
                    reason = "invalid_internal_payload"
                elif (
                    focused
                    and not outside_target
                    and old["directions"][key] == "Output"
                    and key in scoped_payloads
                ):
                    reason = "outside_registered_signals"
                elif focused and outside_target and old["directions"][key] != "Input":
                    reason = "outside_target_drift"
                else:
                    raise ValueError(f"Historical functional drift at {x['cycle']}/{phase}/{key}")
                counts = differences.setdefault(reason, {})
                counts[key] = counts.get(key, 0) + 1
    require(not reset, "No reset release")
    return dict(
        exact=not differences,
        differences=differences,
        historical=old["wave_sha256"],
        current=new["wave_sha256"],
    )

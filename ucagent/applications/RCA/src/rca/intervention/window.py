"""Optional one-node, native WaveInfo cross-check on a verified precompiled package."""

import argparse
import json
from pathlib import Path
import shutil

from .archive import digest, read, require
from .contract import inventory, write
from .native import REGISTRATION, check_inventory, session, trace
from .reuse import adopt, recheck
from .reporting import session_cost
from ..claim_review.wave_context import decode_wave_context, read_wave_context
from ..validation import fingerprint

LABELS = ("original", "A", "B")


def reference(root, label):
    report = read(root / "report.json")
    contract = read(root / "contract.json")
    require(
        fingerprint(contract) == report["contract"]
        and report["probe_only"] is True
        and report["confirmation_eligible"] is False,
        "Unbound probe report",
    )
    claim = contract["claim"]
    if label == "original":
        job = Path(report["jobs"]["base"])
        trial = read(root / "baseline.json")
        require(fingerprint(trial) == contract["baseline"], "Changed original")
        inputs = root / "original/inputs"
    else:
        job = root / report["jobs"]["trials"][label]
        (row,) = [r for r in report["results"] if r["id"] == label]
        trial = row["trial"]
        inputs = root / ("candidate" + label) / "inputs"
    require(inventory(inputs) == trial["inputs"], "Different source inputs")
    producer = Path(trial["build"]["upstream"]["job"]) if "upstream" in trial["build"] else job
    (task,) = (job / "work").glob("task-*@*")
    registration = task / REGISTRATION
    require(
        digest(registration) == trial.get("registration", {}).get("after", trial["inputs"][REGISTRATION]),
        "Different registered sources",
    )
    check_inventory(read(inputs / REGISTRATION), read(registration), trial["inputs"], claim["dut"])
    wave = trial["targeted"]["waves"][claim["target"]]
    ctx = read_wave_context(task / "ut_project" / wave["path"], claim["dut"])
    require(ctx["wave_sha256"] == wave["sha256"], "Different anchor waveform")
    plan = window_plan(claim, ctx)
    plan.update(
        probe_only=True,
        reference_sha256=digest(root / "report.json"),
        instruction="仅核对一个节点的新时间窗。本任务已移交登记的原生包。禁止重新编译、"
        "编辑、修改判据、发布、全量或额外节点。只运行一次 targets 指定的节点，保留波形，"
        "即使用例 FAIL 也须取样。以该次的运行编号、完整节点名和给定 signal_groups、"
        "begin_time、end_time 调用原生 WaveInfo 取得 timeline，信号目录不算取样。"
        "简记窗口变化，随后 Check、SetCurrentStageJournal、Complete。",
    )
    return plan, inputs, registration, producer, trial, ctx, claim


def window_plan(claim, ctx):
    cycle = claim["cycle"]
    times = ctx["times"]
    require(ctx["start"] == 0 and 0 <= cycle < len(times), "Outside window")
    signal = claim["signal"]
    prefix = signal.removesuffix("_resp_valid")
    inputs = [k for k in ("reset", prefix + "_req_valid") if ctx["directions"].get(k) == "Input"]
    outputs = [
        k for k in (signal, prefix + "_req_ready", "io_lqFull") if ctx["directions"].get(k) == "Output"
    ]
    require(inputs and signal in outputs, "Missing window pins")

    def exact(names):
        return [ctx["scope"] + "." + k for k in names]

    return dict(
        dut=claim["dut"],
        seed=claim["seed"],
        targets=[claim["target"]],
        begin_time=max(0, times[max(0, cycle - 2)] - 1),
        end_time=times[min(len(times) - 1, cycle + 1)] + 1,
        signal_groups=dict(
            clocks=exact([ctx["clock"]]),
            inputs=exact(inputs),
            outputs=exact(outputs),
            internal=exact([claim["witness"]]),
        ),
        cycle=cycle,
        at_time=times[cycle],
    )


def stage(root, job, label):
    plan, inputs, registration, producer, *_ = reference(root, label)
    recipe = read(producer / "options.json")["ut_native_build_recipe"]
    job.mkdir(exist_ok=False)
    dest = job / "prepared"
    shutil.copytree(
        inputs,
        dest,
        ignore=lambda path, names: (
            ["input_inventory.json"] if Path(path) == (inputs / REGISTRATION).parent else []
        ),
    )
    shutil.copyfile(registration, dest / REGISTRATION)
    write(dest / "claim.json", plan)
    adopt(job, producer, inputs, recipe)
    write(job / "input.json", inventory(dest))
    write(job / "options.json", dict(ut_run_seed=plan["seed"], ut_native_build_recipe=recipe))


def compare_timeline(plan, ctx, timeline):
    """Require actual time samples matching both phases of each rising edge in scope."""
    start, end = plan["begin_time"], plan["end_time"]
    times = [v["time"] for v in timeline]
    require(times and times == sorted(set(times)) and times[0] == start and times[-1] < end, "Window drift")
    pins = {k for names in plan["signal_groups"].values() for k in names}
    require(all(set(v["values"]) == pins for v in timeline), "Incomplete native samples")
    (clk,) = plan["signal_groups"]["clocks"]
    points = []
    for r in decode_wave_context(ctx)["rows"]:
        t = r["time"]
        if not start < t < end:
            continue
        for phase, stamp in (("before", t - 1), ("settled", t)):
            values = next(row["values"] for row in reversed(timeline) if row["time"] <= stamp)
            require(values[clk] == ("0" if phase == "before" else "1"), "Wrong clock phase")
            sample = {k.rsplit(".", 1)[1]: v for k, v in values.items() if k != clk}
            require(all(str(r[phase][k]) == v for k, v in sample.items()), "Native WaveInfo value drift")
            points.append(dict(cycle=r["cycle"], phase=phase, time=stamp, values=sample))
    require(any(v["cycle"] == plan["cycle"] and v["phase"] == "settled" for v in points), "Missing cursor")
    return points


def check(root, job, label):
    from toffee_ut.simulation.build_receipts import (
        identities_match_run,
        selected_wrapper,
    )
    from toffee_ut.simulation.pytest_runner import archived_run
    from toffee_ut.workspace.layout import project_layout
    from rca.case_review import first_failure

    plan, inputs, registration, producer, prior, ctx, claim = reference(root, label)
    task, proof, returned = session(job, "reproduce")
    require(
        proof["session"] not in {p["session"] for p in read(root / "report.json")["sessions"]},
        "Reused review session",
    )
    require(
        read(job / "prepared/claim.json") == read(task / "claim.json") == plan
        and inventory(job / "prepared") == read(job / "input.json"),
        "Observation request drift",
    )
    static = dict(prior["inputs"])
    static[REGISTRATION] = digest(registration)
    for folder in (job / "prepared", task):
        files = inventory(folder, exclude=folder / "ut_project/dut")
        require(
            {
                k: v
                for k, v in files.items()
                if k != "claim.json" and (k == REGISTRATION or not k.startswith("ut_project/results/"))
            }
            == static,
            "Different observation sources",
        )
    dut, node = claim["dut"], claim["target"]
    layout = project_layout(task, dut)
    recipe = read(producer / "options.json")["ut_native_build_recipe"]
    require(read(job / "inherited-build.json")["job"] == str(producer), "Different producer")
    _, built = recheck(job, task, inputs, recipe, layout)
    require(built["package_files"] == prior["package"], "Window package drift")
    (receipt,) = (task / "ut_project/results").glob("*/receipt.json")
    record = read(receipt)
    run = archived_run(task, "ut_project", record["run"])
    case = run["cases"]["cases"][node]
    expected = prior["targeted"]["cases"][node]
    (response,) = returned
    require(
        record["seed"] == case["declared_native_seed"] == claim["seed"]
        and record["runtime"] == prior["environment"]["runtime"]
        and record["selection"] == dict(targets=[node], keyword="", markers="")
        and not record["full_selection"]
        and set(run["cases"]["cases"]) == {node}
        and response["run"] == record["run"]
        and response["tests"] == {case["status"]: 1}
        and not case["selftest"]
        and len(case["native_duts"]) == 1
        and identities_match_run(case["native_duts"], run, selected_wrapper(layout)),
        "Unbound targeted run",
    )
    require(
        (expected["status"] == "passed" and case["status"] == "PASS")
        or (
            case["status"] == "FAIL"
            and expected["status"] == "failure"
            and fingerprint(first_failure(case["phases"]["call"]["failure"])) == expected["detail"]
        ),
        "Different first failure",
    )
    measured = trace(task, dut, run, node, claim)
    require(measured["rows"] == prior["targeted"]["waves"][node]["rows"], "Different repeated trace")
    (log,) = (task / ".ucagent/sessions").glob("*/single/stdout.log")
    observed = []
    for line in log.read_text().splitlines():
        if not line.startswith("{"):
            continue
        e = json.loads(line)
        item = e.get("item", {})
        if (
            e.get("type") != "item.completed"
            or item.get("tool") != "WaveInfo"
            or item.get("status") != "completed"
        ):
            continue
        msg = json.loads(item["result"]["content"][0]["text"])
        if not msg.get("ok") or not msg.get("timeline"):
            continue
        if not all(msg[k] == plan[k] for k in ("signal_groups", "begin_time", "end_time")):
            continue
        require(
            msg["test_case_name"] == node
            and msg["run"] == record["run"]
            and msg["waveform"] == measured["path"],
            "Different waveform or node",
        )
        samples = compare_timeline(plan, ctx, msg["timeline"])
        observed.append(dict(query=item["arguments"], timeline=msg["timeline"], points=samples))
    require(observed, "No exact numeric WaveInfo return")
    return dict(
        label=label,
        registration=plan,
        proof=proof,
        run=record["run"],
        case=case["status"],
        receipt=digest(receipt),
        wave=measured,
        observations=observed,
        cost=session_cost(job),
        probe_only=True,
        confirmation_eligible=False,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("action", choices=("stage", "check", "verify"))
    parser.add_argument("label", choices=LABELS)
    parser.add_argument("--job")
    args = parser.parse_args()
    root = args.root.resolve()
    key = args.job or "window_" + args.label
    require(key.isidentifier() and not (root / key).is_symlink(), "Invalid window job")
    job = root / key
    if args.action == "stage":
        stage(root, job, args.label)
    else:
        evidence = check(root, job, args.label)
        out = job / "window.json"
        if args.action == "check":
            write(out, evidence)
        require(evidence == read(out), "Window record drift")


if __name__ == "__main__":
    main()

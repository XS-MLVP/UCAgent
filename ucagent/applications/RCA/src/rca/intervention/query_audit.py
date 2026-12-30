"""Audit time-window use separately from the simulator run and the RCA classification."""

from .archive import read, require
from .native import capture
from .native_group import events, numeric_reply, parse_reply


def audit_queries(job):
    from toffee_ut.simulation.pytest_runner import archived_run

    (task,) = (job / "work").glob("task-*@*")
    (log,) = (job / "codex/sessions").rglob("*.jsonl")
    summary, calls = events(log, task)
    sel = read(job / "prepared/claim.json")
    target = sel["targets"][0]
    registered = sel.get("native_window")
    rows = []
    for name, args, raw in calls:
        if name != "WaveInfo":
            continue
        if not args.get("signal_groups") or '"timeline":' not in raw:
            rows.append(
                dict(
                    kind="catalog" if '"ok": true' in raw else "unavailable", node=args.get("test_case_name")
                )
            )
            continue
        path = args.get("run") or parse_reply(raw).get("run")
        require(path, "No run in numeric observation")
        run = archived_run(task, "ut_project", path)
        node = args["test_case_name"]
        relative, ctx = capture(task, sel["dut"], run, node)
        binding = dict(run=path, node=node, path=relative, waveform=ctx["wave_sha256"])
        data, clipped = numeric_reply(task, sel["dut"], binding, args, raw)
        exact = bool(
            registered
            and node == target
            and not run["record"]["full_selection"]
            and all(data[k] == registered[k] for k in ("begin_time", "end_time", "signal_groups"))
        )
        rows.append(
            dict(
                kind="registered" if exact else "numeric",
                clipped=clipped,
                binding=binding,
                query=args,
                timeline=data["timeline"],
            )
        )
    return dict(
        session=summary["id"], trace_log=summary["log"], target=target, registered=registered, queries=rows
    )


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    from .contract import write

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("job", type=Path)
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    job = args.job.resolve()
    observed = audit_queries(job)
    output = job / "query-audit.json"
    if not args.verify:
        write(output, observed)
    require(read(output) == observed, "Changed query evidence")
    print([(v["kind"], len(v.get("timeline", []))) for v in observed["queries"]])

"""Resource admission for independent, already-prepared native UCAgent jobs.

The operator supplies the same trusted launch script as for one job. No input
is interpreted as a command, tool request, model reply or workflow transition.
"""

import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import time

from ..delta import inventory
from .capacity import MIB, decide, sample

DEFAULT_MIB = {
    "edit": 768,
    "predict": 768,
    "challenge": 1024,
    "replay": 1536,
    "trial": 2048,
    "group": 2048,
    "review": 1536,
}
IDENT = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
BLOCKED = re.compile(rb"unexpected status 403|403 forbidden|HTTP\S* 403", re.I)


def validate(root, names, mode):
    if mode not in DEFAULT_MIB or not names or len(set(names)) != len(names):
        raise ValueError("Expected distinct prepared jobs")
    for name in names:
        if len(name.split("/")) != 2 or not all(IDENT.fullmatch(k) for k in name.split("/")):
            raise ValueError("Use project/job within this workspace")
        job = root / name
        if (
            job.resolve(strict=True) != job
            or not (job / "prepared/claim.json").is_file()
            or (job / "prepared").is_symlink()
            or (job / "prepared/claim.json").is_symlink()
            or any(
                (job / f).exists() or (job / f).is_symlink()
                for f in (
                    "start",
                    "end",
                    "run.exit",
                    "work",
                    "home",
                    "tmp",
                    "cache",
                    "codex",
                    "run.log",
                    "launch.yaml",
                )
            )
        ):
            raise ValueError(f"Expected unused independent workspace: {name}")
        ledger = job / "input.json"
        if (
            ledger.is_symlink()
            or not ledger.is_file()
            or (job / "prepared/.ucagent").exists()
            or inventory(job / "prepared") != json.loads(ledger.read_bytes())
        ):
            raise ValueError(f"Changed prepared files: {name}")
        claim = json.loads((job / "prepared/claim.json").read_bytes())
        if claim.get("scope") == "review" and "members" in claim:
            expected = {"review"}
        elif "members" in claim and "axes" in claim:
            expected = {"group"}
        elif "targets" in claim:
            expected = {"trial", "replay"}
        elif "candidate" in claim:
            expected = {"edit"}
        elif "observations" in claim:
            expected = {"challenge"}
        else:
            expected = {"predict"}
        if mode not in expected:
            raise ValueError(f"Prepared for a different stage: {name}")
        if mode in ("trial", "replay"):
            options = job / "options.json"
            if options.is_symlink():
                raise ValueError("Linked build options")
            registration = json.loads(options.read_bytes())
            recipe = registration["ut_native_build_recipe"]
            if (
                type(recipe["jobs"]) is not int
                or recipe["jobs"] != 1
                or recipe["top"] != claim["dut"]
                or registration["ut_run_seed"] != claim["seed"]
            ):
                raise ValueError("Require the registered seed, DUT and one build job per lane")


def resident_mib(pid):
    # PSS avoids double-counting shared libraries. On a missing sample, reserve
    # the entire worker estimate, rather than treating the missing memory as free.
    try:
        import psutil
    except ImportError:
        return 0
    try:
        parent = psutil.Process(pid)
        return (
            sum(getattr(p.memory_full_info(), "pss", 0) for p in [parent, *parent.children(recursive=True)])
            // MIB
        )
    except (psutil.Error, OSError):
        return 0


def forbidden(job):
    logs = [job / "run.log", *job.glob("work/task-*/.ucagent/sessions/**/*.log")]
    return any(BLOCKED.search(f.read_bytes()) for f in logs if f.is_file())


def successful(job, code):
    try:
        start, end, exitcode = (json.loads((job / n).read_bytes()) for n in ("start", "end", "run.exit"))
        return (
            code == 0
            and type(exitcode) is int
            and exitcode == 0
            and type(start) is int
            and type(end) is int
            and 0 < start <= end
            and (job / "run.log").is_file()
        )
    except (OSError, ValueError):
        return False


def drain(root, names, mode, launch, write_event, *, policy, poll=8, idle_timeout=1800, probe=sample):
    """Only admit new work on fresh observations. Never cancel a live job to meet a lower limit."""
    waiting, running, failed, peaks = list(names), {}, [], {}
    last_busy = time.monotonic()
    high = 0
    while waiting or running:
        for name, process in list(running.items()):
            code = process.poll()
            if code is None:
                continue
            denied = forbidden(root / name)
            ok = not denied and successful(root / name, code)
            write_event(
                "finish", name=name, returncode=code, launcher_ok=ok, blocked=denied, peak_mib=peaks[name]
            )
            if not ok:
                failed.append(name)
            del running[name]
            last_busy = time.monotonic()
        if not running and (failed or not waiting):
            break
        active = {name: resident_mib(p.pid) for name, p in running.items()}
        for name, size in active.items():
            peaks[name] = max(peaks[name], size)
        resources = probe()
        decision = decide(resources, len(waiting), tuple(active.values()), **policy)
        write_event("sample", active_mib=active, decision=decision)
        if waiting and not failed and decision["admit"]:
            if any(forbidden(root / name) for name in running):
                failed.append("HTTP 403")
                write_event("blocked", reason="HTTP 403")
            else:
                for _ in range(decision["admit"]):
                    name = waiting[0]
                    try:
                        validate(root, [name], mode)
                        process = launch(name)
                    except (ValueError, OSError, KeyError) as exc:
                        failed.append(name)
                        write_event("refused", name=name, reason=type(exc).__name__)
                        break
                    waiting.pop(0)
                    running[name] = process
                    peaks[name] = 0
                    high = max(high, len(running))
                    write_event("start", name=name, pid=process.pid, concurrent=len(running))
        if not running and (failed or time.monotonic() - last_busy >= idle_timeout):
            if not failed:
                failed.append("capacity timeout")
            break
        if running:
            last_busy = time.monotonic()
            try:
                next(iter(running.values())).wait(timeout=poll)
            except subprocess.TimeoutExpired:
                pass
        elif waiting:
            time.sleep(min(poll, idle_timeout))
    write_event("summary", peak_concurrent=high, failed=failed, unstarted=waiting, peaks_mib=peaks)
    return not failed and not waiting


def execute(args, policy):
    root = args.workspace.absolute()
    app = Path(__file__).resolve().parents[1]
    launcher = (args.launcher or app / "scripts/launch-job.sh").absolute()
    if args.mode == "review":
        from ..campaign import registered

        plan = registered(root)
        plan.check(args.jobs)
    if args.launcher is None:
        import sys
        import ucagent

        library = Path(ucagent.__file__).resolve().parents[1]
        if not (library / "ucagent/__init__.py").is_file():
            raise ValueError("UCAgent runtime root is missing")
        cfg = {"group": "multi", "review": "review"}.get(args.mode, "standalone")
        config = (args.config or app / "launch_configs" / (cfg + ".yaml")).absolute()
        if not config.is_file():
            raise ValueError("Missing application configuration")
    if (
        root.resolve(strict=True) != root
        or not root.is_dir()
        or launcher.resolve(strict=True) != launcher
        or not launcher.is_file()
        or not IDENT.fullmatch(args.record)
        or args.poll < 1
        or args.idle_timeout <= 0
    ):
        raise ValueError("Invalid workspace, launcher, record or interval")
    # UCAgent reserves directory locks on workspace ancestors for cleanup.
    # Holding one here blocks every real child before its Master can start.
    lock = os.open(root / ".rca-queue.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        validate(root, args.jobs, args.mode)
        trace = root / "schedules"
        if trace.is_symlink():
            raise ValueError("Linked scheduler directory")
        trace.mkdir(mode=0o700, exist_ok=True)
        with (trace / (args.record + ".jsonl")).open("x") as stream:

            def event(kind, **fields):
                line = json.dumps(dict(event=kind, t=time.time(), **fields), sort_keys=True)
                print(line, file=stream, flush=True)
                if kind != "sample":
                    print(line, flush=True)

            def launch(name):
                # No shell interpolation. The caller owns this operator script.
                env = dict(
                    os.environ,
                    CMAKE_BUILD_PARALLEL_LEVEL="1",
                    MAKEFLAGS="-j1",
                    OMP_NUM_THREADS="1",
                    OPENBLAS_NUM_THREADS="1",
                    RCA_WORKSPACE=str(root),
                )
                if args.launcher is None:
                    env.update(UCAGENT_ROOT=str(library), RCA_PYTHON=sys.executable, RCA_CONFIG=str(config))
                return subprocess.Popen(
                    ["bash", str(launcher), *name.split("/"), args.mode],
                    start_new_session=True,
                    env=env,
                    stdin=subprocess.DEVNULL,
                )

            event("policy", mode=args.mode, jobs=args.jobs, policy=policy)
            return drain(
                root,
                args.jobs,
                args.mode,
                launch,
                event,
                policy=policy,
                poll=args.poll,
                idle_timeout=args.idle_timeout,
            )
    finally:
        os.close(lock)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--pending", default=8, type=int)
    run = commands.add_parser("run")
    run.add_argument("--workspace", type=Path, required=True)
    run.add_argument("--launcher", type=Path, help="Optional operator-owned launch script")
    run.add_argument("--config", type=Path, help="Override the bundled native configuration")
    run.add_argument("--record", required=True)
    run.add_argument("--poll", type=int, default=8)
    run.add_argument("--idle-timeout", type=int, default=1800)
    run.add_argument("jobs", nargs="+")
    for command in (plan, run):
        command.add_argument("--mode", choices=list(DEFAULT_MIB), required=True)
        command.add_argument("--profile", choices=("auto", "laptop", "server"), default="auto")
        command.add_argument("--max-parallel", type=int)
        command.add_argument("--reserve-mib", type=int)
        command.add_argument("--mib-per-job", type=int)
    args = parser.parse_args(argv)
    policy = dict(
        profile=args.profile,
        reserve_mib=args.reserve_mib,
        max_parallel=args.max_parallel,
        mib_per_job=DEFAULT_MIB[args.mode] if args.mib_per_job is None else args.mib_per_job,
    )
    check = decide(sample(), args.pending if args.command == "plan" else len(args.jobs), **policy)
    if args.command == "plan":
        print(json.dumps(check, indent=2))
    elif not execute(args, policy):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

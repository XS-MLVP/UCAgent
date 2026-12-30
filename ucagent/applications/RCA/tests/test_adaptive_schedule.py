"""Offline resource, queue and native completion tests. No DUT or model calls."""

from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from types import SimpleNamespace

import pytest

from rca.intervention import schedule
from rca.intervention.capacity import Resources, decide, sample
from rca.intervention.termination import worker_completion, termination, accepted, MARKER

SERVER = Resources(32, 2, 64 * 1024, 48 * 1024, False)
MOBILE = replace(SERVER, portable=True)
POLICY = {"mib_per_job": 2048}


def put(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))


def test_devices_and_limits():
    assert decide(SERVER, 16, **POLICY)["admit"] == 16
    assert decide(SERVER, 16, max_parallel=4, **POLICY)["admit"] == 4
    assert decide(SERVER, 16, profile="laptop", **POLICY)["admit"] == 2
    assert decide(MOBILE, 16, profile="server", **POLICY)["admit"] == 2
    assert decide(replace(MOBILE, unplugged=True), 16, **POLICY)["admit"] == 1
    assert decide(replace(SERVER, load=30), 16, **POLICY)["admit"] == 2
    for fields in ({"cpu_stall": 50}, {"memory_stall": 1}, {"available_mib": 0}, {"cores": 0}):
        assert decide(replace(SERVER, **fields), 16, **POLICY)["admit"] == 0
    # Existing lanes are never killed, even on a sudden switch to battery.
    choice = decide(replace(MOBILE, unplugged=True), 16, (50, 80), **POLICY)
    assert choice["concurrent"] == 2 and choice["admit"] == 0


def test_forecast_and_capacity_change():
    r = replace(MOBILE, available_mib=5120)
    assert decide(r, 3, **POLICY)["admit"] == 1
    assert decide(r, 3, (100,), **POLICY)["admit"] == 0
    assert decide(r, 3, (1600,), **POLICY)["admit"] == 1
    assert decide(r, 3, (4500,), **POLICY)["admit"] == 1
    assert decide(replace(r, available_mib=2500), 3, (2500,), **POLICY)["admit"] == 0
    for kw in ({"mib_per_job": 0}, {"reserve_mib": -1}, {"profile": "other"}, {"max_parallel": 0}):
        with pytest.raises(ValueError):
            decide(r, 3, **{**POLICY, **kw})


def platform(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(12)))
    put(proc / "meminfo", "MemTotal: 67108864 kB\nMemAvailable: 33554432 kB\n")
    put(proc / "loadavg", "2.5 2 2 3/201 123\n")
    return proc, sys


def test_hybrid_limits_and_battery(tmp_path, monkeypatch):
    proc, sys = platform(tmp_path, monkeypatch)
    put(
        proc / "self/mountinfo",
        "34 33 0:29 / /sys/fs/cgroup/unified rw - cgroup2 cgroup2 rw\n"
        "40 33 0:35 / /sys/fs/cgroup/cpu,cpuacct rw - cgroup cgroup rw,cpu,cpuacct\n"
        "49 33 0:44 / /sys/fs/cgroup/memory rw - cgroup cgroup rw,memory\n",
    )
    put(proc / "self/cgroup", "3:cpu,cpuacct:/user/team\n12:memory:/user/team\n0::/user/team\n")
    cg = sys / "fs/cgroup"
    put(cg / "cpu,cpuacct/user/cpu.cfs_quota_us", 350000)
    put(cg / "cpu,cpuacct/user/cpu.cfs_period_us", 100000)
    put(cg / "cpu,cpuacct/user/team/cpu.cfs_quota_us", -1)
    put(cg / "memory/user/memory.limit_in_bytes", 9 * 1024**3)
    put(cg / "memory/user/memory.usage_in_bytes", 5 * 1024**3)
    put(cg / "memory/user/team/memory.limit_in_bytes", 7 * 1024**3)
    put(cg / "memory/user/team/memory.usage_in_bytes", 1 * 1024**3)
    put(sys / "class/power_supply/BAT0/type", "Battery")
    put(sys / "class/power_supply/BAT0/status", "Discharging")
    r = sample(proc, sys)
    assert (r.cores, r.available_mib, r.total_mib, r.portable, r.unplugged) == (3.5, 4096, 7168, True, True)
    assert decide(r, 10, **POLICY)["admit"] == 1


def test_v2_ancestor_cgroup_and_psi(tmp_path, monkeypatch):
    proc, sys = platform(tmp_path, monkeypatch)
    put(proc / "self/mountinfo", "10 1 0:5 /team /sys/fs/cgroup rw - cgroup2 cgroup2 rw\n")
    put(proc / "self/cgroup", "0::/team/work\n")
    cg = sys / "fs/cgroup"
    put(cg / "cpu.max", "600000 100000")
    put(cg / "work/cpu.max", "max 100000")
    put(cg / "memory.max", 24 * 1024**3)
    put(cg / "memory.current", 1 * 1024**3)
    put(cg / "work/memory.max", "max")
    assert decide(sample(proc, sys), 12, **POLICY)["admit"] == 5
    put(cg / "work/memory.pressure", "some avg10=2.41 avg60=0.01 avg300=0.00 total=1234")
    assert decide(sample(proc, sys), 12, **POLICY)["admit"] == 0
    put(cg / "work/memory.max", 2048 * 1024**2)
    assert sample(proc, sys).available_mib == 0
    put(sys / "class/dmi/id/chassis_type", 10)
    assert sample(proc, sys).portable


def prepare(root, names):
    for name in names:
        put(root / name / "prepared/claim.json", {"axes": [], "members": []})
        put(root / name / "input.json", schedule.inventory(root / name / "prepared"))


def test_isolation(tmp_path):
    prepare(tmp_path, ["P/A", "P/B"])
    schedule.validate(tmp_path, ["P/A", "P/B"], "group")
    (tmp_path / "P/C").symlink_to(tmp_path / "P/A")
    for names in [["P/A", "P/A"], ["P/C"], ["P/../A"], ["../B"], ["P/A;cd"], []]:
        with pytest.raises(ValueError):
            schedule.validate(tmp_path, names, "group")
    put(tmp_path / "P/A/start", 1)
    with pytest.raises(ValueError):
        schedule.validate(tmp_path, ["P/A"], "group")


def test_live_queue_changes_and_stops(tmp_path, monkeypatch):
    names = ["P/A", "P/B", "P/C", "P/D"]
    prepare(tmp_path, names)
    history = []
    monkeypatch.setattr(schedule, "resident_mib", lambda pid: 750)

    class Process:
        pid = 1
        done = False

        def __init__(self, name):
            self.name = name

        def poll(self):
            return 0 if self.done else None

        def wait(self, timeout):
            for k, v in (("start", 1), ("end", 2), ("run.exit", 0), ("run.log", "ok")):
                put(tmp_path / self.name / k, v)
            self.done = True

    samples = iter([MOBILE, replace(MOBILE, memory_stall=10), replace(MOBILE, unplugged=True), MOBILE])
    assert schedule.drain(
        tmp_path,
        names,
        "group",
        Process,
        lambda kind, **row: history.append((kind, row)),
        policy=POLICY,
        probe=lambda: next(samples),
    )
    assert [row["decision"]["admit"] for kind, row in history if kind == "sample"] == [2, 0, 1, 1]
    assert history[-1][1]["peak_concurrent"] == 2


@pytest.mark.parametrize("fault", ["403 Forbidden", "bad_exit", "no_exit"])
def test_stop_admission_on_error(tmp_path, fault):
    names = ["P/A", "P/B"]
    prepare(tmp_path, names)

    def launch(name):
        for key, value in (("start", 1), ("end", 2), ("run.log", fault)):
            put(tmp_path / name / key, value)
        if fault != "no_exit":
            put(tmp_path / name / "run.exit", int(fault == "bad_exit"))
        return SimpleNamespace(pid=1, wait=lambda timeout: 0, poll=lambda: 0)

    assert not schedule.drain(
        tmp_path,
        names,
        "group",
        launch,
        lambda *args, **kwargs: None,
        policy=dict(**POLICY, max_parallel=1),
        probe=lambda: SERVER,
    )
    assert not (tmp_path / "P/B/start").exists()


def test_real_isolated_launch(tmp_path):
    # This script only records the launcher contract and timestamps.
    names = ["P/A", "P/B", "Q/A", "Q/B", "R/A"]
    prepare(tmp_path, names)
    launcher = tmp_path / "test-launch"
    put(
        launcher,
        """set -eu
job="$RCA_WORKSPACE/$1/$2"
flock -n -s "$RCA_WORKSPACE" true
test "$3" = group && test "$CMAKE_BUILD_PARALLEL_LEVEL" = 1 && test "$MAKEFLAGS" = -j1
date +%s > "$job/start"
printf 'launcher ok' > "$job/run.log"
echo 0 > "$job/run.exit"
date +%s > "$job/end"
""",
    )
    args = SimpleNamespace(
        workspace=tmp_path, launcher=launcher, record="run1", mode="group", jobs=names, poll=1, idle_timeout=3
    )
    # Pin the resource sample to a server, independently of the build machine.
    original = schedule.drain
    from unittest.mock import patch

    with patch.object(schedule, "drain", lambda *a, **kw: original(*a, **kw, probe=lambda: SERVER)):
        assert schedule.execute(args, POLICY)
    rows = [json.loads(x) for x in (tmp_path / "schedules/run1.jsonl").read_text().splitlines()]
    assert rows[-1]["peak_concurrent"] == len(names) and len(
        {r["pid"] for r in rows if r["event"] == "start"}
    ) == len(names)


def worker(root):
    j = root / "job"
    task = j / "work/task-1@dut@rca-inquiry@predict"
    info = task / ".ucagent"
    history = j / "work/.ucagent/master_db/task_history/task-1/client"
    shared = dict(task_id="task-1", client_id="client", workspace_id="task-1")
    workflow = "rca-inquiry:predict"
    result = dict(
        **shared,
        workflow=workflow,
        status="succeeded",
        error=None,
        stages=[dict(index=0, name="predict", completed=True, skipped=False)],
    )
    for name in ("run_result.json", "reported_result.json"):
        put(history / name, result)
    put(
        info / "ucagent_info.json",
        dict(
            **shared,
            workflow_ref=workflow,
            time_begin=2,
            time_end=5,
            all_completed=True,
            is_agent_exit=True,
            stage_index=1,
        ),
    )
    put(info / "runtime_config.json", dict(launch_context=dict(workflow_ref=workflow)))
    put(info / "last_validation.json", dict(operation="Complete", stage_index=0, passed=True, time=4))
    put(info / "sessions/s/single/stdout.log", dict(type="turn.completed"))
    put(info / "sessions/s/single/session.json", dict(session_id="abcdef"))
    put(
        j / "codex/sessions/abcdef.jsonl",
        "\n".join(
            map(
                json.dumps,
                [
                    dict(type="session_meta", payload=dict(id="abcdef", cwd=str(task))),
                    dict(
                        type="event_msg",
                        payload=dict(type="task_complete"),
                        timestamp=datetime.fromtimestamp(6, timezone.utc).isoformat(),
                    ),
                ],
            )
        ),
    )
    put(j / "run.log", "done")
    put(j / "start", 1)
    return j, info, history


def test_missing_launcher_exit_stays_unknown(tmp_path):
    j, info, history = worker(tmp_path)
    put(j / MARKER, worker_completion(j))
    status = termination(j)
    assert status["exit_code"] is None and accepted(j, status)
    assert not accepted(j, {})
    put(j / "run.exit", 1)
    with pytest.raises(ValueError):
        termination(j)


@pytest.mark.parametrize("fault", ["skip", "aborted", "incomplete", "403", "invalid", "changed"])
def test_worker_rejects_incomplete_or_changed_receipts(tmp_path, fault):
    j, info, history = worker(tmp_path)
    put(j / MARKER, worker_completion(j))
    if fault == "skip":
        report = json.loads((history / "run_result.json").read_bytes())
        report["stages"][0]["skipped"] = True
        for name in ["run_result.json", "reported_result.json"]:
            put(history / name, report)
    elif fault == "aborted":
        put(info / "sessions/s/single/stdout.log", dict(type="turn.failed"))
    elif fault == "incomplete":
        put(history / "reported_result.json", {})
    elif fault == "403":
        put(j / "run.log", "HTTP/2 403")
    elif fault == "invalid":
        put(info / "last_validation.json", dict(operation="Complete", stage_index=0, passed=False, time=4))
    else:
        put(j / "run.log", "changed")
    with pytest.raises(ValueError):
        termination(j)


def test_admission_rechecks_snapshot_and_recipe(tmp_path):
    prepare(tmp_path, ["P/A"])
    job = tmp_path / "P/A"
    with pytest.raises(ValueError, match="different stage"):
        schedule.validate(tmp_path, ["P/A"], "edit")
    put(job / "prepared/claim.json", {"targets": ["one"], "dut": "d", "seed": 37})
    with pytest.raises(ValueError, match="Changed"):
        schedule.validate(tmp_path, ["P/A"], "trial")
    put(job / "input.json", schedule.inventory(job / "prepared"))
    for n, seed, top in [(2, 37, "d"), (1, 32, "d"), (1, 37, "other"), (True, 37, "d")]:
        put(job / "options.json", {"ut_native_build_recipe": {"top": top, "jobs": n}, "ut_run_seed": seed})
        with pytest.raises(ValueError, match="registered"):
            schedule.validate(tmp_path, ["P/A"], "trial")
    put(job / "options.json", {"ut_native_build_recipe": {"top": "d", "jobs": 1}, "ut_run_seed": 37})
    schedule.validate(tmp_path, ["P/A"], "trial")

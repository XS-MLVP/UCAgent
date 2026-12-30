"""Decide how many *additional independent workspaces* fit at this instant.

One compiler job per workspace. None of these numbers changes a registered
selection, model, build recipe or the order of dependent workflow stages.
"""

from dataclasses import asdict, dataclass
import math
import os
from pathlib import Path

MIB = 1024 * 1024
PORTABLE = {8, 9, 10, 11, 14, 30, 31, 32}


def _text(path):
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return ""


def _num(path):
    token = _text(path)
    return int(token) if token.isdecimal() else None


def _controllers(proc, system):
    """Support unified, hybrid and v1 Linux, also when mounted below a namespace root."""
    mounts = []
    for row in _text(proc / "self/mountinfo").splitlines():
        prefix, _, suffix = row.partition(" - ")
        fields, kind = prefix.split(), suffix.split()
        if len(fields) >= 5 and len(kind) >= 3 and kind[0] in ("cgroup", "cgroup2"):
            where = Path(fields[4].replace(r"\040", " "))
            if where.is_relative_to("/sys"):
                where = system / where.relative_to("/sys")
            mounts.append((set(kind[2].split(",")) if kind[0] == "cgroup" else set(), Path(fields[3]), where))
    for row in _text(proc / "self/cgroup").splitlines():
        fields = row.split(":", 2)
        if len(fields) != 3:
            continue
        group = Path(fields[2])
        labels = set(filter(None, fields[1].split(",")))
        if ".." in group.parts or not group.is_absolute():
            continue
        for controllers, root, mount in mounts:
            if labels and not labels.intersection(controllers) or not labels and controllers:
                continue
            if group.is_relative_to(root):
                folder = mount / group.relative_to(root)
            else:
                folder = mount / group.relative_to("/")
            while True:
                yield labels, folder
                if folder == mount:
                    break
                folder = folder.parent


def _pressure(path, level):
    for line in _text(path).splitlines():
        fields = line.split()
        if fields and fields[0] == level:
            for field in fields:
                if field.startswith("avg10="):
                    try:
                        return float(field[6:])
                    except ValueError:
                        return 0.0
    return 0.0


@dataclass(frozen=True)
class Resources:
    cores: float
    load: float
    total_mib: int
    available_mib: int
    portable: bool
    unplugged: bool = False
    memory_stall: float = 0.0
    cpu_stall: float = 0.0
    cpu_limit: float | None = None
    memory_limit_mib: int | None = None


def sample(proc=Path("/proc"), system=Path("/sys")):
    affinity = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    memory = {}
    for row in _text(proc / "meminfo").splitlines():
        key, _, value = row.partition(":")
        if key in ("MemTotal", "MemAvailable") and value.strip().split() and value.split()[0].isdecimal():
            memory[key] = int(value.split()[0]) // 1024
    total, free = memory.get("MemTotal", 0), memory.get("MemAvailable", 0)
    cpu_stall = _pressure(proc / "pressure/cpu", "some")
    memory_stall = _pressure(proc / "pressure/memory", "some")
    quotas, limits = [], []
    for labels, folder in _controllers(proc, system):
        if not labels:
            pair = _text(folder / "cpu.max").split()
            if len(pair) == 2 and all(x.isdecimal() for x in pair) and int(pair[1]) > 0:
                quotas.append(int(pair[0]) / int(pair[1]))
            limit, used = _num(folder / "memory.max"), _num(folder / "memory.current")
            cpu_stall = max(cpu_stall, _pressure(folder / "cpu.pressure", "some"))
            memory_stall = max(memory_stall, _pressure(folder / "memory.pressure", "some"))
        else:
            if "cpu" in labels:
                quota, period = _num(folder / "cpu.cfs_quota_us"), _num(folder / "cpu.cfs_period_us")
                if quota is not None and period:
                    quotas.append(quota / period)
            if "memory" not in labels:
                continue
            limit, used = _num(folder / "memory.limit_in_bytes"), _num(folder / "memory.usage_in_bytes")
        if limit is not None and limit < 1 << 60:
            limits.append(limit // MIB)
            free = min(free, max(0, limit - used) // MIB if used is not None else 0)
    batteries = [d for d in (system / "class/power_supply").glob("*") if _text(d / "type") == "Battery"]
    portable = bool(batteries) or _num(system / "class/dmi/id/chassis_type") in PORTABLE
    unplugged = any(_text(d / "status").lower() == "discharging" for d in batteries)
    load = _text(proc / "loadavg").split()
    return Resources(
        min([affinity, *quotas]),
        float(load[0]) if load else 0.0,
        min([total, *limits]),
        free,
        portable,
        unplugged,
        memory_stall,
        cpu_stall,
        min(quotas, default=None),
        min(limits, default=None),
    )


def decide(
    resources, pending, active_mib=(), *, mib_per_job, reserve_mib=None, max_parallel=None, profile="auto"
):
    """Reserve the as-yet unused part of each running job's forecast exactly once."""
    if (
        not all(type(v) is int and v >= 0 for v in (pending, *active_mib))
        or type(mib_per_job) is not int
        or mib_per_job <= 0
        or reserve_mib is not None
        and (type(reserve_mib) is not int or reserve_mib < 0)
        or max_parallel is not None
        and (type(max_parallel) is not int or max_parallel < 1)
        or profile not in {"auto", "laptop", "server"}
    ):
        raise ValueError("Invalid capacity settings")
    r = resources
    active = len(active_mib)
    mobile = r.portable or r.unplugged or profile == "laptop"
    reserve = min(2048, max(512, r.total_mib // 16)) if reserve_mib is None else reserve_mib
    remaining = sum(max(0, mib_per_job - used) for used in active_mib)
    usable = max(0, min(r.total_mib, r.available_mib) - reserve - remaining)
    # Load average is system-wide. Never subtract host load directly from a smaller cgroup quota.
    cpu = max(1, math.floor(r.cores) - (1 if r.cores >= 4 else 0)) if r.cores > 0 else 0
    limits = dict(queue=pending, memory=usable // mib_per_job, cpu=max(0, cpu - active))
    if r.cpu_limit is None and r.cores > 0:
        limits["load"] = max(0, math.floor(r.cores - max(r.load, active))) if r.cores > 1 else int(not active)
    if mobile:
        limits["device"] = max(0, (1 if r.unplugged else 2) - active)
    if max_parallel is not None:
        limits["operator"] = max(0, max_parallel - active)
    if r.memory_stall >= 1 or r.cpu_stall >= 50:
        limits["pressure"] = 0
    if not r.total_mib or not r.available_mib:
        limits["unknown_memory"] = 0
    admit = min(limits.values())
    return dict(
        profile="laptop" if mobile else "server",
        resources=asdict(r),
        limits=limits,
        reasons=[k for k, v in limits.items() if v == admit],
        active=len(active_mib),
        worker_mib=mib_per_job,
        reserve_mib=reserve,
        unallocated_mib=remaining,
        admit=admit,
        concurrent=active + admit,
    )

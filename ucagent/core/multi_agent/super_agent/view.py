"""Read-only, sub-owned display state; no frontend or runtime dependencies."""
from contextlib import contextmanager
import copy
import os
from pathlib import Path
import threading
import time
import sqlite3
import weakref
import heapq

from ucagent.core.agent.settings import skills_enabled
from ucagent.util.output import AGENT_ACTOR
from ucagent.util.functions import format_stage_elapsed


class SubSnapshotChanged(RuntimeError):
    """A sub changed repeatedly during capture; callers must retry rather than mix attempts."""


def sub_actor(agent, record):
    """Keep logical Sub identity stable while identifying each execution attempt."""
    from ucagent.util.config import Config
    run = agent.cfg.get_value("agent_run", Config({}))
    return {"task_id": run.get_value("task_id", None), "client_id": run.get_value("client_id", None),
            "sub_id": record.key, "agent_role": "sub", "sub_attempt": record.sub_attempt}


@contextmanager
def sub_output(agent, record):
    """Carry actor identity through model, tool and MCP execution contexts."""
    token = AGENT_ACTOR.set(sub_actor(agent, record))
    try:
        yield
    finally:
        AGENT_ACTOR.reset(token)


def scope_mission(manager, stages, *, time_costs=None, time_running_indices=None):
    """Project delegated stages, optionally using one sub attempt's own stage timings."""
    rows = []
    for index, stage in enumerate(manager.stages):
        if stage not in stages:
            continue
        time_cost_seconds = (stage.get_time_cost() if time_costs is None
                             else time_costs.get(index, 0.0))
        rows.append({"index": index, "name": stage.name, "title": stage.title(),
                     "is_completed": stage.is_completed(), "is_skipped": stage.is_skipped(),
                     "is_current": index == manager.stage_index, "fail_count": stage.fail_count,
                     "time_cost": format_stage_elapsed(time_cost_seconds),
                     "time_cost_seconds": time_cost_seconds,
                     "time_running": (index in (time_running_indices or ()) if time_costs is not None else
                         stage.time_start is not None and stage.time_end is None
                         and stage.time_paused_at is None), "skill_list": list(stage.skill_list or [])})
    return {"mission_name": manager.cfg.mission.name, "current_index": manager.stage_index, "stages": rows}


class SubDisplay:
    """Retain a final snapshot after sub teardown, without borrowing parent statistics."""

    def __init__(self, sub):
        self.sub = sub
        self.stages = (sub.record.lease.root, *sub.record.lease.steps)
        self.lock = threading.RLock()
        self.baseline = None
        self.changed = []
        self.scanned_at = 0.0
        self.ended_at = None
        self.initial_turns = sub.record.budget.backend_turns
        self.stage_costs = {}
        self.active_stage_index = None
        self.stage_started_at = None
        manager = sub.stage_manager
        self.root_stage_index = next((index for index, stage in enumerate(manager.stages)
                                      if stage is sub.record.lease.root), None)
        timed_stages = sub.record.lease.steps or (sub.record.lease.root,)
        self.timed_stage_indices = {index for index, stage in enumerate(manager.stages)
                                    if stage in timed_stages}

    def advance_stage(self, previous_index, next_index, *, at=None):
        """Close this sub's current stage interval when its authorized step advances."""
        at = time.monotonic() if at is None else at
        with self.lock:
            if self.active_stage_index != previous_index or self.stage_started_at is None:
                raise RuntimeError("Sub stage timer is out of sync with the stage manager")
            self.stage_costs[previous_index] = self.stage_costs.get(previous_index, 0.0) + max(
                0.0, at - self.stage_started_at)
            self.active_stage_index = next_index if next_index in self.timed_stage_indices else None
            self.stage_started_at = at if self.active_stage_index is not None else None

    def _stage_time_costs(self, now):
        """Return this attempt's elapsed time per stage, including its live stage."""
        costs = dict(self.stage_costs)
        end = self.ended_at if self.ended_at is not None else now
        if self.active_stage_index is not None:
            costs[self.active_stage_index] = costs.get(self.active_stage_index, 0.0) + max(
                0.0, end - self.stage_started_at)
        if self.root_stage_index is not None:
            started = self.sub.record.started or end
            costs[self.root_stage_index] = max(0.0, end - started)
        return costs

    def _files(self):
        """Stream the sub's output scope; exclude links and runtime metadata."""
        root = Path(self.sub.workspace)
        if self.sub.record.split:
            paths = (root / name for name in self.sub.record.spec.outputs)
        else:
            def walk():
                """Yield regular candidates without retaining all workspace paths."""
                for directory, dirs, files in os.walk(root):
                    dirs[:] = [name for name in dirs if name not in {
                        ".ucagent", ".git", ".venv", "__pycache__"}
                        and not (name.startswith(".") and name.endswith("_cache"))
                        and not (Path(directory) / name).is_symlink()]
                    for name in files:
                        yield Path(directory) / name
            paths = walk()
        for path in paths:
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                stat = path.stat()
                yield str(path.relative_to(root)), stat.st_mtime_ns, stat.st_size
            except OSError:
                continue

    def start(self):
        """Keep exact change/deletion evidence in an ephemeral disk index, not a path dictionary."""
        with self.lock:
            stage_index = self.sub.stage_manager.stage_index
            if stage_index in self.timed_stage_indices:
                self.active_stage_index = stage_index
                self.stage_started_at = self.sub.record.started or time.monotonic()
            self.baseline = sqlite3.connect("", check_same_thread=False)
            self.baseline.execute("PRAGMA cache_size=-512")
            self.baseline.execute("CREATE TABLE files(path TEXT PRIMARY KEY, stamp INTEGER, size INTEGER, seen INTEGER DEFAULT 0)")
            self._cleanup = weakref.finalize(self, self.baseline.close)
            with self.baseline:
                self.baseline.executemany("INSERT INTO files(path,stamp,size) VALUES(?,?,?)", self._files())
            self._scan_generation = 0

    def tool_snapshot(self):
        """Read activity without scanning the workspace or consulting the backend."""
        return [{"name": tool.name, "call_count": tool.call_count,
                 "is_hot": self.ended_at is None and tool.is_hot()} for tool in self.sub.test_tools]

    def snapshot(self, *, final=False):
        """Read actual sub counters and scoped progress; scan files at most once a second."""
        sub, now = self.sub, time.monotonic()
        with self.lock:
            if final and self.ended_at is None:
                self.ended_at = now
            if self.baseline is not None and (final or now - self.scanned_at >= 1):
                self._scan_generation += 1
                generation, changed = self._scan_generation, []
                def retain(path, stamp, deleted=False):
                    """Keep only the five most recent display candidates."""
                    item = (stamp, path, deleted)
                    if len(changed) < 5:
                        heapq.heappush(changed, item)
                    elif item > changed[0]:
                        heapq.heapreplace(changed, item)
                with self.baseline:
                    for path, stamp, size in self._files():
                        previous = self.baseline.execute("SELECT stamp,size FROM files WHERE path=?", (path,)).fetchone()
                        if previous != (stamp, size):
                            retain(path, stamp / 1e9)
                        if previous is not None:
                            self.baseline.execute("UPDATE files SET seen=? WHERE path=?", (generation, path))
                    for (path,) in self.baseline.execute("SELECT path FROM files WHERE seen!=?", (generation,)):
                        retain(path, time.time(), True)
                self.changed = [{"path": path, "mtime": stamp, **({"deleted": True} if deleted else {})}
                                for stamp, path, deleted in sorted(changed, reverse=True)]
                self.scanned_at = now
                if final:
                    self._cleanup()
                    self.baseline = None
            files = [{**row, "age_seconds": max(0, time.time() - row["mtime"])} for row in self.changed]
            tools = self.tool_snapshot()
            duration = max(0, (self.ended_at or now) - (sub.record.started or now))
            budget = sub.record.budget
            stats = {"Run Time": f"{duration:.1f}s", "LLM": "—", "Token Speed": "—", "Idle": "—",
                     "Tool Calls": sum(row["call_count"] for row in tools),
                     "Backend Turns": budget.backend_turns - self.initial_turns,
                     "Tool Failures": budget.failure_counts.get("tool_failure", 0),
                     "Backend Failures": budget.failure_counts.get("backend_failure", 0),
                     "Repeated Checker Failures": budget.failure_counts.get("checker_repeat", 0)}
            backend = sub.backend
            if backend is not None:
                model = backend.model_name()
                stats["LLM"] = "?" if model == "UnknownModel" else model
                speed, idle = backend.token_speed(), backend.idle()
                if speed >= 0: stats["Token Speed"] = f"{speed:.2f} tok/s"
                if idle >= 0: stats["Idle"] = f"{idle:.2f}s"
                observed = backend.get_statistics()
                usage = observed.get("usage") or observed.get("provider_usage", {}).get("all", {})
                for key, label in (("input_tokens", "Input Tokens"), ("output_tokens", "Output Tokens")):
                    if key in usage: stats[label] = usage[key]
            running_indices = set()
            if self.ended_at is None:
                if self.root_stage_index is not None:
                    running_indices.add(self.root_stage_index)
                if self.active_stage_index is not None:
                    running_indices.add(self.active_stage_index)
            mission = scope_mission(sub.stage_manager, self.stages,
                time_costs=self._stage_time_costs(now), time_running_indices=running_indices)
            if self.ended_at:
                for stage in mission["stages"]:
                    stage["time_running"] = False
            return copy.deepcopy({"mission": mission, "final": bool(self.ended_at),
                                  "captured_at": time.time(),
                                  "changed_files": files, "tools": tools, "statistics": stats,
                                  "backend": sub.cfg.agent.backend.key_name,
                                  "use_skills": skills_enabled(sub.cfg)})

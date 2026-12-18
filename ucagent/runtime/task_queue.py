"""Shared launch ordering and admission policy, independent of HTTP and process executors."""
import time


ACTIVE_TASK_STATUSES = frozenset({"preparing", "unknown", "pending", "starting", "running", "stopping"})
WAITING_TASK_STATUS = "waiting"


class TaskQueue:
    """Order the caller's canonical task records; callers serialize mutations with their launch lock."""

    def __init__(self, tasks=()):
        """Continue after every persisted queue sequence even if the system clock moved backwards."""
        self.sequence = max(time.time(), max((self.order(task) + 1 for task in tasks), default=0))

    @staticmethod
    def order(task):
        """Use an explicit queue sequence, falling back to creation time for legacy records."""
        for key in ("queue_seq", "created_at"):
            try:
                value = float(task.get(key) or 0)
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
        return 0.0

    def waiting(self, tasks):
        """Return the current waiting records in deterministic dispatch order."""
        return sorted((task for task in tasks if task.get("process_status") == WAITING_TASK_STATUS),
                      key=lambda task: (self.order(task), str(task.get("task_id") or "")))

    def enqueue(self, task):
        """Assign a new position after every previously admitted or reordered task."""
        task.update(process_status=WAITING_TASK_STATUS, queued_at=time.time(), queue_seq=self.sequence)
        self.sequence += 1

    def reorder(self, tasks, task_ids):
        """Validate the entire waiting set before changing any persisted queue position."""
        normalized = [str(item or "").strip() for item in (task_ids or [])]
        if not normalized:
            raise ValueError("'task_ids' must list every waiting task in the desired start order")
        if len(set(normalized)) != len(normalized):
            raise ValueError("'task_ids' contains duplicate task ids")
        waiting = {task["task_id"]: task for task in self.waiting(tasks)}
        unknown = [task_id for task_id in normalized if task_id not in waiting]
        if unknown:
            raise ValueError(f"Task(s) not in the waiting queue: {', '.join(unknown)}")
        missing = [task_id for task_id in waiting if task_id not in set(normalized)]
        if missing:
            raise ValueError(f"'task_ids' is missing waiting task(s): {', '.join(missing)}")
        for task_id in normalized:
            waiting[task_id]["queue_seq"] = self.sequence
            self.sequence += 1
        return normalized

    @staticmethod
    def active_count(tasks):
        """Count reserved process slots until their actual executor has drained."""
        return sum(task.get("process_status") in ACTIVE_TASK_STATUSES and task.get("agent_role") != "global"
                   for task in tasks)

    @staticmethod
    def capacity(tasks, request, *, exclude=None):
        """Apply per-session execution and shared resource limits to current task facts."""
        owner = request.get("owner_session_id")
        if not owner:
            return True
        policy = request.get("execution_policy", {})
        active = [row for row in tasks if row["task_id"] != exclude
                  and row.get("process_status") in ACTIVE_TASK_STATUSES]
        executing = [row for row in active if row.get("execution") not in {"paused", "waiting_human"}
                     or not row.get("subs_drained", False)]
        if sum(row.get("owner_session_id") == owner for row in executing) >= int(policy.get("max_parallel_supers", 1)):
            return False
        for resource in request.get("resources", []):
            if sum(resource in row.get("resources", []) for row in executing) >= int(policy.get("resources", {}).get(resource, 0)):
                return False
        return True

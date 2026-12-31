"""Verify and publish workflow evidence independently of Master HTTP and queue state."""
import fnmatch
import json
from pathlib import Path
import shutil

from ucagent.core.task.contracts import WorkflowRunResult
from ucagent.core.task.contracts import WorkflowSpec, AgentArtifactRef, AgentBundleRef
from ucagent.core.task.result import _artifact_path, sha256_file, verify_workflow_run_result
from ucagent.util.persistence import atomic_json
from ucagent.runtime.workspace_preparation import resolve_task_workflow
from ucagent.runtime.transcript import failure_message, record_failure


class WorkflowEvidence:
    """Own immutable execution evidence and return explicit task outcome transitions."""

    def __init__(self, root):
        """Keep all receipts and accepted artifacts beneath the management history root."""
        self.root = Path(root) / "task_history"

    def report(self, task, client_id, payload, *, registered):
        """Persist one immutable final receipt fenced to the registered current execution."""
        result = WorkflowRunResult.model_validate(payload)
        if task.get("auxiliary_workflow"):
            raise ValueError("An in-place auxiliary workflow cannot report acceptance for the primary workflow")
        if (task["task_id"] != result.task_id or task["client_id"] != client_id or result.client_id != client_id
                or task["workspace_id"] != result.workspace_id or task.get("workflow") != result.workflow):
            raise ValueError("Receipt does not belong to the current task/client/workspace")
        if not registered:
            raise ValueError("Receipt client is not registered")
        path = self.root / task["task_id"] / client_id / "reported_result.json"
        if path.exists():
            if json.loads(path.read_text()) != result.model_dump():
                raise ValueError("Conflicting final receipt for this client")
            return
        if task.get("evidence_status") in {"accepted", "rejected", "missing"}:
            raise ValueError("The execution has already settled without this receipt")
        atomic_json(path, result.model_dump())

    def finalize(self, task, workspace, client):
        """Verify actual exit, final heartbeat, stages and artifact bytes before acceptance."""
        history = self.root / task["task_id"] / task["client_id"]
        reported = history / "reported_result.json"

        def rejected(status, outcome, cause, *, phase="acceptance"):
            update = {"evidence_status": status, "task_outcome": outcome, "evidence_error": failure_message(cause)}
            if task.get("error") or task.get("launch_error"):
                update["error"] = task.get("error") or task["launch_error"]
            else:
                failure = {"client_id": task["client_id"]}
                if phase == "execution":
                    action = ("Execution stopped before completion. Resume the task when ready."
                              if outcome == "cancelled"
                              else "Inspect the workflow failure and correct its inputs before resuming.")
                else:
                    action = "Inspect the final receipt, stages and artifacts for this execution."
                update["error"] = record_failure(failure, phase, cause, action)
                update["failure"] = failure["failure"]
            return update

        if not reported.exists():
            outcome = "failed"
            if task.get("stop_requested") or task.get("task_outcome") == "cancelled":
                outcome = "cancelled"
            elif task.get("exit_code") is None and task.get("process_status") != "failed":
                outcome = "unknown"
            return rejected("missing", outcome, "Final workflow receipt was not reported")
        try:
            receipt = WorkflowRunResult.model_validate_json(reported.read_text())
            if receipt.status in {"cancelled", "failed"}:
                return rejected("rejected", receipt.status, receipt.error or f"Workflow {receipt.status}",
                                phase="execution")
            if task.get("exit_code") != 0:
                raise ValueError(f"Workflow process did not exit successfully: {task.get('exit_code')}")
            if not client.get("client_exit"):
                raise ValueError("Workflow has no final exit heartbeat")
            req = task["cli_args_structured"]
            ws = workspace
            spec = WorkflowSpec(agent_mode="single" if task.get("agent_role") == "single" else "multi", task_id=task["task_id"], workflow=req["workflow"], applications=req["applications"],
                             application_sources=req.get("application_sources", []),
                             instruction=req["instruction"], dut_name=req["dut_name"])
            archive = history / "accepted"
            if archive.exists() and json.loads((archive / "receipt.json").read_text()) != receipt.model_dump():
                raise ValueError("Conflicting immutable acceptance snapshot")
            # Publication can precede the task database save; reconcile against the immutable version.
            result = verify_workflow_run_result(reported, archive if archive.exists() else ws["workspace_dir"], spec,
                     list(resolve_task_workflow(req).outputs), client_id=task["client_id"], workspace_id=task["workspace_id"])
            final_stages = ((client.get("task_list") or {}).get("task_list") or {}).get("stage_list", [])
            if (len(final_stages) != len(result.stages)
                    or client.get("total_stage_count") != len(result.stages)
                    or not client.get("is_mission_complete")
                    or any(row.get("index") != stage.index or row.get("name") != stage.name
                           or row.get("is_completed") is not stage.completed
                           or row.get("is_skipped") is not stage.skipped
                           for row, stage in zip(final_stages, result.stages))):
                raise ValueError("Receipt stages do not match the completed workflow's final heartbeat")
            if not archive.exists():
                staging = history / "accepting"
                staging.mkdir(exist_ok=True)
                for artifact in result.artifacts:
                    source = _artifact_path(Path(ws["workspace_dir"]), artifact.path)
                    destination = _artifact_path(staging, artifact.path)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.exists():
                        destination.chmod(0o600)
                    shutil.copyfile(source, destination)
                    if sha256_file(destination) != artifact.sha256:
                        raise ValueError("Artifact changed while archiving acceptance")
                atomic_json(staging / "receipt.json", result.model_dump())
                for path in staging.rglob("*"):
                    if path.is_file():
                        path.chmod(0o444)
                staging.rename(archive)
            return dict(evidence_status="accepted", task_outcome="succeeded", evidence_revision=1,
                        artifacts={r.path: r.model_dump() for r in result.artifacts},
                        stages=[r.model_dump() for r in result.stages])
        except (OSError, ValueError) as error:
            return rejected("rejected", "failed", error)

    def artifact(self, task_id, client_id, path):
        """Resolve only immutable, digest-verified accepted artifact versions."""
        ref = AgentArtifactRef(task_id=task_id, client_id=client_id, path=path)
        root = self.root / ref.task_id / ref.client_id / "accepted"
        result = WorkflowRunResult.model_validate_json((root / "receipt.json").read_text())
        if result.task_id != ref.task_id or result.client_id != ref.client_id or result.status != "succeeded":
            raise ValueError("Artifact receipt does not match the accepted execution")
        receipt = next((row for row in result.artifacts if row.path == path), None)
        if receipt is None:
            raise ValueError("Path is not an accepted artifact")
        target = _artifact_path(root, path)
        if not target.is_file() or target.stat().st_size != receipt.size or sha256_file(target) != receipt.sha256:
            raise ValueError("Accepted artifact digest does not match")
        return target, receipt.model_dump()

    def bundle(self, task_id, client_id, prefix="", include=(), exclude=()):
        """Resolve an immutable, digest-verified set of accepted artifacts under an optional prefix."""
        ref = AgentBundleRef(task_id=task_id, client_id=client_id, prefix=prefix,
                             include=list(include), exclude=list(exclude))
        root = self.root / ref.task_id / ref.client_id / "accepted"
        result = WorkflowRunResult.model_validate_json((root / "receipt.json").read_text())
        if result.task_id != ref.task_id or result.client_id != ref.client_id or result.status != "succeeded":
            raise ValueError("Bundle receipt does not match the accepted execution")
        entries = []
        manifest_files = {}
        prefix_slash = ref.prefix + "/" if ref.prefix else ""
        for receipt in result.artifacts:
            path = receipt.path
            if ref.prefix:
                if path == ref.prefix:
                    rel = Path(path).name
                elif path.startswith(prefix_slash):
                    rel = path[len(prefix_slash):]
                else:
                    continue
            else:
                rel = path
            if ref.include and not any(fnmatch.fnmatchcase(rel, pat) for pat in ref.include):
                continue
            if ref.exclude and any(fnmatch.fnmatchcase(rel, pat) for pat in ref.exclude):
                continue
            target = _artifact_path(root, path)
            if not target.is_file() or target.stat().st_size != receipt.size or sha256_file(target) != receipt.sha256:
                raise ValueError(f"Accepted bundle artifact digest does not match: {path}")
            row = receipt.model_dump()
            entries.append((rel, target, row))
            manifest_files[rel] = row
        if not entries:
            raise ValueError("No accepted artifacts matched the requested bundle")
        metadata = {
            "task_id": ref.task_id,
            "client_id": ref.client_id,
            "workflow": result.workflow,
            "prefix": ref.prefix,
            "include": list(ref.include),
            "exclude": list(ref.exclude),
            "files": manifest_files,
        }
        return entries, metadata


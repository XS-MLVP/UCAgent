"""Runtime-authored workflow run receipts and parent-side artifact verification."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ucagent.util.persistence import atomic_json
from ucagent.core.task.contracts import WorkflowSpec, canonical_file
from ucagent.core.task.contracts import (
    ArtifactReceipt,
    StageReceipt,
    WorkflowRunResult,
)


def sha256_file(path: Path) -> str:
    """Hash one regular file without retaining its contents."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _artifact_path(workspace: Path, relative: str) -> Path:
    """Resolve a declared artifact and reject paths outside the run workspace."""
    if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError(f"Artifact path must be workspace-relative: {relative!r}")
    root = workspace.resolve()
    raw = root / relative
    if raw.is_symlink():
        raise ValueError(f"Artifact must not be a symlink: {relative!r}")
    path = raw.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Artifact path escapes the run workspace: {relative!r}")
    return path


def _declared_outputs(agent) -> list[str]:
    """Read the active workflow's declared outputs without trusting model text."""
    from ucagent.core.plugins import resolve_workflow_ref

    selector = getattr(agent, "workflow_ref", "") or None
    from ucagent.core.task.contracts import YAML_WORKFLOW
    if not selector or selector == YAML_WORKFLOW:
        return []
    selected = resolve_workflow_ref(getattr(agent, "plugins", ()) or (), selector)
    if selected is None:
        return []
    return list(selected[1].outputs)


def _collect_artifacts(agent, result_path: Path) -> list[ArtifactReceipt]:
    """Capture declared outputs, or discover canonical files in the workflow output tree."""
    workspace = Path(agent.workspace).resolve()
    declared = _declared_outputs(agent)
    candidates: list[str] = []
    if declared:
        candidates.extend(declared)
    else:
        output = Path(agent.output_dir).resolve()
        if output.is_relative_to(workspace) and output.is_dir():
            for path in sorted(output.rglob("*")):
                if not path.is_file() or path.is_symlink() or path.resolve() == result_path:
                    continue
                relative = path.relative_to(workspace).as_posix()
                try:
                    canonical_file(relative)
                except ValueError:
                    # Local tool caches and other non-deliverable files can share the output tree.
                    continue
                candidates.append(relative)
    receipts = []
    for relative in dict.fromkeys(candidates):
        path = _artifact_path(workspace, relative)
        if not path.is_file() or path.is_symlink():
            continue
        if path.resolve() == result_path.resolve():
            continue
        receipts.append(ArtifactReceipt(path=relative, size=path.stat().st_size, sha256=sha256_file(path)))
    return receipts


def write_workflow_run_result(agent, status: str, *, error: str | None = None):
    """Write the trusted result from the child runtime after its stage gate has returned."""
    from ucagent.core.task.contracts import WorkflowRunResult

    if not agent.cfg.has_attr("agent_run"):
        return None
    result_path = agent.cfg.get_value("agent_run.result_path", None)
    task_id = agent.cfg.get_value("agent_run.task_id", None)
    if not result_path or not task_id:
        return None
    result_path = Path(str(result_path)).resolve()
    workspace = Path(agent.workspace).resolve()
    if result_path.is_relative_to(workspace):
        raise ValueError("Mission run result must be written outside the business workspace")
    workflow = getattr(agent, "workflow_ref", "") or ""
    if not workflow or workflow.count(":") != 1:
        raise ValueError("Mission run requires a selected application-ID:workflow-name identity")
    stages = [
        StageReceipt(index=index, name=stage.name,
                     completed=stage.is_completed(), skipped=stage.is_skipped())
        for index, stage in enumerate(agent.stage_manager.stages)
    ]
    payload = WorkflowRunResult(
        task_id=str(task_id),
        workflow=workflow,
        client_id=agent.cfg.get_value("agent_run.client_id"),
        workspace_id=agent.cfg.get_value("agent_run.workspace_id"),
        status=status,
        stages=stages,
        artifacts=_collect_artifacts(agent, result_path),
        error=error,
    )
    atomic_json(result_path, payload.model_dump())
    return payload


def validate_accepted_stages(stages: list[StageReceipt]) -> None:
    """Require the same ordered, complete stage evidence on acceptance and reuse."""
    if not stages or [stage.index for stage in stages] != list(range(len(stages))):
        raise ValueError("Workflow receipt must contain an ordered, nonempty stage list")
    if any(not (stage.completed or stage.skipped) for stage in stages):
        raise ValueError("Workflow run result reports an incomplete stage")
    if not any(stage.completed and not stage.skipped for stage in stages):
        raise ValueError("Workflow acceptance requires at least one completed, unskipped stage")


def verify_workflow_run_result(
    result_path: str | Path,
    workspace: str | Path,
    run: WorkflowSpec,
    expected_outputs: list[str],
    *,
    client_id: str,
    workspace_id: str,
) -> WorkflowRunResult:
    """Verify the runtime receipt and recompute every artifact digest in the child workspace."""
    payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
    result = WorkflowRunResult.model_validate(payload)
    if result.task_id != run.task_id:
        raise ValueError("Run result identity does not match the scheduled run")
    if result.workflow != run.workflow:
        raise ValueError("Run result workflow does not match the scheduled workflow")
    if result.client_id != client_id or result.workspace_id != workspace_id:
        raise ValueError("Run result client/workspace does not match the scheduled execution")
    if result.status != "succeeded":
        raise ValueError(result.error or f"Workflow run ended with status {result.status}")
    validate_accepted_stages(result.stages)
    root = Path(workspace).resolve()
    artifacts = {item.path: item for item in result.artifacts}
    declared = set(expected_outputs)
    unexpected = sorted(set(artifacts) - declared) if declared else []
    if unexpected:
        raise ValueError("Workflow run result contains undeclared artifacts: " + ", ".join(unexpected))
    for relative in expected_outputs:
        if relative not in artifacts:
            raise ValueError(f"Workflow run result is missing declared output: {relative}")
    for relative, receipt in artifacts.items():
        path = _artifact_path(root, relative)
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Run artifact is not a regular file: {relative}")
        if path.stat().st_size != receipt.size or sha256_file(path) != receipt.sha256:
            raise ValueError(f"Run artifact changed after runtime acceptance: {relative}")
    return result

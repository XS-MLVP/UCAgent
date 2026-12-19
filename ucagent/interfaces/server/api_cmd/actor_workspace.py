"""Resolve live Sub identity separately from saved nested workspace selection."""
from pathlib import Path

from fastapi import HTTPException
from ucagent.runtime.workspace.access import WorkspaceTarget


def actor_key(query):
    """Distinguish Xpra sessions even when two attempts share the same workspace."""
    return (query["actor"], int(query["attempt"])) if "actor" in query else ()


def live_target(server, query):
    """Use the scheduler-owned directory for exactly one currently mounted attempt."""
    multi = getattr(server.agent, "multi_agent", None)
    if not multi or query.get("expected_client_id") != server.views.buffer.identity.get("client_id"):
        raise HTTPException(409, "A live parent execution is required")
    if query.get("sub_workspace"):
        raise HTTPException(400, "A live actor cannot select another workspace")
    try:
        workspace, isolated = multi.sub_workspace(query["actor"], int(query["attempt"]))
    except (KeyError, ValueError) as error:
        raise HTTPException(409, "Sub attempt unavailable. Reopen it from Agents.") from error
    base = Path(server.agent.workspace).resolve()
    root = Path(workspace).resolve()
    if (isolated and Path(workspace).absolute() != root) or not root.is_relative_to(base) or isolated == (root == base) or not root.is_dir():
        raise HTTPException(403, "Sub workspace is unavailable")
    return WorkspaceTarget(str(root), str(root.relative_to(base)) if isolated else "", True)

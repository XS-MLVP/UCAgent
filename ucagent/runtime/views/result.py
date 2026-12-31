"""Application-owned result presentation for an already authorized execution."""
import json
from typing import Literal

from pydantic import Field

from ucagent.core.task.contracts import StrictContract


class ResultSection(StrictContract):
    """A labelled detail with optional links to accepted evidence."""

    title: str
    detail: str
    links: list[str] = Field(default_factory=list)


class ResultView(StrictContract):
    """Neutral summary. A missing percentage is distinct from zero."""

    title: str
    status: Literal["PASS", "FAIL", "INCOMPLETE", "INFO"]
    run: str
    metrics: dict[str, int | str]
    percentages: dict[str, float | None]
    sections: list[ResultSection]
    report: str | None = None


def project_result(provider, session, row):
    """Expose no workspace paths, live files or unverified artifacts to the projection."""
    if row.get("evidence_status") != "accepted" or row.get("task_outcome") != "succeeded":
        raise ValueError("Result requires accepted evidence")
    if provider is None:
        return None
    paths = frozenset(row.get("artifacts", {}))

    def read(path):
        """Read exactly one registered, digest-checked artifact without accepting a truncated preview."""
        if path not in paths:
            raise ValueError("Result requested an unlisted artifact")
        file = session.read_agent_artifact(row["task_id"], row["client_id"], path, 1048576)
        if file.get("truncated") or not isinstance(file.get("content"), str):
            raise ValueError("Result requires a complete text artifact (maximum 1 MiB)")
        return file["content"]

    data = provider(paths, read)
    if data is None:
        return None
    view = ResultView.model_validate(data)
    if any(isinstance(value, int) and abs(value) >= 2**53 for value in view.metrics.values()):
        raise ValueError("Metric outside the safe integer range. Use text for larger values.")
    if any(value is not None and not 0 <= value <= 100 for value in view.percentages.values()):
        raise ValueError("Invalid result percentage")
    if ((view.report is not None and view.report not in paths)
            or any(link not in paths for section in view.sections for link in section.links)):
        raise ValueError("Result references an unlisted artifact")
    result = view.model_dump()
    if len(json.dumps(result, ensure_ascii=False).encode()) > 2 * 1024 * 1024:
        raise ValueError("Result view exceeds 2 MiB")
    return result

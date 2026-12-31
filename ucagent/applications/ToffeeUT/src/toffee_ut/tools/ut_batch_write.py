"""The UTBatchWrite tool."""
from typing import Any

from pydantic import BaseModel, Field
import yaml

from ucagent import UCTool

from ..workspace.batch_writes import BatchWriteArgs, write_batch
from ..workspace.write_permissions import require_writable


class UTBatchWrite(UCTool):
    """Author one maintained contract through the same batch engine used by the Skill."""

    name: str = "UTBatchWrite"
    budget_category: str = Field(default="mutate", exclude=True)
    description: str = ("Preview or atomically apply structured document batches. Upsert requirements, scenarios, "
                        "source reviews and review fields; expand current native zeros without copying them manually. "
                        "Uses existing artifact formats. No tests run and no stage acceptance is granted. "
                        "Read guide_doc/ut_batch_writing.md for supported sections and coverage rules.")
    args_schema: type[BaseModel] = BatchWriteArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, **request):
        """Keep the batch within configured file authority and return bounded repair diagnostics."""
        try:
            return write_batch(self.workspace, self.project, self.dut, request, self.cfg,
                               authorize=lambda paths: require_writable(self.workspace, self.cfg, paths))
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return {"ok": False, "error_code": "UT_BATCH_WRITE_INVALID", "error": str(error)[:1800],
                    "next_action": "Read the named artifact and guide_doc/ut_batch_writing.md. Correct the batch or "
                                   "preview the current document again; keep existing evidence and rerun Check after applying."}

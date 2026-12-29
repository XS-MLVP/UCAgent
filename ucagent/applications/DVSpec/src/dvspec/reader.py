"""Read bounded excerpts from the bundled DVSpec reference only."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ucagent import UCTool

from . import DESIGN_TEMPLATE, PLAN_TEMPLATE, README, ROOT, SPEC

DOCUMENTS = {
    "handbook": README,
    "Design": SPEC / "Design/README.md",
    "Verification": SPEC / "Verification/README.md",
    "Model": SPEC / "Model/README.md",
    "Traceability": SPEC / "Traceability/README.md",
    "Extensions": SPEC / "Extensions/README.md",
    "delivery": SPEC / "Extensions/delivery.md",
    "schema": SPEC / "Model/schema.yaml",
    "design_template": DESIGN_TEMPLATE,
    "plan_template": PLAN_TEMPLATE,
    "example_model": SPEC / "Model/example/GenericBlock_model.yaml",
    "example_design": SPEC / "Model/example/GenericBlock_design_document_zh.md",
    "example_plan": SPEC / "Model/example/GenericBlock_verification_plan_zh.md",
    "example_trace": SPEC / "Model/example/GenericBlock_trace.md",
    "example_rtl": SPEC / "Model/example/inputs/GenericBlock/GenericBlock.sv",
}


class ReadDVSpecArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: Literal[*DOCUMENTS] = Field(default="handbook", description="DVSpec section or example to read.")
    start: int = Field(default=1, ge=1, description="First line to return, counting from 1.")
    count: int = Field(default=40, ge=1, le=100, description="Maximum number of lines to return.")


class ReadDVSpec(UCTool):
    """Read a section of the standard without accessing task inputs or outputs."""

    name: str = "ReadDVSpec"
    budget_category: str = Field(default="inspect", exclude=True)
    description: str = (
        "Read the DVSpec overview, design and verification rules, model fields, traceability, "
        "extensions, templates, schema or register example. Use next_start to continue. Examples are not DUT evidence."
    )
    args_schema: type[BaseModel] = ReadDVSpecArgs

    def _run(self, document: str = "handbook", start: int = 1, count: int = 40) -> dict:
        path = DOCUMENTS[document]
        lines = path.read_text(encoding="utf-8").splitlines()
        if start > len(lines):
            return {"document": document, "error": "Line outside document", "total": len(lines),
                    "next_action": f"Retry ReadDVSpec with start between 1 and {len(lines)}."}
        end = min(start + count - 1, len(lines))
        return {"document": document, "path": path.relative_to(ROOT).as_posix(),
                "start": start, "end": end, "total": len(lines),
                "next_start": end + 1 if end < len(lines) else None,
                "content": "\n".join(lines[start - 1:end])}

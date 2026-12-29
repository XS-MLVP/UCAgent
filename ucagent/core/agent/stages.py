"""Validate stage trees before initialization and number their executable nodes."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator

from ucagent.core.agent.settings import skills_enabled


class CheckerBinding(BaseModel):
    """Only checker-owned argument maps are extensible."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    name: Annotated[str, Field(min_length=1)] = ""
    clss: Annotated[str, Field(min_length=1)]
    args: dict[str, Any] = Field(default_factory=dict)
    extra_args: dict[str, Any] = Field(default_factory=dict)


class StageDeclaration(BaseModel):
    """Describe one stage without opening files or instantiating a checker."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    name: Annotated[str, Field(min_length=1)]
    desc: str
    task: list[Any] | str | dict[str, Any]
    stage: list[StageDeclaration] = Field(default_factory=list)
    checker: list[CheckerBinding] = Field(default_factory=list)
    reference_files: list[str] | str = Field(default_factory=list)
    output_files: list[str] = Field(default_factory=list)
    skill_list: list[str] = Field(default_factory=list)
    force_use_skill: bool = True
    skip: bool = False
    ignore: bool = False
    need_human_check: bool = False
    need_pass_llm_suggestion: bool | None = None
    need_fail_llm_suggestion: bool | None = None
    pre_cmds: list[str] | None = None
    post_cmds: list[str] | None = None
    tool_budget: dict[str, dict[str, int | None]] | None = None

    @field_validator("tool_budget")
    @classmethod
    def validate_tool_budget(cls, value):
        """Validate the declaration before VerifyStage applies the resolved default overrun."""
        from ucagent.core.tools.budget import parse_stage_tool_budget
        parse_stage_tool_budget(value)
        return value


_DECLARATIONS = TypeAdapter(list[StageDeclaration])


def stage_declarations(stages, *, partial=False):
    """Check supplied fields in each layer and require a complete tree after resolution."""
    data = [item.as_dict() if hasattr(item, "as_dict") else item for item in stages] if isinstance(stages, list) else stages
    try:
        return _DECLARATIONS.validate_python(data, strict=True)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        if partial:
            errors = [item for item in errors if item["type"] != "missing"]
            if not errors:
                return
        problems = ["stage." + ".".join(map(str, item["loc"])) + ": " + item["msg"]
                    for item in errors[:8]]
        raise ValueError("Invalid stage configuration: " + "; ".join(problems)) from None


def is_group(children, checkers, outputs, references, pre_cmds=None, post_cmds=None):
    """A container contributes an index only if it has an independent responsibility."""
    return bool(children) and not (checkers or outputs or references or pre_cmds or post_cmds)


def execution_order(stages):
    """Visit children before their parent, omitting ignored subtrees and pure groups."""
    for stage in stages:
        if stage.ignore:
            continue
        yield from execution_order(stage.stage)
        if not is_group(stage.stage, stage.checker, stage.output_files, stage.reference_files,
                        stage.pre_cmds, stage.post_cmds):
            yield stage


def saved_stage_skips(progress):
    """Extract persisted per-stage skip flags from a loaded progress mapping."""
    if not isinstance(progress, dict):
        return None
    records = progress.get("stages_info")
    if not isinstance(records, dict) or not records:
        return None
    return {
        int(idx): row["is_skipped"]
        for idx, row in records.items()
        if str(idx).isdigit() and isinstance(row, dict) and type(row.get("is_skipped")) is bool
    }


def validate_stage_selection(cfg, skip=None, unskip=None, start=None, *,
                             require_stages=False, saved_skips=None, check_runnable=False):
    """Check explicit startup edits against the same indices the stage manager will execute."""
    if not require_stages and not skip and not unskip and start is None:
        return
    ordered = list(execution_order(stage_declarations(cfg.get_value("stage", []))))
    count = len(ordered)
    if require_stages and not count:
        raise ValueError("A YAML workflow must define at least one stage outside ignored subtrees")
    for name, indices in (("skip", skip or ()), ("unskip", unskip or ()),
                          ("force_stage_index", () if start is None else (start,))):
        if any(type(index) is not int or not 0 <= index < count for index in indices):
            raise ValueError(f"{name} must identify a stage in the selected workflow")
    if set(skip or ()).intersection(unskip or ()):
        raise ValueError("Conflicting skip and unskip requests for the same stage")
    if start is not None and (check_runnable or saved_skips is not None):
        skipped = [stage.skip for stage in ordered]
        if saved_skips:
            for idx, value in saved_skips.items():
                if 0 <= idx < count and type(value) is bool:
                    skipped[idx] = value
        for idx in skip or ():
            skipped[idx] = True
        for idx in unskip or ():
            skipped[idx] = False
        if skipped[start]:
            raise ValueError(
                f"Stage {start} ({ordered[start].name}) is skipped and cannot run. "
                "Select a runnable stage or unskip it first."
            )


def stage_plan_digest(cfg):
    """Bind saved decisions to their resolved workflow, declarations and required evidence."""
    stages = stage_declarations(cfg.get_value("stage", []))
    def declaration(stage):
        """Batch descriptions can change as work advances without changing the contract."""
        result = stage.model_dump(exclude={"desc", "stage"})
        # Preserve existing plan digests for workflows without stage budgets.
        if stage.tool_budget is None:
            result.pop("tool_budget")
        result["stage"] = [declaration(child) for child in stage.stage]
        return result

    plan = {
        "applications": cfg.get_value("applications", []),
        "output": cfg.get_value("output"),
        "skill": skills_enabled(cfg),
        "stages": [declaration(stage) for stage in stages],
    }
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()

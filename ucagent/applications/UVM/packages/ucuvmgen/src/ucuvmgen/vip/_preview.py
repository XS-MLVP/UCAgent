"""Render and check the editable reference sources for one VIP."""

from pathlib import Path

from ..component import load_fill_as_include
from ..output import is_generated_file, validate_preview_files
from .agent import AgentPlan, plan_agent


def plan_vip_preview(description: Path) -> AgentPlan:
    return plan_agent(description, read_fill=load_fill_as_include)


def obsolete_vip_preview_files(plan: AgentPlan, directory: Path) -> tuple[Path, ...]:
    return tuple(sorted(
        path for path in directory.rglob("*")
        if path.relative_to(directory).as_posix() not in plan.sources and is_generated_file(path)
    ))


def validate_vip_preview(description: Path) -> None:
    plan = plan_vip_preview(description)
    output = description.resolve().parent / "preview"
    validate_preview_files(
        {output / name: source for name, source in plan.sources.items()},
        obsolete_vip_preview_files(plan, output),
    )

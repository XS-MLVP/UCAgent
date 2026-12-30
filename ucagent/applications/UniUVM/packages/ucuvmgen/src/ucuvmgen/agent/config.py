"""Register and unregister reusable Flat Sequences in an Agent description."""

from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Literal

from ..component import load_description, load_fill_as_include
from .._config_edit import ConfigUpdate, update_yaml_field, write_config
from .agent import plan_agent, write_agent_plan
from .sequence import sequence_fill_path


def configure_sequence(
    description: Path, action: Literal["add", "remove"], operation: str,
    *, check_path: Callable[[Path], None] | None = None,
) -> list[Path]:
    """Update an Agent and its preview, optionally checking destinations before writing."""
    description = description.resolve()
    if description.suffix not in (".yaml", ".yml"):
        raise ValueError(f"Expected a YAML Agent description: {description}")
    original = description.read_text(encoding="utf-8")
    read_fill = partial(load_fill_as_include, allow_missing=True)
    document = load_description(description)
    plan = plan_agent(description, read_fill=read_fill, document=document)
    sequences = document.setdefault("sequences", {})
    path = sequence_fill_path(plan.name, operation)

    fills = ()
    if action == "add":
        if operation in sequences:
            raise ValueError(f"{description}: Sequence already exists: {operation}")
        target = description.parent / path
        resolved = target.resolve()
        if not resolved.is_relative_to(description.parent) or resolved in plan.input_files:
            raise ValueError(f"{description}: Sequence fill overlaps an Agent input or is outside the Agent: {target}")
        sequences[operation] = path.as_posix()
        fills = (target,)
    elif action == "remove":
        if operation not in sequences:
            raise ValueError(f"{description}: Unknown sequence: {operation}")
        del sequences[operation]
    else:
        raise ValueError(f"Unknown sequence action: {action}")

    updated = update_yaml_field(original, document, "sequences")
    preview = plan_agent(description, read_fill=read_fill, document=document)
    output = description.parent / "preview"
    if check_path is not None:
        check_path(description)
        for path in fills:
            check_path(path)
        for name in (*preview.sources, *preview.obsolete):
            check_path(output / name)
    refresh = partial(write_agent_plan, preview, output)
    return write_config(ConfigUpdate(description, original, updated, fills), refresh=refresh)

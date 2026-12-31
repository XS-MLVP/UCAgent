"""Render plan-owned covergroups and describe their editable SV fills."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..component import load_description
from ..plan_schema import validate_covergroups


@dataclass(frozen=True)
class CoverageShell:
    members: str
    constructor_lines: tuple[str, ...]
    fills: dict[Path, str]


def load_covergroups(plan_file: Path, *, allow_missing: bool = False) -> list[dict]:
    plan = load_description(plan_file)
    if allow_missing and isinstance(plan, dict) and "covergroups" not in plan:
        return []
    try:
        validate_covergroups(plan)
    except ValueError as error:
        raise ValueError(f"{plan_file}: {error}") from error
    return plan["covergroups"]


def _group_comment(group: dict) -> list[str]:
    def lines(prefix: str, text: str) -> list[str]:
        first, *rest = text.replace("*/", "* /").strip().splitlines()
        return [prefix + first, *(" " * len(prefix) + line for line in rest)]

    content = lines(f"Group cg_{group['id']} — ", group["name"])
    content.extend(lines("Description: ", group["desc"]))
    for point in group["coverpoints"]:
        content.extend(lines(f"  Point cp_{point['id']} — ", point["name"]))
        content.extend(lines("    Sample: ", point["sample"]))
        for entry in point["bins"]:
            content.extend(lines(f"    - bin_{entry['id']} — ", f"{entry['name']}: {entry['condition']}"))
    return ["  /* " + content[0], *("   * " + line for line in content[1:]), "   */"]


def coverage_fill_paths(groups: list[dict], existing: Mapping[str, str], root: Path) -> dict[str, str]:
    directory = root / "fills/coverage"
    return {
        group["id"]: existing.get(group["id"], (directory / f"{group['id']}.svh").as_posix())
        for group in groups
    }


def render_coverage_shell(groups: list[dict], paths: Mapping[str, str]) -> CoverageShell:
    fills = {}
    members = []
    constructor_lines = []
    for group in groups:
        name = f"cg_{group['id']}"
        fill = Path(paths[group["id"]])
        fills[fill] = ""
        members.extend([
            *(_group_comment(group) if "coverpoints" in group else []),
            f"  covergroup {name} with function sample(coverage_event_t observed);",
            f'    `include "{fill.as_posix()}"',
            "  endgroup",
            "",
        ])
        constructor_lines.append(f"    {name} = new();")

    return CoverageShell("\n".join(members), tuple(constructor_lines), fills)


def render_coverage_analysis(sources: Mapping[str, str], groups: list[dict]) -> tuple[str, str]:
    """Declare a typed event and forward every transaction to all planned covergroups."""
    if not groups:
        return "", ""

    source_names = ", ".join(f"COV_FROM_{name}" for name in sources)
    if not source_names:
        source_names = "COV_NO_SOURCE"
    fields = [
        f"  typedef enum int {{ {source_names} }} coverage_source_t;",
        "  typedef struct {",
        "    coverage_source_t source;",
        *(f"    {item_type} {name}_item;" for name, item_type in sources.items()),
        "  } coverage_event_t;",
        "",
    ]
    callbacks = [
        "  function void sample_all(coverage_event_t observed);",
        *(f"    cg_{group['id']}.sample(observed);" for group in groups),
        "  endfunction",
    ]
    for name, item_type in sources.items():
        callbacks.extend([
            "",
            f"  virtual function void write_{name}({item_type} item);",
            "    coverage_event_t observed;",
            f"    observed = '{{source: COV_FROM_{name}, {name}_item: item, default: null}};",
            "    sample_all(observed);",
            "  endfunction",
        ])
    return "\n".join(fields), "\n".join(callbacks)

"""Index the emitted SystemVerilog on demand without modifying the testbench."""

from pathlib import Path
import re

from ..component import load_description
from ..output import is_generated_file
from ._layout import TB_DIR
from ._validate_coverage import _declared_paths
from .coverage import load_covergroups
from .test import case_ids_from_plan


def _test_location(path: Path) -> dict:
    case = path.stem
    lines = path.read_text(encoding="utf-8").splitlines()
    marker = f"    // BEGIN fill test.{case}.body ["
    try:
        vseq = next(i for i, line in enumerate(lines) if line.startswith(f"class {case}_vseq extends "))
        start = next(i for i, line in enumerate(lines) if line.startswith(marker))
        end = lines.index(f"    // END fill test.{case}.body", start + 1)
        test = lines.index(f"class {case}_test extends uvm_test;", end + 1)
    except (StopIteration, ValueError) as error:
        raise ValueError(f"{path}: Incomplete generated test. Regenerate the testbench.") from error
    return {
        "file": f"tests/{path.name}", "fill": lines[start][len(marker):-1],
        "vseq": {"name": f"{case}_vseq", "line": vseq + 1},
        "body": {"start": start + 2, "end": end},
        "test": {"name": f"{case}_test", "line": test + 1},
    }


def _coverage_locations(description: Path, path: Path) -> dict:
    # Only the group wrappers are in the generated file. Their includes provide the bins.
    lines = path.read_text(encoding="utf-8").splitlines()
    groups = {}
    members = []
    for i, line in enumerate(lines):
        group = re.fullmatch(r"  covergroup cg_(\w+) with function sample\(coverage_event_t observed\);", line)
        if not group:
            continue
        include = re.fullmatch(r'    `include "(.+)"', lines[i + 1]) if i + 1 < len(lines) else None
        if not include or lines[i + 2:i + 3] != ["  endgroup"]:
            raise ValueError(f"{path}:{i + 1}: Incomplete generated covergroup. Regenerate the testbench.")
        group_id = group[1]
        groups[group_id] = {
            "file": f"env/{path.name}", "fill": include[1], "symbol": f"cg_{group_id}",
            "line": i + 1, "points": {},
        }
        members.extend(lines[i:i + 3])
    if not groups:
        return {}
    try:
        declarations, _ = _declared_paths(description, "\n".join(members))
    except ValueError as error:
        for group in groups.values():
            group["location_error"] = str(error)
        return groups
    for symbols, locations in declarations.items():
        if len(symbols) < 2 or len(locations) != 1:
            continue
        group = groups.get(symbols[0].removeprefix("cg_"))
        if group is None:
            continue
        filename, line, _ = locations[0].rsplit(":", 2)
        if Path(filename).resolve() != (description.parent / group["fill"]).resolve():
            continue
        point_id = symbols[1].removeprefix("cp_")
        if len(symbols) == 2:
            group["points"][point_id] = {"symbol": symbols[1], "line": int(line), "bins": {}}
        elif point_id in group["points"]:
            bin_id = symbols[2].removeprefix("bin_")
            group["points"][point_id]["bins"][bin_id] = {"symbol": symbols[2], "line": int(line)}
    return groups


def list_testbench_sources(
    description: Path, output: Path | None = None, *, testplan: Path | None = None,
) -> dict:
    """Return locations from the selected output, even if the plan has since changed."""
    description = description.resolve()
    if not description.is_file():
        raise ValueError(f"Testbench does not exist: {description}")
    directory = output if output is not None else description.parent / TB_DIR
    if not is_generated_file(directory / "tb_top.sv"):
        raise ValueError(f"No generated testbench in {directory}. Run ucuvmgen testbench generate first.")
    candidates = [directory / name for name in ("tb_top.sv", "uc_clk_rst_if.sv", "rtl.f", "filelist.f")]
    for folder in ("agents", "env", "tests"):
        candidates.extend((directory / folder).rglob("*.sv*"))
    index = {"generator": "ucuvmgen", "files": [], "tests": {}, "covergroups": {}}
    for path in sorted(candidates):
        if path.suffix not in {".sv", ".svh", ".f"} or not is_generated_file(path):
            continue
        relative = path.relative_to(directory)
        index["files"].append(relative.as_posix())
        if relative.parent == Path("tests") and path.suffix == ".svh":
            index["tests"][path.stem] = _test_location(path)
        elif relative.parent == Path("env") and path.name.endswith("_coverage.svh"):
            index["covergroups"].update(_coverage_locations(description, path))
    if testplan is not None:
        plan = load_description(testplan)
        if not isinstance(plan, dict):
            raise ValueError(f"{testplan}: Expected a test plan mapping")
        cases = case_ids_from_plan(testplan) if plan.get("testpoints") else []
        groups = load_covergroups(testplan) if plan.get("covergroups") else []
        index["pending"] = {
            "tests": [case for case in cases if case not in index["tests"]],
            "covergroups": [group["id"] for group in groups if group["id"] not in index["covergroups"]],
        }
    return index

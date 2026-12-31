"""Validate planned coverage paths against SystemVerilog declarations."""

from collections import defaultdict
from pathlib import Path

from ..resources import uvm_home
from .coverage import load_covergroups, render_coverage_shell


def _planned_paths(groups: list[dict]) -> dict[tuple[str, ...], str]:
    paths = {}
    for group in groups:
        group_id = group["id"]
        group_path = (f"cg_{group_id}",)
        paths[group_path] = group_id
        for point in group["coverpoints"]:
            point_id = point["id"]
            point_path = (*group_path, f"cp_{point_id}")
            paths[point_path] = f"{group_id}.{point_id}"
            for bin_entry in point["bins"]:
                bin_id = bin_entry["id"]
                paths[(*point_path, f"bin_{bin_id}")] = f"{group_id}.{point_id}.{bin_id}"
    return paths


def _declared_paths(description: Path, members: str) -> tuple[dict[tuple[str, ...], list[str]], list[str]]:
    from pyslang import DiagnosticEngine, SourceManager, SyntaxKind, SyntaxTree, TokenKind

    source_manager = SourceManager()
    source_manager.addUserDirectories(str(uvm_home() / "src"))
    source_manager.addUserDirectories(str(description.parent))
    wrapper = (
        '`include "uvm_macros.svh"\n'
        'class uc_coverage_check;\n'
        f'{members}\n'
        'endclass\n'
    )
    tree = SyntaxTree.fromText(wrapper, source_manager, name="coverage checker")
    errors = [diagnostic for diagnostic in tree.diagnostics if diagnostic.isError()]
    if errors:
        detail = DiagnosticEngine.reportAll(source_manager, errors[:5]).strip()
        raise ValueError(f"{description}: Coverage implementation contains SystemVerilog syntax errors\n{detail}")
    if tree.root.kind != SyntaxKind.ClassDeclaration:
        raise ValueError(f"{description}: Coverage fills must belong to the single generated class body")

    def location(token) -> str:
        loc = source_manager.getFullyExpandedLoc(token.location)
        filename = source_manager.getFullPath(loc.buffer)
        return f"{filename or description}:{source_manager.getLineNumber(loc)}:{source_manager.getColumnNumber(loc)}"

    paths = defaultdict(list)
    problems = []
    for item in tree.root.items:
        if item.kind != SyntaxKind.CovergroupDeclaration:
            problems.append(f"{location(item.getFirstToken())}: Coverage fills must only add content to generated covergroups")
    for group in tree.root.items:
        if group.kind != SyntaxKind.CovergroupDeclaration:
            continue
        group_path = (group.name.valueText,)
        paths[group_path].append(location(group.getFirstToken()))
        for point in group.members:
            if point.kind != SyntaxKind.Coverpoint:
                continue
            if point.label is None:
                problems.append(f"{location(point.coverpoint)}: Coverpoint requires an explicit name")
                continue
            point_name = point.label.name
            point_path = (*group_path, point_name.valueText)
            paths[point_path].append(location(point_name))
            for bin_node in point.members:
                if bin_node.kind == SyntaxKind.CoverageBins and bin_node.keyword.kind == TokenKind.BinsKeyword:
                    paths[(*point_path, bin_node.name.valueText)].append(location(bin_node.name))

    return paths, problems


def check_coverage_paths(plan_path: Path, description: Path, paths: dict[str, str]) -> None:
    """Require each planned group, point and ordinary bin to have one SV declaration."""
    groups = load_covergroups(plan_path)
    if paths.keys() != {group["id"] for group in groups}:
        raise ValueError(f"{description}: Coverage group paths do not match the test plan. Synchronize coverage paths first.")
    shell = render_coverage_shell(groups, paths)
    planned = _planned_paths(groups)
    actual, problems = _declared_paths(description, shell.members)
    for path in sorted(planned.keys() - actual.keys()):
        problems.append(f"{plan_path}: Missing SystemVerilog declaration for {planned[path]}（{'.'.join(path)}）")
    for path in sorted(actual.keys() - planned.keys()):
        problems.append(f"{', '.join(actual[path])}: Unexpected SystemVerilog declaration {'.'.join(path)}")
    for path, locations in sorted(actual.items()):
        if len(locations) > 1:
            problems.append(f"{', '.join(locations)}: Duplicate SystemVerilog declaration for {planned.get(path, '.'.join(path))}")
    if problems:
        raise ValueError("\n".join(problems))

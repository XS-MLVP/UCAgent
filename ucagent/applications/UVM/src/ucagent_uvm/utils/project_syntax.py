"""Validate project syntax before attempting a repair build."""

from pathlib import Path

from ucuvmgen.testbench import check_testbench


def check_project_syntax(description: Path, *, wired: bool = False, testplan: Path | None = None) -> None:
    report = check_testbench(description, testplan=testplan)
    result = report.wired_syntax if wired else report.syntax
    result.raise_for_errors()

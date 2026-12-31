"""Match planned coverage paths to explicit SystemVerilog declarations."""

from pathlib import Path

from ucagent import Checker
from ucuvmgen.testbench import check_testbench


class CoverageImplementationChecker(Checker):
    description = "Check the project's Coverage implementation."

    def __init__(self, plan_file, testbench_file, *, cfg, require_draft=False):
        super().__init__()
        self.plan_file = plan_file
        self.testbench_file = testbench_file
        self.require_draft = require_draft

    def do_check(self, **kwargs):
        """Check the actual SV coverage paths against the plan."""
        root = Path(self.workspace).resolve()
        description = root / self.testbench_file
        report = check_testbench(description, testplan=root / self.plan_file)
        try:
            if self.require_draft:
                report.wired_preview.raise_for_errors()
            report.coverage.raise_for_errors()
        except ValueError as error:
            return False, str(error)
        return True, "Coverage 的 SV 覆盖组、覆盖点及普通 bin 声明与 testplan 一一对应。"

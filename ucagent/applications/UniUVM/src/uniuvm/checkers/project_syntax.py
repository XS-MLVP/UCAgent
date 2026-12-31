"""Check the current project for SystemVerilog syntax errors."""

from pathlib import Path

from ucagent import Checker

from ..utils.project_syntax import check_project_syntax


class ProjectSyntaxChecker(Checker):
    def __init__(self, testbench_file, *, cfg, wired=False, plan_file=None):
        super().__init__()
        self.testbench_file = testbench_file
        self.wired = wired
        self.plan_file = plan_file

    def do_check(self, **kwargs):
        """Parse the current RTL and UVM sources and report syntax errors."""
        root = Path(self.workspace)
        testplan = root / self.plan_file if self.plan_file is not None else None
        try:
            check_project_syntax(root / self.testbench_file, wired=self.wired, testplan=testplan)
        except (OSError, RuntimeError, ValueError) as error:
            return False, str(error)
        return True, "当前项目的 RTL、UVM 模板及已有填充均通过 SV 语法检查。"

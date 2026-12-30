"""Require a successful compile for the current testbench sources."""

from pathlib import Path

from ucagent import Checker

from ..utils.sync_compile import _SESSIONS, _compile_status, _lock


class UvmSyncCompileChecker(Checker):
    def __init__(self, testbench_file, *, cfg):
        super().__init__()
        self.testbench_file = testbench_file

    def do_check(self, **kwargs):
        """Require a successful compile of the current generated tests and environment."""
        workspace = Path(self.workspace).resolve()
        project = workspace / Path(self.testbench_file).parent
        try:
            key = _SESSIONS.get(self.stage.name)
            if key is None:
                raise ValueError("当前阶段没有配置测试用例编译验收")
            with _lock:
                session = self.smanager_get_value(key)
                if not session:
                    return False, "请先调用 CompileUvmSync 编译完整的验证环境和测试用例。"
                status, message = _compile_status(
                    project, session, lambda current: self.smanager_set_value(key, current, persist=True),
                    workspace=workspace,
                )
                return status == "passed", message
        except (OSError, RuntimeError, ValueError) as error:
            return False, f"无法核对当前 UVM 编译输入：{error}"

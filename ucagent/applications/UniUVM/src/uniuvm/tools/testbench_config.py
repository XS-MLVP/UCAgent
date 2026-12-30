"""Expose generator configuration edits to UCAgent stages."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ucuvmgen.testbench.config import (
    AgentAction, apply_testbench_update, plan_agent_update, plan_coverage_update, plan_testbench_init, plan_tests_update,
)


class _TestbenchConfigTool(ManagerTool, BaseReadWrite):
    output_dir: Path = Path("uvm_project")

    def bind(self, manager):
        self.output_dir = Path(manager.agent.output_dir)
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _apply(self, planner, *args, **kwargs) -> str:
        workspace = Path(self.workspace).resolve()
        description = workspace / self.output_dir / "testbench.yaml"
        def check_path(path: Path) -> None:
            relative = path.resolve().relative_to(workspace).as_posix()
            writable, reason, _ = self.check_file(relative, for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(reason)

        try:
            update = planner(description, *args, **kwargs)
            written = apply_testbench_update(update, check_path=check_path)
            return "Updated:\n" + "\n".join(path.relative_to(workspace).as_posix() for path in written)
        except (OSError, ValueError) as error:
            return f"Testbench configuration update failed: {error}"


class InitUvmTestbenchArgs(BaseModel):
    project_name: str = Field(description="SystemVerilog project name used for generated classes and packages.")


class InitUvmTestbench(_TestbenchConfigTool):
    name: str = "InitUvmTestbench"
    description: str = "Create testbench.yaml, shared fills, and an initial generated preview."
    args_schema: type[BaseModel] = InitUvmTestbenchArgs

    def _run(self, project_name: str) -> str:
        return self._apply(plan_testbench_init, project_name, directory=Path(".uniuvm"))


class SetUvmTestbenchAgentArgs(BaseModel):
    action: AgentAction
    instance: str
    spec: str | None = Field(default=None, description="Existing Agent description path relative to testbench.yaml.")
    mode: Literal["active", "passive"] | None = None


class SetUvmTestbenchAgent(_TestbenchConfigTool):
    name: str = "SetUvmTestbenchAgent"
    description: str = "Add, update, or remove an agent instance in testbench.yaml. Refresh the preview and clear endpoint mappings for removed agents."
    args_schema: type[BaseModel] = SetUvmTestbenchAgentArgs

    def _run(self, action: AgentAction, instance: str, spec: str | None = None, mode: str | None = None) -> str:
        return self._apply(plan_agent_update, action, instance, spec=spec, mode=mode)


class SyncUvmCoverage(_TestbenchConfigTool):
    name: str = "SyncUvmCoverage"
    description: str = "Register coverage groups from testplan.yaml, create missing fills, and refresh the preview."

    def _run(self) -> str:
        return self._apply(plan_coverage_update)


class SyncUvmTests(_TestbenchConfigTool):
    name: str = "SyncUvmTests"
    description: str = "Register tests and shared sequence paths, create missing fills, and refresh the preview."

    def _run(self) -> str:
        return self._apply(plan_tests_update)

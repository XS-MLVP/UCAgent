"""Expose draft and complete testbench rendering to UCAgent stages."""

from pathlib import Path

from ucagent import BaseReadWrite, ManagerTool

from ucuvmgen.output import write_components
from ucuvmgen.testbench import refresh_testbench_preview
from ucuvmgen.testbench.tb import obsolete_tb_outputs, plan_tb


class GenerateUvmTestbench(ManagerTool, BaseReadWrite):
    name: str = "GenerateUvmTestbench"
    description: str = "Generate a complete testbench and its tests from the registered configuration and completed fills."
    output_dir: Path = Path("uvm_project")
    draft: bool = False

    def bind(self, manager):
        self.output_dir = Path(manager.agent.output_dir)
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self) -> str:
        workspace = Path(self.workspace).resolve()
        project = workspace / self.output_dir
        description = project / "testbench.yaml"
        def check_path(path: Path) -> None:
            relative = path.resolve().relative_to(workspace).as_posix()
            writable, reason, _ = self.check_file(relative, for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(reason)

        try:
            if self.draft:
                written = refresh_testbench_preview(
                    description, testplan=project / "testplan.yaml", check_path=check_path,
                )
            else:
                plan = plan_tb(description, require_plan=True)
                output = project / "generated"
                obsolete = obsolete_tb_outputs(plan, output)
                sources = {output / path: source for path, source in plan.sources.items()}
                for path in (*sources, *obsolete):
                    check_path(path)
                written = write_components(sources, input_files=plan.input_files, obsolete=obsolete)
            return "Generated:\n" + "\n".join(path.relative_to(workspace).as_posix() for path in written)
        except (OSError, ValueError) as error:
            return f"Testbench generation failed: {error}"


class GenerateUvmTestbenchDraft(GenerateUvmTestbench):
    name: str = "GenerateUvmTestbenchDraft"
    description: str = "Refresh the testbench preview after updating its inputs."
    draft: bool = True

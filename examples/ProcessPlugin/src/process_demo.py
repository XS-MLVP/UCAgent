"""Compile and simulate a bundled circuit through two host-selected executors."""

from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel

from ucagent import EmptyArgs, ExecutionRequest, Plugin, PluginContext, UCTool


def create_tool(context: PluginContext) -> UCTool:
    """Bind the host dispatcher and paths without exposing them as tool arguments."""
    cwd = str(context.workspace)
    source = str(context.plugin_root / "smoke.sv")
    processes = context.processes

    class RunIcarusSmoke(UCTool):
        """Run a fixed Icarus Verilog smoke test without a shell."""

        name: str = "RunIcarusSmoke"
        description: str = "Compile and simulate the bundled adder with Icarus Verilog."
        args_schema: type[BaseModel] = EmptyArgs

        def _run(self) -> str:
            """Require a fresh image and the expected simulation output."""
            with TemporaryDirectory() as scratch:
                image = Path(scratch) / "adder.vvp"
                build = processes.run(ExecutionRequest(
                    ("iverilog", "-g2012", "-o", str(image), source), cwd=cwd, timeout_s=10,
                ), profile="compile")
                if build.returncode:
                    return f"Compilation failed ({build.returncode}): {build.stderr}"
                if not image.is_file() or not image.stat().st_size:
                    return "Compilation produced no image."

                result = processes.run(ExecutionRequest(
                    ("vvp", str(image)), cwd=cwd, timeout_s=10,
                ), profile="simulation")
                if result.returncode or result.stdout.strip() != "PASS":
                    return f"Simulation failed ({result.returncode}): {result.stdout} {result.stderr}"
                return "PASS"

    return RunIcarusSmoke()


def get_plugin() -> Plugin:
    """Register the smoke test only when this example is selected."""
    return Plugin(
        name="process-demo", version="0.1.0", root=Path(__file__).resolve().parent,
        description="Dispatch compilation and simulation separately.",
        tool_factories=(create_tool,),
    )

"""Expose project-local Agent configuration operations to UCAgent stages."""

from pathlib import Path
import re

from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ucuvmgen.component import SV_IDENTIFIER
from ucuvmgen.agent import configure_sequence, init_agent


class InitUvmAgentArgs(BaseModel):
    agent_name: str = Field(description="Base name for the SystemVerilog types and packages, e.g. channel for channel_agent.")
    response: bool = Field(default=False, description="Create a separate response transaction.")


class InitUvmAgent(ManagerTool, BaseReadWrite):
    name: str = "InitUvmAgent"
    description: str = "Initialize a project-local Agent and return its spec path relative to testbench.yaml."
    args_schema: type[BaseModel] = InitUvmAgentArgs
    output_dir: Path = Path("uvm_project")

    def bind(self, manager):
        self.output_dir = Path(manager.agent.output_dir)
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, agent_name: str, response: bool = False) -> str:
        if re.fullmatch(SV_IDENTIFIER, agent_name) is None:
            return f"Agent name must be a valid SystemVerilog identifier: {agent_name}"

        workspace = Path(self.workspace).resolve()
        directory = Path(".uniuvm/agents") / f"{agent_name}_agent"
        destination = workspace / self.output_dir / directory
        try:
            relative = destination.relative_to(workspace)
            writable, reason, checked_path = self.check_dir(relative.as_posix(), for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(reason)
            init_agent(agent_name, Path(checked_path), response=response)
        except (OSError, ValueError) as error:
            return f"Could not initialize Agent: {error}"

        return f"Created Agent spec: {(directory / 'agent.yaml').as_posix()}"


class AddUvmAgentSequenceArgs(BaseModel):
    spec: str = Field(description="Existing Agent description path relative to testbench.yaml. Use the agent's spec value.")
    operation: str = Field(description="New Flat Sequence operation name, expressed as a SystemVerilog identifier.")


class AddUvmAgentSequence(ManagerTool, BaseReadWrite):
    name: str = "AddUvmAgentSequence"
    description: str = "Register a Flat Sequence in a project-local Agent, create its missing fill, and refresh the Agent preview."
    args_schema: type[BaseModel] = AddUvmAgentSequenceArgs
    output_dir: Path = Path("uvm_project")

    def bind(self, manager):
        self.output_dir = Path(manager.agent.output_dir)
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, spec: str, operation: str) -> str:
        workspace = Path(self.workspace).resolve()
        relative_spec = Path(spec)
        if relative_spec.is_absolute() or ".." in relative_spec.parts:
            return "Agent spec must be a path within the project relative to testbench.yaml."
        description = workspace / self.output_dir / relative_spec

        def check_path(path: Path, *, allow_missing: bool = True) -> None:
            relative = path.relative_to(workspace).as_posix()
            writable, reason, _ = self.check_file(relative, for_write=True, allow_missing=allow_missing)
            if not writable:
                raise ValueError(reason)

        try:
            check_path(description, allow_missing=False)
            written = configure_sequence(description, "add", operation, check_path=check_path)
        except (OSError, ValueError) as error:
            return f"Could not add Agent Sequence: {error}"

        paths = "\n".join(path.relative_to(workspace).as_posix() for path in written)
        return f"Registered sequences.{operation}. Edit the fill listed in the Agent description.\nUpdated:\n{paths}"

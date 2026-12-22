"""Expose project-local VIP configuration operations to UCAgent stages."""

from pathlib import Path
import re

from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ucuvmgen.component import SV_IDENTIFIER
from ucuvmgen.vip import configure_sequence, init_vip


class InitUvmVipArgs(BaseModel):
    vip_name: str = Field(description="VIP name used for the generated SystemVerilog types and packages.")
    response: bool = Field(default=False, description="Create a separate response transaction.")


class InitUvmVip(ManagerTool, BaseReadWrite):
    name: str = "InitUvmVip"
    description: str = "Initialize a project-local VIP and return its spec path relative to testbench.yaml."
    args_schema: type[BaseModel] = InitUvmVipArgs
    output_dir: Path = Path("uvm_project")

    def bind(self, manager):
        self.output_dir = Path(manager.agent.output_dir)
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, vip_name: str, response: bool = False) -> str:
        if re.fullmatch(SV_IDENTIFIER, vip_name) is None:
            return f"VIP name must be a valid SystemVerilog identifier: {vip_name}"

        workspace = Path(self.workspace).resolve()
        directory = Path("vip") / f"{vip_name}_vip"
        destination = workspace / self.output_dir / directory
        try:
            relative = destination.relative_to(workspace)
            writable, reason, checked_path = self.check_dir(relative.as_posix(), for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(reason)
            init_vip(vip_name, Path(checked_path), response=response)
        except (OSError, ValueError) as error:
            return f"Could not initialize VIP: {error}"

        return f"Created VIP spec: {(directory / 'vip.yaml').as_posix()}"


class AddUvmVipSequenceArgs(BaseModel):
    spec: str = Field(description="Existing VIP description path relative to testbench.yaml. Use the agent's spec value.")
    operation: str = Field(description="New Flat Sequence operation name, expressed as a SystemVerilog identifier.")


class AddUvmVipSequence(ManagerTool, BaseReadWrite):
    name: str = "AddUvmVipSequence"
    description: str = "Register a Flat Sequence in a project-local VIP, create its missing fill, and refresh the VIP preview."
    args_schema: type[BaseModel] = AddUvmVipSequenceArgs
    output_dir: Path = Path("uvm_project")

    def bind(self, manager):
        self.output_dir = Path(manager.agent.output_dir)
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, spec: str, operation: str) -> str:
        workspace = Path(self.workspace).resolve()
        relative_spec = Path(spec)
        if relative_spec.is_absolute() or ".." in relative_spec.parts:
            return "VIP spec must be a path within the project relative to testbench.yaml."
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
            return f"Could not add VIP Sequence: {error}"

        paths = "\n".join(path.relative_to(workspace).as_posix() for path in written)
        return f"Registered sequences.{operation}. Edit the fill listed in the VIP description.\nUpdated:\n{paths}"

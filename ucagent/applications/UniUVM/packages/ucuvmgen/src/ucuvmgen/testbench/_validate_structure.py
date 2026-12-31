"""Validate the testbench structure and the Agents it references."""

from collections.abc import Sequence
from functools import partial
from pathlib import Path
import re

from ..component import (
    Fill, SV_IDENTIFIER, load_description, load_fill, load_fill_as_include, load_nonempty_fill, relative_input_path,
)
from ..resources import uvm_home
from ._layout import work_dir
from .dut import plan_dut, resolve_dut_ports
from .env import AgentConfig, plan_project_env, validate_env_description
from .tb import render_tb_top
from .test import validate_test_paths
from ..agent.agent import AgentPlan, plan_agent


_DEFINITION_FIELDS = {"interface.declarations", "transaction.definition", "response_transaction.definition"}
_TRANSACTOR_FIELDS = {"agent.driver.drive_trans", "agent.monitor.collect_trans"}


def validate_testbench_structure(
    description: Path, *, check_connections: bool = False, testplan: Path | None = None,
) -> list[str]:
    """Validate and render the skeleton without publishing any generated files."""
    description = description.resolve()
    project = load_description(description)
    agents = validate_env_description(description, project)
    validate_test_paths(description, project.get("tests", {}))
    dut = plan_dut(description, project["tb"], agents, allow_pending_ports=True)
    if not dut.filelist.is_file():
        raise ValueError(f"{description}: tb.dut.filelist must name an existing file: {dut.filelist}")

    validate_referenced_agents(description, agents, library=work_dir(description, project) / "agents")

    check_mappings = check_connections and dut.ports is not None
    if check_mappings or dut.clock_reset is not None:
        resolve_dut_ports(description, dut, agents, require_vif_connections=check_mappings)
    if check_connections and dut.top_fill is not None:
        load_fill(description, "tb.top_fill", dut.top_fill.as_posix())

    def read_scaffold_fill(path: Path, field: str, filename: str) -> Fill:
        if path == description:
            fill = relative_input_path(path, field, filename)
            if not (path.parent / fill).exists():
                return Fill(fill, "")
        return load_fill_as_include(path, field, filename)

    env = plan_project_env(description, project, read_fill=read_scaffold_fill, draft=True, testplan=testplan)
    render_tb_top(env)
    return ["tb.dut.ports"] if dut.ports is None else []


def validate_referenced_agents(
    description: Path,
    agents: Sequence[AgentConfig],
    *,
    library: Path,
    require_definitions: bool = False,
    require_transactors: bool = False,
) -> None:
    """Validate each referenced Agent and check that generated type names are unique."""
    root = description.parent.resolve()
    names_by_source = {}
    sources_by_name = {}
    for agent in agents:
        expected_name = None
        if agent.spec.is_relative_to(library):
            parts = agent.spec.relative_to(library).parts
            if len(parts) == 2 and parts[1] == "agent.yaml":
                expected_name = _agent_directory_name(parts[0])
            if expected_name is None:
                raise ValueError(
                    f"{description}：env.agents.{agent.name}.spec must use {library}/<name>_agent/agent.yaml"
                )

        source = (root / agent.spec).resolve()
        if not source.is_file():
            raise ValueError(
                f"{description}：env.agents.{agent.name}.spec references a missing Agent description: {agent.spec}. "
                "Initialize the Agent or reference an existing description."
            )
        if source not in names_by_source:
            names_by_source[source] = _validate_agent_spec(
                source, require_definitions=require_definitions, require_transactors=require_transactors
            )
        name = names_by_source[source]
        if expected_name is not None and name != expected_name:
            raise ValueError(f"{source}: Agent name does not match its directory. Expected {expected_name}")
        previous = sources_by_name.setdefault(name, source)
        if previous != source:
            raise ValueError(f"{description}: Different Agent descriptions share the name {name}：{previous}, {source}")


def _agent_directory_name(directory: str) -> str | None:
    name = directory.removesuffix("_agent")
    if name != directory and re.fullmatch(SV_IDENTIFIER, name):
        return name
    return None


def _load_required_fill(spec: Path, field: str, filename: str, *, required_fields: set[str]) -> Fill:
    if field in required_fields:
        load_nonempty_fill(spec, field, filename)
    return load_fill_as_include(spec, field, filename)


def _check_agent_syntax(
    spec: Path, plan: AgentPlan, *, require_definitions: bool, require_transactors: bool
) -> None:
    from pyslang import DiagnosticEngine, SourceManager, SyntaxTree

    sources = {}
    if require_definitions:
        definitions = (f"{plan.interface_type}.sv", f"{plan.name}_txn_pkg.sv", f"{plan.name}_rsp_pkg.sv")
        sources.update((name, plan.sources[name]) for name in definitions if name in plan.sources)
    if require_transactors:
        # The generated Agent package includes UVM macros before these class headers.
        for role in ("driver", "monitor"):
            name = f"{plan.name}_{role}.svh"
            sources[name] = '`include "uvm_macros.svh"\n' + plan.sources[name]

    source_manager = SourceManager()
    source_manager.addUserDirectories(str(spec.resolve().parent))
    source_manager.addUserDirectories(str(uvm_home() / "src"))
    problems = []
    for name, source in sources.items():
        tree = SyntaxTree.fromText(source, source_manager, name=name)
        error = next((d for d in tree.diagnostics if d.isError()), None)
        if error is not None:
            problems.append(DiagnosticEngine.reportAll(source_manager, [error]).strip())
    if problems:
        raise ValueError(f"{spec}: Generated Agent sources contain SystemVerilog syntax errors\n" + "\n".join(problems))


def _validate_agent_spec(
    spec: Path,
    *,
    require_definitions: bool = False,
    require_transactors: bool = False,
) -> str:
    """Validate the Agent description and check the fill contents required by the selected check."""
    required_fields: set[str] = set()
    if require_definitions:
        required_fields.update(_DEFINITION_FIELDS)
    if require_transactors:
        required_fields.update(_TRANSACTOR_FIELDS)
    read_fill = (
        partial(_load_required_fill, required_fields=required_fields)
        if required_fields else load_fill_as_include
    )
    plan = plan_agent(spec, read_fill=read_fill)
    if required_fields:
        _check_agent_syntax(
            spec, plan, require_definitions=require_definitions, require_transactors=require_transactors,
        )
    return plan.name

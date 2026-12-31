"""Generate an Env and assemble its Agents from a structural description."""

from dataclasses import dataclass, field
from pathlib import Path
import re

from ..component import (
    FillLoader,
    SV_IDENTIFIER,
    load_fill,
    load_fill_as_include,
    load_description,
    relative_input_path,
    render_fill,
    validate_fields,
)
from ..agent.agent import AgentPlan, plan_agent
from ._layout import work_dir
from ._env_render import render_analysis_component, render_env, render_env_package, render_virtual_sequencer
from .clock_reset import ClockResetConfig, plan_clock_reset
from .coverage import load_covergroups, render_coverage_analysis, render_coverage_shell


RESERVED_ENV_INSTANCES = frozenset({"new", "vseqr", "build_phase", "connect_phase"})


@dataclass(frozen=True)
class AgentConfig:
    name: str
    mode: str
    spec: Path

    @property
    def bus_name(self) -> str:
        return f"{self.name}_bus"


@dataclass(frozen=True)
class AgentInstance(AgentConfig):
    plan: AgentPlan


@dataclass(frozen=True)
class EnvPlan:
    name: str
    agents: list[AgentInstance]
    sources: dict[Path, str]
    input_files: tuple[Path, ...]
    clock_reset: ClockResetConfig | None = None
    coverage_fills: dict[Path, str] = field(default_factory=dict)
    obsolete: tuple[Path, ...] = ()
    pending_agents: tuple[AgentConfig, ...] = ()
    coverage_paths: dict[str, str] = field(default_factory=dict)
    coverage_members: str = ""

    @property
    def test_package_name(self) -> str:
        return f"{self.name}_test_pkg"


def _instances(description: Path, group: str, values: object) -> dict:
    if not isinstance(values, dict):
        raise ValueError(f"{description}: env.{group} must be a mapping keyed by instance name")
    for name in values:
        if not re.fullmatch(SV_IDENTIFIER, name):
            raise ValueError(f"{description}: env.{group} contains invalid instance name {name}")
    return values


def validate_env_description(description: Path, project: object) -> list[AgentConfig]:
    """Validate the topology and paths without requiring implementations to exist."""
    sections = ("tb", "env", "tests") if isinstance(project, dict) and "tests" in project else ("tb", "env")
    fields = {"name": SV_IDENTIFIER}
    if isinstance(project, dict) and "work_dir" in project:
        fields["work_dir"] = None
    validate_fields(description, "project root", project, fields, groups=sections)
    work_dir(description, project)
    name = project["name"]
    values = project["env"]
    has_coverage = isinstance(values, dict) and "coverage" in values
    groups = ("agents", "scoreboards", "coverage") if has_coverage else ("agents", "scoreboards")
    validate_fields(description, "env", values, {}, groups=groups)
    agent_values = _instances(description, "agents", values["agents"])
    scoreboard_values = _instances(description, "scoreboards", values["scoreboards"])

    analysis_components = tuple(scoreboard_values)
    conflicts = agent_values.keys() & scoreboard_values.keys()
    if "coverage" in agent_values or "coverage" in scoreboard_values:
        conflicts.add("coverage")
    if "scoreboard" in agent_values and not scoreboard_values:
        conflicts.add("scoreboard")
    if values.get("coverage"):
        analysis_components += ("coverage",)
    conflicts |= (agent_values.keys() | scoreboard_values.keys()) & RESERVED_ENV_INSTANCES
    if conflicts:
        raise ValueError(f"{description}: Conflicting Env instance names: {', '.join(sorted(conflicts))}")
    class_names = {f"{name}_env", f"{name}_vseqr"}
    for instance in analysis_components:
        component_type = f"{name}_{instance}"
        component_classes = {component_type, f"{component_type}_inputs"}
        if class_names & component_classes:
            raise ValueError(f"{description}: Cannot derive a unique class name for Env component {instance}")
        class_names.update(component_classes)

    agents = []
    for instance, config in agent_values.items():
        section = f"env.agents.{instance}"
        validate_fields(description, section, config, {"spec": None, "mode": None})
        if config["mode"] not in {"active", "passive"}:
            raise ValueError(f"{description}: {section}.mode must be active or passive")
        spec = relative_input_path(description, f"{section}.spec", config["spec"])
        agents.append(AgentConfig(instance, config["mode"], spec))

    for instance, config in scoreboard_values.items():
        section = f"env.scoreboards.{instance}"
        fields = {"checks": None}
        if isinstance(config, dict) and "reference_model" in config:
            fields["reference_model"] = None
        validate_fields(description, section, config, fields)
        for field in fields:
            relative_input_path(description, f"{section}.{field}", config[field])
    if has_coverage:
        coverage = values["coverage"]
        fields = ("groups",) if isinstance(coverage, dict) and coverage else ()
        validate_fields(description, "env.coverage", coverage, {}, groups=fields)
        if fields:
            for group_id, fill in _instances(description, "coverage.groups", coverage["groups"]).items():
                relative_input_path(description, f"env.coverage.groups.{group_id}", fill)
    return agents


def plan_project_env(
    description: Path,
    project: object,
    *,
    read_fill: FillLoader = load_fill,
    draft: bool = False,
    allow_incomplete: bool = False,
    testplan: Path | None = None,
) -> EnvPlan:
    """Plan the Env declared in a testbench description."""
    configs = validate_env_description(description, project)
    clock_reset = plan_clock_reset(description, project["tb"])
    name = project["name"]
    values = project["env"]
    analysis_components = tuple(values["scoreboards"])
    if values.get("coverage"):
        analysis_components += ("coverage",)

    agents = []
    pending_agents = []
    plans = {}
    for config in configs:
        source = (description.parent / config.spec).resolve()
        if not source.is_file():
            if allow_incomplete and not source.exists():
                pending_agents.append(config)
                continue
            raise ValueError(f"{description}: env.agents.{config.name}.spec references a missing file: {config.spec}")
        if source not in plans:
            plans[source] = plan_agent(source, read_fill=read_fill)
        agents.append(AgentInstance(config.name, config.mode, config.spec, plans[source]))

    scoreboards = {}
    inputs = [description]
    for instance, config in values["scoreboards"].items():
        section = f"env.scoreboards.{instance}"
        checks = read_fill(description, f"{section}.checks", config["checks"])
        inputs.append((description.parent / checks.path).resolve())
        implementation = render_fill(checks, f"scoreboard.{instance}.checks", "  ")
        if "reference_model" in config:
            model = load_fill_as_include(
                description, f"{section}.reference_model", config["reference_model"], allow_missing=allow_incomplete,
            )
            inputs.append((description.parent / model.path).resolve())
            model_include = render_fill(model, f"scoreboard.{instance}.reference_model", "  ")
            implementation = f"{model_include}\n\n{implementation}"
        scoreboards[instance] = implementation
    coverage = None
    coverage_fills = {}
    registered = {}
    groups = []
    if values.get("coverage"):
        plan_file = testplan.resolve() if testplan is not None else None
        registered = values["coverage"]["groups"]
        if registered:
            if plan_file is not None and plan_file.is_file():
                planned = load_covergroups(plan_file, allow_missing=allow_incomplete)
                groups = [group for group in planned if group["id"] in registered]
                inputs.append(plan_file)
            described = {group["id"] for group in groups}
            groups.extend({"id": group_id} for group_id in registered if group_id not in described)
        coverage = render_coverage_shell(groups, registered)
        for group in groups:
            group_id = group["id"]
            filename = registered[group_id]
            field_name = f"env.coverage.groups.{group_id}"
            target = (description.parent / filename).resolve()
            if target in coverage_fills or target in inputs:
                raise ValueError(f"{description}: Coverage fill overlaps another input file: {filename}")
            if not draft or target.exists():
                read_fill(description, field_name, filename)
            coverage_fills[target] = coverage.fills[Path(filename)]
            inputs.append(target)
    outputs = {}
    if clock_reset is not None:
        source = Path(__file__).resolve().parents[1] / "templates" / "uc_clk_rst_if.sv"
        outputs[Path(source.name)] = source.read_text(encoding="utf-8")
        inputs.append(source)

    agent_names = set()
    obsolete = []
    for plan in plans.values():
        if clock_reset is not None and plan.interface_type == "uc_clk_rst_if":
            raise ValueError(f"{description}: Agent interface name uc_clk_rst_if conflicts with the shared clock and reset interface")
        if plan.name in agent_names:
            raise ValueError(f"{description}: Different agent descriptions use the same name: {plan.name}")
        agent_names.add(plan.name)

        agent_dir = Path("agents") / f"{plan.name}_agent"
        outputs.update({agent_dir / filename: source for filename, source in plan.sources.items()})
        obsolete.extend(agent_dir / filename for filename in plan.obsolete)
        inputs.extend(plan.input_files)

    env_dir = Path("env")
    env_headers = {}
    if agents and analysis_components:
        analysis_header = env_dir / "analysis" / f"{name}_imps.svh"
        env_headers[analysis_header] = "".join(f"`uvm_analysis_imp_decl(_{agent.name})\n" for agent in agents)

    for instance, implementation in scoreboards.items():
        env_headers[env_dir / f"{name}_{instance}.svh"] = render_analysis_component(
            f"{name}_{instance}",
            "uc_scoreboard_base",
            agents,
            implementation,
        )
    if coverage is not None:
        event, callbacks = render_coverage_analysis({agent.name: agent.plan.item_type for agent in agents}, groups)
        env_headers[env_dir / f"{name}_coverage.svh"] = render_analysis_component(
            f"{name}_coverage",
            "uc_coverage_base",
            agents,
            "\n".join(part for part in (event, coverage.members, callbacks) if part),
            constructor_lines=coverage.constructor_lines,
        )
    has_clock = clock_reset is not None
    env_headers[env_dir / f"{name}_vseqr.svh"] = render_virtual_sequencer(name, agents, has_clock=has_clock)
    env_headers[env_dir / f"{name}_env.svh"] = render_env(name, agents, analysis_components, has_clock=has_clock)
    outputs.update(env_headers)
    outputs[env_dir / f"{name}_env_pkg.sv"] = render_env_package(name, env_headers)
    return EnvPlan(name, agents, outputs, tuple(inputs), clock_reset, coverage_fills, tuple(obsolete), tuple(pending_agents),
                   registered, coverage.members if coverage is not None else "")


def plan_env(description: Path, *, testplan: Path | None = None) -> EnvPlan:
    description = description.resolve()
    return plan_project_env(description, load_description(description), testplan=testplan)

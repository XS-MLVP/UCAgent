"""Plan DUT configuration and map Agent interfaces to elaborated RTL ports."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import re

from ..component import SV_IDENTIFIER, load_fill_as_include, relative_input_path, validate_fields
from ..agent.agent import plan_agent
from ..agent.interface import read_interface_signals
from .clock_reset import ClockResetConfig, plan_clock_reset
from .env import AgentConfig, AgentInstance
from .rtl import RtlPort, read_ports


@dataclass(frozen=True)
class PortConnection:
    width: int
    endpoints: tuple[str, ...]


def _plan_port_mappings(
    description: Path, ports: object, agents: Sequence[AgentConfig]
) -> dict[str, tuple[str, ...]]:
    if not isinstance(ports, dict):
        raise ValueError(f"{description}: tb.dut.ports must map <agent_instance>.<signal> to DUT ports")

    agent_names = {agent.name for agent in agents}
    by_port: dict[str, list[str]] = {}
    for endpoint, port in ports.items():
        if re.fullmatch(rf"{SV_IDENTIFIER}\.{SV_IDENTIFIER}", endpoint) is None:
            raise ValueError(f"{description}: tb.dut.ports keys must use <agent_instance>.<signal>: {endpoint}")
        if not isinstance(port, str) or re.fullmatch(SV_IDENTIFIER, port) is None:
            raise ValueError(f"{description}: Endpoint {endpoint} must map to a valid DUT port name")
        agent_name = endpoint.split(".", 1)[0]
        if agent_name not in agent_names:
            raise ValueError(f"{description}: tb.dut.ports endpoint {endpoint} references unknown agent instance {agent_name}")
        by_port.setdefault(port, []).append(endpoint)

    return {port: tuple(endpoints) for port, endpoints in by_port.items()}


def _rtl_filelist(description: Path, filename: str) -> Path:
    relative = Path(filename)
    field = "tb.dut.filelist"
    if relative.is_absolute():
        raise ValueError(f"{description}: {field} must be relative to the description file")
    filelist = description.parent / relative
    if re.search(r'["\\\x00-\x1f\x7f]', str(filelist)):
        raise ValueError(f"{description}: {field} contains characters unsupported in a VCS file list")
    return filelist


@dataclass(frozen=True)
class DutPlan:
    module: str
    filelist: Path
    ports: dict[str, tuple[str, ...]] | None
    top_fill: Path | None
    clock_reset: ClockResetConfig | None = None
    unconnected: frozenset[str] = frozenset()


def plan_dut(
    description: Path, tb: object, agents: Sequence[AgentConfig], *, allow_pending_ports: bool = False
) -> DutPlan:
    fields = {"top_fill": None} if isinstance(tb, dict) and "top_fill" in tb else {}
    validate_fields(description, "tb", tb, fields, groups=("dut",))
    dut = tb["dut"]
    top_fill = relative_input_path(description, "tb.top_fill", tb["top_fill"]) if fields else None
    has_ports = isinstance(dut, dict) and "ports" in dut
    groups = ("ports",) if has_ports or not allow_pending_ports else ()
    if isinstance(dut, dict):
        groups += tuple(field for field in ("clock", "reset", "unconnected") if field in dut)
    validate_fields(description, "tb.dut", dut, {"module": SV_IDENTIFIER, "filelist": None}, groups=groups)
    filelist = _rtl_filelist(description, dut["filelist"])
    ports = None
    if has_ports:
        ports = _plan_port_mappings(description, dut["ports"], agents)
    unconnected = dut.get("unconnected", {})
    if not isinstance(unconnected, dict):
        raise ValueError(f"{description}: tb.dut.unconnected must map <agent_instance>.<signal> to a reason for leaving it unconnected")
    for endpoint, reason in unconnected.items():
        if re.fullmatch(rf"{SV_IDENTIFIER}\.{SV_IDENTIFIER}", endpoint) is None:
            raise ValueError(f"{description}: tb.dut.unconnected keys must use <agent_instance>.<signal>: {endpoint}")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{description}: tb.dut.unconnected.{endpoint} requires a reason for leaving it unconnected")
    return DutPlan(dut["module"], filelist, ports, top_fill, plan_clock_reset(description, tb), frozenset(unconnected))


def _validate_vif_connections(description: Path, dut: DutPlan, agents: Sequence[AgentConfig]) -> None:
    signals_by_spec = {}
    declared = set()
    for agent in agents:
        spec = (description.parent / agent.spec).resolve()
        if spec not in signals_by_spec:
            plan = agent.plan if isinstance(agent, AgentInstance) else plan_agent(spec, read_fill=load_fill_as_include)
            filename = f"{plan.interface_type}.sv"
            include_dirs = (description.parent.resolve(), spec.parent) if isinstance(agent, AgentInstance) else (spec.parent,)
            signals_by_spec[spec] = read_interface_signals(plan.sources[filename], filename, include_dirs)
        declared.update(f"{agent.name}.{signal}" for signal in signals_by_spec[spec])

    connected = {endpoint for endpoints in (dut.ports or {}).values() for endpoint in endpoints}
    listed = connected | dut.unconnected
    problems = []
    if unknown := listed - declared:
        problems.append(f"Endpoints are missing from their agent interfaces: {', '.join(sorted(unknown))}")
    if repeated := connected & dut.unconnected:
        problems.append(f"Endpoints appear in both tb.dut.ports and tb.dut.unconnected: {', '.join(sorted(repeated))}")
    if missing := declared - listed:
        problems.append(
            f"Unmapped VIF signals: {', '.join(sorted(missing))}. "
            "Map them in tb.dut.ports or give a reason in tb.dut.unconnected."
        )
    if problems:
        raise ValueError(f"{description}: \n" + "\n".join(problems))


def _validate_clock_reset_ports(
    description: Path,
    dut: DutPlan,
    rtl_ports: dict[str, RtlPort],
    agents: Sequence[AgentConfig],
) -> None:
    config = dut.clock_reset
    if config is None:
        return

    driven_ports = {"clock": config.clock_port}
    if config.reset is not None:
        driven_ports["reset"] = config.reset.port
    agents_by_name = {agent.name: agent for agent in agents}
    mappings = dut.ports or {}
    for field, port in driven_ports.items():
        rtl_port = rtl_ports.get(port)
        if rtl_port is None or not rtl_port.is_input or rtl_port.width != 1:
            raise ValueError(f"{description}: tb.dut.{field}.port must name a single-bit DUT input: {port}")
        for endpoint in mappings.get(port, ()):
            name, signal = endpoint.split(".", 1)
            agent = agents_by_name[name]
            if agent.mode != "active":
                continue
            plan = agent.plan if isinstance(agent, AgentInstance) else plan_agent(
                description.parent / agent.spec, read_fill=load_fill_as_include
            )
            if signal in plan.driven_signals:
                raise ValueError(f"{description}: DUT port {port} is driven by the template. Remove the driver on Agent endpoint {endpoint}.")


def resolve_dut_ports(
    description: Path, dut: DutPlan, agents: Sequence[AgentConfig], *,
    require_vif_connections: bool = True,
) -> dict[str, PortConnection]:
    if require_vif_connections:
        _validate_vif_connections(description, dut, agents)
    rtl_ports = read_ports(dut.filelist, dut.module)
    mappings = dut.ports or {}
    unknown = mappings.keys() - rtl_ports.keys()
    if unknown:
        raise ValueError(f"{description}: tb.dut.ports maps to unknown RTL ports: {', '.join(sorted(unknown))}")
    connections = {}
    interface_names = {agent.bus_name for agent in agents}
    _validate_clock_reset_ports(description, dut, rtl_ports, agents)
    for port, rtl_port in rtl_ports.items():
        if f"dut_{port}" in interface_names:
            raise ValueError(f"{description}: DUT signal dut_{port} has the same name as an agent interface instance")
        connections[port] = PortConnection(rtl_port.width, mappings.get(port, ()))
    return connections

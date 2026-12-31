"""Generic pyslang-based multi-module RTL topology and structural fact extractor."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .paths import direct_path

Name = Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z_0-9$.\[\]-]*$")]
Ident = Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z_0-9]*$")]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

PathKind = Literal[
    "direct",
    "bit_slice_or_concat",
    "combinational_glue",
    "constant_tie",
    "expression",
    "multi_driver",
    "unresolved",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ParameterInfo(Contract):
    value: str
    default_value: str | None = None
    is_overridden: bool = False


class PortBinding(Contract):
    port: str
    direction: Literal["input", "output", "inout"]
    width: int = Field(ge=1)
    expression: str
    binding_kind: Literal["net", "slice", "constant", "concat", "expression", "unconnected"]
    net: str | None = None
    slice: str | None = None
    constant_value: str | None = None
    referenced_nets: list[str] = Field(default_factory=list)


class InstanceInfo(Contract):
    instance_path: str
    instance_name: str
    module: str
    source_file: str | None = None
    source_line: int | None = None
    definition_file: str | None = None
    definition_line: int | None = None
    clock_ports: list[str] = Field(default_factory=list)
    clock_nets: list[str] = Field(default_factory=list)
    reset_ports: list[str] = Field(default_factory=list)
    reset_nets: list[str] = Field(default_factory=list)
    parameters: dict[str, ParameterInfo] = Field(default_factory=dict)
    ports: list[PortBinding] = Field(default_factory=list)


class TopPort(Contract):
    name: str
    direction: Literal["input", "output", "inout"]
    width: int = Field(ge=1)


class GlueLogic(Contract):
    kind: Literal["continuous_assign", "procedural"]
    source_file: str | None = None
    source_line: int | None = None
    expression: str
    targets: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


class ConstantTie(Contract):
    instance_path: str
    module: str
    port: str
    width: int = Field(ge=1)
    constant_value: str
    source: Literal["port_literal", "top_assign"]
    expression: str
    source_file: str | None = None
    source_line: int | None = None


class LinkEdge(Contract):
    source_instance: str
    source_module: str
    source_port: str
    source_width: int = Field(ge=1)
    target_instance: str
    target_module: str
    target_port: str
    target_width: int = Field(ge=1)
    net: str
    path_kind: PathKind
    source_slice: str | None = None
    target_slice: str | None = None
    glue_expressions: list[str] = Field(default_factory=list)
    requires_alignment_review: bool = False


class IntermediaryPath(Contract):
    source_instance: str
    source_module: str
    intermediary_instance: str
    intermediary_module: str
    target_instance: str
    target_module: str
    entry_nets: list[str] = Field(default_factory=list)
    exit_nets: list[str] = Field(default_factory=list)


class InstancePair(Contract):
    pair_id: str
    instance_a: str
    module_a: str
    instance_b: str
    module_b: str
    direct_link_count: int = Field(ge=0)
    transformed_link_count: int = Field(ge=0)
    shared_clocks: list[str] = Field(default_factory=list)
    clock_domain_status: Literal["same_clock", "multi_clock_or_cdc", "unknown"] = "unknown"
    shared_top_inputs: list[str] = Field(default_factory=list)
    links: list[LinkEdge] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)


class Topology(Contract):
    top: Ident
    rtl_files: dict[str, Hash] = Field(min_length=1)
    defines: list[str] = Field(default_factory=list)
    param_overrides: dict[str, str] = Field(default_factory=dict)
    top_ports: list[TopPort] = Field(default_factory=list)
    instances: list[InstanceInfo] = Field(default_factory=list)
    glue_logic: list[GlueLogic] = Field(default_factory=list)
    constant_ties: list[ConstantTie] = Field(default_factory=list)
    links: list[LinkEdge] = Field(default_factory=list)
    intermediary_paths: list[IntermediaryPath] = Field(default_factory=list)
    instance_pairs: list[InstancePair] = Field(default_factory=list)


def _discover_rtl_files(source: Path, top: str, filelist: str | None = None) -> tuple[Path, list[Path]]:
    """Resolve RTL files strictly within the source workspace (supports filelist.txt or recursive/flat discovery)."""
    source = source.resolve()
    search_root = source / top if (source / top).is_dir() and not list(source.glob("*.sv")) and not list(source.glob("*.v")) else source
    candidates: list[Path] = []
    if filelist:
        fl_path = direct_path(source, filelist)
        base = fl_path.parent
    elif (search_root / "filelist.txt").is_file():
        fl_path = direct_path(source, (search_root / "filelist.txt").relative_to(source).as_posix())
        base = fl_path.parent
    else:
        fl_path = None
        base = search_root

    if fl_path is not None:
        for raw_line in fl_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.split("//", 1)[0].split("#", 1)[0].strip()
            if not line or line.startswith("+") or line.startswith("-"):
                continue
            rel = (base / line).resolve()
            if not rel.is_relative_to(source):
                raise ValueError(f"filelist entry escapes workspace: {line}")
            checked = direct_path(source, rel.relative_to(source).as_posix())
            if not checked.is_file():
                raise ValueError(f"filelist entry does not exist: {line}")
            candidates.append(checked)
    else:
        for suffix in ("*.sv", "*.v"):
            for path in sorted(search_root.glob(suffix)):
                if path.is_file() and not path.is_symlink():
                    candidates.append(direct_path(source, path.relative_to(source).as_posix()))

    unique = list(dict.fromkeys(candidates))
    if not unique:
        raise ValueError(f"No .v/.sv RTL files found in {source.name}/ for top {top}")
    return source, unique


def _syntax_text(expr) -> str:
    if expr is None:
        return ""
    if getattr(expr, "syntax", None) is not None:
        return " ".join(str(expr.syntax).split())
    return str(expr)


def _source_location(source: Path, sm, node) -> tuple[str | None, int | None]:
    if node is None or getattr(node, "syntax", None) is None:
        return None, None
    loc = node.syntax.sourceRange.start
    if loc is None:
        return None, None
    try:
        line = sm.getLineNumber(loc)
        raw_name = sm.getFileName(loc)
    except Exception:
        return None, None
    if not raw_name:
        return None, line or None
    try:
        resolved = Path(raw_name).resolve()
        rel = resolved.relative_to(source).as_posix() if resolved.is_relative_to(source) else raw_name
    except OSError:
        rel = raw_name
    return rel, line or None


def _collect_symbol_refs(sv, expr) -> list[str]:
    """Collect distinct top-level net/variable/port symbol names referenced by an expression."""
    found: list[str] = []

    def visit(node):
        if isinstance(node, sv.NamedValueExpression):
            sym = node.symbol
            if sym is not None and sym.name and isinstance(
                sym, (sv.NetSymbol, sv.VariableSymbol, sv.PortSymbol)
            ):
                if sym.name not in found:
                    found.append(sym.name)

    if expr is not None:
        expr.visit(visit)
    return found


def _unwrap_expr(sv, expr):
    """Strip assignment wrappers and implicit width-preserving conversions."""
    while expr is not None:
        if isinstance(expr, sv.AssignmentExpression):
            expr = expr.left
        elif isinstance(expr, sv.ConversionExpression) and getattr(expr, "isImplicit", False):
            expr = expr.operand
        else:
            break
    return expr


def _constant_text(expr) -> str | None:
    val = getattr(expr, "constant", None)
    if val is not None:
        return str(val)
    return None


def _classify_port_binding(sv, connection) -> PortBinding:
    port = connection.port
    direction = {
        sv.ArgumentDirection.In: "input",
        sv.ArgumentDirection.Out: "output",
        sv.ArgumentDirection.InOut: "inout",
    }.get(port.direction)
    if direction is None:
        raise ValueError(f"Unsupported port direction on {port.name}")
    width = max(1, int(port.type.bitWidth or 1))
    raw_expr = connection.expression
    if raw_expr is None or isinstance(raw_expr, sv.EmptyArgumentExpression):
        return PortBinding(
            port=port.name,
            direction=direction,
            width=width,
            expression="",
            binding_kind="unconnected",
        )

    unwrapped = _unwrap_expr(sv, raw_expr)
    text = _syntax_text(unwrapped)
    refs = _collect_symbol_refs(sv, unwrapped)
    const = _constant_text(unwrapped)

    if const is not None and not refs:
        return PortBinding(
            port=port.name,
            direction=direction,
            width=width,
            expression=text or const,
            binding_kind="constant",
            constant_value=const,
        )
    if isinstance(unwrapped, sv.NamedValueExpression) and unwrapped.symbol is not None:
        return PortBinding(
            port=port.name,
            direction=direction,
            width=width,
            expression=text,
            binding_kind="net",
            net=unwrapped.symbol.name,
            referenced_nets=refs,
        )
    if isinstance(unwrapped, (sv.RangeSelectExpression, sv.ElementSelectExpression)):
        base = _unwrap_expr(sv, unwrapped.value)
        base_net = base.symbol.name if isinstance(base, sv.NamedValueExpression) and base.symbol else None
        slice_str = None
        if base_net and text.startswith(base_net):
            slice_str = text[len(base_net):].strip()
        return PortBinding(
            port=port.name,
            direction=direction,
            width=width,
            expression=text,
            binding_kind="slice",
            net=base_net,
            slice=slice_str,
            referenced_nets=refs,
        )
    if isinstance(unwrapped, (sv.ConcatenationExpression, sv.ReplicationExpression)):
        return PortBinding(
            port=port.name,
            direction=direction,
            width=width,
            expression=text,
            binding_kind="concat",
            referenced_nets=refs,
        )
    return PortBinding(
        port=port.name,
        direction=direction,
        width=width,
        expression=text,
        binding_kind="expression",
        referenced_nets=refs,
    )


def _iter_active_members(sv, scope):
    """Yield members of an InstanceBody including active generate blocks."""
    for sym in scope:
        if isinstance(sym, sv.GenerateBlockSymbol):
            if not sym.isUninstantiated:
                yield from _iter_active_members(sv, sym)
        elif isinstance(sym, sv.GenerateBlockArraySymbol):
            for entry in sym.entries:
                if not entry.isUninstantiated:
                    yield from _iter_active_members(sv, entry)
        else:
            yield sym


def _collect_procedural_io(sv, proc_sym) -> tuple[list[str], list[str]]:
    """Collect written targets and read sources of a top-level procedural block."""
    targets: list[str] = []
    sources: list[str] = []

    def visit(node):
        if isinstance(node, sv.AssignmentExpression):
            for name in _collect_symbol_refs(sv, node.left):
                if name not in targets:
                    targets.append(name)
            for name in _collect_symbol_refs(sv, node.right):
                if name not in sources:
                    sources.append(name)
            return sv.VisitAction.Skip
        if isinstance(node, sv.NamedValueExpression):
            sym = node.symbol
            if sym is not None and sym.name and isinstance(sym, (sv.NetSymbol, sv.VariableSymbol, sv.PortSymbol)):
                if sym.name not in sources:
                    sources.append(sym.name)
        return sv.VisitAction.Advance

    proc_sym.visit(visit)
    return targets, sources


def _extract_clock_reset_ports(sv, inst_sym, bindings: list[PortBinding]) -> tuple[list[str], list[str], list[str], list[str]]:
    """Infer clock and async-reset input ports directly from the instance's own procedural edge controls."""
    input_ports = {
        p.internalSymbol: p.name
        for p in inst_sym.body.portList
        if isinstance(p, sv.PortSymbol) and p.direction == sv.ArgumentDirection.In and p.internalSymbol is not None
    }
    clock_ports: list[str] = []
    reset_ports: list[str] = []

    def port_of(expr) -> str | None:
        unwrapped = _unwrap_expr(sv, expr)
        if isinstance(unwrapped, sv.NamedValueExpression) and unwrapped.symbol in input_ports:
            return input_ports[unwrapped.symbol]
        return None

    def collect_edges(timing) -> list[str]:
        found: list[str] = []
        if isinstance(timing, sv.SignalEventControl):
            if timing.edge in (sv.EdgeKind.PosEdge, sv.EdgeKind.NegEdge):
                name = port_of(timing.expr)
                if name and name not in found:
                    found.append(name)
        elif isinstance(timing, sv.EventListControl):
            for ev in timing.events:
                for name in collect_edges(ev):
                    if name not in found:
                        found.append(name)
        return found

    def visit(node):
        if isinstance(node, sv.InstanceSymbol) and node is not inst_sym:
            return sv.VisitAction.Skip
        if isinstance(node, sv.TimedStatement):
            edges = collect_edges(node.timing)
            if edges:
                if edges[0] not in clock_ports:
                    clock_ports.append(edges[0])
                for extra in edges[1:]:
                    if extra not in reset_ports and extra not in clock_ports:
                        reset_ports.append(extra)
        return sv.VisitAction.Advance

    inst_sym.body.visit(visit)
    binding_map = {b.port: b for b in bindings}
    clock_nets = sorted({binding_map[p].net for p in clock_ports if p in binding_map and binding_map[p].net})
    reset_nets = sorted({binding_map[p].net for p in reset_ports if p in binding_map and binding_map[p].net})
    return sorted(clock_ports), clock_nets, sorted(reset_ports), reset_nets


def _instance_parameters(sv, inst_sym) -> dict[str, ParameterInfo]:
    params: dict[str, ParameterInfo] = {}
    override_names: set[str] = set()
    try:
        parent = inst_sym.syntax.parent if inst_sym.syntax is not None else None
        if parent is not None and getattr(parent, "parameters", None) is not None:
            for item in parent.parameters.parameters:
                if hasattr(item, "name") and item.name is not None:
                    override_names.add(item.name.valueText)
                else:
                    # Positional override marks all non-local params as potentially overridden.
                    override_names.add("*")
    except Exception:
        pass
    for param in inst_sym.body.parameters:
        if getattr(param, "isLocalParam", False):
            continue
        default_val = None
        if getattr(param, "initializer", None) is not None:
            default_val = _syntax_text(param.initializer)
        val_str = str(param.value)
        overridden = param.name in override_names or ("*" in override_names and default_val is not None and default_val != val_str)
        params[param.name] = ParameterInfo(
            value=val_str,
            default_value=default_val,
            is_overridden=overridden,
        )
    return params


def decompose(
    source: Path,
    top: str,
    *,
    filelist: str | None = None,
    include_dirs: list[str] | None = None,
    defines: list[str] | None = None,
    param_overrides: dict[str, str] | None = None,
) -> Topology:
    """Elaborate any SystemVerilog/Verilog top module with pyslang and extract structural facts."""
    import pyslang as sv

    TypeAdapter(Ident).validate_python(top)
    root, files = _discover_rtl_files(Path(source), top, filelist=filelist)

    sm = sv.SourceManager()
    for inc in include_dirs or []:
        inc_path = direct_path(root, inc)
        if not inc_path.is_dir():
            raise ValueError(f"Include directory does not exist: {inc}")
        sm.addUserDirectories(str(inc_path))
    # Allow includes relative to each source file directory inside the workspace.
    for parent in dict.fromkeys(p.parent for p in files):
        sm.addUserDirectories(str(parent))

    bag = sv.Bag()
    comp_opts = sv.CompilationOptions()
    comp_opts.topModules = {top}
    overrides = dict(param_overrides or {})
    if overrides:
        comp_opts.paramOverrides = [f"{top}.{k}={v}" for k, v in sorted(overrides.items())]
    bag.compilationOptions = comp_opts

    pp_opts = sv.PreprocessorOptions()
    active_defines = list(defines or [])
    if active_defines:
        pp_opts.predefines = active_defines
    bag.preprocessorOptions = pp_opts

    compilation = sv.Compilation(bag)
    rtl_hashes: dict[str, str] = {}
    for path in files:
        rel = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        rtl_hashes[rel] = sha256(raw).hexdigest()
        tree = sv.SyntaxTree.fromFile(str(path), sm, bag)
        compilation.addSyntaxTree(tree)

    errors = [d for d in compilation.getAllDiagnostics() if d.isError()]
    tops = compilation.getRoot().topInstances
    if errors or len(tops) != 1 or tops[0].body.definition.name != top:
        rendered = sv.DiagnosticEngine.reportAll(sm, errors[:5]) if errors else f"top instances: {[t.name for t in tops]}"
        raise ValueError(f"Top {top} elaboration failed: {rendered[:1200]}")

    top_inst = tops[0]
    body = top_inst.body

    top_ports: list[TopPort] = []
    top_input_ports: set[str] = set()
    for p in body.portList:
        if not isinstance(p, sv.PortSymbol) or not p.name:
            continue
        direction = {
            sv.ArgumentDirection.In: "input",
            sv.ArgumentDirection.Out: "output",
            sv.ArgumentDirection.InOut: "inout",
        }.get(p.direction)
        if direction is None:
            continue
        top_ports.append(TopPort(name=p.name, direction=direction, width=max(1, int(p.type.bitWidth or 1))))
        if direction in ("input", "inout"):
            top_input_ports.add(p.name)

    instances: list[InstanceInfo] = []
    glue_logic: list[GlueLogic] = []
    constant_ties: list[ConstantTie] = []

    # Maps top-level net name -> drivers / sinks
    # driver entry: (inst_path, module, port_binding)
    net_drivers: dict[str, list[tuple[str, str, PortBinding]]] = {}
    net_sinks: dict[str, list[tuple[str, str, PortBinding]]] = {}
    # glue net propagation: target_net -> list[(source_net, glue_expr)]
    glue_edges: dict[str, list[tuple[str, GlueLogic]]] = {}
    const_assigned_nets: dict[str, tuple[str, GlueLogic]] = {}

    for sym in _iter_active_members(sv, body):
        if isinstance(sym, sv.InstanceSymbol):
            inst_path = f"{top}.{sym.name}"
            inst_file, inst_line = _source_location(root, sm, sym)
            def_file, def_line = _source_location(root, sm, sym.body.definition)
            bindings: list[PortBinding] = []
            for pc in sym.portConnections:
                if not isinstance(pc.port, sv.PortSymbol):
                    continue
                binding = _classify_port_binding(sv, pc)
                bindings.append(binding)
                if binding.binding_kind == "constant" and binding.direction == "input":
                    constant_ties.append(ConstantTie(
                        instance_path=inst_path,
                        module=sym.body.definition.name,
                        port=binding.port,
                        width=binding.width,
                        constant_value=binding.constant_value or binding.expression,
                        source="port_literal",
                        expression=binding.expression,
                        source_file=inst_file,
                        source_line=inst_line,
                    ))
                for ref_net in binding.referenced_nets:
                    if binding.direction in ("output", "inout"):
                        net_drivers.setdefault(ref_net, []).append((inst_path, sym.body.definition.name, binding))
                    if binding.direction in ("input", "inout"):
                        net_sinks.setdefault(ref_net, []).append((inst_path, sym.body.definition.name, binding))

            clk_ports, clk_nets, rst_ports, rst_nets = _extract_clock_reset_ports(sv, sym, bindings)
            instances.append(InstanceInfo(
                instance_path=inst_path,
                instance_name=sym.name,
                module=sym.body.definition.name,
                source_file=inst_file,
                source_line=inst_line,
                definition_file=def_file,
                definition_line=def_line,
                clock_ports=clk_ports,
                clock_nets=clk_nets,
                reset_ports=rst_ports,
                reset_nets=rst_nets,
                parameters=_instance_parameters(sv, sym),
                ports=bindings,
            ))
        elif isinstance(sym, sv.ContinuousAssignSymbol):
            assign = sym.assignment
            src_file, src_line = _source_location(root, sm, sym)
            targets = _collect_symbol_refs(sv, assign.left)
            sources = _collect_symbol_refs(sv, assign.right)
            expr_text = _syntax_text(assign)
            glue = GlueLogic(
                kind="continuous_assign",
                source_file=src_file,
                source_line=src_line,
                expression=expr_text,
                targets=targets,
                sources=sources,
            )
            glue_logic.append(glue)
            rhs_const = _constant_text(_unwrap_expr(sv, assign.right))
            if rhs_const is not None and not sources:
                for tgt in targets:
                    const_assigned_nets[tgt] = (rhs_const, glue)
            else:
                for tgt in targets:
                    for src_net in sources:
                        glue_edges.setdefault(tgt, []).append((src_net, glue))
        elif isinstance(sym, sv.ProceduralBlockSymbol):
            if sym.procedureKind in (sv.ProceduralBlockKind.Initial, sv.ProceduralBlockKind.Final):
                continue
            src_file, src_line = _source_location(root, sm, sym)
            targets, sources = _collect_procedural_io(sv, sym)
            if targets or sources:
                glue = GlueLogic(
                    kind="procedural",
                    source_file=src_file,
                    source_line=src_line,
                    expression=_syntax_text(sym)[:400],
                    targets=targets,
                    sources=sources,
                )
                glue_logic.append(glue)
                for tgt in targets:
                    for src_net in sources:
                        glue_edges.setdefault(tgt, []).append((src_net, glue))

    # Record constant ties propagated via top-level `assign net = const;`
    for net_name, (const_val, glue) in const_assigned_nets.items():
        for inst_path, mod_name, binding in net_sinks.get(net_name, []):
            if binding.binding_kind in ("net", "slice"):
                constant_ties.append(ConstantTie(
                    instance_path=inst_path,
                    module=mod_name,
                    port=binding.port,
                    width=binding.width,
                    constant_value=const_val,
                    source="top_assign",
                    expression=glue.expression,
                    source_file=glue.source_file,
                    source_line=glue.source_line,
                ))

    links: list[LinkEdge] = []
    seen_edges: set[tuple] = set()

    # 1. Direct / slice / concat / multi-driver links sharing the same net
    for net_name in sorted(set(net_drivers) & set(net_sinks)):
        drivers = net_drivers[net_name]
        sinks = net_sinks[net_name]
        multi_driver = len(drivers) > 1 or net_name in glue_edges or net_name in top_input_ports
        for s_inst, s_mod, s_bind in drivers:
            for t_inst, t_mod, t_bind in sinks:
                if s_inst == t_inst:
                    continue
                if multi_driver:
                    pkind: PathKind = "multi_driver"
                elif s_bind.binding_kind == "net" and t_bind.binding_kind == "net" and s_bind.width == t_bind.width:
                    pkind = "direct"
                elif s_bind.binding_kind in ("net", "slice", "concat") and t_bind.binding_kind in ("net", "slice", "concat"):
                    pkind = "bit_slice_or_concat"
                else:
                    pkind = "expression"
                key = (s_inst, s_bind.port, t_inst, t_bind.port, net_name, pkind)
                if key in seen_edges:
                    continue
                seen_edges.add(key)
                links.append(LinkEdge(
                    source_instance=s_inst,
                    source_module=s_mod,
                    source_port=s_bind.port,
                    source_width=s_bind.width,
                    target_instance=t_inst,
                    target_module=t_mod,
                    target_port=t_bind.port,
                    target_width=t_bind.width,
                    net=net_name,
                    path_kind=pkind,
                    source_slice=s_bind.slice,
                    target_slice=t_bind.slice,
                    requires_alignment_review=(pkind != "direct"),
                ))

    # 2. Glue-mediated links (bounded backward traversal from sink nets through top-level glue logic)
    for sink_net, sinks in sorted(net_sinks.items()):
        if sink_net not in glue_edges:
            continue
        # BFS up to depth 4 across top-level glue assignments
        frontier = [(sink_net, [])]
        visited = {sink_net}
        reached_drivers: list[tuple[str, list[str]]] = []
        for _ in range(4):
            next_frontier = []
            for cur_net, exprs in frontier:
                for src_net, glue in glue_edges.get(cur_net, []):
                    chain = [*exprs, glue.expression]
                    if src_net in net_drivers:
                        reached_drivers.append((src_net, chain))
                    if src_net not in visited and src_net in glue_edges:
                        visited.add(src_net)
                        next_frontier.append((src_net, chain))
            frontier = next_frontier
            if not frontier:
                break
        for src_net, chain in reached_drivers:
            for s_inst, s_mod, s_bind in net_drivers[src_net]:
                for t_inst, t_mod, t_bind in sinks:
                    if s_inst == t_inst:
                        continue
                    key = (s_inst, s_bind.port, t_inst, t_bind.port, f"{src_net}->{sink_net}", "combinational_glue")
                    if key in seen_edges:
                        continue
                    seen_edges.add(key)
                    links.append(LinkEdge(
                        source_instance=s_inst,
                        source_module=s_mod,
                        source_port=s_bind.port,
                        source_width=s_bind.width,
                        target_instance=t_inst,
                        target_module=t_mod,
                        target_port=t_bind.port,
                        target_width=t_bind.width,
                        net=f"{src_net}->{sink_net}",
                        path_kind="combinational_glue",
                        source_slice=s_bind.slice,
                        target_slice=t_bind.slice,
                        glue_expressions=list(dict.fromkeys(chain)),
                        requires_alignment_review=True,
                    ))

    # 3. Discover 2-hop intermediary module paths (A -> M -> B) so indirect paths are never mistaken for direct links
    outgoing: dict[str, dict[str, list[str]]] = {}
    for edge in links:
        outgoing.setdefault(edge.source_instance, {}).setdefault(edge.target_instance, []).append(edge.net)
    inst_by_path = {inst.instance_path: inst for inst in instances}
    intermediary_paths: list[IntermediaryPath] = []
    for mid, dst_map in sorted(outgoing.items()):
        srcs = [src for src, targets in outgoing.items() if mid in targets and src != mid]
        for src in sorted(srcs):
            for dst, exit_nets in sorted(dst_map.items()):
                if dst in (src, mid):
                    continue
                intermediary_paths.append(IntermediaryPath(
                    source_instance=src,
                    source_module=inst_by_path[src].module,
                    intermediary_instance=mid,
                    intermediary_module=inst_by_path[mid].module,
                    target_instance=dst,
                    target_module=inst_by_path[dst].module,
                    entry_nets=sorted(set(outgoing[src][mid])),
                    exit_nets=sorted(set(exit_nets)),
                ))

    # 4. Cluster links into sparse adjacent instance pairs with structural and clock-domain risk flags
    tied_instances = {tie.instance_path for tie in constant_ties}
    pair_links: dict[tuple[str, str], list[LinkEdge]] = {}
    for edge in links:
        a, b = sorted((edge.source_instance, edge.target_instance))
        pair_links.setdefault((a, b), []).append(edge)

    # Also compute shared top-level inputs per pair
    inst_top_inputs: dict[str, set[str]] = {}
    for inst in instances:
        shared = set()
        for pb in inst.ports:
            if pb.direction in ("input", "inout"):
                shared.update(n for n in pb.referenced_nets if n in top_input_ports)
        inst_top_inputs[inst.instance_path] = shared

    # Multi-sink nets across instances (fanout indicator)
    multi_sink_nets = {net for net, sinks in net_sinks.items() if len({s[0] for s in sinks}) > 1}

    instance_pairs: list[InstancePair] = []
    for (a_path, b_path), edges in sorted(pair_links.items()):
        inst_a, inst_b = inst_by_path[a_path], inst_by_path[b_path]
        direct_count = sum(1 for e in edges if e.path_kind == "direct")
        transformed_count = len(edges) - direct_count
        clks_a, clks_b = set(inst_a.clock_nets), set(inst_b.clock_nets)
        shared_clocks = sorted(clks_a & clks_b)
        if not clks_a or not clks_b:
            clk_status: Literal["same_clock", "multi_clock_or_cdc", "unknown"] = "unknown"
        elif clks_a == clks_b and len(clks_a) == 1:
            clk_status = "same_clock"
        else:
            clk_status = "multi_clock_or_cdc"

        flags: list[str] = []
        directions = {(e.source_instance, e.target_instance) for e in edges}
        if len(directions) > 1:
            flags.append("bidirectional_signals")
        if clk_status == "multi_clock_or_cdc":
            flags.append("possible_cdc")
        if any(e.path_kind == "combinational_glue" for e in edges):
            flags.append("has_combinational_glue")
        if any(e.path_kind in ("bit_slice_or_concat", "expression", "multi_driver") for e in edges):
            flags.append("has_transformed_connection")
        if any(p.is_overridden for p in (*inst_a.parameters.values(), *inst_b.parameters.values())):
            flags.append("has_parameter_override")
        if a_path in tied_instances or b_path in tied_instances:
            flags.append("has_constant_tie")
        if any(e.net in multi_sink_nets for e in edges):
            flags.append("multi_sink_fanout")

        pair_id = f"{inst_a.instance_name}__{inst_b.instance_name}"
        instance_pairs.append(InstancePair(
            pair_id=pair_id,
            instance_a=a_path,
            module_a=inst_a.module,
            instance_b=b_path,
            module_b=inst_b.module,
            direct_link_count=direct_count,
            transformed_link_count=transformed_count,
            shared_clocks=shared_clocks,
            clock_domain_status=clk_status,
            shared_top_inputs=sorted(inst_top_inputs[a_path] & inst_top_inputs[b_path]),
            links=edges,
            risk_flags=flags,
        ))

    return Topology(
        top=top,
        rtl_files=rtl_hashes,
        defines=active_defines,
        param_overrides=overrides,
        top_ports=top_ports,
        instances=instances,
        glue_logic=glue_logic,
        constant_ties=constant_ties,
        links=links,
        intermediary_paths=intermediary_paths,
        instance_pairs=instance_pairs,
    )

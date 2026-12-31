"""Extract typed ports and bounded assignment facts with the slang HDL frontend."""

from __future__ import annotations

import importlib
import re

from .verilog import strip_comments


def load_frontend():
    """Load the plugin-owned frontend or explain how to restore its dependency."""
    try:
        return importlib.import_module("pyslang")
    except ImportError as exc:
        raise ValueError("Missing pyslang; install the RTL2Spec plugin dependencies and retry") from exc


def slang_source_line(tree, offset) -> int:
    """Return a one-based physical source line for a pyslang source offset."""
    return tree.sourceManager.getLineNumber(offset)


def syntax_tree(text: str):
    """Parse an explicit source view without reading includes or guessing invalid syntax."""
    slang = load_frontend()
    # Inputs are already preprocessed within the allowed source tree. A syntax
    # parse must never let an include perform an additional filesystem read.
    if "`" in text:
        from .verilog import VerilogPreprocessor

        tree = slang.SyntaxTree.fromText(VerilogPreprocessor().process(text)[0])
    else:
        tree = slang.SyntaxTree.fromText(text)
    check_syntax(slang, tree)
    return slang, tree


def check_syntax(slang, tree) -> None:
    """Report bounded syntax diagnostics from the current compilation unit."""
    errors = [item for item in tree.diagnostics if item.isError()]
    if errors:
        details = slang.DiagnosticEngine.reportAll(tree.sourceManager, errors[:5])
        raise ValueError("Invalid SystemVerilog source: " + details[:2000])


def module_declarations(slang, tree, module: str) -> list:
    """Find active declarations for the selected module."""
    declarations = []

    def visit(node):
        """Collect matching module declarations from the syntax tree."""
        if (isinstance(node, slang.SyntaxNode) and node.kind == slang.SyntaxKind.ModuleDeclaration
                and node.header.name.valueText == module):
            declarations.append(node)

    tree.root.visit(visit)
    return declarations


def module_lines(text: str, module: str) -> list[int]:
    """Locate actual module declarations, excluding comments and string literals."""
    slang, tree = syntax_tree(text)
    return [slang_source_line(tree, node.sourceRange.start) for node in module_declarations(slang, tree, module)]


def active_declaration(slang, tree, module: str):
    """Select exactly one active definition of the requested module."""
    declarations = module_declarations(slang, tree, module)
    if len(declarations) != 1:
        raise ValueError(f"expected exactly one definition of {module}, found {len(declarations)}")
    return declarations[0]


def active_module_header(slang, tree, module: str) -> str:
    """Render the header only after verifying the module has a unique active declaration."""
    printer = slang.SyntaxPrinter()
    printer.setIncludeComments(False)
    printer.setIncludeDirectives(False)
    printer.setIncludeSkipped(False)
    printer.setExpandMacros(True)
    printer.print(active_declaration(slang, tree, module).header)
    return printer.str().strip()


def elaborated_top(text: str, module: str, overrides: dict | None, *, split_view=False):
    """Resolve one top in the specified parameter context, retaining its compilation and source map."""
    slang, tree = syntax_tree(text)
    options = slang.CompilationOptions()
    if split_view:
        options.flags = slang.CompilationFlags.IgnoreUnknownModules
    options.topModules = {module}
    options.paramOverrides = [f"{module}.{name}={value}" for name, value in (overrides or {}).items()]
    bag = slang.Bag()
    bag.compilationOptions = options
    compilation = slang.Compilation(bag)
    compilation.addSyntaxTree(tree)
    tops = compilation.getRoot().topInstances
    errors = [item for item in compilation.getAllDiagnostics() if item.isError()]
    if errors:
        details = slang.DiagnosticEngine.reportAll(tree.sourceManager, errors[:5])
        raise ValueError("SystemVerilog elaboration failed: " + details[:2000])
    if len(tops) != 1 or tops[0].body.definition.name != module:
        raise ValueError(f"Expected exactly one top module {module}; select its compilation files")
    return slang, tree, compilation, tops[0].body


def typed_ports(text: str, module: str, overrides: dict | None = None) -> list[dict]:
    """Elaborate one selected top and return exact fixed-size integral port shapes."""
    slang, tree, compilation, body = elaborated_top(text, module, overrides)
    nonansi_ranges = {}

    def collect_port_declarations(node):
        """Collect active non-ANSI declaration ranges for the selected module."""
        if not isinstance(node, slang.SyntaxNode) or node.kind != slang.SyntaxKind.PortDeclaration:
            return
        owner = node.parent
        if not (
            isinstance(owner, slang.SyntaxNode)
            and owner.kind == slang.SyntaxKind.ModuleDeclaration
            and owner.header.name.valueText == module
        ):
            return
        for declarator in node.declarators:
            nonansi_ranges[declarator.name.valueText] = (
                slang_source_line(tree, node.sourceRange.start),
                slang_source_line(tree, node.sourceRange.end),
            )

    tree.root.visit(collect_port_declarations)
    parameters = {item.name for item in body.parameters if not item.isLocalParam}
    if set(overrides or {}) - parameters:
        raise ValueError("Unknown or non-overridable parameters: " + ", ".join(sorted(set(overrides) - parameters)))
    ports = []
    for index, port in enumerate(body.portList):
        if port.kind != slang.SymbolKind.Port:
            raise ValueError(f"Unsupported interface port {port.name}; supply an integral port view")
        direction = {slang.ArgumentDirection.In: "input", slang.ArgumentDirection.Out: "output",
                     slang.ArgumentDirection.InOut: "inout"}.get(port.direction)
        if direction is None or not port.name:
            raise ValueError("Unsupported unnamed or ref port; supply named input/output/inout ports")
        datatype = port.type.canonicalType
        unpacked = []
        while datatype.isUnpackedArray and datatype.isFixedSize:
            bounds = datatype.fixedRange
            unpacked.append(f"[{bounds.left}:{bounds.right}]")
            datatype = datatype.arrayElementType.canonicalType
        canonical_datatype = datatype
        if not datatype.isIntegral or not datatype.isFixedSize or datatype.bitWidth <= 0:
            raise ValueError(f"Unsupported non-integral or dynamic port type for {port.name}: {port.type}")
        width = datatype.bitWidth
        signedness = "signed" if datatype.isSigned else "unsigned"
        packed = []
        while datatype.isPackedArray:
            bounds = datatype.fixedRange
            packed.append(f"[{bounds.left}:{bounds.right}]")
            datatype = datatype.arrayElementType.canonicalType
        declaration_start, declaration_end = nonansi_ranges.get(
            port.name,
            (
                slang_source_line(tree, port.syntax.sourceRange.start),
                slang_source_line(tree, port.syntax.sourceRange.end),
            ),
        )
        header_start = slang_source_line(tree, port.syntax.sourceRange.start)
        header_end = slang_source_line(tree, port.syntax.sourceRange.end)
        ports.append({"index": index, "direction": direction, "name": port.name,
                      "range": "".join(packed), "width": width,
                      "unpacked_range": "".join(unpacked), "type": str(port.type),
                      "signedness": signedness,
                      "canonical_type": str(canonical_datatype),
                      "packed_dimensions": "".join(packed),
                      "unpacked_dimensions": "".join(unpacked),
                      # externalLoc points at the direction/type declaration for
                      # non-ANSI ports and at the ANSI declaration otherwise.
                      "source_line": declaration_start,
                      "source_end_line": declaration_end,
                      "header_line": header_start,
                      "header_end_line": header_end})
    return ports


def constant_decodes(text: str, module: str, overrides: dict | None) -> dict:
    """Index whole-input constant tests in direct selects, positive guards and ordinary case labels."""
    directives = re.sub(r'"(?:\\.|[^"\\])*"', '""', strip_comments(text))
    if '`' in re.sub(r'(?m)^[ \t]*`(?:timescale|default_nettype|celldefine|endcelldefine)\b[^\n]*', '', directives):
        return {}
    slang, tree, compilation, body = elaborated_top(text, module, overrides)
    inputs = {port.internalSymbol: port.name for port in body.portList if port.direction == slang.ArgumentDirection.In}
    found = {}

    def record(address, constant, location):
        """Bind only a full input (not a slice or cast) to an elaborated, known integer."""
        while isinstance(address, slang.ConversionExpression) and address.isImplicit and address.operand.type.bitWidth <= address.type.bitWidth:
            address = address.operand
        value = constant.constant
        if not isinstance(address, slang.NamedValueExpression) or address.symbol not in inputs or value is None:
            return
        if isinstance(value.value, slang.SVInt) and not value.value.hasUnknown:
            start = slang_source_line(tree, location.start)
            end = slang_source_line(tree, location.end)
            found.setdefault(inputs[address.symbol], []).append((start, end, int(value.value)))

    def collect(node):
        """Ignore other instances, inactive generate branches, and non-dispatch expressions."""
        if isinstance(node, slang.Symbol) and node.kind not in {
            slang.SymbolKind.InstanceBody, slang.SymbolKind.GenerateBlock, slang.SymbolKind.GenerateBlockArray,
            slang.SymbolKind.ProceduralBlock, slang.SymbolKind.StatementBlock, slang.SymbolKind.ContinuousAssign,
        }:
            return slang.VisitAction.Skip
        if isinstance(node, slang.GenerateBlockSymbol) and node.isUninstantiated:
            return slang.VisitAction.Skip
        if isinstance(node, slang.ProceduralBlockSymbol) and node.procedureKind in {
            slang.ProceduralBlockKind.Initial, slang.ProceduralBlockKind.Final,
        }:
            return slang.VisitAction.Skip
        if isinstance(node, slang.CaseStatement) and node.condition == slang.CaseStatementCondition.Normal:
            for group in node.items:
                for label in group.expressions:
                    record(node.expr, label, label.sourceRange)
        if isinstance(node, (slang.ConditionalStatement, slang.ConditionalExpression)):
            pending = [condition.expr for condition in node.conditions if condition.pattern is None]
        elif isinstance(node, slang.ContinuousAssignSymbol) and isinstance(node.assignment, slang.AssignmentExpression):
            pending = [node.assignment.right]
        else:
            return
        while pending:
            expr = pending.pop()
            if not isinstance(expr, slang.BinaryExpression):
                continue
            if expr.op == slang.BinaryOperator.LogicalAnd:
                pending.extend((expr.left, expr.right))
            elif expr.op == slang.BinaryOperator.Equality:
                record(expr.left, expr.right, expr.sourceRange)
                record(expr.right, expr.left, expr.sourceRange)

    body.visit(collect)
    return found


def state_drive_lines(text: str, module: str) -> set[int]:
    """Locate assignments and instance connections in the selected active module."""
    slang, tree = syntax_tree(text)
    lines = set()
    kind = slang.SyntaxKind

    def collect_line(part):
        if isinstance(part, slang.Token) and part.rawText:
            lines.add(slang_source_line(tree, part.location))

    def visit(node):
        if not isinstance(node, slang.SyntaxNode):
            return
        if node.kind == kind.Declarator:
            if node.parent.kind not in {kind.NetDeclaration, kind.DataDeclaration} or node.initializer is None:
                return
        elif node.kind == kind.NamedPortConnection:
            if node.expr is None and node.openParen.kind == slang.TokenKind.OpenParenthesis:
                return
        elif not (node.kind.name.endswith('AssignmentExpression') and hasattr(node, 'left')) and node.kind not in {
            kind.OrderedPortConnection, kind.WildcardPortConnection,
        }:
            return
        node.visit(collect_line)

    for declaration in module_declarations(slang, tree, module):
        declaration.visit(visit)
    return lines


def assignment_facts(text: str, module: str, *, analysis: bool = False, reset_port: str | None = None,
                     captured_children: bool = False) -> list[dict]:
    """Extract assignments with exact guards/events, excluding unsupported control scopes."""
    # Re-preprocessing authored evidence without its compilation-unit macro
    # state could turn an inactive branch into a fact about the selected build.
    directives = re.sub(r'"(?:\\.|[^"\\])*"', '""', strip_comments(text))
    directives = re.sub(r"(?m)^[ \t]*`(?:timescale|default_nettype|celldefine|endcelldefine)\b[^\n]*", "", directives)
    if "`" in directives:
        raise ValueError(f"Assignment facts require the captured preprocessed RTL view for macros/includes/conditional compilation; cite evidence/{module}.preprocessed.sv if available, otherwise use no_deterministic_fact and explain the unresolved compilation context")
    slang, tree = syntax_tree(text)
    facts = []

    def visit(node):
        """Inspect assignment nodes while preserving their enclosing process conditions."""
        if not isinstance(node, slang.SyntaxNode):
            return
        if (analysis or captured_children) and node.kind == slang.SyntaxKind.NetDeclaration:
            owner = node.parent
            if (owner.kind == slang.SyntaxKind.ModuleDeclaration and (captured_children or owner.header.name.valueText == module)
                    and node.delay is None):
                for decl in node.declarators:
                    if isinstance(decl, slang.SyntaxNode) and decl.initializer is not None:
                        facts.append({"lhs": decl.name.valueText, "rhs": str(decl.initializer.expr).strip(),
                                      "operator": "=", "process": "continuous", "event": None, "guards": [],
                                      "start_line": slang_source_line(tree, decl.sourceRange.start),
                                      "end_line": slang_source_line(tree, decl.sourceRange.end)})
            return
        if node.kind not in {
            slang.SyntaxKind.AssignmentExpression, slang.SyntaxKind.NonblockingAssignmentExpression,
        }:
            return
        if node.right.kind == slang.SyntaxKind.TimingControlExpression:
            return
        parent = node.parent
        guards = []
        event = None
        event_edge = None
        async_guard = None
        edge_triggered = False
        event_line = None
        event_guard_depth = 0
        process = None
        while parent is not None:
            kind = parent.kind
            if kind == slang.SyntaxKind.ContinuousAssign:
                if parent.delay is not None:
                    return
                process = "continuous"
            elif kind == slang.SyntaxKind.ConditionalStatement:
                # ElseClause is a separate child, so ancestry records polarity.
                child = node
                while child.parent != parent:
                    child = child.parent
                guards.append({"condition": str(parent.predicate).strip(),
                               "branch": "else" if child.kind == slang.SyntaxKind.ElseClause else "then"})
            elif kind == slang.SyntaxKind.TimingControlStatement:
                if event is not None or parent.timingControl.kind not in {
                    slang.SyntaxKind.EventControl, slang.SyntaxKind.EventControlWithExpression,
                    slang.SyntaxKind.ImplicitEventControl,
                }:
                    return
                if parent.timingControl.kind != slang.SyntaxKind.ImplicitEventControl:
                    event_signals = []

                    def collect_event_signal(child):
                        """Count explicit signal event terms without interpreting their predicates."""
                        if (isinstance(child, slang.SyntaxNode)
                                and child.kind == slang.SyntaxKind.SignalEventExpression):
                            event_signals.append(child)

                    parent.timingControl.visit(collect_event_signal)
                    edges = [str(signal.edge).strip() for signal in event_signals]
                    if len(edges) != 1:
                        if not (len(edges) > 1 and guards and all(edge in {'posedge', 'negedge', 'edge'} for edge in edges)):
                            return
                        if not analysis:
                            if len(edges) != 2:
                                return
                            async_guard = guards[-1]
                    event_edge = edges[0]
                    edge_triggered = all(edge in {'posedge', 'negedge'} for edge in edges)
                event = str(parent.timingControl).strip()
                if reset_port is not None:
                    event_line = slang_source_line(tree, parent.timingControl.sourceRange.start)
                    event_guard_depth = len(guards)
            elif kind in {slang.SyntaxKind.AlwaysBlock, slang.SyntaxKind.AlwaysFFBlock,
                          slang.SyntaxKind.AlwaysCombBlock, slang.SyntaxKind.AlwaysLatchBlock}:
                process = str(parent.keyword).strip()
            elif kind == slang.SyntaxKind.ModuleDeclaration:
                if process is None or (not captured_children and str(parent.header.name.valueText) != module):
                    return
                # A plain eventless ``always`` is an infinite zero-delay
                # process, not a bounded combinational fact.  always_comb and
                # always_latch intentionally have implicit sensitivity and are
                # handled as valid eventless processes.
                if process in {"always", "always_ff"} and event is None:
                    return
                if process == "always_ff" and event_edge not in {"posedge", "negedge", "edge"}:
                    return
                start = tree.sourceManager.getLineNumber(node.sourceRange.start)
                end = tree.sourceManager.getLineNumber(node.sourceRange.end)
                fact = {"lhs": str(node.left).strip(), "rhs": str(node.right).strip(),
                        "operator": node.operatorToken.rawText, "process": process,
                        "event": event, "guards": list(reversed(guards)),
                        "start_line": start, "end_line": end}
                if async_guard is not None:
                    if async_guard is not guards[-1]:
                        return
                    name = re.fullmatch(r'[!~]?\s*([a-zA-Z_]\w*)', async_guard['condition'])
                    branch = {**async_guard, 'branch': 'then'}
                    if not name or not reset_mode({**fact, 'guards': [branch]}, name[1]):
                        return
                if event_line is not None:
                    fact.update(event_line=event_line, event_guard_depth=len(guards) - event_guard_depth,
                                direct_target=(node.left.identifier.valueText
                                               if node.left.kind == slang.SyntaxKind.IdentifierName else None),
                                edge_triggered=edge_triggered and process in {'always', 'always_ff'})
                facts.append(fact)
                return
            elif kind not in {slang.SyntaxKind.ExpressionStatement, slang.SyntaxKind.SequentialBlockStatement,
                              slang.SyntaxKind.ElseClause}:
                # Case, loop, generate and function scopes need their own
                # semantics; accepting them as an unconditional fact is unsafe.
                return
            parent = parent.parent

    tree.root.visit(visit)
    return facts


def instance_outputs(text, module, ports, view, child_view, limit=8):
    """Follow one named direct connection, retaining unresolved sites without guessing direction."""
    slang, tree = syntax_tree(text)
    top = active_declaration(slang, tree, module)
    outputs = {port['name'] for port in ports if port['direction'] == 'output'}
    destinations = {name: [{'subject': name}] for name in outputs}
    for member in top.members:
        if member.kind != slang.SyntaxKind.ContinuousAssign or member.delay is not None:
            continue
        for assignment in member.assignments:
            if (isinstance(assignment, slang.SyntaxNode) and assignment.left.kind == slang.SyntaxKind.IdentifierName
                    and assignment.right.kind == slang.SyntaxKind.IdentifierName and assignment.left.identifier.valueText in outputs):
                wire = assignment.right.identifier.valueText
                destinations.setdefault(wire, []).append({
                    'subject': assignment.left.identifier.valueText, 'wire': wire,
                    'assign_line': slang_source_line(tree, assignment.sourceRange.start),
                })
    captured = {member.header.name.valueText for member in getattr(tree.root, 'members', [])
                if member.kind == slang.SyntaxKind.ModuleDeclaration}
    cache = {}
    samples = {'resolved': [], 'unresolved': []}
    counts = dict.fromkeys(samples, 0)

    def drivers(name):
        try:
            if name in captured:
                path, content, child_ports = view, text, typed_ports(text, name)
            else:
                source = child_view(name)
                if source is None:
                    return 'missing_module'
                path, content, child_ports = source
            declared = {port['name']: [] for port in child_ports if port['direction'] == 'output'}
            for fact in assignment_facts(content, name, analysis=True):
                if fact['lhs'] in declared:
                    declared[fact['lhs']].append(fact)
            return path, declared
        except ValueError:
            return 'unsupported_module'

    for node in top.members:
        if node.kind != slang.SyntaxKind.HierarchyInstantiation:
            continue
        name = node.type.valueText
        for part in node.instances:
            if not isinstance(part, slang.SyntaxNode) or part.decl is None:
                continue
            for conn in part.connections:
                if conn.kind != slang.SyntaxKind.NamedPortConnection or conn.expr is None:
                    continue
                net = str(conn.expr).strip()
                if net not in destinations:
                    continue
                site = {'module': name, 'instance': part.decl.name.valueText,
                        'port': conn.name.valueText, 'line': slang_source_line(tree, conn.sourceRange.start)}
                if node.parameters is not None or part.decl.dimensions:
                    site['reason'] = 'specialized_instance'
                else:
                    if name not in cache:
                        cache[name] = drivers(name)
                    result = cache[name]
                    if isinstance(result, str):
                        site['reason'] = result
                    else:
                        path, declared = result
                        if site['port'] not in declared:
                            continue
                        assignments = declared[site['port']]
                        if assignments:
                            site.update(path=path, count=len(assignments), assignments=assignments[:2])
                        else:
                            site.update(path=path, reason='no_local_assignment')
                status = 'unresolved' if 'reason' in site else 'resolved'
                for destination in destinations[net]:
                    counts[status] += 1
                    if len(samples[status]) < limit:
                        samples[status].append({**destination, **site})
    return {key: {'count': counts[key], 'examples': sites} for key, sites in samples.items()}


def expression_tokens(value: str, *, event: bool = False) -> tuple[str, ...]:
    """Compare HDL text as tokens so whitespace/comments cannot change literal contents."""
    wrapper = "always " + value + ";" if event else "assign __value = " + value + ";"
    slang, tree = syntax_tree("module __fact; " + wrapper + " endmodule")
    if tree.root.kind != slang.SyntaxKind.ModuleDeclaration or len(tree.root.members) != 1:
        raise ValueError("Expected one HDL expression or event; remove extra statements or declarations")
    member = tree.root.members[0]
    if event:
        if (member.kind != slang.SyntaxKind.AlwaysBlock
                or member.statement.kind != slang.SyntaxKind.TimingControlStatement
                or member.statement.statement.kind != slang.SyntaxKind.EmptyStatement
                or member.statement.timingControl.kind not in {
                    slang.SyntaxKind.EventControl, slang.SyntaxKind.EventControlWithExpression,
                    slang.SyntaxKind.ImplicitEventControl,
                }):
            raise ValueError("Expected one HDL event control such as @(posedge clock)")
        expression = member.statement.timingControl
    else:
        if member.kind != slang.SyntaxKind.ContinuousAssign or len(member.assignments) != 1:
            raise ValueError("Expected one HDL expression; remove extra assignments")
        expression = member.assignments[0].right
    tokens = []
    expression.visit(lambda child: tokens.append(child.rawText) if isinstance(child, slang.Token) else None)
    return tuple(tokens)


def port_shape(port: dict) -> str:
    """Serialize direction, packed element width and any fixed unpacked dimensions."""
    direction = {"input": "I", "output": "O", "inout": "IO"}[port["direction"]]
    return f"{direction}/{port['width']}" + port.get("unpacked_range", "")


def has_reset_port(ports: list[dict], name: str) -> bool:
    """Identify the configured input by its exact RTL name."""
    return any(port['name'] == name and port['direction'] == 'input' for port in ports)


def reset_mode(fact: dict, name: str) -> str | None:
    """Classify an outer reset branch with a clock edge and optional matching reset edge."""
    if (fact['process'] not in {'always', 'always_ff'} or not fact['event'] or not fact['guards']
            or fact['guards'][0]['branch'] != 'then' or fact.get('event_guard_depth')):
        return None
    condition = expression_tokens(fact['guards'][0]['condition'])
    if condition not in {(name,), ('!', name), ('~', name)}:
        return None
    polarity = 'high' if condition == (name,) else 'low'
    edges = {'posedge': 'high', 'negedge': 'low'}
    event = expression_tokens(fact['event'], event=True)
    match event:
        case ('@', '(', edge, clock, ')') if edge in edges and clock != name:
            return f'sync_active_{polarity}'
        case ('@', '(', edge, first, 'or' | ',', other, second, ')') if (
            edge in edges and other in edges and first != second and name in (first, second)
            and edges[edge if first == name else other] == polarity
        ):
            return f'async_active_{polarity}'
    return None


def observe_reset(text: str, module: str, ports: list[dict], path: str, name: str) -> dict:
    """Describe supported reset idioms observed in the captured XiangShan root view."""
    present = has_reset_port(ports, name)
    result = {'port': name, 'has_reset_port': present, 'status': 'no_reset_port', 'samples': [], 'evidence_lines': []}
    if not present:
        result['reason'] = 'missing_input'
        return result
    port = next(port for port in ports if port['name'] == name)
    if port['width'] != 1 or any(port.get(key) for key in ('range', 'packed_dimensions', 'unpacked_range')):
        result.update(status='undetermined', reason='reset_input_is_not_scalar')
        return result
    samples = {}
    try:
        for fact in assignment_facts(text, module, analysis=True, reset_port=name):
            if (not fact.get('event_line') or not fact['guards'] or fact['guards'][0]['branch'] != 'then'
                    or name not in expression_tokens(fact['guards'][0]['condition'])):
                continue
            mode = reset_mode(fact, name) or 'undetermined'
            samples.setdefault(mode, {'mode': mode, 'event': fact['event'][:160],
                                      'condition': fact['guards'][0]['condition'][:80],
                                      'evidence': {'path': path, 'start_line': fact['event_line'], 'end_line': fact['end_line']}})
    except ValueError:
        result.update(status='undetermined', reason='cannot_extract_assignments')
        return result
    result['status'] = ('mixed' if len(samples.keys() - {'undetermined'}) > 1 else
                        'undetermined' if 'undetermined' in samples else next(iter(samples), 'unobserved_in_top'))
    result['samples'] = list(samples.values())
    result['evidence_lines'] = [sample['evidence'] for sample in samples.values()]
    return result

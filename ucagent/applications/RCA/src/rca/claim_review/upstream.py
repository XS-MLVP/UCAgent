"""Find candidate input producers in a partial SoC export, without inferring reachability."""

from .locations import rtl_top
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import json
import re

from toffee_ut.workspace.paths import direct_path, local_path


def producers(work, archive, parent, pins, *, depth=12, downstream=False):
    import pyslang as sv

    def identifier(value):
        if not re.fullmatch(r"[A-Za-z_]\w*", value):
            raise ValueError("Expected a simple RTL identifier")
        return value

    if not 1 <= depth <= 32 or not 1 <= len(pins) <= 64 or len(set(pins)) != len(pins):
        raise ValueError("Expected distinct inputs and bounded depth")
    meta = json.loads(direct_path(work / "record.json").read_bytes())
    raw = direct_path(work / "inputs.lock").read_bytes()
    if sha256(raw).hexdigest() != meta["inputs"]:
        raise ValueError("Changed source inventory")
    inventory = json.loads(raw)
    top = identifier(rtl_top(work, work.name))
    anchors = {top: f"{top}_RTL/{top}.sv", identifier(parent): f"contract-context/{parent}.sv"}
    if len(anchors) != 2:
        raise ValueError("Expected distinct parent and DUT")
    sources = {}
    kinds = sv.SyntaxKind

    @lru_cache(None)
    def module(name):
        path = direct_path(local_path(archive, identifier(name) + ".sv"))
        if not path.is_file():
            if name in anchors:
                raise ValueError("Missing anchor module")
            return None
        data = path.read_bytes()
        digest = sha256(data).hexdigest()
        if name in anchors:
            rel = anchors[name]
            if inventory.get(rel) != digest or direct_path(local_path(work, rel)).read_bytes() != data:
                raise ValueError("Archive does not match the frozen input")
        text = data.decode()
        if re.search(r"(?m)^\s*`include\b", text):
            raise ValueError("Use self-contained SystemVerilog files")
        tree = sv.SyntaxTree.fromText(text)
        root = tree.root
        if (any(d.isError() for d in tree.diagnostics) or root.kind != kinds.ModuleDeclaration
                or root.header.name.valueText != name):
            raise ValueError(f"Expected a single parseable module in {path.name}")
        sources[name] = digest
        lines = text.splitlines()
        ports, links, assigns, uses = {}, defaultdict(list), defaultdict(list), defaultdict(list)
        direction = ""
        for port in root.header.ports.ports:
            if port.kind == kinds.ImplicitAnsiPort:
                direction = port.header.direction.valueText or direction
                ports[port.declarator.name.valueText] = direction

        def location(node):
            start = tree.sourceManager.getLineNumber(node.sourceRange.start)
            end = tree.sourceManager.getLineNumber(node.sourceRange.end)
            return dict(module=name, start=start, end=end, text="\n".join(lines[start - 1:end]))

        def index_reads(node, expr, **extra):
            if not downstream or name == top:
                return
            refs = set()

            def collect(item):
                if item.kind == kinds.IdentifierName:
                    refs.add(item.identifier.valueText)

            expr.visit(collect)
            edge = dict(**location(node), **extra)
            if extra["use"] == "assignment":
                guards = []
                current = node
                while current.parent is not None:
                    enclosing = current.parent
                    if enclosing.kind == kinds.ConditionalStatement:
                        positive = enclosing.statement.sourceRange.start == current.sourceRange.start
                        guards.append(dict(**location(enclosing.predicate), positive=positive))
                    current = enclosing
                if guards:
                    edge["guards"] = guards
            for ref in refs:
                uses[ref].append(edge)

        for member in root.members:
            if member.kind == kinds.NetDeclaration:
                for decl in member.declarators:
                    if decl.kind == kinds.Declarator and decl.initializer:
                        rhs = decl.initializer.expr
                        index_reads(decl, rhs, use="wire")
                        other = rhs.identifier.valueText if rhs.kind == kinds.IdentifierName else None
                        assigns[decl.name.valueText].append(dict(rhs=other, operator="wire", **location(decl)))
            if member.kind == kinds.HierarchyInstantiation:
                for inst in member.instances:
                    if inst.kind != kinds.HierarchicalInstance or not inst.decl:
                        continue
                    for c in inst.connections:
                        if c.kind != kinds.NamedPortConnection or c.expr is None:
                            continue
                        signal = c.expr.getFirstToken()
                        if signal.kind == sv.TokenKind.Identifier and signal.location == c.expr.getLastToken().location:
                            links[signal.valueText].append(dict(
                                child=member.type.valueText, instance=inst.decl.name.valueText,
                                port=c.name.valueText, **location(c)))
                        else:
                            index_reads(c, c.expr, use="port_expression", child=member.type.valueText,
                                        instance=inst.decl.name.valueText, port=c.name.valueText)
        if name != top:
            def visit(node):
                if node.kind in (kinds.AssignmentExpression, kinds.NonblockingAssignmentExpression):
                    index_reads(node, node.right, use="assignment")
                    if node.left.kind == kinds.IdentifierName:
                        other = node.right.identifier.valueText if node.right.kind == kinds.IdentifierName else None
                        assigns[node.left.identifier.valueText].append(dict(
                            rhs=other, operator=node.operatorToken.rawText, **location(node)))
            root.visit(visit)
        return ports, links, assigns, uses

    ports, _, _, _ = module(top)
    _, links, _, _ = module(parent)

    remaining = 2048

    def follow(name, signal, route, visited=frozenset()):
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise ValueError("Producer search exceeded its traversal budget")
        if (name, signal) in visited:
            return [dict(stop="cycle", route=route)]
        visited = visited | {(name, signal)}
        if len(route) >= depth:
            return [dict(stop="depth", route=route)]
        _, connections, assigns, uses = module(name)
        paths = []
        if downstream:
            paths.extend(dict(stop="read_candidate", route=route + [edge]) for edge in uses.get(signal, ()))
        for item in ([] if downstream else assigns.get(signal, ())):
            if item["rhs"]:
                paths.extend(follow(name, item["rhs"], route + [item], visited))
            else:
                paths.append(dict(stop="expression", route=route + [item]))
        for edge in connections.get(signal, ()):
            child = edge["child"]
            if child == top and name == parent:
                continue
            info = module(child)
            if not info:
                paths.append(dict(stop="missing_module", route=route + [edge]))
            elif info[0].get(edge["port"]) == ("input" if downstream else "output"):
                paths.extend(follow(child, edge["port"], route + [edge], visited))
        return paths or [dict(stop="unresolved", route=route)]

    results = {}
    for pin in pins:
        if ports.get(identifier(pin)) != ("output" if downstream else "input"):
            raise ValueError("Unexpected DUT port direction")
        paths = []
        for signal, conns in links.items():
            for link in conns:
                if link["child"] == top and link["port"] == pin:
                    paths.extend(follow(parent, signal, [link]))
        results[pin] = paths or [dict(stop="unconnected_or_complex", route=[])]
    return dict(scope="syntax_candidates_only", inputs=meta["inputs"], sources=sources, paths=results)

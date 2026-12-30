"""Elaborate pinned SystemVerilog and trace structural paths to observed outputs."""
from collections import defaultdict, deque


def drivers(dut, sources):
    """Index assignments and instance connections by elaborated destination."""
    try:
        import pyslang as sv
    except ImportError as exc:
        raise ValueError('RTL tracing requires pyslang >=9,<10') from exc
    manager = sv.SourceManager()
    compilation = sv.Compilation()
    for path, text in sources.items():
        if '\x60' in text:
            raise ValueError('Select preprocessed RTL without external directives')
        compilation.addSyntaxTree(sv.SyntaxTree.fromText(text, manager, name=path))
    tops = [item for item in compilation.getRoot().topInstances if item.name == dut]
    if len(tops) != 1 or any(d.isError() for d in compilation.getAllDiagnostics()):
        raise ValueError('Could not elaborate the pinned DUT and its dependencies')
    graph = defaultdict(list)

    def names(expr):
        """Collect elaborated signal identities referenced by an expression."""
        found = set()

        def collect(item):
            """Visit elaborated signals, connections, branches and assignment nodes."""
            if isinstance(item, sv.NamedValueExpression):
                found.add(item.symbol.hierarchicalPath)

        expr.visit(collect)
        return found

    def add(target, expr, data, control, guards, kind, registered=False):
        """Record one source-located driver and its dependency categories."""
        pos = expr.sourceRange.start
        graph[target].append(dict(target=target, kind=kind, path=str(manager.getFileName(pos)),
                                  line=manager.getLineNumber(pos), register=registered,
                                  expression=' '.join(str(expr.syntax).split()),
                                  data=sorted(data), control=sorted(control), guards=guards))

    def walk(tree, control, guards):
        """Traverse a branch while preserving its inherited control guards."""
        def branch(stmt, conditions, label):
            """Propagate branch predicates into the selected statement traversal."""
            if stmt is not None:
                deps = control.union(*(names(c) for c in conditions))
                walk(stmt, deps, [*guards, label])

        def collect(item):
            """Visit elaborated signals, connections, branches and assignment nodes."""
            if isinstance(item, sv.InstanceSymbol):
                for connection in item.portConnections:
                    port, expr = connection.port, connection.expression
                    if expr is None or port.internalSymbol is None:
                        continue
                    signal = port.internalSymbol.hierarchicalPath
                    if port.direction == sv.ArgumentDirection.In:
                        add(signal, expr, names(expr), set(), [], 'input')
                    elif port.direction == sv.ArgumentDirection.Out and isinstance(expr, sv.AssignmentExpression):
                        if isinstance(expr.left, sv.NamedValueExpression):
                            add(expr.left.symbol.hierarchicalPath, expr.left, {signal}, set(), [], 'output')
            if isinstance(item, sv.ConditionalStatement):
                tests = [condition.expr for condition in item.conditions]
                label = ' && '.join(str(test.syntax).strip() for test in tests)
                branch(item.ifTrue, tests, label)
                branch(item.ifFalse, tests, f'!({label})')
                return sv.VisitAction.Skip
            if isinstance(item, sv.CaseStatement):
                for group in item.items:
                    values = ', '.join(str(val.syntax).strip() for val in group.expressions)
                    branch(group.stmt, [item.expr, *group.expressions], f'{item.expr.syntax} in {values}')
                branch(item.defaultCase, [item.expr], f'{item.expr.syntax} default')
                return sv.VisitAction.Skip
            if not isinstance(item, sv.AssignmentExpression) or item.syntax is None:
                return
            lhs = item.left
            while isinstance(lhs, (sv.ElementSelectExpression, sv.RangeSelectExpression)):
                lhs = lhs.value
            if not isinstance(lhs, sv.NamedValueExpression):
                return sv.VisitAction.Skip
            target = lhs.symbol.hierarchicalPath
            data = {target} if item.isCompound else set()
            controls = control | (names(item.left) - {target})
            conditions = list(guards)

            def dependencies(expr):
                """Separate conditional guards from assignment data dependencies."""
                if isinstance(expr, sv.ConditionalExpression):
                    for condition in expr.conditions:
                        controls.update(names(condition.expr))
                        conditions.append(str(condition.expr.syntax).strip())
                    expr.left.visit(dependencies)
                    expr.right.visit(dependencies)
                    return sv.VisitAction.Skip
                if isinstance(expr, sv.NamedValueExpression):
                    data.add(expr.symbol.hierarchicalPath)

            item.right.visit(dependencies)
            add(target, item, data, controls, conditions, 'assignment', item.isNonBlocking)
            return sv.VisitAction.Skip

        tree.visit(collect)

    walk(tops[0], set(), [])
    return dict(graph)


def trace(graph, sink, signal, path, line):
    """Find an unambiguous assignment and a shortest dependency path, bounding feedback."""
    queue = deque([(sink, [])])
    seen = set()
    matches = []
    while queue:
        current, route = queue.popleft()
        if current in seen:
            continue
        seen.add(current)
        for edge in graph.get(current, []):
            if (edge['kind'] == 'assignment' and edge['path'] == path and edge['line'] == line
                    and signal in (current, current.rsplit('.', 1)[-1])):
                chain = [dict(edge, via='anchor'), *reversed(route)]
                matches.append(dict(sink=sink, path=chain, register_boundaries=sum(e['register'] for e in chain)))
            for kind in ('data', 'control'):
                for name in edge[kind]:
                    if name not in seen:
                        queue.append((name, [*route, dict(edge, via=kind, source=name)]))
    if len(matches) != 1:
        raise ValueError('Expected one reachable assignment. Check hierarchy, output, driver and source line.')
    return matches[0]

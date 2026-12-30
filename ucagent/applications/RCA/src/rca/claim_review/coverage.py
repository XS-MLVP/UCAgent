"""Exact contract sources for independent review. No inference from a DUT or CASE name."""

from collections import defaultdict
from pathlib import Path
import re

from toffee_ut.workspace.paths import direct_path, digest, local_path
from .contract_refs import contract_context

ROLES = ('producer', 'consumer', 'timing_source')


def _pins(plan, key):
    """Select declared ports and the actual ports used by each mechanical check."""
    ports = {}

    def add(direction, *names):
        for name in names:
            if name:
                pin = name.rsplit('.', 1)[-1]
                if ports.setdefault(pin, direction) != direction:
                    raise ValueError(f'{key}: inconsistent direction for {pin}')

    item = plan.interface_contracts.get(key)
    if item:
        add('Input', *item.inputs)
        add('Output', *item.outputs)
    scope = plan.scope_checks.get(key)
    if scope:
        add(
            'Input',
            scope.reset,
            scope.event_valid,
            scope.request_valid,
            *scope.arguments.values(),
            *(k.target for k in scope.keys),
            *scope.guards,
        )
        add('Output', scope.request_ready, scope.response_valid, scope.response_value)
    tx = plan.transactions.get(key)
    if tx:
        add('Input', tx.clock, tx.reset, tx.req_valid, tx.resp_ready)
        add('Output', tx.req_ready, tx.resp_valid)
    check = plan.isolation_checks.get(key)
    if check:
        add(
            'Input',
            check.clock,
            check.reset,
            check.event_valid,
            check.event_key,
            check.request_valid,
            check.request_key,
        )
        add('Output', check.request_ready, check.response_valid, check.response_value)
    proof = plan.progress_proofs.get(key)
    if proof:
        add('Input', proof.clock, proof.reset, proof.entry_valid)
        add('Output', proof.entry_ready, *proof.progress)
    return ports


def _top_ports(text, dut):
    """Only index resolved ports of a single self-contained ANSI module header."""
    try:
        import pyslang as sv
    except ImportError:
        return {}, 'port_parser_unavailable'
    # Preserve physical lines. Neither comments nor strings can define a port or a driver.
    code = re.sub(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', lambda m: re.sub(r'[^\n]', ' ', m[0]), text, flags=re.S
    )
    headers = list(re.finditer(r'(?m)^[ \t]*module\s+' + re.escape(dut) + r'\b[^;]*;', code))
    if len(headers) != 1 or chr(96) in headers[0][0]:
        return {}, 'unresolved_top_header'
    header = headers[0]
    tree = sv.SyntaxTree.fromText('\n' * text.count('\n', 0, header.start()) + header[0] + '\nendmodule')
    comp = sv.Compilation()
    comp.addSyntaxTree(tree)
    instances = comp.getRoot().topInstances
    if len(instances) != 1 or any(d.isError() for d in comp.getAllDiagnostics()):
        return {}, 'invalid_top_header'
    directions = {sv.ArgumentDirection.In: 'Input', sv.ArgumentDirection.Out: 'Output'}
    ports = {}
    for port in instances[0].body.portList:
        n = tree.sourceManager.getLineNumber(port.location)
        if port.direction in directions:
            ports[port.name] = dict(
                direction=directions[port.direction], width=port.type.bitWidth, declaration=n, assignments=[]
            )
    # Assignment hits are navigation only. Full causal tracing is a separate check.
    end = re.search(r'\bendmodule\b', code[header.end() :])
    if end:
        body = code[header.end() : header.end() + end.start()]
        base = code.count('\n', 0, header.end()) + 1
        for i, line in enumerate(body.splitlines(), base):
            for match in re.finditer(r'\bassign\s+([a-zA-Z_]\w*)\s*(?:\[[^\]]+\]\s*)?=(?!=)', line):
                if match[1] in ports:
                    ports[match[1]]['assignments'].append(i)
    return ports, None


def _context(workspace, facts, plan, key, signed, ports, cache):
    """Exact checklist sites and adjacent members of that same assigned interface bundle.

    These ranges supply navigation only. No nearby line can stand in for a missing citation.
    """
    selected = defaultdict(set)
    anchors = []
    spec = plan.interface_contracts.get(key)
    allowed = set(signed) | set(plan.interface_rtl)

    def content(name):
        if name not in allowed:
            raise ValueError(f'{key}: interface context outside registered RTL: {name}')
        if ('raw', name) not in cache:
            path = direct_path(local_path(workspace, name))
            if digest(path) != facts['files'][name]['sha256']:
                raise ValueError('Companion interface changed')
            cache['raw', name] = path.read_text(encoding='utf-8').splitlines()
        return cache['raw', name]

    if spec:
        for span in spec.context:
            lines = content(span.path)
            if not (1 <= span.line <= span.end <= len(lines)) or span.end - span.line >= 1024:
                raise ValueError(f'{key}: invalid interface source interval')
            selected[span.path].update(range(span.line, span.end + 1))
        anchors.extend((r.path, r.line) for role in ROLES for r in getattr(spec, role) if r.path in allowed)
    for role in ROLES:
        site = plan.test_checks.get(key, {}).get(role, '')
        match = re.fullmatch(r'([^#]+)#([1-9]\d*)', site)
        if match and match[1] in allowed:
            anchors.append((match[1], int(match[2])))
    for name, n in anchors:
        lines = content(name)
        if n > len(lines) or not lines[n - 1].strip():
            raise ValueError(f'{key}: invalid checklist anchor {name}#{n}')
        selected[name].add(n)
        # Some companion ports add hierarchy prefixes. Expand only the exact
        # bus anchored by a selected declaration, and only explicitly used pins.
        assignment = re.match(r'\s*assign\s+(\w+)\s*=', lines[n - 1])
        if not assignment or '_bits_' not in assignment[1]:
            continue
        prefix = assignment[1].split('_bits_', 1)[0]
        matching = {
            p.split('_bits_', 1)[0]
            for p in ports
            if '_bits_' in p and assignment[1].endswith('_' + p.removeprefix('io_'))
        }
        for base in matching:
            names = {prefix + p[len(base) :] for p in ports if p.startswith(base + '_')}
            for i, text in enumerate(lines, 1):
                member = re.match(r'\s*assign\s+(\w+)\s*=', text)
                if member and member[1] in names:
                    for j in range(i, min(len(lines), i + 15) + 1):
                        selected[name].add(j)
                        if ';' in lines[j - 1]:
                            break
    if sum(map(len, selected.values())) > 2048:
        raise ValueError(f'{key}: narrow interface context to at most 2048 lines')
    return [
        dict(path=name, line=n, quote=content(name)[n - 1])
        for name in sorted(selected)
        for n in sorted(selected[name])
        if content(name)[n - 1].strip()
    ]


def _interface(workspace, facts, plan, key, cache):
    row = facts['cases'][key]
    spec = plan.interface_contracts.get(key)
    required = _pins(plan, key)
    roles, gaps, ports = {}, [], {}
    signed = row['signed_rtl']
    if spec:
        for role in ROLES:
            for ref in getattr(spec, role):
                if ref.path not in [*signed, *plan.interface_rtl, *plan.specifications]:
                    raise ValueError(f'{key}: {role} is not a pinned interface or contract source')
                path = direct_path(local_path(workspace, ref.path))
                if digest(path) != facts['files'][ref.path]['sha256']:
                    raise ValueError('Interface source changed')
                lines = path.read_text(encoding='utf-8').splitlines()
                if ref.line > len(lines) or ref.quote not in lines[ref.line - 1]:
                    raise ValueError(f'{key}: interface citation mismatch at {ref.path} line {ref.line}')
                roles.setdefault(role, []).append(ref.model_dump())
    if required:
        tops = [x for x in signed if Path(x).stem == facts['dut']]
        problem = 'missing_or_ambiguous_signed_top'
        if len(tops) == 1:
            (top,) = tops
            if top not in cache:
                path = direct_path(local_path(workspace, top))
                if digest(path) != facts['files'][top]['sha256']:
                    raise ValueError('Signed top changed while collecting interfaces')
                text = path.read_text(encoding='utf-8')
                cache[top] = text.splitlines(), *_top_ports(text, facts['dut'])
            lines, index, problem = cache[top]
        if problem:
            gaps.append(dict(reason=problem))
        else:
            wave = row.get('evidence_context', {}).get('clock_data')
            for pin, direction in sorted(required.items()):
                part = index.get(pin)
                if not part or part['direction'] != direction:
                    gaps.append(dict(reason='missing_or_reversed_port', pin=pin))
                    continue
                # The sampled clock is stored separately, never as an I/O data column.
                if wave and pin == wave['clock']:
                    matched = direction == 'Input' and part['width'] == 1
                else:
                    matched = not wave or (
                        wave['directions'].get(pin) == direction and wave['widths'].get(pin) == part['width']
                    )
                if not matched:
                    gaps.append(dict(reason='waveform_port_mismatch', pin=pin))
                    continue

                def ref(n):
                    return dict(path=top, line=n, quote=lines[n - 1].strip())

                ports[pin] = dict(
                    direction=direction,
                    width=part['width'],
                    declaration=ref(part['declaration']),
                    assignments=[ref(n) for n in part['assignments'][:8]],
                    truncated=len(part['assignments']) > 8,
                )
    context = _context(workspace, facts, plan, key, signed, ports, cache)
    return dict(
        ports=ports,
        roles=roles,
        context=context,
        gaps=gaps,
        status='incomplete' if gaps else 'indexed' if required or roles or context else 'not_selected',
    )


def collect_contracts(workspace, facts, plan):
    """Resolve every registered primary clause and review anchor against the same input revision."""
    from . import ReferenceLimits

    limits = (plan.reference_limits or ReferenceLimits()).model_dump()
    links = [x.model_dump(exclude_none=True) for x in plan.clause_dependencies]
    for dep in links:
        if dep['source']['path'] not in plan.specifications or (
            'path' in dep['target'] and dep['target']['path'] not in plan.specifications
        ):
            raise ValueError('Clause dependencies must use registered specifications')
    cache = {}
    cases = {k: _interface(workspace, facts, plan, k, cache) for k in facts['cases']}
    claims = {}
    for name, binding in plan.bindings.items():
        roots = [dict(path=binding.spec_path, line=binding.spec_line)]
        if plan.operator:
            roots += [r.source.model_dump() for r in plan.operator.clauses.get(name, ())]
        for key in binding.cases:
            roots.extend(
                c for refs in cases[key]['roles'].values() for c in refs if c['path'] in plan.specifications
            )
        context = contract_context(workspace, plan.specifications, roots, dependencies=links,
                                   note_context=facts.get('schema', 0) >= 9, **limits)
        for path, item in context['sources'].items():
            if item['sha256'] != facts['files'][path]['sha256']:
                raise ValueError('Specification changed during reference lookup')
        claims[name] = context
    return dict(claims=claims, cases=cases)


def attach_context(data, workspace, facts):
    """Add explicit source labels in blind packets without copying any review or model text."""
    nodes = {r['node'] for r in data['native']}
    keys = [k for k, c in facts['cases'].items() if c['nodeid'] in nodes]
    if {facts['cases'][k]['nodeid'] for k in keys} != nodes or any(
        facts['cases'][k]['original_signature'] != data['run_signature'] for k in keys
    ):
        raise ValueError('Contract plan must cover every selected node on the same signed run')
    contracts = facts['contracts']
    claims = [k for k, x in facts['plan'].get('bindings', {}).items() if set(keys).intersection(x['cases'])]
    files, selected = {}, defaultdict(dict)

    def lines(path):
        if path not in files:
            f = direct_path(local_path(workspace, path))
            if digest(f) != facts['files'][path]['sha256']:
                raise ValueError('Contract evidence changed')
            files[path] = f.read_text(encoding='utf-8').splitlines()
        return files[path]

    def include(path, line, text):
        if selected[path].setdefault(line, text) != text:
            raise ValueError(f'Inconsistent contract source {path}:{line}')

    context = {k: contracts['claims'][k] for k in claims}
    for item in context.values():
        for path, content in item['sources'].items():
            for line in content['lines']:
                if line['text'].strip():
                    include(path, line['line'], line['text'])
    cases = {k: contracts['cases'][k] for k in keys}
    for case in cases.values():
        for ref in case['context']:
            include(ref['path'], ref['line'], ref['quote'])
        for port in case['ports'].values():
            for ref in [port['declaration'], *port['assignments']]:
                include(ref['path'], ref['line'], lines(ref['path'])[ref['line'] - 1])
        for refs in case['roles'].values():
            for ref in refs:
                include(ref['path'], ref['line'], lines(ref['path'])[ref['line'] - 1])
    paths = {k: facts['cases'][k]['path_check'] for k in keys if 'path_check' in facts['cases'][k]}
    for item in paths.values():
        for ref in [*item['anchors'], *item['pins'].values()]:
            include(ref['path'], ref['line'], lines(ref['path'])[ref['line'] - 1])
    counts = defaultdict(int)
    for path, block in sorted(selected.items()):
        category = 'S' if path in facts['plan']['specifications'] else 'R'
        counts[category] += 1
        label = category + str(counts[category])
        data['sources'][label] = dict(
            name=Path(path).name,
            path=path,
            digest=facts['files'][path]['sha256'],
            text='\n'.join(f'{label}L{n} {s}' for n, s in sorted(block.items())),
        )
    data['contract_evidence'] = dict(
        interfaces=cases,
        references={k: {n: v for n, v in context[k].items() if n != 'sources'} for k in context},
    )
    if facts.get('schema', 0) >= 8:
        # Transmit the registered condition and observations only. The operators'
        # opinions, provisional verdicts and patch outcomes stay outside the packet.
        selected_checks = facts['plan'].get('premise_checks', {})
        data['contract_evidence']['premises'] = {
            k: dict(condition=selected_checks[k], samples=facts['cases'][k]['premise_check']['samples'],
                    gaps=facts['cases'][k]['premise_check']['gaps'])
            for k in keys if k in selected_checks
        }
        data['contract_evidence']['layers'] = {
            path: role for path, role in facts['plan'].get('source_roles', {}).items() if path in selected
        }
        data['contract_evidence']['scopes'] = {
            key: facts['plan'].get('claim_scopes', {}).get(key, 'unit') for key in claims
        }
    if facts.get('schema', 0) >= 9:
        from .panel_queue import screen_packet, structural_leads
        leads = screen_packet(data) if data.get('focus') or data.get('allegation') else list(
            structural_leads(data['sources']))
        if leads:
            data['contract_evidence']['structural_leads'] = leads
        data['contract_evidence']['path_conditions'] = {
            k: dict(condition=facts['plan']['path_checks'][k]['condition'],
                    samples=v['check']['samples'],gaps=v['gaps'],anchors=v['anchors']) for k,v in paths.items()
        }
    return data

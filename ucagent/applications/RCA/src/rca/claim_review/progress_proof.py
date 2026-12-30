"""Prove a post-handshake trap in a bounded, single-clock RTL subset.

The native trace witnesses reachability. For induction, unmentioned state and
all inputs except deasserted reset are arbitrary. Unknown guards enable both
branches. Every potentially enabled write must preserve the invariant. This
is deliberately incomplete: an inconclusive check never grants credit.
"""
from rca.run_records import reference as run_reference
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from toffee_ut.simulation.build_receipts import validate_package_receipts
from toffee_ut.workspace.layout import project_layout
from toffee_ut.workspace.paths import direct_path, local_path
from rca.run_records import archived_run
from toffee_ut.simulation.waveform import _selected_waveform, waveform_revision

from .cycle_trace import cycle_trace


Name = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z_]\w{0,127}$')]


class ProgressProof(BaseModel):
    """Top-level ports, whole-register constants and a same-run positive control."""
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True, str_min_length=1)
    waveform: str
    control_node: str
    clock: Name
    reset: Name
    entry_valid: Name
    entry_ready: Name
    progress: list[Name] = Field(min_length=1, max_length=16)
    invariant: dict[Name, Annotated[int, Field(ge=0)]] = Field(min_length=1, max_length=32)

    @model_validator(mode='after')
    def distinct(self):
        names = [self.clock, self.reset, self.entry_valid, self.entry_ready, *self.progress, *self.invariant]
        if len(set(names)) != len(names):
            raise ValueError('Progress, handshake, clock, reset and state must be distinct')
        return self


def _require(value, reason):
    if not value:
        raise ValueError('Progress proof: ' + reason)


def _rtl(workspace, project, dut, record, signed_rtl):
    """Only accept the package recipe of the authenticated DUT, with no external defines."""
    layout = project_layout(workspace, dut, project)
    evidence = validate_package_receipts(workspace, layout)
    _require(evidence['credit'] == 'package-files', 'missing package-bound build')
    ref = evidence['receipts'][0]
    text = direct_path(local_path(layout['root'], ref['path'])).read_bytes()
    _require(hashlib.sha256(text).hexdigest() == ref['sha256'], 'build receipt changed')
    build = json.loads(text)
    package = build.get('package_files', {})
    _require(any(n.endswith('.so') for n in package)
             and all(record['source_after'].get(f'dut/{dut}/{n}') == h for n, h in package.items()),
             'native package differs from signed run')
    opts = build['options']
    _require(opts['top'] == dut == opts['export_name'] and not opts['rtl_defines']
             and not opts['include_dirs'] and not opts['timing'], 'unsupported top, defines, includes or timing')
    files = [opts['source_file'], *opts['filelist']]
    _require(set(files) <= set(signed_rtl), 'pin every compiled RTL source')
    sources = {}
    for path, expected in build['inputs'].items():
        content = direct_path(local_path(workspace, path)).read_bytes()
        _require(hashlib.sha256(content).hexdigest() == expected == record['source_after'].get('workspace:' + path),
                 'source differs from signed RTL: ' + path)
        if path in files:
            sources[path] = content.decode('utf-8')
    _require(set(sources) == set(files), 'incomplete build sources')
    return sources, build['inputs'], ref['sha256']


def _design(dut, sources, proof):
    """Elaborate in memory only. Disallow active includes, generated code and extra state drivers."""
    try:
        import pyslang as sv
    except ImportError as error:
        raise ValueError('Progress proof requires pyslang 9') from error
    sm, comp = sv.SourceManager(), sv.Compilation()
    for name, text in sources.items():
        _require('``' not in text and '\\\n' not in text, 'unsupported preprocessor continuation')
        # An active include becomes a compilation error. Inactive simulation guards are allowed.
        text = re.sub(r'`include\b[^\n]*', '`error "External include forbidden"', text)
        _require(not re.search(r'`(?!ifn?def\b|else\b|endif\b|define\b|error\b|'
                               r'INIT_RANDOM_PROLOG_\b|RANDOM\b|RANDOMIZE_DELAY\b|INIT_RANDOM\b|FIRRTL_(?:BEFORE|AFTER)_INITIAL\b)', text),
                 'unsupported preprocessor directive')
        tree = sv.SyntaxTree.fromText(text, sm, name=name)
        if 'VERILATOR' in text:
            alternate = sv.SyntaxTree.fromText('`define VERILATOR 1\n' + text)
            _require(not any(e.isError() for e in alternate.diagnostics)
                     and str(alternate.root).strip() == str(tree.root).strip(),
                     'tool-specific conditional changes the elaborated design')
        comp.addSyntaxTree(tree)
    tops = list(comp.getRoot().topInstances)
    _require(len(tops) == 1 and tops[0].name == dut and not any(d.isError() for d in comp.getAllDiagnostics()),
             'expected one successfully elaborated top')
    top = tops[0]
    ports, nets, writes, registers, assign_lines = {}, {}, defaultdict(list), {}, {}
    signals = {s.name: s for s in top.body if isinstance(s, (sv.NetSymbol, sv.VariableSymbol))}

    def signal(expr):
        _require(isinstance(expr, sv.NamedValueExpression) and expr.symbol == signals.get(expr.symbol.name),
                 'whole, local signal required')
        return expr.symbol.name

    def driver(name, expr):
        _require(name not in nets, 'multiple combinational drivers')
        nets[name] = expr

    def condition(node):
        _require(len(node.conditions) == 1 and node.conditions[0].pattern is None, 'unsupported condition')
        return node.conditions[0].expr

    def visit_statement(stmt, block, initial, guards):
        if isinstance(stmt, sv.BlockStatement):
            _require(stmt.blockKind == sv.StatementBlockKind.Sequential, 'parallel statements')
            visit_statement(stmt.body, block, initial, guards)
        elif isinstance(stmt, sv.StatementList):
            for sub in stmt.list:
                visit_statement(sub, block, initial, guards)
        elif isinstance(stmt, sv.ConditionalStatement):
            test = condition(stmt)
            visit_statement(stmt.ifTrue, block, initial, guards + [(test, True)])
            if stmt.ifFalse is not None:
                visit_statement(stmt.ifFalse, block, initial, guards + [(test, False)])
        elif isinstance(stmt, sv.ExpressionStatement) and isinstance(stmt.expr, sv.AssignmentExpression):
            a = stmt.expr
            _require(a.timingControl is None and not a.isCompound and a.isNonBlocking != initial,
                     'expected ordinary nonblocking clocked assignments')
            expected_assignments.add(a)
            target = signal(a.left)
            if not initial:
                _require(registers.setdefault(target, block) is block, 'multiple sequential drivers')
                writes[target].append((guards, a.right))
                assign_lines.setdefault(target, []).append(sm.getLineNumber(a.sourceRange.start))
        elif not isinstance(stmt, sv.EmptyStatement):
            raise ValueError('Progress proof: unsupported sequential statement')

    assignments = set()
    expected_assignments = set()
    allowed = ('PortSymbol NetSymbol VariableSymbol InstanceSymbol InstanceBodySymbol ContinuousAssignSymbol '
                   'ProceduralBlockSymbol TimedStatement EventListControl SignalEventControl BlockStatement '
                   'StatementList ConditionalStatement ExpressionStatement EmptyStatement AssignmentExpression '
                   'NamedValueExpression IntegerLiteral ConversionExpression RangeSelectExpression '
                   'ElementSelectExpression UnaryExpression BinaryExpression ConditionalExpression '
                   'ConcatenationExpression ReplicationExpression').split()

    def safe(node):
        _require(type(node).__name__ in allowed, 'unsupported RTL construct ' + type(node).__name__)
        if isinstance(node, sv.AssignmentExpression):
            assignments.add(node)
        if isinstance(node, sv.UnaryExpression):
            _require('increment' not in node.op.name.lower() and 'decrement' not in node.op.name.lower(), 'side effect')
        if isinstance(node, sv.InstanceSymbol):
            _require(all(c.port.direction == sv.ArgumentDirection.In for c in node.portConnections),
                     'only passive output monitors supported')
        if isinstance(node, sv.NetSymbol):
            _require(node.netType.name == 'wire' and node.delay is None, 'net resolution or delay')

    for item in top.body:
        item.visit(safe)
        if isinstance(item, sv.PortSymbol):
            _require(item.internalSymbol == signals.get(item.name) and item.direction in
                     (sv.ArgumentDirection.In, sv.ArgumentDirection.Out), 'unsupported port')
            ports[item.name] = item
        elif isinstance(item, sv.NetSymbol) and item.initializer is not None:
            driver(item.name, item.initializer)
        elif isinstance(item, sv.ContinuousAssignSymbol):
            _require(item.delay is None, 'delayed driver')
            expected_assignments.add(item.assignment)
            driver(signal(item.assignment.left), item.assignment.right)
        elif isinstance(item, sv.ProceduralBlockSymbol):
            body = item.body
            if item.procedureKind == sv.ProceduralBlockKind.Initial:
                # Only time-zero initialization, no events or delayed writes.
                visit_statement(body, item, True, [])
                continue
            _require(item.procedureKind in (sv.ProceduralBlockKind.Always, sv.ProceduralBlockKind.AlwaysFF)
                     and isinstance(body, sv.TimedStatement), 'expected clocked block')
            event = body.timing
            events = event.events if isinstance(event, sv.EventListControl) else [event]
            _require(all(isinstance(e, sv.SignalEventControl) and e.edge == sv.EdgeKind.PosEdge
                         and e.iffCondition is None for e in events), 'positive edges required')
            _require([signal(e.expr) for e in events] in ([proof.clock], [proof.clock, proof.reset]),
                     'different clock or external asynchronous escape')
            visit_statement(body.stmt, item, False, [])
    _require(assignments == expected_assignments, 'hidden assignment in an expression or monitor')
    _require(not nets.keys() & registers.keys(), 'multiple state drivers')
    for name in [proof.clock, proof.reset, proof.entry_valid, proof.entry_ready, *proof.progress]:
        direction = sv.ArgumentDirection.In if name in (proof.clock, proof.reset, proof.entry_valid) else sv.ArgumentDirection.Out
        _require(name in ports and ports[name].direction == direction and ports[name].type.bitWidth == 1,
                 'expected a single-bit top-level port: ' + name)
    for name, value in proof.invariant.items():
        _require(name in registers and name not in ports and value.bit_length() <= signals[name].type.bitWidth,
                 'invalid invariant register ' + name)
    return sv, comp, signals, nets, writes, assign_lines


def _induct(dut, sources, proof):
    """Conservative bit-vector constant propagation over one arbitrary successor edge."""
    sv, comp, signals, nets, writes, locations = _design(dut, sources, proof)
    fixed = {**proof.invariant, proof.reset: 0}
    pending = set()
    used = set()

    def lookup(name):
        if name in fixed:
            return fixed[name]
        if name not in nets:
            return None   # Free primary input or state outside the invariant.
        _require(name not in pending, 'combinational loop')
        pending.add(name)
        value = evaluate(nets[name])
        pending.remove(name)
        fixed[name] = value
        return value

    def evaluate(expr):
        """None denotes *all* possible values. It cannot establish a required result."""
        width = expr.type.bitWidth
        if not (0 < width <= 1024) or expr.type.isSigned:
            return None
        if isinstance(expr, sv.NamedValueExpression):
            name = expr.symbol.name
            _require(expr.symbol == signals.get(name), 'nonlocal reference')
            return lookup(name)
        if isinstance(expr, sv.IntegerLiteral):
            return None if expr.value.hasUnknown else int(expr.value)
        if isinstance(expr, sv.ConversionExpression):
            if expr.constant is not None and not expr.constant.hasUnknown():
                return int(expr.constant.value)
            if width == expr.operand.type.bitWidth:
                return evaluate(expr.operand)
        if isinstance(expr, sv.ElementSelectExpression):
            base, selector = evaluate(expr.value), expr.selector.constant
            if (base is not None and selector is not None and not selector.hasUnknown()
                    and expr.value.type.fixedRange.left == expr.value.type.bitWidth - 1
                    and expr.value.type.fixedRange.right == 0 and width == 1
                    and 0 <= int(selector.value) < expr.value.type.bitWidth):
                return (base >> int(selector.value)) & 1
        if isinstance(expr, sv.RangeSelectExpression):
            base = evaluate(expr.value)
            lo, hi = expr.right.constant, expr.left.constant
            if (base is not None and lo is not None and hi is not None and
                    expr.selectionKind == sv.RangeSelectionKind.Simple and
                    not lo.hasUnknown() and not hi.hasUnknown() and
                    expr.value.type.fixedRange.left == expr.value.type.bitWidth - 1
                    and expr.value.type.fixedRange.right == 0 and
                    0 <= int(lo.value) <= int(hi.value) < expr.value.type.bitWidth):
                return (base >> int(lo.value)) & ((1 << width) - 1)
        if isinstance(expr, sv.UnaryExpression):
            value = evaluate(expr.operand)
            if value is None:
                return None
            if expr.op.name == 'BitwiseNot':
                return value ^ ((1 << width) - 1)
            if expr.op.name in ('LogicalNot', 'BitwiseOr'):
                return int(not value) if expr.op.name == 'LogicalNot' else int(bool(value))
        if isinstance(expr, sv.BinaryExpression):
            left, right = evaluate(expr.left), evaluate(expr.right)
            op = expr.op.name
            if op in ('BinaryAnd', 'LogicalAnd') and (left == 0 or right == 0):
                return 0
            if left is None or right is None:
                return None
            if op in ('Equality', 'Inequality'):
                return int((left == right) == (op == 'Equality'))
            if op in ('BinaryAnd', 'BinaryOr'):
                return left & right if op == 'BinaryAnd' else left | right
            if op in ('LogicalAnd', 'LogicalOr'):
                return int(bool(left and right if op == 'LogicalAnd' else left or right))
        if isinstance(expr, sv.ConditionalExpression):
            if len(expr.conditions) != 1 or expr.conditions[0].pattern is not None:
                return None
            guard = evaluate(expr.conditions[0].expr)
            if guard is not None:
                return evaluate(expr.left if guard else expr.right)
            left, right = evaluate(expr.left), evaluate(expr.right)
            return left if left == right else None
        if isinstance(expr, sv.ConcatenationExpression):
            value = 0
            for part in expr.operands:
                item = evaluate(part)
                if item is None:
                    return None
                value = (value << part.type.bitWidth) | item
            return value
        if isinstance(expr, sv.ReplicationExpression) and evaluate(expr.concat) == 0:
            return 0
        return None

    for name, value in proof.invariant.items():
        for guards, rhs in writes[name]:
            if any((v := evaluate(expr)) is not None and bool(v) != expected
                   for expr, expected in guards):
                continue
            _require(evaluate(rhs) == value, 'possible state escape through ' + name)
        if any(len(guards) == 1 and isinstance(expr, sv.NamedValueExpression)
               and expr.symbol.name == proof.reset and expected and evaluate(rhs) not in (None, value)
               for guards, rhs in writes[name] for expr, expected in guards):
            used.add(name)
    _require(used, 'reset must break the claimed trap')
    for name in [proof.entry_ready, *proof.progress]:
        _require(lookup(name) == 0, 'progress not excluded for ' + name)
    return {name: locations[name] for name in proof.invariant}


def _trace(workspace, project, dut, run, node, proof, control):
    try:
        from pywellen import Waveform
    except ImportError as exc:
        raise ValueError('Progress proof requires pywellen') from exc
    case = run['cases']['cases'][node]
    _require(case['status'] == ('PASS' if control else 'FAIL') and
             case['declared_native_seed'] == run['record']['seed'] and not case['selftest']
             and len(case['native_duts']) == 1, 'use single-DUT, same-seed failure/control')
    relative = None if control else Path(proof.waveform).relative_to(project).as_posix()
    choice = SimpleNamespace(test_case_name=node, waveform=relative)
    relative = _selected_waveform(workspace, project, dut, run, choice)
    path, revision = waveform_revision(workspace / project, run['record'], relative)
    _require(path.stat().st_size <= 128 * 1024 * 1024, 'trace exceeds local proof limit')
    wave = Waveform(str(path))
    prefix = f'TOP.{dut}_top.{dut}.'
    names = [proof.reset, proof.entry_valid, proof.entry_ready, *proof.progress, *proof.invariant]
    clock = prefix + proof.clock
    clocks = [v for v in wave.all_vars() if v.full_name == clock]
    _require(len(clocks) == 1 and clocks[0].bitwidth == 1, 'ambiguous clock')
    edges = clocks[0].tv
    _require(0 < len(edges) <= 65536 and all(v in (0, 1) for _, v in edges), 'unsupported clock trace')
    trace = cycle_trace(wave, clock, [prefix + n for n in names], count=len(edges))
    before = [{n: row['before'][prefix+n] for n in names} for row in trace['rows']]
    last_reset = max((r['time'] for r in trace['rows'] if r['before'][prefix + proof.reset] == 1),
                     default=-1)
    reset, = (v for v in wave.all_vars() if v.full_name == prefix + proof.reset)
    _require(all(value == 0 for t, value in reset.tv if t > last_reset),
             'unobserved reset transition after sampled reset')
    with path.open('rb') as data:
        sha = hashlib.file_digest(data, 'sha256').hexdigest()
    _require(waveform_revision(workspace / project, run['record'], relative) == (path, revision),
             'waveform changed during analysis')
    return before, (Path(project) / relative).as_posix(), sha


def _witness(proof, rows, control):
    """A reset must precede acceptance and the trap, not just occur during initialization."""
    reset = max((i for i, r in enumerate(rows) if r[proof.reset] == 1), default=-1)
    _require(reset >= 0 and all(r[proof.reset] == 0 for r in rows[reset + 1:]), 'no clean reset witness')
    entered = next((i for i, r in enumerate(rows) if i > reset and
                    r[proof.entry_valid] == r[proof.entry_ready] == 1), None)
    _require(entered is not None, 'no accepted input after reset')
    _require(all(r[n] in (0, 1) for r in rows[reset + 1:] for n in
                 [proof.entry_valid, proof.entry_ready, *proof.progress]), 'ambiguous handshake or progress')
    result = dict(reset_cycle=reset, entry_cycle=entered, last_cycle=len(rows)-1)
    if control:
        _require(all(rows[entered][n] == 0 for n in proof.progress), 'control already progressing before entry')
        seen = {n: next((i for i, r in enumerate(rows) if i > entered and r[n] == 1), None)
                for n in proof.progress}
        _require(None not in seen.values(), 'control must show each progress output asserted after acceptance')
        return dict(result, progress_cycles=seen)
    _require(all(r[n] == 0 for r in rows[entered:] for n in proof.progress),
             'progress or ambiguous output after acceptance')
    matched = [i for i, r in enumerate(rows) if i > reset and all(r[n] == v for n, v in proof.invariant.items())]
    _require(len(matched) >= 2 and matched[0] > entered and matched[-1] == len(rows)-1
             and matched == list(range(matched[0], len(rows)))
             and all(rows[i][proof.entry_ready] == 0 for i in matched), 'missing persistent post-entry trap witness')
    return dict(result, invariant_cycle=matched[0])


def verify_progress(workspace, project, dut, run, case, proof):
    """Reopen signed native evidence, check the trace and prove a local post-entry trap."""
    signed = archived_run(workspace, project, case['run'], current=False, historical=True)
    record = signed['record']
    node = case['nodeid']
    _require(run_reference(run['record']) == run_reference(record) == case['original_signature']
             and record['dut'] == dut and case['reproduced_failure'] and proof.waveform in case['waveforms']
             and node != proof.control_node, 'unbound native case or control')
    sources, hashes, build = _rtl(workspace, project, dut, record, case['signed_rtl'])
    return _prove_trace(workspace, project, dut, signed, node, proof, sources, hashes, build)


def _prove_trace(workspace, project, dut, signed, node, proof, sources, hashes, build):
    record = signed['record']
    _require(node in signed['cases']['cases'] and proof.control_node in signed['cases']['cases'],
             'the same signed run must contain both selected nodes')
    trace, name, digest = _trace(workspace, project, dut, signed, node, proof, False)
    control, ctl_name, ctl_digest = _trace(workspace, project, dut, signed, proof.control_node, proof, True)
    _require(name != ctl_name and digest != ctl_digest, 'control cannot reuse trigger waveform')
    witness = _witness(proof, trace, False)
    counter = _witness(proof, control, True)
    drivers = _induct(dut, sources, proof)
    return dict(status='proved', method='post_entry_register_induction_v1', invariant=proof.invariant,
                progress=proof.progress, drivers=drivers, waveform=name, sha256=digest, witness=witness,
                control_node=proof.control_node, control_waveform=ctl_name, control_sha256=ctl_digest,
                control_witness=counter, original=run_reference(record), build=build, rtl=hashes,
                assumptions=['single positive-edge clock', 'no further reset', 'elaborated two-state RTL'],
                scope='Local state trap only; protocol obligation and upstream legality require review')


def recheck_progress(workspace, project, dut, case, origin, previous, proof):
    """Check a fresh run on the same inputs against the original build at its real location.

    Only a separate read-only comparison uses this path. It cannot create
    package credit for a receipt-free workspace or amend either signed review.
    """
    fields = ('nodeid', 'first_failure', 'source_scope_id', 'seed', 'native_classes')
    _require(all(case[k] == previous[k] for k in fields)
             and case['reproduced_failure'] and previous['reproduced_failure']
             and case['first_failure'] and previous['progress_proof']['status'] == 'proved',
             'different invocation, first diagnosis or source scope')
    old = archived_run(origin, project, previous['run'], current=False, historical=True)['record']
    signed = archived_run(workspace, project, case['run'], current=False, historical=True)
    fresh = signed['record']
    _require(run_reference(old) == previous['original_signature']
             and run_reference(fresh) == case['original_signature'] != run_reference(old)
             and old['dut'] == fresh['dut'] == dut
             and all(old[k] == fresh[k] for k in ('runtime', 'seed', 'source_after', 'extra_inputs')),
             'different signed DUT, runtime, inputs or repeated evidence')
    _require(len(case['waveforms']) == 1 and case['nodeid'] != proof.control_node,
             'unambiguous new trace and distinct control required')
    selected = proof.model_copy(update={'waveform': case['waveforms'][0]})
    # _rtl validates the original build recipe and compares every package
    # and RTL digest against the second run. No copied receipt is accepted.
    sources, hashes, build = _rtl(origin, project, dut, fresh, previous['signed_rtl'])
    for path, expected in hashes.items():
        content = direct_path(local_path(workspace, path)).read_bytes()
        _require(hashlib.sha256(content).hexdigest() == expected, 'current source changed')
    result = _prove_trace(workspace, project, dut, signed, case['nodeid'], selected, sources, hashes, build)
    for k in ('invariant', 'progress', 'drivers', 'build', 'rtl'):
        _require(result[k] == previous['progress_proof'][k], 'different structural proof')
    return result

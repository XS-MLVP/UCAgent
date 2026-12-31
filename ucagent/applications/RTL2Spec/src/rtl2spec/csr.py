"""Enumerate CSR decode candidates and check the plan against the current elaboration."""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field

from .evidence import local_path, synthesis_view
from .sv_frontend import elaborated_top, slang_source_line

CSR_SELECTOR = re.compile(r'csr_?(?:addr|num|index|idx|id)', re.I)


def csr_bank(name):
    return bool(re.fullmatch(r'(?:(?:new_?)?csr|\w*csr_?(?:file|bank|block|unit|decoder|regs|regfile|top))(?:_\d+)?', name, re.I))


def capture_csr(split, module, root_view, hashes):
    """Keep decoder and readback definitions independent of the optional analysis tree depth."""
    from .handoff import direct_instances

    captured = {module: root_view}
    pending = [module]
    while pending:
        parent = pending.pop()
        text = captured[parent].decode()
        lines = text.splitlines()
        for instance in direct_instances(text, parent):
            name = instance['rtl_name']
            if name in captured:
                continue
            block = '\n'.join(lines[instance['start_line'] - 1:instance['end_line']])
            decoder = csr_bank(name) or re.search(r'\.\w*(?:addr|csr_num)\s*\(', block, re.I)
            if not decoder and not re.search(r'\.rdata\s*\(', block):
                continue
            filename = f'{name}.sv'
            if filename not in hashes or not re.fullmatch(r'[a-zA-Z_][\w$]*', name):
                raise ValueError(f'{parent}.{instance["name"]}: missing split CSR definition {filename}')
            raw = (split / filename).read_bytes()
            if hashlib.sha256(raw).hexdigest() != hashes[filename]:
                raise ValueError(f'{filename}: CSR definition changed during capture; regenerate evidence')
            captured[name] = synthesis_view(raw.decode())
            if decoder:
                pending.append(name)
    return b'\n'.join(captured.values())


@dataclass
class Decode:
    lines: set[int] = field(default_factory=set)
    width: int | None = None
    fields: list[tuple[int, int, str, int]] = field(default_factory=list)


def scan_decodes(text, module, parameters=None, *, split=False):
    """Index whole 12-bit CSR selectors by elaborated instance and constant, never by offset."""
    slang, tree, compilation, body = elaborated_top(text, module, parameters, split_view=split)
    selectors = {}
    candidates = defaultdict(Decode)
    outputs = {}
    layouts = {}
    selects = []

    def named(expr):
        while isinstance(expr, slang.ConversionExpression) and expr.isImplicit and expr.type.bitWidth >= expr.operand.type.bitWidth:
            expr = expr.operand
        if isinstance(expr, slang.NamedValueExpression):
            return expr.symbol

    def match(address, value, location):
        signal = named(address)
        if signal is None or signal.hierarchicalPath not in selectors:
            return None
        constant = value.constant
        if constant is None or not isinstance(constant.value, slang.SVInt) or constant.value.hasUnknown:
            return None
        number = int(constant.value)
        if not 0 <= number < 4096:
            return None
        key = selectors[signal.hierarchicalPath], number
        candidates[key].lines.add(slang_source_line(tree, location.start))
        return key

    def comparison(expr):
        for operand in (expr.left, expr.right):
            if isinstance(operand, slang.BinaryExpression) and operand.op == slang.BinaryOperator.BinaryAnd:
                for side in (operand.left, operand.right):
                    signal = named(side)
                    if signal and signal.hierarchicalPath in selectors:
                        raise ValueError(f'{signal.hierarchicalPath}: 第 {slang_source_line(tree, expr.sourceRange.start)} 行包含掩码译码，不能按精确 CSR 编号验收')
        return match(expr.left, expr.right, expr.sourceRange) or match(expr.right, expr.left, expr.sourceRange)

    def visit(node):
        if isinstance(node, slang.GenerateBlockSymbol) and node.isUninstantiated:
            return slang.VisitAction.Skip
        if isinstance(node, slang.ProceduralBlockSymbol) and node.procedureKind in {
            slang.ProceduralBlockKind.Initial, slang.ProceduralBlockKind.Final,
        }:
            return slang.VisitAction.Skip
        if isinstance(node, slang.InstanceBodySymbol):
            for port in node.portList:
                if port.direction != slang.ArgumentDirection.In or port.type.bitWidth != 12 or not port.internalSymbol:
                    continue
                if (CSR_SELECTOR.search(port.name)
                        or (csr_bank(node.definition.name) or csr_bank(module)) and re.search(r'addr|num|index|^csr$', port.name, re.I)):
                    path = port.internalSymbol.hierarchicalPath
                    selectors.setdefault(path, path)
        elif isinstance(node, (slang.NetSymbol, slang.VariableSymbol)) and node.type.bitWidth == 12 and CSR_SELECTOR.search(node.name):
            parent = named(node.initializer)
            if parent and parent.hierarchicalPath in selectors:
                selectors[node.hierarchicalPath] = selectors[parent.hierarchicalPath]
            else:
                selectors.setdefault(node.hierarchicalPath, node.hierarchicalPath)
        elif isinstance(node, slang.BinaryExpression) and node.op in {
            slang.BinaryOperator.Equality, slang.BinaryOperator.Inequality,
            slang.BinaryOperator.CaseEquality, slang.BinaryOperator.CaseInequality,
        }:
            comparison(node)
        elif isinstance(node, slang.CaseStatement):
            signal = named(node.expr)
            if signal and signal.hierarchicalPath in selectors:
                for group in node.items:
                    for label in group.expressions:
                        if node.condition != slang.CaseStatementCondition.Normal or not match(node.expr, label, label.sourceRange):
                            raise ValueError(f'{signal.hierarchicalPath}: CSR case 含非确定标签，不能据此验收完整编号清单')
        elif isinstance(node, slang.InstanceSymbol):
            for connection in node.portConnections:
                expr = connection.expression
                port = connection.port
                if (port.direction == slang.ArgumentDirection.In and port.type.bitWidth == 12
                        and port.internalSymbol and (parent := named(expr)) and parent.hierarchicalPath in selectors):
                    selectors[port.internalSymbol.hierarchicalPath] = selectors[parent.hierarchicalPath]
                if connection.port.name == 'rdata' and isinstance(expr, slang.AssignmentExpression):
                    signal = named(expr.left)
                    if signal:
                        outputs[signal.hierarchicalPath] = node.hierarchicalPath + '.rdata'
        elif isinstance(node, slang.ContinuousAssignSymbol) and isinstance(node.assignment, slang.AssignmentExpression):
            signal = named(node.assignment.left)
            expr = node.assignment.right
            if signal and signal.name == 'rdata' and isinstance(expr, slang.ConcatenationExpression):
                low = 0
                parts = []
                for operand in reversed(expr.operands):
                    item = named(operand)
                    high = low + operand.type.bitWidth - 1
                    if item and item.name.startswith('reg_'):
                        parts.append((high, low, item.name[4:], slang_source_line(tree, operand.sourceRange.start)))
                    low = high + 1
                if low == signal.type.bitWidth:
                    layouts[signal.hierarchicalPath] = parts
        elif isinstance(node, slang.ConditionalExpression) and len(node.conditions) == 1:
            select = node.conditions[0].expr
            if signal := named(select):
                select = signal.initializer
            value = named(node.left)
            if (value and value.name.endswith('_rdata') and isinstance(select, slang.BinaryExpression)
                    and select.op == slang.BinaryOperator.Equality and (key := comparison(select))):
                selects.append((key, value.hierarchicalPath, value.type.bitWidth))

    body.visit(visit)
    for key, signal, width in selects:
        if signal in outputs:
            candidates[key].width = width
            candidates[key].fields = layouts.get(outputs[signal], [])
    if not candidates and (split or csr_bank(module) and selectors):
        raise ValueError(f'{module}: 未能解析 CSR 编号，检查实际译码子模块、12 位选择信号及 case/常量比较；不能用空清单验收')
    return dict(candidates)


def inventory(root, manifest, output_dir):
    module = manifest['module']
    split = 'csr_sha256' in manifest
    suffix = 'csr' if split else 'preprocessed'
    path = f'{output_dir}/evidence/{module}.{suffix}.sv'
    if not split and 'source_baseline' not in manifest:
        return path, {}
    text = local_path(root, path).read_text(encoding='utf-8')
    if not split and 'csr' not in text.lower():
        return path, {}
    return path, scan_decodes(text, module, manifest.get('compilation', {}).get('parameters'), split=split)


def seed_views(draft, path, candidates, digest):
    """Seed only measured facts. Empty semantics deliberately block publication."""
    sources = {}

    def source(line):
        if line not in sources:
            key = f'SRC-CSR-L{line}'
            sources[line] = key
            draft['sources'][key] = dict(kind='implementation', path=path, sha256=digest,
                                         ranges=[[line, line]], basis='')
        return sources[line]

    for position, ((selector, number), item) in enumerate(sorted(candidates.items())):
        fields = {}
        for high, low, label, line in item.fields:
            slot = re.sub('[^a-z0-9_]', '_', label.lower())
            if not re.fullmatch('[a-z][a-z0-9_]*', slot) or slot in fields:
                slot = f'bits_{low}'
            fields[slot] = dict(high=high, low=low, source=source(line), access='', reset=None,
                                read='', write='', update='', checks=[])
        draft.setdefault('csr_views', {})[f'csr_{number:03x}_{position}'] = dict(
            selector=selector, number=number, decode=source(min(item.lines)), width=item.width,
            condition='', fields=fields)


def verify_inventory(model, path, candidates):
    """Reject missing, invented or untraceable numbers before publishing either document."""
    accounted = set()
    for name, view in [*model.csr_views.items(), *((None, item) for item in model.csr_exclusions)]:
        key = view.selector, view.number
        item = candidates.get(key)
        label = f'{name or "csr_exclusions"}: {view.selector} 0x{view.number:03X}'
        if not item:
            raise ValueError(f'{label} 不在 {path} 本次 CSR 译码清单中，核对选择信号和编号')
        source = model.sources[view.decode]
        if source.kind != 'implementation' or source.path != path or not any(source.covers(line) for line in item.lines):
            raise ValueError(f'{label} 的 decode 必须引用该编号的译码，如 {path}:{min(item.lines)}')
        accounted.add(key)
        if name is None:
            if item.width:
                raise ValueError(f'{label} 已识别读回路径，不得排除')
            continue
        if re.fullmatch(r'csr_[0-9a-f]{3}_[0-9]+', name):
            raise ValueError(f'{label}: 把临时候选键替换为有依据的视图名，如 mstatus')
        if item.width and item.width != view.width:
            raise ValueError(f'{label}: 读回位宽为 {item.width}，核对 width')
        for high, low, field_name, line in item.fields:
            for field in view.fields.values():
                if field.low > high or field.high < low:
                    continue
                if field.low < low or field.high > high or field.access == 'reserved':
                    raise ValueError(f'{label}: 对照 {path}:{line} 单列 {field_name}[{high}:{low}]，不能合并或标为保留')
                source = model.sources[field.source]
                if source.kind != 'implementation' or source.path != path or not source.covers(line):
                    raise ValueError(f'{label}: {field_name} 的 source 须覆盖读回位置 {path}:{line}')
    missing = sorted(candidates.keys() - accounted)
    if missing:
        samples = '、'.join(f'{signal} 0x{number:03X} (L{min(candidates[signal, number].lines)})'
                           for signal, number in missing[:5])
        raise ValueError(f'{path}: CSR 漏列 {len(missing)}/{len(candidates)} 个译码候选：{samples}。补 csr_views，非寄存器比较用 csr_exclusions 逐项说明。')
    if candidates and not model.csr_views:
        raise ValueError('CSR 不可整组排除：核对实际寄存器访问视图')
    return {'candidates': len(candidates), 'views': len(model.csr_views), 'excluded': len(model.csr_exclusions),
            'fields': sum(len(view.fields) for view in model.csr_views.values()),
            'unchecked_fields': sum(bool(field.exclusion) for view in model.csr_views.values() for field in view.fields.values())}

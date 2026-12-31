"""Check the current instance's documented software register views against captured decode evidence."""

import re

from .documents import ARTIFACT_TEXT, ID_RE
from .evidence import local_path
from .sv_frontend import constant_decodes


def unsigned(value):
    """Read a bounded unsigned decimal or hex cell without guessing units or encodings."""
    if re.fullmatch(r'0x[0-9a-fA-F]{1,256}', value):
        return int(value, 16)
    if re.fullmatch(r'[0-9]{1,256}', value):
        return int(value)
    return None


def check_registers(root, module, manifest, ports, output_dir, scope_rows, tables, evidence, open_states, fail, *, csr=False):
    """Validate applicability, concrete offsets, explicitly related views, field bounds and reset encodings."""
    schema = ARTIFACT_TEXT['contract']['register_map']
    scopes = [row for row in scope_rows if row['cells'][0] == schema['scope']]
    if len(scopes) != 1:
        fail('REGISTER_SCOPE', f"Declare one {schema['scope']} row with Present or None and its E-* basis in 适用性")
        return
    _, status, basis = scopes[0]['cells']
    explanation = ID_RE.sub('', basis)
    if (status not in {'Present', 'None'} or not any(char.isalnum() for char in explanation)
            or not set(ID_RE.findall(basis)).intersection(evidence)):
        fail('REGISTER_SCOPE', f"Use Present or None for {schema['scope']}; explain why and cite its E-* basis", scopes[0]['line'])
        return
    present = status == 'Present'
    if csr and not tables:
        return
    selected = {}
    for key in ('addresses', 'fields'):
        header = schema[key]
        matches = [table for table in tables if table['header'] == header]
        if bool(matches) != present or (key == 'addresses' and len(matches) > 1) or any(not table['rows'] for table in matches):
            fail('REGISTER_TABLE', f"{status}: when present, use one address map and one or more populated field tables in 附录 → 寄存器明细. Check: {' | '.join(header)}", scopes[0]['line'])
            return
        selected[key] = [row for table in matches for row in table['rows']]
    if not present:
        return
    for key, entries in selected.items():
        for row in entries:
            if row['raw_count'] != len(schema[key]) or not all(row['cells']):
                fail('REGISTER_TABLE', f"Fill all cells of the {key} row; use '-' only for a register without an alias target", row['line'])
                return

    rtl = f'{output_dir}/evidence/{module}.preprocessed.sv'
    origins = {rtl}
    if 'source_baseline' not in manifest:
        origins.add(f'{output_dir}/evidence/{module}.sv')
    content = local_path(root, rtl).read_text(encoding='utf-8')
    try:
        decodes = constant_decodes(content, module, manifest.get('compilation', {}).get('parameters'))
    except ValueError:
        # A captured standalone top may lack the surrounding elaboration context.
        decodes = {}
    port_widths = {port['name']: port['width'] for port in ports if port['direction'] == 'input' and not port.get('unpacked_range')}
    registers = {}
    occupied = {}
    for row in selected['addresses']:
        offset, name, width, access, port, alias, _, source = row['cells']
        line = row['line']
        width = unsigned(width)
        if name in registers or name == '-' or not width or access not in {'R', 'W', 'RW'} or port not in port_widths:
            fail('REGISTER_VIEW', f'{name}: use a unique name, positive bit width, R/W/RW direction and actual scalar or packed address input; observed {row["cells"][:5]}', line)
            continue
        address = unsigned(offset)
        registers[name] = (port, address, access, width, alias, line)
        refs = evidence.get(source, [])
        if len(refs) != 1 or refs[0][0] not in origins or not 1 <= refs[0][1] <= refs[0][2] <= refs[0][1] + 99:
            fail('REGISTER_EVIDENCE', f'{name}: cite one E-* covering the decode in {rtl} (1–100 lines)', line)
            continue
        _, start, end = refs[0]
        location = f'{rtl}:{start}-{end}'
        candidates = {(value, first) for first, last, value in decodes.get(port, []) if start <= first and last <= end}
        values = {value for value, _ in candidates}
        if address is None:
            if not offset.startswith('OPEN-DECODE-') or open_states.get(offset) not in {'Open', 'Deferred'}:
                fail('REGISTER_OFFSET', f'{name}: use a byte offset or a defined Open/Deferred OPEN-DECODE-* instead of {offset!r}', line)
        elif address.bit_length() > port_widths[port]:
            fail('REGISTER_OFFSET', f'{name}: {offset} does not fit {port} ({port_widths[port]} bits)', line)
        elif len(values) != 1:
            fail('REGISTER_DECODE', f'{name}: {location} does not identify one constant byte offset on {port}; narrow the source range or replace {offset} with an Open/Deferred OPEN-DECODE-* and request manual review', line)
        elif address not in values:
            expected, source_line = min(candidates)
            fail('REGISTER_OFFSET', f'{name}: documented {offset}; expected {expected:#x} from {port} at {rtl}:{source_line}. Correct the offset or the cited decode', line)
        if address is not None:
            for direction in access:
                occupied.setdefault((port, address, direction), []).append(name)

    for name, (port, address, access, width, alias, line) in registers.items():
        if alias == '-':
            continue
        target = registers.get(alias)
        if not target or address is None or (port, address, width) != (target[0], target[1], target[3]) or not set(access) <= set(target[2]) or target[4] != '-':
            fail('REGISTER_ALIAS', f'{name}: alias target {alias} must be a canonical view of the same port, offset, width and applicable direction(s)', line)
    for (port, address, direction), names in occupied.items():
        roots = {name if registers[name][4] == '-' else registers[name][4] for name in names}
        if len(roots) > 1:
            fail('REGISTER_COLLISION', f'{port} {address:#x} {direction}: {", ".join(names[:8])} overlap; correct the offsets or declare a supported same-address alias', registers[names[-1]][5])

    slots = {}
    for row in selected['fields']:
        name, bits, field, field_width, access, reset, _, _, references = row['cells']
        line = row['line']
        if name not in registers:
            fail('REGISTER_FIELD', f'{name}.{field}: define its address view before listing fields', line)
            continue
        _, _, direction, width, _, _ = registers[name]
        match = re.fullmatch(r'([0-9]{1,9})(?::([0-9]{1,9}))?', bits)
        high, low = (int(match[1]), int(match[2] or match[1])) if match else (-1, -1)
        if not 0 <= low <= high < width:
            fail('REGISTER_BITS', f'{name}.{field}: {bits} is outside {width} bits or not in msb:lsb order', line)
            continue
        if unsigned(field_width) != high - low + 1:
            fail('REGISTER_WIDTH', f'{name}.{field}: {bits} requires a field width of {high - low + 1} bits', line)
        previous = slots.setdefault(name, [])
        if any(low <= other_high and other_low <= high for other_low, other_high in previous):
            fail('REGISTER_BITS', f'{name}.{field}: bit range {bits} overlaps an already defined field', line)
        previous.append((low, high))
        if access not in {'RO', 'WO', 'RW'} or not set(access.rstrip('O')) <= set(direction):
            fail('REGISTER_ACCESS', f'{name}.{field}: {access} must be RO, WO or RW compatible with {direction}', line)
        number = unsigned(reset)
        if number is not None and number.bit_length() > high - low + 1:
            fail('REGISTER_RESET', f'{name}.{field}: reset {reset} exceeds {high - low + 1} bits', line)
        elif number is None and reset not in schema['non_numeric_reset'] and open_states.get(reset) not in {'Open', 'Deferred'}:
            fail('REGISTER_RESET', f'{name}.{field}: use an unsigned reset value, {schema["non_numeric_reset"]}, or an active OPEN-*', line)
        tokens = set(ID_RE.findall(references))
        if not any(token.startswith('BEH-') for token in tokens) or not tokens.intersection(evidence):
            fail('REGISTER_FIELD', f'{name}.{field}: cite the defining BEH-* and E-*', line)
    for name in registers.keys() - slots.keys():
        fail('REGISTER_FIELD', f'{name}: add its software-visible fields', registers[name][5])

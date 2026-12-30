"""Recover unresolved obligations from split panels, without changing any verdict."""
from collections import Counter, defaultdict
import hashlib
import json
import re

from ..validation import fingerprint


def _checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'Panel digest mismatch: {path.name}')
    return json.loads(data)


def structural_leads(sources, cited=None):
    """Structural leads only. Excerpts cannot prove clock, enable or sampling semantics."""
    for key, source in sources.items():
        if not re.fullmatch(r'R\d+', key):
            continue
        drivers = defaultdict(list)
        for line in source['text'].splitlines():
            m = re.fullmatch(r'(R\d+L\d+)\s+(\w+)\s*<=\s*([^;]+);\s*(?://.*)?', line)
            if m and m[1].split('L')[0] == key:
                drivers[m[2]].append((m[1], m[3].strip()))

        def trace(pin):
            refs = []
            seen = set()
            while pin in drivers:
                if pin in seen or len(drivers[pin]) != 1:
                    return None, []
                seen.add(pin)
                ref, pin = drivers[pin][0]
                if not re.fullmatch(r'\w+', pin):
                    return None, []
                refs.append(ref)
            return pin, refs

        fields = defaultdict(list)
        for name in sorted(drivers):
            if '_bits_' in name:
                fields[name.split('_bits_', 1)[0]].append(name)
        for valid in sorted(drivers):
            if not valid.endswith('_valid'):
                continue
            origin, control = trace(valid)
            if not origin or not origin.endswith('_valid'):
                continue
            for bits in fields[valid.removesuffix('_valid')]:
                payload, data = trace(bits)
                if (payload == origin.removesuffix('_valid') + bits[len(valid)-6:] and len(control) != len(data)
                        and (cited is None or cited.intersection(control + data))):
                    yield dict(source=key, valid=valid, bits=bits, valid_path=control, bits_path=data,
                               check='核对时钟、使能和旁路。分别比较单脉冲、连续异载荷及停顿下的实际消费事件。')


def screen_packet(packet):
    """Screen the original allegation independently of panel eligibility or labels."""
    text = '\n'.join([packet.get('allegation', ''), *packet.get('focus', [])])
    identifiers = set(re.findall(r'[A-Za-z_]\w*', text))
    return [lead for lead in structural_leads(packet['sources'])
            if identifiers.intersection((lead['valid'], lead['bits'], lead['valid'].removesuffix('_valid')))]


def panel_followups(folder, rows, *, inspect_item=None):
    catalog = json.loads((folder / 'catalog.json').read_bytes())
    primary = json.loads((folder / 'primary.lock.json').read_bytes())
    resolution = folder / 'resolution.lock.json'
    third = json.loads(resolution.read_bytes()) if resolution.exists() else {}
    if not rows or len(rows) != len(catalog) or len({r['item'] for r in rows}) != len(rows):
        raise ValueError('Incomplete or duplicate panel items')
    todo = []
    screening = []
    used = set()
    for row, meta in zip(rows, catalog, strict=True):
        h = row['packet']
        if (not re.fullmatch('[a-f0-9]{64}', h) or h != meta['packet'] or row['item'] != meta['item']
                or len(row['opinions']) not in (2, 3)):
            raise ValueError('Panel catalog mismatch')
        packet = _checked(folder / 'inputs' / (h + '.json'), h)
        focus = packet['focus']
        if (packet['unit'] != meta['dut'] or [n['node'] for n in packet['native']] != meta['nodes']
                or len(focus) != meta['count'] or len(row['parts']) != len(focus)):
            raise ValueError('Panel subject mismatch')
        leads = screen_packet(packet)
        if leads:
            screening.append(dict(dut=meta['dut'], item=row['item'], packet=h, structural_leads=leads))
        eligible = []
        for role, vote in zip('abc', row['opinions']):
            key = role + '/' + h
            lock = third if role == 'c' else primary
            result = _checked(folder / 'reviews' / key / 'result.json', lock.get(key))
            op = vote['opinion']
            if (result['finding'] != vote or key in used
                    or [p['i'] for p in op['parts']] != list(range(1, len(focus)+1))):
                raise ValueError('Frozen panel vote mismatch')
            used.add(key)
            if not vote['gaps']:
                eligible.append(op)
        pending = []
        cited = set()
        for i, claim in enumerate(focus):
            counts = Counter(op['parts'][i]['verdict'] for op in eligible
                             if op['parts'][i]['verdict'] != 'rtl' or op['verdict'] == 'rtl')
            label = next((v for v, n in counts.items() if n >= 2), 'open')
            if label != row['parts'][i]:
                raise ValueError('Panel part tally mismatch')
            if label != 'open':
                continue
            leads = [op['parts'][i] for op in eligible if op['mechanism'] == 'established'
                     and op['contract'] == 'unspecified' and op['parts'][i]['verdict'] == 'open']
            if len(leads) >= 2:
                refs = sorted({r for part in leads for r in part['refs'] if r.startswith('R')})
                cited.update(refs)
                pending.append(dict(i=i+1, claim=claim, refs=refs, reasons=[p['reason'] for p in leads]))
        if inspect_item is not None:
            inspect_item(meta, packet, eligible, row['parts'])
        if pending:
            todo.append(dict(dut=meta['dut'], item=row['item'], packet=h, nodes=meta['nodes'],
                             status='needs_contract', obligations=pending,
                             prior_votes=[x['opinion']['verdict'] for x in row['opinions']],
                             structural_leads=list(structural_leads(packet['sources'], cited))))
    if used != set(primary) | set(third) or primary.keys() & third.keys():
        raise ValueError('Incomplete panel locks')
    return dict(scope='investigation_only', examined=len(rows), followups=todo, screening=screening,
                input_digest=fingerprint([catalog, primary, third]))

"""Collect the same pinned source and pin samples for blind review and CASE audits."""
from rca.run_records import has_junit, reference as run_reference
from pathlib import Path
import re

from rca.run_records import archived_run
from rca.case_review import first_failure
from .call_arguments import call_arguments
from .wave_context import signed_wave_context


def native_context(workspace, project, dut, run, node, *, waveforms, clock='clock', waveform=None):
    """Use the live, signed source tree and exact test identity. Never select stale spans."""
    case = run['cases']['cases'].get(node)
    record = run['record']
    if not case or case.get('selftest') or record.get('dut', dut) != dut:
        raise ValueError('Expected a signed functional node on the selected DUT')
    result = {'source': call_arguments(workspace, project, node, record['source_after'])}
    if waveforms:
        if not case.get('waveforms'):
            result['wave_gap'] = 'No registered waveform for this test'
        else:
            result['clock_data'] = signed_wave_context(
                workspace, project, dut, run, node, clock=clock, waveform=waveform)
    return result


def packet(workspace, project, dut, run_name, nodes, *, clock='clock', waveforms=True):
    """Read-only extraction for native nodes, including ones with no published CASE yet."""
    workspace = Path(workspace).resolve()
    run = archived_run(workspace, project, run_name)
    record = run['record']
    if not nodes or len(nodes) != len(set(nodes)) or record['dut'] != dut or not has_junit(record):
        raise ValueError('Select unique nodes from a signed JUnit run of this DUT')
    items = []
    for node in nodes:
        evidence = native_context(workspace, project, dut, run, node, waveforms=waveforms, clock=clock)
        row = run['cases']['cases'][node]
        if not evidence['source']['definition']:
            raise ValueError(f'{node}: cannot locate the original signed test definition')
        failures = {k: v['failure'] for k, v in row['phases'].items() if v.get('failure')}
        items.append(dict(node=node, status=row['status'], failures=failures,
                          first_failure=first_failure(failures.get('call', '')), **evidence))
    return dict(dut=dut, project=project, run=run_name, signature=run_reference(record), seed=record['seed'],
                native=items)


def blind_material(data, *, workspace=None):
    """Generate fresh T citations for the reviewer. Never reuse locations from another tree."""
    def redact(value):
        if workspace is not None:
            base = Path(workspace).resolve()
            value = value.replace(str(base / data['project']) + '/', '').replace(str(base) + '/', '')
        return re.sub(r' at 0x[0-9a-fA-F]+>', '>', value)

    sources, origin, spans, items = {}, {}, {}, []
    for item in data['native']:
        source = item['source']
        calls = []
        for ref in [source['definition'], *(c['callee'] for c in source['calls'])]:
            path = ref['path']
            if path not in origin:
                origin[path] = (f'T{len(origin) + 1}', ref['sha256'])
                spans[path] = {}
            if origin[path][1] != ref['sha256']:
                raise ValueError('Conflicting revisions of a signed source')
            for line, text in enumerate(ref['excerpt'].splitlines(), ref['start']):
                if spans[path].setdefault(line, text) != text:
                    raise ValueError('Conflicting excerpts of a signed source')
        for c in source['calls']:
            fn, site = c['callee'], c['caller']
            calls.append(dict(helper=fn['name'], definition=[origin[fn['path']][0], fn['start'], fn['end']],
                              caller=[origin[site['path']][0], site['line']], depth=c['depth'],
                              truncated=fn['truncated'], unresolved=c['unresolved'],
                              arguments={k: dict(source=v['source'], known=v['known'], value=v['value'])
                                         for k, v in c['arguments'].items()}))
        # Do not include verdicts, patch results or working-directory prefixes from tracebacks.
        failure = item['first_failure']
        observed = dict(node=item['node'], status=item['status'], calls=calls,
                        diagnostics=[redact(x) for x in source['diagnostics']],
                        failures={k: redact(v) for k, v in item['failures'].items()})
        if failure and failure[1]:
            observed['location'] = dict(path=redact(failure[1][0]), line=int(failure[1][1]))
        for key in ('clock_data', 'wave_gap'):
            if key in item:
                observed[key] = item[key]
        items.append(observed)
    for path, (key, digest) in origin.items():
        lines = spans[path]
        sources[key] = dict(name=Path(path).name, path=path, digest=digest,
                            text='\n'.join(f'{key}L{n} {lines[n]}' for n in sorted(lines)))
    return dict(unit=data['dut'], native=items, sources=sources, run_signature=data['signature'],
                clock_format='Every selected pin starts with an explicit sample. [edge, value] or '
                             '[edge, before, settled]. Hold the previous settled value across gaps. '
                             'Null and X/Z are unknown. Never infer a missing pin or dynamic argument.')

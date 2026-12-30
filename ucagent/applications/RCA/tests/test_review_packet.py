"""No CASE handoff or preselected line numbers are needed to collect a blind test input."""
import hashlib
import json
from copy import deepcopy

import pytest

from rca.claim_review import packet as api


def test_live_helper_lines_and_constant_pins_in_blind_input(tmp_path, monkeypatch):
    root = tmp_path / 'ut/tests'
    root.mkdir(parents=True)
    files = {
        'tests/test_bus.py': 'from bus_api import *\n\ndef test_probe():\n    issue(hold=1)\n    assert 0 == 1\n',
        'tests/bus_api.py': '\n' * 17 + 'def issue(key=0, hold=3):\n    return (key, hold)\n\ndef unrelated():\n    pass\n',
    }
    for path, code in files.items():
        (tmp_path / 'ut' / path).write_text(code)
    node = 'tests/test_bus.py::test_probe'
    record = dict(dut='cache', files=['junit.xml'], signature='native', seed=17,
                  source_after={k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()})
    case = dict(status='FAIL', waveforms=[{}], selftest=False,
                phases={'call': {'failure': f'env object at 0x123abc>\nE   assert 0 == 1\n{root}/test_bus.py:5: AssertionError'}})
    run = dict(record=record, cases={'cases': {node: case}})
    monkeypatch.setattr(api, 'archived_run', lambda *args: run)
    monkeypatch.setattr(api, 'signed_wave_context', lambda *a, **k: {'io_delta': {'selector': [[0, 0]]}})
    raw = api.packet(tmp_path, 'ut', 'cache', 'results/b', [node])
    compact = api.blind_material(raw, workspace=tmp_path)
    row, = compact['native']
    assert row['location'] == {'path': 'tests/test_bus.py', 'line': 5}
    assert row['clock_data']['io_delta']['selector'] == [[0, 0]]
    call, = row['calls']
    assert call['arguments']['key'] == dict(source='default', known=True, value=0)
    assert call['arguments']['hold'] == dict(source='keyword', known=True, value=1)
    assert 'T2L18 def issue(' in compact['sources']['T2']['text']
    assert 'unrelated' not in json.dumps(compact)
    assert '0x123abc' not in json.dumps(compact) and str(tmp_path) not in json.dumps(compact)
    assert 'clock_data' not in api.packet(tmp_path, 'ut', 'cache', 'results/b', [node], waveforms=False)['native'][0]
    for dut, nodes in [('cache', [node, node]), ('other', [node]), ('cache', ['tests/test_other.py::test_probe'])]:
        with pytest.raises(ValueError):
            api.packet(tmp_path, 'ut', dut, 'results/b', nodes)
    changed = deepcopy(raw)
    changed['native'].append(deepcopy(raw['native'][0]))
    changed['native'][1]['source']['definition']['sha256'] = 'changed'
    with pytest.raises(ValueError, match='Conflicting revisions'):
        api.blind_material(changed)


def test_explicit_wave_gap_for_unrecorded_test(tmp_path, monkeypatch):
    monkeypatch.setattr(api, 'call_arguments', lambda *a: dict(definition={}, calls=[], diagnostics=[]))
    run = dict(record=dict(dut='u', source_after={}), cases={'cases': {'node': {'selftest': False, 'waveforms': []}}})
    facts = api.native_context(tmp_path, 'ut', 'u', run, 'node', waveforms=True)
    assert facts['wave_gap'] and 'clock_data' not in facts

"""White-box checks for post-entry traps. Synthetic inputs exercise pure primitives only."""
import pytest
from pydantic import ValidationError

from rca.claim_review import progress_proof as pp


SOURCE = """module Queue(input logic clk, reset, valid, release_now, output logic ready, done);
  reg busy;
  assign ready = ~busy;
  assign done = ~busy & release_now;
  always_ff @(posedge clk or posedge reset) begin
    if (reset) busy <= 1'b0;
    else if (ready && valid) busy <= 1'b1;
  end
endmodule"""


def plan(**edits):
    raw = dict(clock='clk', reset='reset', entry_valid='valid', entry_ready='ready', progress=['done'],
               invariant={'busy': 1}, waveform='ut/results/run/bad.fst', control_node='tests/x.py::good')
    return pp.ProgressProof(**{**raw, **edits})


def prove(text=SOURCE, **kwargs):
    pytest.importorskip('pyslang')
    return pp._induct('Queue', {'q.sv': text}, plan(**kwargs))


def rows():
    return [dict(zip(('reset', 'valid', 'ready', 'done', 'busy'), bits, strict=True)) for bits in
            [(1, 0, 1, 0, 0), (0, 1, 1, 0, 0), (0, 0, 0, 0, 1), (0, 0, 0, 0, 1)]]


def test_trap_requires_induction_and_two_witnesses():
    assert prove()['busy'] == [6, 7]
    assert pp._witness(plan(), rows(), False)['invariant_cycle'] == 2
    good = rows()
    good[2].update(busy=0, ready=1, done=1)
    assert pp._witness(plan(), good, True)['progress_cycles'] == {'done': 2}


@pytest.mark.parametrize('values', [
    {'progress': []}, {'progress': ['ready']}, {'progress': ['done', 'done']}, {'reset': 'valid'},
    {'invariant': {}}, {'invariant': {'busy': -1}}, {'invariant': {'busy': True}},
    {'entry_valid': 'x; system'}, {'invariant': {'q.d': 1}},
])
def test_reject_empty_alias_and_unsized_plan(values):
    with pytest.raises(ValidationError):
        plan(**values)


@pytest.mark.parametrize('old,new', [
    ('else if (ready', "else if (release_now) busy <= 1'b0;\n    else if (ready"),
    ('assign done = ~busy & release_now', 'assign done = release_now'),
    ('assign ready = ~busy', 'assign ready = ~busy | release_now'),
    ('posedge clk', 'negedge clk'),
    ('posedge clk', 'posedge release_now'),
    ('posedge reset', 'posedge release_now'),
    ('busy <=', 'busy ='),
    ('endmodule', "always @(posedge clk) busy <= 1'b0;\nendmodule"),
    ('endmodule', "always @(posedge clk) force busy = 1'b0;\nendmodule"),
    ('endmodule', "assign done = 1'b0;\nendmodule"),
    ('module Queue', '`include "outside.svh"\nmodule Queue'),
    ('module Queue', '`ifdef VERILATOR\n`error "unsupported conditional"\n`endif\nmodule Queue'),
    ('endmodule', "always @(posedge clk) begin #1 busy <= 1'b0; end\nendmodule"),
])
def test_unconstrained_escape_or_unmodelled_driver_cannot_pass(old, new):
    with pytest.raises(ValueError):
        prove(SOURCE.replace(old, new))


@pytest.mark.parametrize('changes', [
    {'invariant': {'release_now': 0}}, {'invariant': {'busy': 2}}, {'invariant': {'ghost': 1}},
    {'entry_valid': 'done', 'progress': ['valid']}, {'progress': ['release_now']},
    {'progress': ['missing']}, {'invariant': {'busy': 0}},
])
def test_port_and_register_identity(changes):
    with pytest.raises(ValueError):
        prove(**changes)


@pytest.mark.parametrize('index,key,value', [
    (0, 'reset', 0), (1, 'valid', 0), (1, 'ready', 0), (2, 'reset', None),
    (3, 'busy', 0), (2, 'busy', None), (3, 'ready', 1), (3, 'done', 1), (2, 'done', None),
])
def test_counterexamples_in_real_trace_are_blocking(index,key,value):
    bad = rows()
    bad[index][key] = value
    with pytest.raises(ValueError):
        pp._witness(plan(), bad, False)


def test_non_progressing_control_is_not_a_positive_witness():
    with pytest.raises(ValueError):
        pp._witness(plan(), rows(), True)


def test_signature_and_case_binding(monkeypatch, tmp_path):
    run = dict(record=dict(signature='auth',dut='Queue'))
    case = dict(nodeid='tests/x.py::bad', original_signature='auth', run='results/run',
                reproduced_failure=True, waveforms=[plan().waveform])
    monkeypatch.setattr(pp, 'archived_run', lambda *a, **kw: run)
    for invalid in [
        {**case,'original_signature':'different'}, {**case,'waveforms': []},
        {**case,'reproduced_failure':False}, {**case,'nodeid':plan().control_node},
    ]:
        with pytest.raises(ValueError, match='unbound'):
            pp.verify_progress(tmp_path,'ut','Queue',run,invalid,plan())


def test_tampered_source_or_unpinned_source_fails(monkeypatch,tmp_path):
    import hashlib
    import json
    ref = tmp_path/'build.json'
    source = tmp_path/'q.sv'
    source.write_text(SOURCE)
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    record = {'source_after': {'workspace:q.sv': sha, 'dut/Queue/lib.so': 'original'}}
    opts = dict(top='Queue', export_name='Queue', source_file='q.sv', filelist=[],
                rtl_defines=[], include_dirs=[], timing=False)
    ref.write_text(json.dumps(dict(options=opts,inputs={'q.sv':sha},package_files={'lib.so':'original'})))
    evidence = dict(credit='package-files',receipts=[dict(path='build.json',sha256=hashlib.sha256(ref.read_bytes()).hexdigest())])
    monkeypatch.setattr(pp, 'validate_package_receipts',lambda *a: evidence)
    monkeypatch.setattr(pp, 'project_layout',lambda *a: dict(root=tmp_path))
    assert pp._rtl(tmp_path,'ut','Queue',record,['q.sv'])[0]=={'q.sv':SOURCE}
    with pytest.raises(ValueError,match='pin every'):
        pp._rtl(tmp_path,'ut','Queue',record,[])
    source.write_text(SOURCE+'// tamper')
    with pytest.raises(ValueError,match='signed RTL'):
        pp._rtl(tmp_path,'ut','Queue',record,['q.sv'])

    source.write_text(SOURCE)
    record['source_after']['dut/Queue/lib.so'] = 'other'
    with pytest.raises(ValueError,match='native package'):
        pp._rtl(tmp_path,'ut','Queue',record,['q.sv'])

"""Contract availability, independent observations and mechanical evidence must not collapse into a vote."""

from pathlib import Path
from types import SimpleNamespace as NS
import hashlib
import json

import pytest

from rca import claim_review as cr
from rca.claim_review.coverage import _top_ports, attach_context
from rca.claim_review.independent import freeze
from rca.claim_review.selector_scope import _measured_output
from rca.claim_review.progress_proof import recheck_progress
from rca.evidence_workflows import reviewer_inputs


def packet_fixture(tmp_path, monkeypatch):
    test = 'tests/test_bus.py'
    edits = {
        'ut/' + test: 'def test_bus():\n    assert ack == 1\n',
        'top.sv': (
            'module top(input logic clk, input logic rst, input logic req, output logic ready,\n'
            '           output logic ack);\n// assign ack = nonsense;\n'
            'assign ack = req;\nendmodule\n'
        ),
        'claim.md': 'BUG1 missing ack\n',
        'rules.md': 'v1 transfers require ack on the next cycle.\n',
        'timing.adoc': '[[timing]]\nThe response must be sampled after the edge.\n',
    }
    for p, text in edits.items():
        path = tmp_path / p
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text)

    def sig(path):
        return hashlib.sha256((tmp_path / path).read_bytes()).hexdigest()

    run = dict(
        record=dict(
            source_after={'workspace:top.sv': sig('top.sv'), test: sig('ut/' + test)}, files=['junit.xml']
        ),
        cases={
            'cases': {
                test + '::test_bus': {
                    'phases': {'call': {'failure': f'E   assert 0 == 1\n{test}:2: AssertionError'}}
                }
            }
        },
    )
    row = dict(
        nodeid=test + '::test_bus',
        original_signature='original',
        replay_signature='rerun',
        first_failure='original failure',
        run='results/x',
        report='claim.md',
        waveforms=[],
        original_dut='top',
        native_classes=['DUTtop'],
        seed=37,
        same_native_failure=False,
        verdict={'verdict': 'verification'},
        reproduced_failure=True,
        source_context=dict(definition=dict(path='ut/' + test, start=1, end=2), helper_refs=[]),
    )
    monkeypatch.setattr(cr, 'case_facts', lambda *args, **kwargs: {'case': dict(row)})
    monkeypatch.setattr(cr, 'archived_run', lambda *args, **kwargs: run)
    rule = dict(path='rules.md', line=1, quote='transfers require ack')
    timing = dict(path='timing.adoc', line=2, quote='The response must be sampled after the edge.')
    clause = dict(source=rule, version='v1', effect='requires_expected', applicability='PRIVATE OPERATOR')
    plan = cr.AuditPlan(
        review_id='r',
        cases=['case'],
        specifications=['rules.md', 'timing.adoc'],
        documents=['claim.md'],
        rtl=['top.sv'],
        interface_contracts={'case': dict(inputs=['clk', 'req'], outputs=['ack'])},
        operator=dict(reviewer='op', clauses={'c': [clause]}),
        bindings={
            'c': dict(
                sources=['claim.md#1'],
                cases=['case'],
                stimulus='transfer',
                observed='0',
                expected='1',
                spec_path='rules.md',
                spec_line=1,
                version='v1',
                adopted=True,
                applicability='test mode',
                derivation='use interface rule',
            )
        },
        test_checks={
            'case': dict(
                validity='valid',
                test_expected='1',
                rationale='PRIVATE oracle',
                reset='yes',
                sampling='after edge',
                model='test',
                environment='DUT',
            )
        },
    )
    review = cr.Review(
        reviewer='peer',
        claims=[
            dict(
                claim_id='c',
                sources=[dict(path='claim.md', line=1, quote='missing ack')],
                spec=[rule],
                case_refs=['case'],
                expected='1',
                observed='0',
                stimulus='one req',
                fixture='unit',
                oracle='ack',
                sampling='settled',
                rationale='not acknowledged',
                next_action='inspect output',
            )
        ],
        assessments={
            'c': dict(
                clauses=[dict(clause, applicability='matches')],
                checks={
                    'case': dict(
                        stimulus='reachable',
                        observation='required_output',
                        timing='sampled',
                        producer=dict(path='top.sv', line=4, quote='assign ack = req;'),
                        consumer=rule,
                        timing_source=rule,
                        reasoning='Check response at edge',
                    )
                },
            )
        },
        test_reviews={
            'case': dict(
                source=dict(path='ut/' + test, line=2, quote='assert ack == 1'),
                test_expected='1',
                validity='valid',
                rationale='Peer checked the transfer',
            )
        },
    )
    return (tmp_path, 'ut', 'top'), plan, review, rule, timing


@pytest.fixture
def sample(tmp_path, monkeypatch):
    pytest.importorskip('pyslang')
    return packet_fixture(tmp_path, monkeypatch)


def run(sample):
    args, p, r, _, _ = sample
    freeze(*args, p)
    evidence = cr.inventory(*args, p)
    return cr.adjudicate(args[0], evidence, r)


def test_signed_interface_blind_and_no_substitution(sample):
    args, p, _, _, _ = sample
    freeze(*args, p)
    facts = cr.inventory(*args, p)
    visible = reviewer_inputs(facts)
    assert visible['assignments'] == {'c': dict(sources=['claim.md#1'], cases=['case'])}
    assert visible['clause_locations'] == {'c': [dict(path='rules.md', line=1)]}
    assert 'PRIVATE' not in json.dumps(visible)
    pin = visible['contracts']['cases']['case']['ports']['ack']
    assert pin['declaration']['line'] == 2 and [x['line'] for x in pin['assignments']] == [4]
    data = dict(native=[dict(node='tests/test_bus.py::test_bus')], sources={}, run_signature='original')
    result = attach_context(data, args[0], facts)
    assert 'R1L4 assign ack = req;' in result['sources']['R1']['text']
    assert 'nonsense' not in json.dumps(result) and 'PRIVATE' not in json.dumps(result)
    assert 'S1L1' in result['sources']['S1']['text']
    for bad in [dict(data, run_signature='different'), dict(data, native=[dict(node='another')])]:
        with pytest.raises(ValueError, match='same signed run'):
            attach_context(bad, args[0], facts)


@pytest.mark.parametrize('name', ['ack_extra', 'req', 'missing'])
def test_missing_or_wrong_direction_is_a_gap(sample, name):
    plan = sample[1]
    plan.interface_contracts['case'].inputs = ['clk']
    plan.interface_contracts['case'].outputs = [name]
    result = run(sample)
    assert result['decisions']['c']['violation'] == 'inconclusive'
    assert result['decisions']['c']['test_assessment']['status'] == 'valid'
    assert 'missing_or_reversed_port' in result['assessment']['c']['case_confirmation_gaps']['case']


def test_explicit_roles_require_exact_sources(sample):
    args, p, r, _, _ = sample
    spec = p.interface_contracts['case']
    spec.producer = [cr.Citation(path='top.sv', line=1, quote='req')]
    assert 'unreviewed_producer' in run(sample)['assessment']['c']['case_confirmation_gaps']['case']
    spec.producer[0].line = 999
    with pytest.raises(ValueError, match='citation mismatch'):
        cr.inventory(*args, p)


@pytest.mark.parametrize('bad', ['not_registered', 'test', 'missing', 'truncated', 'unreviewed'])
def test_required_cross_clause_cannot_disappear(sample, bad):
    args, p, r, rule, timing = sample
    other = 'timing.adoc' if bad not in ('not_registered', 'test') else 'ut/tests/test_bus.py'
    p.clause_dependencies = [
        cr.ClauseDependency(
            source=rule, target=dict(path=other, anchor='other' if bad == 'missing' else 'timing')
        )
    ]
    if bad == 'test':
        p.clause_dependencies[0].source.path = other
    if bad in ('not_registered', 'test'):
        with pytest.raises(ValueError, match='registered specifications'):
            run(sample)
        return
    if bad == 'truncated':
        p.reference_limits = cr.ReferenceLimits(max_lines=1)
    rec = run(sample)
    assert rec['decisions']['c']['violation'] == 'inconclusive'
    gaps = rec['assessment']['c']['clause_gaps']
    assert (
        'unreviewed_clause_dependency' if bad == 'unreviewed' else 'incomplete_contract_references'
    ) in gaps


def test_joint_review_of_required_dependency(sample):
    args, p, r, rule, timing = sample
    p.clause_dependencies = [
        cr.ClauseDependency(source=rule, target=dict(path='timing.adoc', anchor='timing'))
    ]
    clause = cr.ClauseReview(
        source=timing,
        version='sha256:' + hashlib.sha256((args[0] / 'timing.adoc').read_bytes()).hexdigest(),
        effect='requires_expected',
        applicability='same selected timing mode',
    )
    p.operator.clauses['c'].append(clause)
    r.claims[0].spec.append(clause.source)
    r.assessments['c'].clauses.append(clause)
    x = run(sample)['decisions']['c']
    assert x['violation'] == 'confirmed' and x['contract']['status'] == 'requires_expected'
    assert x['mechanism']['status'] == 'unknown' and x['repair']['status'] == 'not_evaluated'
    (args[0] / 'timing.adoc').write_text('[[timing]]\nAnother timing guarantee.\n')
    with pytest.raises(ValueError):
        cr.inventory(*args, p)


def test_declared_config_not_silently_accepted_in_archives(sample):
    args, p, *_ = sample
    with pytest.raises(ValueError, match='schema 7'):
        cr.inventory(*args, p, schema=6)


@pytest.mark.parametrize(
    'bad',
    ['no_pin', 'wrong_direction', 'wrong_width', 'not_signed', 'skipped', 'other_clause', 'gaps', 'none'],
)
def test_scope_probe_requires_both_physical_port_and_reviewed_permission(bad):
    spec = cr.Citation(path='unit.md', line=9, quote='Permission')
    port = dict(direction='Output', width=1, declaration={'path': 'Unit.sv'})
    item = dict(gaps=[], ports={'miss': port})
    if bad == 'no_pin':
        item['ports'] = {}
    if bad == 'wrong_direction':
        port['direction'] = 'Input'
    if bad == 'wrong_width':
        port['width'] = 7
    if bad == 'not_signed':
        port['declaration']['path'] = 'soc.sv'
    if bad == 'gaps':
        item['gaps'] = ['unavailable']
    facts = dict(contracts=dict(cases=dict(k=item)), cases=dict(k=dict(signed_rtl=['Unit.sv'])))
    clause = NS(source=spec, effect='allows_observed')
    config = NS(
        scope_checks={'k': NS(response_value='miss')},
        specifications=['unit.md'],
        operator=NS(clauses={'c': [clause]}),
    )
    check = NS(consumer=spec if bad != 'other_clause' else spec.model_copy(update={'line': 10}))
    assessment = NS(checks={'k': check}, clauses=[clause] if bad != 'skipped' else [])
    assert _measured_output(facts, config, 'c', 'k', assessment) == (bad == 'none')


def test_inserted_proof_cannot_replace_pinned_evidence(sample):
    args, p, r, *_ = sample
    freeze(*args, p)
    facts = cr.inventory(*args, p)
    r.test_reviews['case'].validity = 'invalid'
    r.assessments['c'].checks['case'].stimulus = 'invalid'
    # Only exercise the adjudicator on a mechanically verified record here.
    # Actual induction and signed input checks are tested separately.
    facts['cases']['case']['progress_proof'] = {'status': 'proved'}
    with pytest.raises(ValueError, match='changed'):
        cr.adjudicate(args[0], facts, r)


@pytest.mark.parametrize('field', ['nodeid', 'source_scope_id', 'first_failure', 'seed', 'native_classes'])
def test_progress_requires_identical_signed_invocation(field):
    before = dict(
        nodeid='t',
        source_scope_id='s',
        first_failure='h',
        seed=37,
        native_classes=['x'],
        reproduced_failure=True,
        progress_proof={'status': 'proved'},
    )
    after = dict(before)
    after[field] = 'different'
    with pytest.raises(ValueError, match='different invocation'):
        recheck_progress(Path('.'), 'ut', 'demo', after, Path('other'), before, None)


def test_never_index_commented_out_port_or_macro():
    pytest.importorskip('pyslang')
    ports, error = _top_ports(
        '// module Unit(input logic a);\nmodule Unit(output logic b); endmodule', 'Unit'
    )
    assert not error and set(ports) == {'b'}
    assert _top_ports('module Unit(' + chr(96) + 'EXTERNAL); endmodule', 'Unit')[1]


def test_cross_reference_in_multiline_norm_keeps_conditions(tmp_path):
    from rca.claim_review.contract_refs import contract_context

    (tmp_path / 'entry.adoc').write_text(
        "previous paragraph\n\n[#norm:select]#If address valid,\n"
        "only this key is selected.\nSee <<bits>>.#\n\nother paragraph"
    )
    (tmp_path / 'target.adoc').write_text("[[bits]]\n== Keys\nOnly the active bits apply.")
    out = contract_context(tmp_path, ['entry.adoc', 'target.adoc'], [dict(path='entry.adoc', line=4)])
    assert [row['line'] for row in out['sources']['entry.adoc']['lines']] == [3, 4, 5]
    assert out['sources']['target.adoc']['lines'][-1]['line'] == 3


def test_adjacent_assignment_is_only_context_not_a_citation(tmp_path):
    from rca.claim_review.coverage import _context

    text = 'assign io_other = 0;\nassign io_bus_inv_bits_x = f;\nassign io_bus_inv_bits_id = id;\nassign io_bus_inv_bits_dbg = g;'
    (tmp_path / 'soc.sv').write_text(text)
    plan = NS(interface_contracts={}, interface_rtl=['soc.sv'], test_checks={'k': {'producer': 'soc.sv#2'}})
    facts = {'files': {'soc.sv': {'sha256': hashlib.sha256(text.encode()).hexdigest()}}}
    refs = _context(tmp_path, facts, plan, 'k', [], {'io_inv_bits_x': {}, 'io_inv_bits_id': {}}, {})
    assert [r['line'] for r in refs] == [2, 3]
    assert plan.test_checks['k']['producer'] == 'soc.sv#2'
    plan.test_checks['k']['producer'] = 'soc.sv#9'
    with pytest.raises(ValueError, match='anchor'):
        _context(tmp_path, facts, plan, 'k', [], {}, {})


def test_context_range_stays_registered_and_pinned(sample):
    args, p, _, _, _ = sample
    p.interface_contracts['case'].context = [cr.InterfaceRange(path='top.sv', line=1, end=3)]
    rec = run(sample)
    assert [x['line'] for x in rec['contracts']['cases']['case']['context']] == [1, 2, 3]
    p.interface_contracts['case'].context[0].path = 'ut/tests/test_bus.py'
    with pytest.raises(ValueError, match='outside registered'):
        cr.inventory(*args, p)


def test_original_oracle_and_verified_nonprogress_are_separate(sample, monkeypatch):
    args, p, r, _, _ = sample
    r.test_reviews['case'].validity = 'invalid'
    r.assessments['c'].checks['case'].stimulus = 'invalid'
    p.test_checks['case']['validity'] = 'invalid'
    import rca.claim_review.progress_proof as pp

    monkeypatch.setattr(pp, 'verify_progress', lambda *a: dict(status='proved'))
    monkeypatch.setattr('rca.claim_review.packet.native_context', lambda *a, **kw: {})
    p.waveforms = True
    p.progress_proofs = {
        'case': pp.ProgressProof(
            waveform='ut/a.fst',
            control_node='pass',
            clock='clk',
            reset='rst',
            entry_valid='req',
            entry_ready='ready',
            progress=['ack'],
            invariant={'state': 4},
        )
    }
    rec = run(sample)
    d = rec['decisions']['c']
    assert d['mechanism']['status'] == 'established'
    assert d['test_assessment']['status'] == 'invalid'
    assert d['violation'] == 'inconclusive' and d['repair']['status'] == 'not_evaluated'
    assert d['independent_checks']['case']['progress_proof'] == 'proved'


def test_refutation_must_have_matching_case_identity(sample):
    args, p, r, _, _ = sample
    c = r.claims[0]
    c.counterevidence = list(c.spec)
    r.assessments['c'].clauses[0].effect = 'allows_observed'
    p.operator.clauses['c'][0].effect = 'allows_observed'
    p.bindings['c'].expected = '0'
    r.assessments['c'].checks.clear()
    record = run(sample)
    assert record['decisions']['c']['violation'] == 'inconclusive'
    assert 'interface_review_missing' in record['assessment']['c']['clause_gaps']

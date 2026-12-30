"""Citation repair supplements a location. The submitted opinion remains immutable."""

from copy import deepcopy
import hashlib
import json

import pytest
from rca import claim_review as cr
from rca.claim_review.citations import (
    correction_request,
    inspect_panel,
    packet_digest,
    panel_command,
    review_citations,
    supplement_panel,
)
from rca.claim_review.independent import freeze
from rca.claim_review.panel import Layers
from test_independent_decisions import experiment as experiment


def setup_evidence(duplicate=False):
    rule = 'A transfer requires the matching tag.'
    text = rule + '\n\nAnother matching tag rule.\n' + (rule if duplicate else 'Unrelated')
    documents = {'spec': text.encode(), 'test': b'assert result == 1', 'impl': b'assign result = valid;'}
    sources = {
        'S1': {'text': 'S1L1 ' + rule + '\nS1L2 \nS1L3 Another matching tag rule.'},
        'T1': {'text': 'T1L1 assert result == 1'},
        'R1': {'text': 'R1L1 assign result = valid;'},
    }
    packet = dict(sources=sources)
    catalog = dict(
        packet=packet_digest(packet),
        references={
            k: dict(
                source=v, digest=hashlib.sha256(documents[v]).hexdigest(), lines=[1, 3] if k == 'S1' else [1]
            )
            for k, v in [('S1', 'spec'), ('T1', 'test'), ('R1', 'impl')]
        },
    )
    opinion = dict(
        verdict='open',
        mechanism='unresolved',
        contract='uncertain',
        spec_refs=['S1L2'],
        test_refs=['T1L1'],
        rtl_refs=['R1L1'],
        cause='先看S1L2，再看R1L1。',
        transactions=[dict(why='See S1L2.')],
        layers=dict(layer_refs=['S1L2']),
    )
    opts = dict(catalog=catalog, read_source=documents.__getitem__)
    request = correction_request(packet, opinion, **opts)
    response = dict(ticket=request['ticket'], corrections=[dict(ref='S1L2', target='S1L1', quote=rule)])
    return packet, opinion, opts, request, response, documents


def test_locator_only():
    packet, op, opts, request, reply, _ = setup_evidence()
    old = deepcopy(op)
    pre = inspect_panel(packet, op, **opts)
    assert pre['status'] == 'needs_citation' and pre['issues'][0]['reason'] == 'blank'
    assert len(pre['issues'][0]['sites']) == 4
    assert set(request['sources']) == {'S1L1', 'S1L3'} and 'verdict' not in str(request)
    got = supplement_panel(packet, op, reply, **opts)
    assert op == old and got['status'] == 'locator_verified' and got['scope'] == 'location_only'
    assert got['corrected'] == json.loads(json.dumps(old).replace('S1L2', 'S1L1'))
    with pytest.raises(ValueError):
        correction_request(packet, got['corrected'], **opts)


@pytest.mark.parametrize(
    'change',
    [
        'changed_packet',
        'changed_source',
        'changed_opinion',
        'changed_registry',
        'wrong_label',
        'wrong_quote',
        'duplicate_quote',
        'wrong_target',
        'partial',
        'extra_decision',
        'new_ref',
        'duplicate_reply',
        'empty_quote',
        'no_registry',
        'unknown_revision',
        'merge_into_good',
        'bad_type',
    ],
)
def test_no_guess_and_no_edited_judgments(change):
    packet, op, opts, request, reply, documents = setup_evidence(change == 'duplicate_quote')
    row = reply['corrections'][0]
    if change == 'changed_packet':
        packet['new'] = True
    if change == 'changed_source':
        documents['spec'] += b'\n'
    if change == 'changed_opinion':
        op['cause'] = 'change after ticket'
    if change == 'changed_registry':
        opts['catalog']['tag'] = 'other'
    if change == 'wrong_label':
        row['target'] = 'R1L1'
    if change == 'wrong_quote':
        row['quote'] = 'Different'
    if change == 'wrong_target':
        row['target'] = 'S1L3'
    if change == 'partial':
        reply['corrections'] = []
    if change == 'extra_decision':
        reply['verdict'] = 'rtl'
    if change == 'new_ref':
        row['ref'] = 'S1L3'
    if change == 'duplicate_reply':
        reply['corrections'].append(row)
    if change == 'empty_quote':
        row['quote'] = ' '
    if change == 'no_registry':
        opts = {}
    if change == 'unknown_revision':
        opts['catalog']['references']['S1']['digest'] = '0' * 64
    if change == 'merge_into_good':
        op['spec_refs'].append('S1L1')
        reply['ticket'] = correction_request(packet, op, **opts)['ticket']
    if change == 'bad_type':
        row['quote'] = True
    saved = deepcopy(op)
    with pytest.raises(ValueError):
        supplement_panel(packet, op, reply, **opts)
    assert op == saved


@pytest.mark.parametrize('refs', [['T1L1'], ['S0L0'], ['S99L15'], ['S1L1', 'S1L1']])
def test_bad_reference_class_or_unknown_source_is_blocked(refs):
    packet, op, opts, *_ = setup_evidence()
    op['spec_refs'] = refs
    assert inspect_panel(packet, op, **opts)['status'] == 'blocked'
    with pytest.raises(ValueError):
        correction_request(packet, op, **opts)


def test_panel_cli_needs_independent_catalog(tmp_path):
    packet, op, opts, request, reply, docs = setup_evidence()
    for key, raw in docs.items():
        (tmp_path / key).write_bytes(raw)
    for name, data in [('p', packet), ('o', {'opinion': op}), ('c', [opts['catalog']]), ('r', reply)]:
        (tmp_path / name).write_text(json.dumps(data))
    a = (tmp_path / 'p', tmp_path / 'o')
    opts = dict(catalog=tmp_path / 'c', root=tmp_path)
    assert panel_command(*a, request=True, **opts) == request
    with pytest.raises(ValueError):
        panel_command(*a, reply=tmp_path / 'r')
    assert panel_command(*a, reply=tmp_path / 'r', **opts)['corrected']['verdict'] == 'open'
    (tmp_path / 'r').write_text('{"ticket":1,"ticket":2}')
    with pytest.raises(ValueError):
        panel_command(*a, reply=tmp_path / 'r', **opts)


def test_formal_locations_return_every_defect_without_rewriting(experiment):
    args, plan, review, _ = experiment
    freeze(*args, plan)
    facts = cr.inventory(*args, plan)
    initial = review_citations(args[0], facts, review)
    assert initial['status'] == 'verified' and initial['valid']
    review.claims[0].spec[0].line = 18
    review.assessments['c'].clauses[0].version = 'v7'
    saved = review.model_dump()
    report = review_citations(args[0], facts, review)
    assert {i['reason'] for i in report['issues']} == {'out_of_range', 'wrong_revision'}
    assert [i['candidate_line'] for i in report['issues'] if 'candidate_line' in i] == [1]
    assert saved == review.model_dump()
    with pytest.raises(ValueError):
        cr.adjudicate(args[0], facts, review)


def test_formal_no_ambiguous_hint_or_revision_drift(experiment):
    args, plan, review, _ = experiment
    path = args[0] / 'design.adoc'
    path.write_text(path.read_text() * 2)
    freeze(*args, plan)
    facts = cr.inventory(*args, plan)
    review.claims[0].spec[0].line = 3
    hint = review_citations(args[0], facts, review)
    assert hint['issues'] and not any('candidate_line' in x for x in hint['issues'])
    path.write_text('replacement')
    with pytest.raises(ValueError, match='Source changed'):
        review_citations(args[0], facts, review)


def test_layers_cannot_supply_primary_decision():
    data = dict(
        intent='not_evidenced',
        path='unverified',
        intent_basis='no statement',
        path_basis='no consumption trace',
        condition='valid',
        layer_refs=[],
    )
    assert Layers.model_validate(data).path == 'unverified'
    with pytest.raises(ValueError):
        Layers.model_validate(dict(data, verdict='rtl'))


def test_note_never_makes_the_preceding_norm_a_vote(tmp_path):
    from rca.claim_review.contract_refs import contract_context

    doc = '[[norm:bus]]\nAccept on a transfer.\nOnly a transfer.\n\n[NOTE]\n====\nSome implementations\nuse a shared latch.\n====\n'
    (tmp_path / 'rule.adoc').write_text(doc)
    args = tmp_path, ['rule.adoc'], [dict(path='rule.adoc', line=7)]
    legacy = contract_context(*args)
    assert [x['line'] for x in legacy['sources']['rule.adoc']['lines']] == [7]
    result = contract_context(*args, note_context=True)
    assert result['edges'] == []
    assert result['note_context'] == [
        dict(
            path='rule.adoc',
            kind='explanatory_note',
            line=5,
            end=9,
            closed=True,
            complete=True,
            cited=[7],
            preceding_marked_norm={'line': 1, 'end': 3},
        )
    ]
    assert [x['line'] for x in result['sources']['rule.adoc']['lines']] == [1, 2, 3, 5, 6, 7, 8, 9]
    limited = contract_context(*args, note_context=True, max_lines=2)
    assert limited['truncated'] and not limited['note_context'][0]['complete']
    assert len(limited['sources']['rule.adoc']['lines']) == 2


@pytest.mark.parametrize(
    'text,line,inside,complete',
    [
        ('----\n[NOTE]\n====\nexample\n====\n----', 4, False, False),
        ('NOTE: independent opinion\n\nObligation', 3, False, False),
        ('NOTE: independent opinion\ncontinued\n\nEnd', 2, True, True),
        ('[NOTE]\n====\nnot closed', 3, True, False),
        ('[[norm:first]]\nFirst rule\n\n== Other\n\n[NOTE]\n====\nNo link.\n====', 8, True, True),
    ],
)
def test_note_context_is_scoped_to_real_blocks(tmp_path, text, line, inside, complete):
    from rca.claim_review.contract_refs import contract_context

    (tmp_path / 'spec.adoc').write_text(text)
    data = contract_context(tmp_path, ['spec.adoc'], [dict(path='spec.adoc', line=line)], note_context=True)
    assert bool(data.get('note_context')) == inside
    if inside:
        note = data['note_context'][0]
        assert not note['preceding_marked_norm']
        assert note['complete'] == complete


def test_primary_note_requires_an_authority_check_even_with_a_mechanism(experiment):
    from rca.claim_review.assurance import evaluate_support
    from test_independent_decisions import evaluate

    args, plan, review, _ = experiment
    (args[0] / 'design.adoc').write_text('NOTE: Unit v1 expects 1 on a transfer\n')
    record = evaluate(args, plan, review)
    d = record['decisions']['c']
    d['mechanism']['status'] = 'established'
    result = evaluate_support(
        record, plan, review.claims[0], review.assessments['c'], d, record['assessment']['c']
    )
    assert result['status'] == 'contract_only'
    assert 'primary_explanatory_note' in {reason for t in result['actions'] for reason in t['reasons']}
    assert result['authority'][0]['context']['cited'] == [1]

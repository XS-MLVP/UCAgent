import hashlib
import json

import pytest

from rca.claim_review.coverage import attach_context
from rca.claim_review.intent import blind_followups
from rca.claim_review.panel_queue import screen_packet, structural_leads


RTL = ['out_valid <= stage;', 'stage <= src_valid;', 'out_bits_tag <= src_bits_tag;']


def sources(lines):
    return {'R1': {'text': '\n'.join(f'R1L{i} {s}' for i, s in enumerate(lines, 1))}}


@pytest.mark.parametrize('lines', [
    RTL[1:], ['out_valid <= src_valid;', RTL[2]], RTL + ['stage <= bypass;'],
    RTL + ['out_bits_tag <= alternate;'], [RTL[0], 'stage <= out_valid;', RTL[2]],
    [*RTL[:2], 'out_bits_tag <= other_bits_tag;'], [*RTL[:2], 'out_bits_tag <= src_bits_id;'],
    [RTL[0], 'stage <= a ? b : c;', RTL[2]],
])
def test_skip_ambiguous_or_unrelated(lines):
    assert not list(structural_leads(sources(lines)))


def test_nearby_unrelated_driver():
    packet = dict(sources=sources(RTL), focus=['unrelated.valid'])
    assert not screen_packet(packet)
    packet['allegation'] = 'out.valid and out.bits.tag'
    assert len(screen_packet(packet)) == 1


def test_before_voting(tmp_path):
    data = dict(native=[dict(node='node')], run_signature='signed', sources={})
    context = [dict(path='chip.sv', line=i, quote=s) for i, s in enumerate(RTL, 1)]
    facts = dict(schema=9, cases={'case': dict(nodeid='node', original_signature='signed')},
                 contracts=dict(cases={'case': dict(context=context, ports={}, roles={})}),
                 files={'chip.sv': dict(sha256='a'*64)}, plan=dict(specifications=[]))
    result = attach_context(data, tmp_path, facts)
    lead, = result['contract_evidence']['structural_leads']
    assert lead['valid_path'] == ['R1L1', 'R1L2'] and lead['bits_path'] == ['R1L3']
    assert 'verdict' not in lead
    assert not list(structural_leads(result['sources'], {'R1L4'}))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def batch(folder, labels=('open', 'open'), bad=False):
    packet = dict(unit='chip', native=[], focus=['timing', 'assertion'], sources=sources(RTL),
                  allegation='out_valid')
    h = hashlib.sha256(json.dumps(packet).encode()).hexdigest()
    write(folder/'inputs'/f'{h}.json', packet)
    write(folder/'catalog.json', [dict(item='random', dut='chip', nodes=[], count=2, packet=h)])
    locks, opinions = {}, []
    for role, label in zip('ab', labels):
        parts = [dict(i=1, verdict=label, reason='missing obligation', refs=['R1L1']),
                 dict(i=2, verdict='test', reason='invalid sample', refs=['T1L1'])]
        op = dict(verdict='test', mechanism='established', contract='unspecified', parts=parts)
        vote = dict(opinion=op, gaps=['bad citation'] if bad and role == 'b' else [])
        opinions.append(vote)
        key = role + '/' + h
        locks[key] = write(folder/'reviews'/key/'result.json', dict(finding=vote))
    write(folder/'primary.lock.json', locks)
    first = labels[0] if not bad and labels[0] == labels[1] else 'open'
    write(folder/'sealed.json', [dict(item='random', packet=h, opinions=opinions,
                                     verdict='test', parts=[first, 'open' if bad else 'test'])])


def test_preserve_mixed_obligations(tmp_path):
    batch(tmp_path)
    result = blind_followups(tmp_path)
    row, = result['followups']
    assert result['scope'] == 'investigation_only'
    assert row['prior_votes'] == ['test', 'test']
    assert [o['claim'] for o in row['obligations']] == ['timing']
    assert row['structural_leads'][0]['valid'] == 'out_valid'


@pytest.mark.parametrize('change', ['inputs/*', 'reviews/a/*/result.json', 'primary.lock.json'])
def test_bad_inputs(tmp_path, change):
    batch(tmp_path)
    next(tmp_path.glob(change)).write_text('{}')
    with pytest.raises(ValueError):
        blind_followups(tmp_path)


def test_no_quorum(tmp_path):
    batch(tmp_path, bad=True)
    result = blind_followups(tmp_path)
    assert not result['followups']
    assert result['screening'][0]['structural_leads'][0]['valid'] == 'out_valid'


def test_unanimous_test_votes_do_not_erase_physical_lead(tmp_path):
    batch(tmp_path, labels=('test', 'test'))
    result = blind_followups(tmp_path)
    assert not result['followups']
    assert result['screening'][0]['item'] == 'random'
    assert result['scope'] == 'investigation_only'


@pytest.mark.parametrize('field', ['opinions', 'parts'])
def test_modified_panel(tmp_path, field):
    batch(tmp_path)
    path = tmp_path/'sealed.json'
    rows = json.loads(path.read_bytes())
    rows[0][field].pop()
    write(path, rows)
    with pytest.raises(ValueError):
        blind_followups(tmp_path)


def test_split_review_retains_test_and_rtl(tmp_path):
    from rca.claim_review.explore import explore
    batch(tmp_path, labels=('rtl', 'rtl'))
    path = tmp_path/'sealed.json'
    rows = json.loads(path.read_bytes())
    rows[0]['parts'][0] = 'open'  # v9 discarded both independent RTL votes
    write(path, rows)
    before = path.read_bytes()
    item, = explore(tmp_path)['items']
    assert [p['result'] for p in item['parts']] == ['rtl', 'test']
    assert item['legacy_parts'] == ['open', 'test']
    assert 'contract_unspecified' in item['gaps']
    assert 'verdict' not in json.dumps(item['blind_request'])
    assert path.read_bytes() == before


def test_unanimous_test_still_investigated(tmp_path):
    from rca.claim_review.explore import explore
    batch(tmp_path, labels=('test', 'test'))
    row, = explore(tmp_path)['items']
    assert row['status'] == 'investigate'
    assert row['blind_request']['traces'][0]['pins'] == ['src_valid', 'src_bits_tag']
    limited, = explore(tmp_path, budget=0)['items']
    assert limited['budget_exhausted'] and limited['status'] == 'investigate'


@pytest.mark.parametrize('change', ['inputs/*', 'reviews/a/*/result.json', 'primary.lock.json'])
def test_explore_rejects_tampering(tmp_path, change):
    from rca.claim_review.explore import explore
    batch(tmp_path)
    next(tmp_path.glob(change)).write_text('{}')
    with pytest.raises(ValueError):
        explore(tmp_path)


def test_explore_sources_and_conflicts(tmp_path):
    from rca.claim_review.explore import explore
    batch(tmp_path, labels=('rtl', 'refuted'))
    src = tmp_path/'chip.scala'
    src.write_text('val timing = 0\n'*40 + '// src may be held\n// src must advance\n')
    row, = explore(tmp_path, [src, src])['items']
    assert row['parts'][0]['conflict'] and 'opposing_votes' in row['gaps']
    search, = row['blind_request']['searches']
    assert [m['line'] for m in search['matches'][:2]] == [41, 42]
    assert search['total'] == 42
    with pytest.raises(ValueError):
        explore(tmp_path, [tmp_path/'sealed.json'])
    with pytest.raises(ValueError):
        explore(tmp_path, isolation={'unknown': {}})


@pytest.mark.parametrize('budget', [-1, 65])
def test_investigation_bounds(tmp_path, budget):
    from rca.claim_review.explore import explore
    with pytest.raises(ValueError):
        explore(tmp_path, budget=budget)


def test_missing_vote_cannot_create_majority(tmp_path):
    from rca.claim_review.explore import explore
    batch(tmp_path, bad=True)
    row, = explore(tmp_path)['items']
    assert 'no_quorum' in row['gaps']
    assert all(p['result'] == 'open' for p in row['parts'])


@pytest.mark.parametrize('change', ['stale', 'line', 'quote', 'session', 'partial', 'missing', 'conflict', 'agree'])
def test_bound_independent_review(tmp_path, change):
    from rca.claim_review.explore import explore
    batch(tmp_path)
    src = tmp_path/'chip.scala'
    src.write_text('// src must advance\n')
    row, = explore(tmp_path, [src])['items']
    ref = dict(sha256=hashlib.sha256(src.read_bytes()).hexdigest(), line=1, quote='// src must advance')
    replies = [dict(session=role, request_digest=row['request_digest'],
                    parts=[dict(i=i, contract='violated', test='invalid_sampling', basis='advance',
                                counterexample='check stalls', citations=[ref.copy()]) for i in (1, 2)])
               for role in 'ab']
    first = replies[0]['parts'][0]
    if change == 'stale':
        src.write_text('// src may wait\n')
    elif change in ('line', 'quote'):
        first['citations'][0][change] = 2 if change == 'line' else 'invented'
    elif change == 'session':
        replies[1]['session'] = 'a'
    elif change == 'partial':
        replies[0]['parts'].pop()
    elif change == 'missing':
        first['citations'] = []
    elif change == 'conflict':
        first['contract'] = 'allowed'
    if change not in ('conflict', 'agree'):
        with pytest.raises(ValueError):
            explore(tmp_path, [src], replies={row['packet']: replies})
        return
    result, = explore(tmp_path, [src], replies={row['packet']: replies})['items']
    part = result['review']['parts'][0]
    assert part['status'] == ('conflict' if change == 'conflict' else 'needs_signed_audit')
    assert part['tests'] == ['invalid_sampling']
    assert result['status'] == 'investigate'

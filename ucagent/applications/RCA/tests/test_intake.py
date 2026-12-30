"""Model input identity and exact source attribution for cached reviews."""
import hashlib
import json

import pytest

from rca.claim_review import Citation
from rca.claim_review.intake import check_citation, inspect_receipt
from rca.validation import fingerprint


def encode(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def sample(tmp_path):
    name = 'standards/core.adoc'
    source = tmp_path / name
    source.parent.mkdir()
    source.write_bytes('Version v1.2\r\n有效请求仅在 ready 时传输。\r\n'.encode())
    path_hash = digest(source.read_bytes())
    facts = dict(plan=dict(specifications=[name]), files={name: dict(sha256=path_hash)})
    ref = dict(path=name, line=2, quote='仅在 ready 时传输')
    body = dict(model='sample', messages=[dict(role='user', content='private prompt')], max_tokens=32)
    review = dict(claim=dict(claim_id='a', spec=[ref]), assessment=dict(clauses=[]))
    receipt = dict(model='sample', input=digest(encode(body)), id='r1', finish='stop', review=review)
    return facts, ref, body, receipt


def inspect(tmp_path, sample, **overrides):
    facts, ref, body, entry = sample
    args = dict(receipt=encode(entry), current_request=encode(body), origin='records/c.json',
                receipt_sha256=digest(encode(entry)), review_sha256=fingerprint(entry['review']))
    return inspect_receipt(tmp_path, facts, **{**args, **overrides})


def test_verified_sources_and_provenance(tmp_path, sample):
    facts, ref, body, entry = sample
    result = inspect(tmp_path, sample)
    assert result['ok'] and result['reusable'] and not result['gaps']
    assert result['accepted_citations'] == [ref]
    meta = result['provenance']
    assert meta['specifications'][ref['path']] == facts['files'][ref['path']]['sha256']
    assert meta['request_sha256'] == meta['recorded_input'] == entry['input']
    assert meta['review_sha256'] == fingerprint(entry['review'])
    assert 'private prompt' not in str(result)
    assert check_citation(tmp_path, facts, Citation(**ref))['ok']
    for version in ['v1.2', 'sha256:' + facts['files'][ref['path']]['sha256']]:
        assert check_citation(tmp_path, facts, dict(ref, version=version))['ok']


@pytest.mark.parametrize('change,issue', [
    ({'line': True}, 'requires_path_line_quote'), ({'line': '2'}, 'requires_path_line_quote'),
    ({'line': 0}, 'requires_path_line_quote'), ({'line': 3}, 'line_out_of_range'),
    ({'line': 1}, 'quote_mismatch'), ({'quote': '有效请求\n'}, 'quote_mismatch'),
    ({'quote': '请求仅 在 ready'}, 'quote_mismatch'), ({'quote': '  '}, 'requires_path_line_quote'),
    ({'quote': 'v1.2\n有效'}, 'requires_path_line_quote'), ({'version': 'v1'}, 'version_mismatch'),
    ({'sha256': '0' * 64}, 'hash_mismatch'), ({'version': 'sha256:bad'}, 'version_mismatch'),
    ({'path': 'core.adoc'}, 'unregistered_specification'), ({'line_hint': 2}, 'unknown_citation_field'),
])
def test_never_match_by_nearest_line_basename_or_version_prefix(tmp_path, sample, change, issue):
    facts, ref, _, _ = sample
    ref.update(change)
    result = inspect(tmp_path, sample)
    assert not result['reusable'] and not result['accepted_citations']
    assert any(issue in gap for gap in result['gaps'])


def test_legacy_line_cannot_be_used_even_if_it_exists(tmp_path, sample):
    _, _, _, entry = sample
    entry['review'] = dict(spec_line=2)
    result = inspect(tmp_path, sample)
    assert not result['reusable']
    assert 'unbound_spec_line' in result['gaps']
    assert result['provenance']['specifications'] == {}


def test_other_line_change_invalidates_exact_quotation(tmp_path, sample):
    _, ref, _, _ = sample
    path = tmp_path / ref['path']
    path.write_bytes(path.read_bytes() + b'new note')
    assert 'spec[0].specification_hash_mismatch' in inspect(tmp_path, sample)['gaps']


@pytest.mark.parametrize('kind', ['symlink', 'hardlink', 'catalog', 'document', 'alias'])
def test_reject_source_alias_and_catalog(tmp_path, sample, kind):
    facts, ref, _, _ = sample
    src = tmp_path / ref['path']
    name = 'other.adoc'
    if kind == 'symlink':
        (tmp_path / name).symlink_to(src)
    elif kind == 'hardlink':
        (tmp_path / name).hardlink_to(src)
    elif kind == 'catalog':
        name = 'catalog.json'
        (tmp_path / name).write_bytes(src.read_bytes())
    elif kind == 'document':
        name = ref['path']
        facts['plan']['documents'] = [name]
    else:
        name = './' + ref['path']
    facts['files'][name] = facts['files'][ref['path']]
    facts['plan']['specifications'] = [name]
    assert not check_citation(tmp_path, facts, dict(ref, path=name))['ok']


@pytest.mark.parametrize('field,value', [
    ('current_request', None), ('current_request', b'{}'), ('current_request', b'not-json'),
    ('review_sha256', 'bad'), ('receipt_sha256', 'bad'), ('origin', ''),
    ('receipt', b'{"input": "first", "input": "second"}'), ('receipt', b'[]'),
])
def test_missing_or_ambiguous_material_cannot_reuse(tmp_path, sample, field, value):
    result = inspect(tmp_path, sample, **{field: value})
    assert result['gaps'] and not result['ok'] and not result['accepted_citations']


@pytest.mark.parametrize('field,value', [
    ('messages', [{'role': 'user', 'content': 'corrected prompt'}]),
    ('max_tokens', 64), ('thinking', {'type': 'disabled'}), ('model', 'updated')])
def test_request_body_drift_requires_review(tmp_path, sample, field, value):
    _, _, body, _ = sample
    result = inspect(tmp_path, sample, current_request=encode(dict(body, **{field: value})))
    assert 'request_hash_mismatch' in result['gaps']
    assert not result['reusable']


@pytest.mark.parametrize('messages', [[], [{}], [{'role': 'user', 'content': '  '}]])
def test_digest_without_original_prompt_is_not_a_cache_hit(tmp_path, sample, messages):
    _, _, body, entry = sample
    body['messages'] = messages
    entry['input'] = digest(encode(body))
    result = inspect(tmp_path, sample)
    assert 'missing_request_messages' in result['gaps']
    assert not result['reusable']


def test_cannot_promote_partial_or_reassigned_review(tmp_path, sample):
    _, ref, _, entry = sample
    expected = fingerprint(entry['review'])
    entry['review']['claim']['claim_id'] = 'other'
    entry['review']['claim']['spec'].append(dict(ref, line=1))
    entry['finish'] = 'length'
    result = inspect(tmp_path, sample, review_sha256=expected)
    assert {'review_hash_mismatch', 'incomplete_response', 'spec[1].specification_quote_mismatch'} <= set(result['gaps'])
    assert not result['accepted_citations']

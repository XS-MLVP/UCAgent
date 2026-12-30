"""Independent clauses stay line-addressable across local reference chains."""

from hashlib import sha256
import json

import pytest

from rca.claim_review.contract_refs import contract_context


def files(tmp_path, documents):
    for path, content in documents.items():
        p = tmp_path / path
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_bytes(content.encode())
    return list(documents)


def at(path, line, **kw):
    return dict(path=path, line=line, **kw)


def terms(record, path):
    return {row['line']: row['text'] for row in record['sources'][path]['lines']}


def reasons(record):
    return {g['reason'] for g in record['gaps']}


def test_nested_local_reference_cycle_and_hashes(tmp_path):
    docs = {
        'top.md': 'Scope [dispatch](sub/s.md#entry).\nNot a cited rule.',
        'sub/s.md': '# Input {#entry}\nRead xref:../a.adoc#op[contract].\n# Output\nOutside.',
        'a.adoc': '[[op]]\r\n== Rule\r\nSee <<flags,affected bits>>.\r\n== Unrelated\r\nNo.',
        'b.adoc': '[[flags]]\nValues refer to xref:top.md#L1[].\n\nNext block.',
    }
    specs = files(tmp_path, docs)
    result = contract_context(tmp_path, specs, [at('top.md', 1, quote='dispatch')])
    assert result['status'] == 'complete' and not result['truncated']
    assert [e['kind'] for e in result['edges']] == ['markdown', 'xref', 'asciidoc', 'xref']
    assert list(terms(result, 'top.md')) == [1]
    assert list(terms(result, 'sub/s.md')) == [1, 2]
    assert terms(result, 'a.adoc') == {1: '[[op]]', 2: '== Rule', 3: 'See <<flags,affected bits>>.'}
    assert list(terms(result, 'b.adoc')) == [1, 2]
    assert all(result['sources'][k]['sha256'] == sha256(docs[k].encode()).hexdigest() for k in docs)
    assert json.loads(json.dumps(result)) == result
    assert contract_context(tmp_path, reversed(specs), [at('top.md', 1)]) == result


def test_declared_anchor_and_verbatim_range(tmp_path):
    specs = files(tmp_path, {'base.md': 'base\nretired', 'ref.adoc': 'first\n[#scope]#also\nthis.#\n\nother'})
    dependencies = [
        {'source': at('base.md', 1), 'target': {'anchor': 'scope', 'path': 'ref.adoc'}},
        {'source': at('ref.adoc', 3), 'target': at('ref.adoc', 1, end=2, quote='first')},
        {'source': at('base.md', 2), 'target': at('ref.adoc', 5)},
    ]
    result = contract_context(tmp_path, specs, [at('base.md', 1)], dependencies=dependencies)
    assert result['status'] == 'complete'
    assert terms(result, 'ref.adoc') == {1: 'first', 2: '[#scope]#also', 3: 'this.#'}
    assert len(result['edges']) == 2
    assert result['edges'][0]['target'] == dict(path='ref.adoc', line=2, end=3, anchor='scope')


def test_distinguish_same_name_exact_path_and_missing(tmp_path):
    specs = files(
        tmp_path,
        {'a.adoc': '<<id>> <<absent>>\nxref:b.adoc#id[]', 'b.adoc': '[[id]]\nRule B', 'c.adoc': '[[id]]\nRule C'},
    )
    result = contract_context(tmp_path, specs, [at('a.adoc', 1)])
    assert result['status'] == 'incomplete'
    assert reasons(result) == {'ambiguous', 'unresolved'}
    assert not result['edges'] and set(result['sources']) == {'a.adoc'}
    result = contract_context(tmp_path, specs, [at('a.adoc', 2)])
    assert result['status'] == 'complete'
    assert terms(result, 'b.adoc')[2] == 'Rule B'
    assert 'c.adoc' not in result['sources']


def test_md_line_fragment_and_heading_anchors(tmp_path):
    specs = files(
        tmp_path,
        {
            'a.md': '[限制](b.md#%E9%80%89%E6%8B%A9-条件) [names](c.md#L2-L3) [local](#here)\n'
            '<a id="here"></a>\nLocal rule.\n\nunrelated',
            'b.md': '# 选择 条件\nline two\n### Sub\ntext\n# Next\nnext',
            'c.md': 'one\ntwo\nthree\nfour',
        },
    )
    result = contract_context(tmp_path, specs, [at('a.md', 1)])
    assert result['status'] == 'complete'
    assert list(terms(result, 'a.md')) == [1, 2, 3]
    assert list(terms(result, 'b.md')) == [1, 2, 3, 4]
    assert terms(result, 'c.md') == {2: 'two', 3: 'three'}


def test_mnemonic_and_numbered_sections_across_specifications(tmp_path):
    specs = files(
        tmp_path,
        {
            'a.md': 'As specified for OP.CLEAR, follow Section 4.2.\n见第 4.2 节。执行OP.CLEAR。\n'
            'OP.CLEAR is mentioned without an obligation.\n参见另一手册。',
            'b.adoc': '[[op.clear]]\n== Instruction\nClause.\n== 4.2 Rule\nRequired bits.\n== Other',
        },
    )
    for n in (1, 2):
        result = contract_context(tmp_path, specs, [at('a.md', n)])
        assert result['status'] == 'complete'
        assert {e['kind'] for e in result['edges']} == {'section', 'instruction'}
        assert list(terms(result, 'b.adoc')) == [1, 2, 3, 4, 5]
    assert not contract_context(tmp_path, specs, [at('a.md', 3)])['edges']
    assert reasons(contract_context(tmp_path, specs, [at('a.md', 4)])) == {'unresolved'}


@pytest.mark.parametrize(
    ('target', 'gap'),
    [
        (at('rule.md', 3, quote='wanted'), 'quote_mismatch'),
        (at('rule.md', 2), 'empty_line'),
        (at('rule.md', 0), 'invalid_range'),
        (at('rule.md', 4), 'invalid_range'),
        (at('rule.md', True), 'invalid_range'),
        (at('rule.md', 1, end=3), 'invalid_reference'),
        (at('rule.md', 1, sha256='0' * 64), 'digest_mismatch'),
        (at('other.md', 1), 'unregistered_document'),
    ],
)
def test_no_neighbour_substitution(tmp_path, target, gap):
    specs = files(tmp_path, {'rule.md': 'wanted\n\ndifferent'})
    result = contract_context(tmp_path, specs, [target])
    assert reasons(result) == {gap} and result['status'] == 'incomplete'
    assert not result['sources'] and not result['edges']


@pytest.mark.parametrize(
    ('kwargs', 'reason'),
    [
        ({'max_depth': 0}, 'limit_depth'),
        ({'max_lines': 2}, 'limit_lines'),
        ({'max_chars': 8}, 'limit_chars'),
        ({'max_refs': 0}, 'limit_refs'),
        ({'max_bytes': 3}, 'limit_bytes'),
    ],
)
def test_budget_exhaustion_is_never_success(tmp_path, kwargs, reason):
    specs = files(tmp_path, {'a.adoc': '<<b>>\n\n[[b]]\nobligation'})
    result = contract_context(tmp_path, specs, [at('a.adoc', 1)], **kwargs)
    assert result['status'] == 'incomplete' and result['truncated']
    assert reason in reasons(result)
    assert 'obligation' not in str(result['sources'])


def test_undeclared_and_remote_targets_are_not_read(tmp_path):
    specs = files(tmp_path, {'a.md': '[unlisted](extra.md#x) [external](https://example.invalid/foo.md#a)'})
    (tmp_path / 'extra.md').write_text('# Secret')
    result = contract_context(tmp_path, specs, [at('a.md', 1)])
    assert len(result['gaps']) == 2 and reasons(result) == {'unregistered_document'}
    assert 'Secret' not in str(result)
    assert not result['edges']


def test_unsafe_paths_and_empty_label(tmp_path):
    specs = files(tmp_path, {'a.adoc': '<<id>>\n\n[[id]]\n\nOther rule.'})
    (tmp_path / 'alias.adoc').symlink_to(tmp_path / 'a.adoc')
    for path in ['alias.adoc', '../a.adoc', '/outside', '.ucagent/model.md']:
        with pytest.raises(ValueError):
            contract_context(tmp_path, specs + [path], [at('a.adoc', 1)])
    result = contract_context(tmp_path, specs, [at('a.adoc', 1)])
    assert result['status'] == 'incomplete' and 'Other rule.' not in str(result)


def test_fences_and_comments_do_not_create_targets(tmp_path):
    specs = files(tmp_path, {'a.adoc': '<<id>>\n----\n[[id]]\nExample.\n----\n// [[id]]\n\n[[id]]\nReal rule.'})
    result = contract_context(tmp_path, specs, [at('a.adoc', 1)])
    assert result['status'] == 'complete'
    assert list(terms(result, 'a.adoc')) == [1, 8, 9]


def test_adoc_file_stem_and_instruction_heading_do_not_create_two_targets(tmp_path):
    docs = {
        'overview.adoc': 'See <<rules#op.write,Operation>>.\nExecuting OP.WRITE is constrained.',
        'rules.adoc': '[[op.write]]\n== OP.WRITE instruction\nThis is the rule.',
    }
    specs = files(tmp_path, docs)
    for n in (1, 2):
        result = contract_context(tmp_path, specs, [at('overview.adoc', n)])
        assert result['status'] == 'complete'
        assert list(terms(result, 'rules.adoc')) == [1, 2, 3]
        assert result['edges'][0]['target']['line'] == 1


def test_named_sections_and_ambiguous_numbers(tmp_path):
    specs = files(
        tmp_path,
        {
            'top.md': 'See Section "Memories".\nSee Section 5.1.\n见 5.1 节。',
            'one.md': '# Memories\nPhysical.\n# Section 5.1 Limits\nMaximum.',
            'two.adoc': '== 5.1 Other rules\nMinimum.',
        },
    )
    r = contract_context(tmp_path, specs, [at('top.md', 1)])
    assert r['status'] == 'complete'
    assert list(terms(r, 'one.md')) == [1, 2]
    for n in (2, 3):
        r = contract_context(tmp_path, specs, [at('top.md', n)])
        assert reasons(r) == {'ambiguous'}
        assert set(r['sources']) == {'top.md'}


def test_declared_dependency_must_pin_source_and_target(tmp_path):
    specs = files(tmp_path, {'m.md': 'apply\nanother', 'd.adoc': '[[primary]]\nOK.'})
    deps = [
        {'source': at('m.md', 1, quote='another'), 'target': at('d.adoc', 2)},
        {'source': at('m.md', 1), 'target': at('d.adoc', 2, anchor='primary')},
        {'source': at('m.md', 1), 'target': at('d.adoc', 2, end=3)},
    ]
    r = contract_context(tmp_path, specs, [at('m.md', 1)], dependencies=deps)
    assert reasons(r) == {'quote_mismatch', 'invalid_reference', 'invalid_range'}
    assert set(r['sources']) == {'m.md'} and not r['edges']


def test_instruction_references_with_no_namesake_cannot_find_a_related_anchor(tmp_path):
    specs = files(
        tmp_path,
        {
            'm.md': '先执行 OP.FULL 指令。\nSee the POP instruction.\ninsn:op.partial[]',
            'd.adoc': '[[op]]\nBody.\n\n[[op.full.extra]]\nOther.',
        },
    )
    for n in (1, 2, 3):
        r = contract_context(tmp_path, specs, [at('m.md', n)])
        assert reasons(r) == {'unresolved'}
        assert not r['edges']


def test_ascii_inline_anchor_inside_multi_sentence_clause(tmp_path):
    specs = files(
        tmp_path, {'m.md': 'layer', 'd.adoc': 'First.# [#norm:scope]#Read\nonly matching items.#\n\nNeighbour.'}
    )
    dep = {'source': at('m.md', 1), 'target': {'anchor': 'norm:scope'}}
    r = contract_context(tmp_path, specs, [at('m.md', 1)], dependencies=[dep])
    assert r['status'] == 'complete'
    assert list(terms(r, 'd.adoc')) == [1, 2]


def test_empty_missing_and_bad_configuration(tmp_path):
    specs = files(tmp_path, {'m.md': 'm'})
    assert reasons(contract_context(tmp_path, specs, [])) == {'empty_citations'}
    assert reasons(contract_context(tmp_path, ['missing.adoc'], [at('missing.adoc', 1)])) == {
        'unavailable_document'
    }
    with pytest.raises(ValueError):
        contract_context(tmp_path, specs, [at('m.md', 1)], max_depth=-1)
    with pytest.raises(ValueError):
        contract_context(tmp_path, specs, [at('m.md', 1)], dependencies=[{}])


def test_multiple_local_roots_share_one_budget_and_preserve_order(tmp_path):
    specs = files(tmp_path, {'m.md': '[first](n.md#L1)\n[second](n.md#L2)', 'n.md': 'first\nsecond'})
    r = contract_context(tmp_path, specs, [at('m.md', 1), at('m.md', 2)], max_lines=3)
    assert r['status'] == 'incomplete' and r['truncated']
    assert list(terms(r, 'm.md')) == [1, 2] and terms(r, 'n.md') == {1: 'first'}
    assert r['gaps'][0]['source'] == {'path': 'n.md', 'line': 2}


def test_physical_line_shared_by_two_normative_spans(tmp_path):
    specs = files(
        tmp_path,
        {
            'a.adoc': '<<one>>\n<<two>>\n<<missing>>\n\n[#one]#First\nend.# ([#two]#Second\nlast.#)\n\n'
            '[#missing]#Truncated source\n\nUnrelated.#'
        },
    )
    for n, wanted in ((1, [1, 5, 6]), (2, [2, 6, 7])):
        result = contract_context(tmp_path, specs, [at('a.adoc', n)])
        assert result['status'] == 'complete'
        assert list(terms(result, 'a.adoc')) == wanted
    result = contract_context(tmp_path, specs, [at('a.adoc', 3)])
    assert result['status'] == 'incomplete'
    assert list(terms(result, 'a.adoc')) == [3]

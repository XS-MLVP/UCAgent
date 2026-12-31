"""Check the CSR contract without a hardware frontend or tool-specific state."""

import pytest

from dvspec import SPEC
from dvspec.model_views import csr_appendix, render_views, seal_document
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.package import validate_package
from dvspec.revision import impact
from dvspec.verification_model import parse_model


@pytest.fixture
def record():
    data = load_yaml_record((SPEC / 'Model/example/GenericBlock_model.yaml').read_text())
    data['csr_views'] = {'status': dict(
        selector='GenericBlock.csr_addr', number=768, decode='SRC-WRITE', width=8,
        condition='机器模式', fields={
            'enabled': dict(high=0, low=0, access='RW', reset=0, read='使能状态', write='写入后生效',
                            update='复位清零', source='SRC-RESET', checks=['BEH-CLEAR.zero']),
            'upper': dict(high=7, low=1, access='reserved', reset='no_storage', read='读零', write='忽略',
                          update='无', source='SRC-WRITE', exclusion='由整字读回检查，不单独激励'),
        })}
    return data


@pytest.mark.parametrize('mutation, message', [
    ({'low': 1}, '遗漏'), ({'high': 1}, '重叠'), ({'reset': 2}, '复位值'),
    ({'reset': 'OPEN-FAKE'}, 'OPEN-FAKE'), ({'source': 'SRC-NO'}, 'SRC-NO'),
    ({'checks': ['BEH-CLEAR.fake']}, 'BEH-CLEAR.fake'), ({'checks': []}, 'exclusion'),
    ({'exclusion': '无'}, '二选一'), ({'update': ''}, 'update'),
])
def test_csr_requires_full_partition_and_plan(record, mutation, message):
    record['csr_views']['status']['fields']['enabled'].update(mutation)
    with pytest.raises(ValueError, match=message):
        parse_model(dump_model(record))


def test_csr_rejects_duplicate_and_conflicting_views(record):
    view = record['csr_views']['status']
    record['csr_views']['alias'] = view.copy()
    with pytest.raises(ValueError, match='重复'):
        parse_model(dump_model(record))
    record['csr_views']['alias']['condition'] = '虚拟模式'
    parse_model(dump_model(record))
    record['csr_exclusions'] = [dict(selector=view['selector'], number=768, decode='SRC-WRITE', reason='过滤')]
    with pytest.raises(ValueError, match='已排除'):
        parse_model(dump_model(record))


def test_csr_field_revision_reaches_its_bound_target(record):
    before = parse_model(dump_model(record))
    record['csr_views']['status']['fields']['enabled']['reset'] = 1
    assert impact(before, parse_model(dump_model(record))) == ['TP-RESET']


def test_csr_projection_traces_field_and_rejects_resealed_edits(record):
    raw = dump_model(record)
    model = parse_model(raw)
    views = render_views(model, raw)
    plan = views['GenericBlock_verification_plan_zh.md']
    matrix = plan.split('## CSR 字段与验证目标')[1]
    assert 'BEH-CLEAR.zero' in matrix and 'TP-RESET' in matrix and '排除：由整字' in matrix
    assert 'GenericBlock_design_document_zh.md#csr-status' in views['GenericBlock_trace.md']
    design = 'GenericBlock_design_document_zh.md'
    assert '0x300' in csr_appendix(model) and '#csr-status-enabled' in views[design]
    files = {key: value.encode() for key, value in views.items()}
    files['GenericBlock_model.yaml'] = raw.encode()
    validate_package(files, model.module)
    files[design] = seal_document(views[design].replace('使能状态', '相反结论'), model.module, raw).encode()
    with pytest.raises(ValueError, match='CSR'):
        validate_package(files, model.module)

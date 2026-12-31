"""Exercise physical decode coverage, from capture through the model and authored design."""

import hashlib
from types import SimpleNamespace

import pytest

from rtl2spec._standard import dump_model, load_package, load_yaml_record
from rtl2spec.csr import capture_csr, scan_decodes, verify_inventory
from rtl2spec.documents import GUIDES, artifact_paths, markdown_tokens, signal_port_rows, update_metadata
from rtl2spec.generic_evidence import generate_generic
from rtl2spec.model_workflow import run_model
from rtl2spec.review import validate_behavior_facts
from rtl2spec.validation import validate


WRAPPER = '''module CSR(input [31:0] instruction, output [7:0] data);
  NewCSR bank(.addr(instruction[31:20]), .out(data));
endmodule
'''
DECODER = '''module NewCSR(input [11:0] addr, output [7:0] out);
  wire sel = addr == 12'h300;
  wire [7:0] status_rdata;
  Status status(.rdata(status_rdata));
  assign out = sel ? status_rdata : 8'h0;
  wire illegal = addr != 12'h301;
  Permit permit(.addr(addr));
endmodule
'''
STATUS = '''module Status(output [7:0] rdata);
  logic reg_mie, reg_mpie;
  assign rdata = {reg_mpie, 3'b0, reg_mie, 3'b0};
endmodule
'''
PERMIT = '''module Permit(input [11:0] addr);
  wire permit = addr == 12'h300 || 12'h302 == addr;
endmodule
'''


def test_split_csr_captures_readback_and_descendant_comparisons(tmp_path):
    hashes = {}
    for name, body in [('NewCSR', DECODER), ('Status', STATUS), ('Permit', PERMIT)]:
        path = tmp_path / f'{name}.sv'
        path.write_text(body)
        hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    snapshot = capture_csr(tmp_path, 'CSR', WRAPPER.encode(), hashes)
    found = scan_decodes(snapshot.decode(), 'CSR', split=True)
    assert set(found) == {('CSR.bank.addr', number) for number in [768, 769, 770]}
    status = found['CSR.bank.addr', 768]
    assert len(status.lines) == 2 and status.width == 8
    assert [slot[:3] for slot in status.fields] == [(3, 3, 'mie'), (7, 7, 'mpie')]
    (tmp_path / 'NewCSR.sv').write_text(DECODER.replace('301', '309'))
    with pytest.raises(ValueError, match='changed'):
        capture_csr(tmp_path, 'CSR', WRAPPER.encode(), hashes)


def test_readback_fields_cannot_be_hidden_by_a_word_or_exclusion():
    path = 'outputs/evidence/CSR.csr.sv'
    candidates = scan_decodes(WRAPPER + DECODER + STATUS + PERMIT, 'CSR')
    source = SimpleNamespace(path=path, kind='implementation', covers=lambda line: True)
    view = SimpleNamespace(selector='CSR.bank.addr', number=768, width=8, decode='SRC-SEL',
                           fields={'word': SimpleNamespace(high=7, low=0, access='RW')})
    model = SimpleNamespace(csr_exclusions=[], csr_views={'status': view}, sources={'SRC-SEL': source})
    with pytest.raises(ValueError, match='mie'):
        verify_inventory(model, path, candidates)
    model.csr_views.clear()
    model.csr_exclusions.append(view)
    with pytest.raises(ValueError, match='不得排除'):
        verify_inventory(model, path, candidates)


def test_review_uses_children_only_in_the_captured_view(tmp_path):
    content = WRAPPER + DECODER + STATUS + PERMIT
    path = 'CSR.csr.sv'
    (tmp_path / path).write_text(content)
    baseline = {'module': 'CSR', 'sources': {path: hashlib.sha256(content.encode()).hexdigest()}}
    fact = dict(kind='assignment', lhs='sel', rhs="addr == 12'h300", operator='=', process='continuous',
                event=None, guards=[], supports=['trigger'], evidence=[dict(path=path, start_line=5, end_line=5)])
    behavior = dict(id='BEH-READ', fact_status='asserted', facts=[fact])
    arguments = tmp_path, [behavior], baseline, tmp_path / 'review.json'
    validate_behavior_facts(*arguments, csr_view=path)
    with pytest.raises(ValueError, match='contradicts'):
        validate_behavior_facts(*arguments)
    fact['rhs'] = "addr == 12'h301"
    with pytest.raises(ValueError, match='contradicts'):
        validate_behavior_facts(*arguments, csr_view=path)


def test_distinct_selectors_and_mixed_masked_decode():
    rtl = '''module CSR(input [11:0] csr_addr, input [11:0] csr_num, output hit);
    assign hit = csr_addr == 12'h300 || csr_num == 12'h300;
    endmodule'''
    assert set(scan_decodes(rtl, 'CSR')) == {('CSR.csr_addr', 768), ('CSR.csr_num', 768)}
    with pytest.raises(ValueError, match='掩码译码'):
        scan_decodes(rtl.replace('csr_num ==', "(csr_num & 12'hff0) =="), 'CSR')


def test_instruction_slice_and_local_selector_alias():
    rtl = '''module CsrFile(input [31:0] instruction, output hit);
      wire [11:0] csr_addr = instruction[31:20];
      wire [11:0] csr_idx = csr_addr;
      assign hit = csr_addr == 12'h300 || csr_idx == 12'h301;
    endmodule'''
    assert set(scan_decodes(rtl, 'CsrFile')) == {('CsrFile.csr_addr', 768), ('CsrFile.csr_addr', 769)}


def test_case_elaboration_context_and_unsupported_selectors():
    text = '''module Bank #(parameter HAS_EXTRA=0)(input [11:0] csr_addr, output logic hit);
      localparam NUMBER = 768;
      always_comb case (csr_addr)
        NUMBER, 769: hit = 1;
        default: hit = 0;
      endcase
      if (HAS_EXTRA) begin wire extra = csr_addr == 770; end
      initial if (csr_addr == 771) $display("test");
    endmodule'''
    assert set(scan_decodes(text, 'Bank')) == {('Bank.csr_addr', 768), ('Bank.csr_addr', 769)}
    assert ('Bank.csr_addr', 770) in scan_decodes(text, 'Bank', {'HAS_EXTRA': 1})
    with pytest.raises(ValueError, match='case'):
        scan_decodes(text.replace('case (', 'casez ('), 'Bank')
    with pytest.raises(ValueError, match='空清单'):
        scan_decodes(WRAPPER, 'CSR', split=True)
    ordinary = text.replace('csr_addr', 'addr')
    assert not scan_decodes(ordinary, 'Bank')


def test_generic_csr_requires_live_inventory_and_synchronizes_appendix(tmp_path):
    guide = (GUIDES / 'counter_example.md').read_text()
    blocks = {token.info: token.content for token in markdown_tokens(guide) if token.type == 'fence'}
    rtl = blocks['verilog'].replace('[1:0] addr_i', '[11:0] addr_i').replace('addr_i', 'csr_addr')
    module = 'ByteCounter'
    path = tmp_path / f'inputs/{module}/{module}.sv'
    path.parent.mkdir(parents=True)
    path.write_text(rtl)
    generate_generic(tmp_path, module, 'DefaultConfig')
    design, plan, report = artifact_paths(tmp_path, module)
    body = blocks['markdown'].replace('addr_i', 'csr_addr').replace('| I | 2 | clk_i', '| I | 12 | clk_i')
    body = body[:body.index('| 字节偏移 |')] + body[body.index('## 端口明细'):]
    design.write_text(body)
    report.write_text('仅验证文档生成，不代表仿真通过。')

    def run(action):
        return run_model(tmp_path, module, 'DefaultConfig', 'outputs', generic=True, action=action)

    result = run('init')
    assert result['ok'] and result['extraction']['csr']['candidates'] == 2, result
    model = tmp_path / result['model']
    data = load_yaml_record(model.read_text())
    data.update(overview='按编号读写计数器', clock_reset='同步复位')
    for row in signal_port_rows(body):
        name, group, description, _, _, _, domain = [value.strip('` ') for value in row['cells']]
        data['ports'][name].update(group=group, domain=domain, description=description)
        data['connections'][group] = description
    data['sources']['SRC-RTL']['ranges'] = [[1, len(rtl.splitlines())]]
    for source in data['sources'].values():
        source['basis'] = '当前计数器接口、逻辑或编号比较'
    data['features']['FEAT-ACCESS'] = dict(title='编号访问', summary='控制计数器', flow='读快照或装载',
                                         highlights=['BEH-BYTES', 'BEH-EXPIRE'])
    for name in ['BEH-BYTES', 'BEH-EXPIRE']:
        data['behaviors'][name] = dict(feature='FEAT-ACCESS', flow='计数读写', when='有效访问',
            expect='计数器按协议读写并报告到期', timing='沿前读', ports=list(data['ports']), sources=list(data['sources']),
            checks={'compare': dict(sample='上升沿前', observe='读回数据', compare='比较预期字节', checked_ports=['rdata_o'])})
    data['testpoints']['TP-READ'] = dict(goal='核对计数及到期', method='formal', priority='P0',
                                         bindings=[dict(check=f'{name}.compare') for name in data['behaviors']])
    for review in data['reviews']:
        review.update(decision='excluded', basis='本测试只验证编号映射', sources=['SRC-RTL'])
    for view in data['csr_views'].values():
        view.update(width=8, condition='有效访问', fields={'data': dict(
            low=0, high=7, access='RW', reset=0, read='读取计数或快照', write='写入装载字节',
            update='计数递减', source='SRC-RTL', checks=['BEH-BYTES.compare'])})
    first, second = data['csr_views'].values()
    data['csr_views'] = {'low': first}
    model.write_text(dump_model(data))
    bad = run('render')
    assert not bad['ok'] and '0x001' in bad['error'] and not plan.exists(), bad
    data['csr_views']['high'] = second
    second['decode'] = first['decode']
    model.write_text(dump_model(data))
    assert 'decode' in run('render')['error']
    second['decode'] = next(key for key in data['sources'] if key not in ('SRC-RTL', first['decode']))
    model.write_text(dump_model(data))
    good = run('render')
    assert good['ok'] and good['extraction']['csr']['fields'] == 2, good
    update_metadata(tmp_path, module, 'DefaultConfig', generic=True)
    result = validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)
    assert result['ok'], result
    assert '#csr-low-data' in design.read_text() and 'TP-READ' in plan.read_text().split('## CSR 字段与验证目标')[1]
    load_package(model.parent, module)
    design.write_text(design.read_text().replace('0x001', '0x002'))
    assert not validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)['ok']
    update_metadata(tmp_path, module, 'DefaultConfig', generic=True)
    assert validate(tmp_path, module, 'DefaultConfig', 'draft', generic=True)['ok']

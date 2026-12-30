"""Single-source reports and authenticated, immutable publications."""
from html import escape
from collections import Counter
import hmac
import json
import os
import re
from pathlib import Path
import tempfile
from urllib.parse import quote

from toffee_ut.workspace.paths import direct_path, write_once
from rca.run_records import _signature
from ..validation import fingerprint
from ..validation.exchange import export_record


def seal(workspace, path, payload):
    """Atomically publish a new record. A second writer cannot replace it."""
    signed = {**payload, 'signature': _signature(workspace, payload, create=True)}
    write_once(direct_path(path), json.dumps(signed, ensure_ascii=False, indent=2).encode())
    return signed


def read(workspace, path):
    """Validate every receipt before following references inside it."""
    data = json.loads(direct_path(path).read_bytes())
    signature = data.pop('signature')
    if not hmac.compare_digest(signature, _signature(workspace, data)):
        raise ValueError(f'Invalid receipt signature in {path.name}')
    return data


def render(record, folder, workspace):
    """Derive all shown facts from the same JSON as the benchmark export."""
    def link(name):
        relative = os.path.relpath(workspace / name, folder)
        return f'<a href="{quote(relative)}">{escape(name)}</a>'

    def detail(value):
        return '<pre>' + escape(json.dumps(value, ensure_ascii=False, indent=2)) + '</pre>'

    lines = ['<!doctype html><html lang="zh"><meta charset="utf-8"><title>Bug 复核</title>',
             '<style>body{max-width:68rem;margin:3rem auto;padding:0 1rem;font:16px/1.6 system-ui;color:#123}'
             'pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f1f5f8;padding:1rem}'
             'a{color:#075c77}h2{border-bottom:1px solid #ccc}</style>',
             '<h1>' + escape(record['dut']) + ' · ' + escape(record['status']) + '</h1>',
             '<a href="evidence.json">完整证据 JSON</a>']
    if record['kind'] == 'audit' and record['schema'] >= 2:
        review = record['review']
        if record['schema'] >= 5:
            lines.append('<h2>分项裁决</h2><p>复跑核实失败现象。机制证据、条款和补丁回归分别评价。'
                         '补丁结果通过独立验证回执关联。</p>')
            if record['schema'] >= 7:
                lines.append('<table><tr><th>声明</th><th>现象</th><th>测试判据</th><th>机制</th>'
                             '<th>合同依据</th><th>原指控违例</th><th>修复验证</th></tr>')
            else:
                lines.append('<table><tr><th>声明</th><th>现象</th><th>机制</th><th>规格违例</th><th>修复验证</th></tr>')
            for key, row in record['decisions'].items():
                labels = (key, row['observation']['status'], row['mechanism']['status'],
                          row['violation'], row['repair']['status'])
                if record['schema'] >= 7:
                    labels = (*labels[:2], row['test_assessment']['status'], labels[2],
                              row['contract']['status'], *labels[3:])
                lines.append('<tr>' + ''.join('<td>' + escape(x) + '</td>' for x in labels) + '</tr>')
            lines.append('</table>')
            if record['schema'] >= 9:
                lines.append('<h2>单元合同、设计意图与整机路径</h2>'
                             '<p>输入符合必要条件只说明与指定路径相容。单元故障与整机触发分别核验。</p>'
                             '<table><tr><th>声明</th><th>单元义务</th><th>独立设计意图</th>'
                             '<th>上游路径</th><th>整机主张</th></tr>')
                for key, row in record['decisions'].items():
                    lanes = row['domains']
                    cells = (key, lanes['unit']['violation'], lanes['design_intent']['status'],
                             lanes['integration']['reachability'], lanes['integration']['violation'])
                    lines.append('<tr>' + ''.join('<td>' + escape(x) + '</td>' for x in cells) + '</tr>')
                lines.append('</table>')
            if record['schema'] >= 8:
                lines.append('<h2>证据充分性与补证任务</h2><p>独立核验必要前提、反证和因果机制。'
                             '合同确认本身不构成根因证明。单元边界的观察也不能直接证明整机可达。</p>')
                for key, row in record['decisions'].items():
                    value = row['assurance']
                    lines.append('<h3>' + escape(key) + ' · ' + escape(value['scope']) + ' · '
                                 + escape(value['status']) + '</h3>')
                    for task in value['actions']:
                        lines.append('<p>' + escape(task.get('case') or key) + '　' + escape(task['request'])
                                     + '　' + escape(', '.join(task['reasons'])) + '</p>')
                    lines.append('<details><summary>条款来源、独立核查与复核范围</summary>' + detail(value) + '</details>')
            if record['schema'] >= 7:
                lines.append('<p>原指控只覆盖所选首错。测试判据无效时仍保留独立的机制证明。'
                             '端口索引标明物理观测点，下游是否消费另查。</p>')
                lines.append('<details><summary>交叉条款、端口原文与证据缺口</summary>'
                             + detail(record['contracts']) + '</details>')
            lines.append('<p>独立审查与提交人</p>' + detail(dict(operator=record.get('independent'),
                         reviewer=review['reviewer'], model_inputs=record.get('model_inputs', {}))))
        for name, source in record.get('files', {}).items():
            if 'error' in source:
                lines.append(f'<p>来源待补　{escape(name)} · {escape(source["error"])}。请补交可读原件后重新审查。</p>')
        if record['schema'] >= 3:
            if 'semantics' in record:
                lines.append('<h2>规格适用性与测试判据核查</h2>' + detail(record['semantics']))
            lines.append('<h2>物理定位与按原始运行分组的验证任务</h2>' + detail(record['attribution']))
        if 'triage_summary' in record:
            lines.append('<h2>待决声明的归并统计</h2><p>以下归并是待后续验证的判读，正式裁决见各声明。</p>'
                         + detail(record['triage_summary']))
            for group in review['triage_groups']:
                lines.append(f'<h3>{escape(group["group_id"])} · {escape(group["disposition"])}</h3>')
                lines.append('<p>' + escape(group['mechanism']) + '</p>')
                lines.append('<p>' + ' · '.join(f'<a href="#claim-{escape(key)}">{escape(key)}</a>'
                                              for key in group['claim_ids']) + '</p>')
                for ref in group['evidence']:
                    lines.append(f'<p>{link(ref["path"])} 第 {ref["line"]} 行</p><blockquote>{escape(ref["quote"])}</blockquote>')
                lines.append(detail(group['gaps']))
        if 'intent_evidence' in record:
            addition = record['intent_evidence']
            lines.append('<h2>设计意图补证</h2><p>单独审查新增依据，保留原始裁决和补丁认证状态。</p>'
                         + link(str(Path(record['project']) / 'results/bug-review'
                                    / addition['previous_review_id'] / 'index.html')) + detail(addition))
        lines.append('<h2>声明与物理根因</h2><ul>')
        for claim in review['claims']:
            key = escape(claim['claim_id'])
            title = escape(claim['sources'][0]['quote'])
            lines.append(f'<li><a href="#claim-{key}">{key} · {title}</a> · {claim["decision"]}</li>')
        lines.append('</ul>')
        for claim in review['claims']:
            key = escape(claim['claim_id'])
            lines.append(f'<h2 id="claim-{key}">{key} · {claim["decision"]}</h2>')
            if record['schema'] >= 5:
                lines.append(detail(record['decisions'][claim['claim_id']]))
            if record['schema'] >= 4:
                assessment = review['assessments'].get(claim['claim_id'])
                lines.append('<h3>条款适用性、激励来源与下游采样</h3>')
                if assessment:
                    lines.append(detail(assessment))
                lines.append('<p>规格与确认条件待核项</p>' + detail(record['assessment'][claim['claim_id']]))
            if claim['root_id']:
                root = escape(claim['root_id'])
                lines.append(f'<a href="#root-{root}">根因 {root}</a>')
            for field, label in [('expected', '规格期望'), ('observed', '实际行为'), ('stimulus', '激励'),
                                 ('fixture', '环境'), ('sampling', '采样'), ('oracle', '判据'),
                                 ('rationale', '裁决依据'), ('next_action', '后续处理')]:
                lines.append(f'<p><strong>{label}</strong>　{escape(claim[field])}</p>')
            for field, label in [('sources', '原始声明'), ('spec', '规格'), ('counterevidence', '反证')]:
                for ref in claim[field]:
                    lines.append(f'<p>{label} · {link(ref["path"])} 第 {ref["line"]} 行</p>'
                                 f'<blockquote>{escape(ref["quote"])}</blockquote>')
            for gap in claim['gaps']:
                lines.append('<p>证据缺口　' + escape(gap) + '</p>')
            for ref in claim['case_refs']:
                lines.append(f'<p><a href="#case-{quote(ref)}">{escape(ref)}</a></p>')
        for root in review['roots']:
            key = escape(root['root_id'])
            members = [escape(c['claim_id']) for c in review['claims'] if c['root_id'] == key]
            lines.append(f'<h2 id="root-{key}">{key} · {", ".join(members)}</h2>')
            lines.append('<p>' + escape(root['mechanism']) + '</p>' + link(root['rtl']['path']) + detail(root))
        for selector, case in record['cases'].items():
            lines.append(f'<h2 id="case-{quote(selector)}">{escape(case["nodeid"])}</h2>' + link(case['report']))
            if record['schema'] >= 4:
                verdict = (case.get('verdict') or {}).get('verdict', '未发布')
                if 'scope_check' in case:
                    lines.append('<h3>测试要求与操作作用域</h3><p>对比实参、引脚和只改变选择条件的原生对照。'
                                 '未覆盖目标只表示本项缺少强制义务，不能推出必须保留。</p>'
                                 + detail(case['scope_check']))
                if 'evidence_context' in case:
                    ctx = case['evidence_context']
                    lines.append('<details><summary>签名测试、辅助函数与实参</summary>'
                                 + detail(ctx['source']) + '</details>')
                    if 'clock_data' in ctx:
                        lines.append('<details><summary>波形初值和逐沿变化（含恒零引脚）</summary>'
                                     + detail(ctx['clock_data']) + '</details>')
                    if 'wave_gap' in ctx:
                        lines.append(detail(ctx['wave_gap']))
                if 'progress_proof' in case:
                    lines.append('<h3>无进展状态的可达性与归纳检查</h3>' + detail(case['progress_proof']))
                if 'isolation' in case:
                    lines.append('<h3>跨事务输入与响应对照</h3>' + detail(case['isolation']))
                lines.append('<p>原生复跑同首错　' + ('是' if case['reproduced_failure'] else '否')
                             + '　CASE 发布判定　' + escape(verdict) + '</p>')
                if 'transactions' in case:
                    lines.append('<h3>上升沿前的请求与响应握手</h3>' + detail(case['transactions']))
            if case.get('location'):
                lines.append('<p>首错 ' + escape(':'.join(case['location'])) + '</p>' + detail(case['assertion']))
            if case.get('fix_report'):
                lines.append('<p>试修记录 ' + link(case['fix_report']) + '</p>')
            if selector in review['test_reviews']:
                test = review['test_reviews'][selector]
                lines.append('<h3>测试正确性</h3>' + link(test['source']['path']) + detail(test))
            for wave in case['waveforms']:
                lines.append('<p>波形 ' + link(wave) + '</p>')
            if selector in review['waveforms']:
                lines.append(detail(review['waveforms'][selector]))
            lines.append('<details><summary>原版与独立复现</summary>' + detail(case) + '</details>')
        if review['excluded'] or review['excluded_sections']:
            lines.append('<h2>排除理由</h2>' + detail(review['excluded']) + detail(review['excluded_sections']))
    elif record['kind'] == 'audit':
        for claim in record['review']['claims']:
            root = claim['root_id']
            lines.append(f"<h2>{escape(claim['claim_id'])} · {claim['decision']}</h2>")
            if root:
                lines.append(f'<a href="#{root}">根因 {root}</a>')
            for citation in claim['sources'] + claim['spec']:
                lines.append(link(citation['path']) + f" 第 {citation['line']} 行<br>")
            lines.append(detail(claim))
        for root in record['review']['roots']:
            lines.append(f"<h2 id=\"{root['root_id']}\">{root['root_id']} · 根因分析</h2>")
            lines.append(link(root['rtl']['path']) + detail(root))
        for case in record['cases'].values():
            lines.append('<h2>' + escape(case['nodeid']) + '</h2>' + link(case['report']))
            for wave in case['waveforms']:
                lines.append('<p>波形 ' + link(wave) + '</p>')
            lines.append(detail(case))
        lines.append(detail(record['review']['excluded']))
    else:
        if record['schema'] >= 3:
            lines.append('<p><a href="gt-bench.json">GT-Bench 验证证据</a></p>')
        if record['schema'] >= 2:
            scope = record['scope']
            if record['schema'] >= 6:
                roles = Counter(x['role'] for x in record['runs']['full_clean']['rows'].values())
                lines.append('<h2>全量用例角色</h2><p>混合辅助项保留在回归集中。触发与对照只接受纯 DUT 节点。</p>'
                             + detail(dict(roles)))
            if scope.get('replay_binding'):
                lines.append('<h2>独立候选回归</h2><p>准入依据为原生同首错复跑。'
                             '回归结果仅适用于冻结范围，原 CASE 判词和规格裁决保持不变。</p>'
                             + detail({k: v['verdict'] for k, v in scope['cases'].items()}))
            if scope.get('probe_only'):
                lines.append('<p>仅验证敏感性。即使定向与全量均通过，也须独立复核修复范围。</p>')
            if scope.get('review_id'):
                report = Path(scope['project']) / 'results/bug-review' / scope['review_id'] / 'index.html'
                lines.append('<p>声明与根因 ' + link(report.as_posix()) + '</p>')
            if record['schema'] >= 4:
                passed = all(row['status'] == 'passed' for row in record['runs']['full_patched']['rows'].values())
                lines.append('<p>全量全通过　' + ('是' if passed else '否') + '</p>')
                for key, label in [('retained_failures', '保留失败'), ('adjudication_required', '待审'), ('new_failures', '新增失败')]:
                    lines.append(f'<p>{label}　{len(record["full"][key])}</p>')
            if record['schema'] >= 5:
                lines.append('<h2>首错变化与对照退化</h2>'
                             '<p>首错迁移仍需审查。请比对原断言是否执行、事务是否一致，并核实超时预算。'
                             '只在冻结的触发、对照与全量检查均满足条件时确认回归。</p>')
                labels = {'unchanged': '首错相同', 'changed': '首错内容变化', 'moved': '首错位置迁移',
                          'moved_to_timeout': '首错迁移至超时', 'insufficient': '首错证据不足'}
                for phase, title in [('targeted', '定向'), ('full', '全量')]:
                    delta = record[phase]
                    lines.append(f'<h3>{title}验证</h3>')
                    if delta['control_regressions']:
                        lines.append('<p>对照退化</p>' + detail(delta['control_regressions']))
                    for node, info in delta['first_failure_changes'].items():
                        if node in scope['triggers'] or info['kind'] != 'unchanged':
                            lines.append(f'<p>{escape(node)} · {labels[info["kind"]]}</p>' + detail(info))
                            if info['kind'] == 'moved' and info['same_diagnostic'] and info.get('same_statement_excerpt'):
                                lines.append('<p>原诊断与语句摘录相同，请核对源码行号变化和调用点。</p>')
            lines.append('<p>本次进度 ' + escape(record['lifecycle']) + '</p>')
            lines.append('<p>补丁 SHA-256 ' + escape(record['patch_sha256']) + '</p>')
            lines.append('<table><tr><th>完整用例</th><th>原版</th><th>候选</th></tr>')
            for node in scope['suite']:
                left = record['runs']['full_clean']['rows'][node]['status']
                right = record['runs']['full_patched']['rows'][node]['status']
                lines.append(f'<tr><td>{escape(node)}</td><td>{escape(left)}</td><td>{escape(right)}</td></tr>')
            lines.append('</table>')
        lines.extend(['<h2>验证范围</h2>', detail(record['scope']), '<h2>定向验证与全量差分</h2>',
                      detail(record['targeted']), detail(record['full'])])
        for name, run in record['runs'].items():
            lines.append(f'<p>{escape(name)} · ' + link(run['path']) + '</p>')
    page = '\n'.join(lines) + '</html>\n'
    if record['schema'] >= (3 if record['kind'] == 'audit' else 4):
        page = re.sub(r'/(?:home|Users|root|private|tmp)/[^\s<>&"]+', '[本地路径]', page)
        page = re.sub(r'(?i)\b(?:api[_-]?key|token|password|secret|bearer)\s*[:= ]\s*[^\s<>&"]+', '[已隐藏]', page)
    return page


def publish(workspace, folder, record):
    """Expose a complete report directory with a single rename."""
    direct_path(folder).parent.mkdir(parents=True, exist_ok=True)
    if folder.exists():
        raise ValueError('Publication already exists. Verify it or select a new ID.')
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        draft = Path(temp)
        (draft / 'index.html').write_text(render(record, folder, workspace), encoding='utf-8')
        seal(workspace, draft / 'evidence.json', record)
        if record['kind'] == 'validation' and record['schema'] >= 3:
            (draft / 'gt-bench.json').write_text(json.dumps(export_record(record), ensure_ascii=False, indent=2),
                                                 encoding='utf-8')
        draft.rename(folder)


def verify(workspace, folder, expected):
    record = read(workspace, folder / 'evidence.json')
    html = direct_path(folder / 'index.html').read_text(encoding='utf-8')
    if fingerprint(record) != fingerprint(expected) or html != render(record, folder, workspace):
        raise ValueError('Publication or referenced inputs changed')
    if record['kind'] == 'validation' and record['schema'] >= 3:
        portable = json.loads(direct_path(folder / 'gt-bench.json').read_bytes())
        if portable != export_record(record):
            raise ValueError('Export differs from the verified runs')
    return record

"""Publish one self-contained CASE at its maintained path with verified original evidence."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
import yaml

from ..workspace.specifications import ContractLoader, contracts, read_spec
from .report_index import CASE_CLASSIFICATIONS, ISSUE_TEXT_FIELDS, case_id, case_reports, validate_rtl_issue
from .waveform_views import WAVE_SUFFIXES, stage_waveform, view_urls, waveform_name
from ..workspace.layout import project_layout
from ..workspace.paths import cached_digest, direct_path, local_path, write_once
from ..simulation.pytest_runner import archived_run


MARKDOWN = MarkdownIt('commonmark').enable('table')
FOLLOWUP_OUTPUTS = {
    'reproduce': ('reproduce.md', 'reproduce.log'),
    'fix': ('fix.md', 'fix.log', 'candidate.diff'),
}
FOLLOWUP_FILES = frozenset().union(*FOLLOWUP_OUTPUTS.values())


def followup_link_targets(originals, action):
    """Allow original files, earlier evidence and this action's attachments, excluding the note itself."""
    outputs = FOLLOWUP_OUTPUTS[action]
    names = set(originals).union(outputs)
    if action == 'fix':
        names.update(FOLLOWUP_OUTPUTS['reproduce'])
    names.remove(outputs[0])
    return names


def case_fix_outcome(status):
    """Translate one verified node's status into its fix note outcome."""
    return 'targeted_pass' if status == 'PASS' else 'still_failing'


def review_note_title(report, dut, document):
    """Build the public title from the maintained report's CASE identity."""
    identifier = case_id(report)
    if not identifier:
        raise ValueError('选定的用例必须是 BUG-<id>-CASE-<id>-<description>/report.md 形式。')
    label = {'reproduce': '问题复核记录', 'fix': '修复验证记录'}[document]
    return f'# {identifier} {dut} {label}'


def parse_review_note(text, report, dut, node, document):
    """Validate the visible title and per-case YAML before evidence checks."""
    title = review_note_title(report, dut, document)
    kind = 'review_decision' if document == 'reproduce' else 'review_result'
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    tokens = MARKDOWN.parse(text)
    headings = [token.map[0] for token in tokens if token.type == 'heading_open' and token.tag == 'h1']
    if len(headings) != 1 or lines[headings[0]] != title or any(line.strip() for line in lines[:headings[0]]):
        raise ValueError(f'{document}.md：必须且只能有一个一级标题：{title}。')
    heading = headings[0]
    if heading == 0 or lines[heading - 1].strip() or len(lines) <= heading + 1 or lines[heading + 1].strip():
        raise ValueError(f'{document}.md：标题前后必须各留一个空行。')
    found = []
    for token in tokens:
        if token.type != 'fence' or token.info.strip() != 'yaml':
            continue
        data = yaml.load(token.content, Loader=ContractLoader)
        if not isinstance(data, dict) or data.get('kind') != kind:
            continue
        closing_line = lines[token.map[1] - 1]
        fence_pattern = r' {0,3}' + re.escape(token.markup[0]) + r'{%d,}[ \t]*' % len(token.markup)
        if not re.fullmatch(fence_pattern, closing_line):
            raise ValueError(f'{document}.md：请闭合 YAML 代码块。')
        found.append((token.map, data))
    if len(found) != 1:
        raise ValueError(f'{document}.md：必须且只能有一个 kind: {kind} 的 YAML 记录块。')
    (start, end), data = found[0]
    prose_lines = lines[:start] + lines[end:]
    if not any(line.strip() for line in prose_lines[heading + 1:]):
        raise ValueError(f'{document}.md：请在标题下用 Markdown 说明本次复核或修复的依据。')
    if document == 'reproduce':
        cases = data.get('cases')
        if not isinstance(cases, dict) or cases.keys() != {node}:
            raise ValueError(f'reproduce.md：cases 中只能包含选定 nodeid {node}。')
        row = cases[node]
        if not isinstance(row, dict) or row.get('verdict') not in ('rtl', 'verification', 'inconclusive'):
            raise ValueError(f'reproduce.md：请把 {node} 分类为 rtl、verification 或 inconclusive。')
        if type(row.get('same_failure')) is not bool:
            raise ValueError('reproduce.md：same_failure 必须填写 true 或 false。')
        if row['verdict'] == 'rtl' and (('requirement' in row) == ('checkpoint' in row) or not any(
                isinstance(row.get(field), str) and row[field].strip() for field in ('requirement', 'checkpoint'))):
            raise ValueError(f'reproduce.md：请为 {node} 的 rtl 结论填写已确认的 requirement 或原引理 checkpoint 和对应来源 refs；'
                             '缺少独立依据时填写 inconclusive。')
        for field in ('first_mismatch', 'stimulus', 'oracle', 'sampling', 'next_action'):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f'reproduce.md：请说明 {node} 的 {field}。')
    else:
        if 'nodeid' in data and data['nodeid'] != node:
            raise ValueError(f'fix.md：nodeid 必须为 {node}（当前为 {data.get("nodeid")!r}）。')
        for field in ('expected', 'scope'):
            if not isinstance(data.get(field), str) or not data[field].strip():
                raise ValueError(f'fix.md：请按 guide_doc/ut_bug_review.md 填写 {field}。')
    return '\n'.join(prose_lines), data


def validate_case_links(prose, names, logfile, *, viewers=()):
    """Accept only links to shipped files (or explicit external HTTP references)."""
    linked_views = set()
    for block in MARKDOWN.parse(prose):
        for token in (block, *(block.children or ())):
            if token.type.startswith('html_'):
                raise ValueError('请在 CASE 交付记录使用 Markdown，不嵌入原始 HTML。')
            href = token.attrGet('href') or token.attrGet('src')
            if not href or href.startswith('#'):
                continue
            if token.type == 'link_open' and href in viewers:
                linked_views.add(href)
                continue
            parsed = urlsplit(href)
            if parsed.scheme in ('http', 'https') and parsed.netloc:
                continue
            if parsed.scheme or parsed.netloc or parsed.query or unquote(parsed.path).removeprefix('./') not in names:
                raise ValueError(f'Link {href!r} is not in this CASE. Use [{logfile}]({logfile}) for the checked test output')
    if linked_views != set(viewers):
        raise ValueError('本例缺少已交付波形的定位链接；请核对本例记录和 Markdown 代码块是否闭合。')


def case_result(run, node, seed, status, phases):
    """Render the comparable part of a CASE log before any arbitrary captured test output."""
    lines = [f'run: {run}', f'nodeid: {node}', f'seed: {seed}', f'status: {status}']
    for phase in ('setup', 'call', 'teardown'):
        if phase not in phases:
            continue
        row = phases[phase]
        lines.extend(['', f"[{phase}] {row['outcome']}"])
        if row.get('failure'):
            lines.append(row['failure'])
    return '\n'.join(lines) + '\n'


def case_log(checked, node, waveform_entries=()):
    """Derive a portable text log for exactly one node from the verified run."""
    record, case = checked['record'], checked['cases']['cases'][node]
    lines = [case_result(record['run'], node, record['seed'], case['status'], case['phases'])]
    for phase, row in case['phases'].items():
        for section in row.get('captured_diagnostics', {}).get('sections', ()):
            lines.extend([f"--- {phase}: {section['name']} ---", section['text']])
            if section.get('truncated'):
                lines.append('[captured output truncated in run]')
        omitted = row.get('captured_diagnostics', {}).get('omitted_sections', 0)
        if omitted:
            lines.append(f'[{omitted} captured sections omitted in run]')
    for entry in waveform_entries:
        lines.extend(['', f"[waveform] {entry['waveform']} at {entry['at_time']}",
                      *(f'{name}: {value}' for name, value in sorted(entry['values'].items())),
                      f"[analysis] {entry['analysis']}"])
    return ('\n'.join(lines) + '\n').encode('utf-8')


def validate_reader_layout(prose):
    """Compare the human-facing document with the shipped case template, ignoring headings in code."""
    template = (Path(__file__).resolve().parents[1] / 'templates/project/docs/bugs/issue_template.md.j2').read_text()
    template = template.split('\n## 机器关联\n', 1)[0].strip()
    sections = re.findall(r'^## (.+)$', template, re.M)
    visible = re.sub(r'^(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ \t]*$', '[code]', prose, flags=re.M | re.S)
    fragments = re.split(r'^## (.+)$', visible, flags=re.M)
    if fragments[1::2] != sections:
        raise ValueError('CASE 的章节必须按 docs/bugs/issue_template.md 的顺序出现：' + '；'.join(sections))
    if any(not body.strip() for body in fragments[2::2]):
        raise ValueError('CASE 中有空章节：请按 docs/bugs/issue_template.md 写明证据，或说明该项暂缺的原因。')
    labels = re.compile(r'^\*\*(.+?)\*\*：[ \t]*(\S[^\n]*)$', re.M)
    front = fragments[0]
    if (not re.match(r'^# \S', front) or len(re.findall(r'^# ', visible, re.M)) != 1
            or [k for k, _ in labels.findall(front)] != [k for k, _ in labels.findall(template.split('\n## ', 1)[0])]):
        raise ValueError('CASE 标题和前置信息必须符合 docs/bugs/issue_template.md。')
    cells = re.compile(r'^\|[ \t]*([^|\n]+?)[ \t]*\|[ \t]*([^|\s][^\n]*)\|[ \t]*$', re.M)
    expected = cells.findall(template.split('\n## ', 3)[2])
    actual = cells.findall(fragments[4])
    if [k for k, _ in actual] != [k for k, _ in expected] or actual[0][1].strip() != '内容':
        raise ValueError('CASE 摘要表必须按 docs/bugs/issue_template.md 的顺序列出七个已填写的字段。')


def reader_report(report):
    """Read an existing draft or historical flat CASE for isolated debugging."""
    report = Path(report)
    if not case_id(report):
        raise ValueError('请选择 BUG-<id>-CASE-<id>-<description> 形式的报告。')
    return parse_case_submission(report.read_text(encoding='utf-8'))


def parse_case_submission(text):
    """Separate the draft's issue binding from the thirteen reader-facing sections."""
    blocks = []
    for block in MARKDOWN.parse(text):
        if block.type != 'fence' or block.info.strip() != 'yaml':
            continue
        data = yaml.load(block.content, Loader=ContractLoader)
        if isinstance(data, dict) and data.get('kind') == 'issue':
            blocks.append((block.map, data))
    if len(blocks) != 1:
        raise ValueError('CASE 提交必须且只能包含一个 kind: issue 记录块。')
    (start, end), issue = blocks[0]
    nodes = issue.get('nodeids')
    classification = issue.get('classification')
    if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], str) or '::' not in nodes[0]:
        raise ValueError('请选择只绑定一个失败 nodeid 的问题记录。')
    if classification not in CASE_CLASSIFICATIONS:
        raise ValueError(f"问题记录的 classification 必须是 {'、'.join(CASE_CLASSIFICATIONS)} 之一。")
    if 'rtl_lemma' in issue:
        raise ValueError('请只填写 checkpoint，具体引理、目标和失败比较由本轮实测记录确定。')
    lines = text.splitlines()
    head = re.sub(r"(?m)^## 机器关联\s*\Z", "", '\n'.join(lines[:start]))
    prose = '\n'.join([head, *lines[end:]]).strip()
    validate_reader_layout(prose)
    return prose, issue


def write_original_files(workspace, project, dut, report, prose, issue, checked, folder, *, historical=False):
    """Stage only this node's original log, checked waveform and portable report in a new directory."""
    from ..simulation.build_receipts import selected_wrapper

    classification = issue['classification']
    run = issue['run']
    node, = issue['nodeids']
    case = checked['cases']['cases'].get(node)
    if (checked['record']['run'] != run or checked['record']['dut'] != dut or
            not case or case['status'] not in {'FAIL', 'ERROR', 'XPASS'}):
        raise ValueError(f"No recorded failure for {dut} / {node} in {run}")
    layout = project_layout(workspace, dut, project)
    root = layout['root']
    wrapper = selected_wrapper(layout)
    instances = [identity for identity in case['native_duts'] if wrapper.items() <= identity.items()]
    waves = sorted({row['path'] for row in case.get('waveforms', []) if row['native_dut'] in instances})
    sample = basis = None
    if classification == 'rtl':
        _, requirements = contracts(workspace, dut, project)
        basis = validate_rtl_issue(workspace, dut, project, checked, requirements, issue, report)
        if basis:
            issue['rtl_lemma'] = basis
        sample, = issue['waveform_evidence']
        waves = [sample['waveform']]

    folder.mkdir(parents=True, exist_ok=False)
    links, bundled, files = [], {}, {}
    for index, wave in enumerate(waves, 1):
        path = local_path(root, wave)
        if not path.is_file():
            if sample:
                raise ValueError(f"Referenced RTL waveform is missing: {wave}")
            links.append(f"原轮已登记但文件缺失：`{wave}`")
            continue
        number = index if len(waves) > 1 else None
        if historical:
            name = ('waveform' if number is None else f'waveform-{number}') + path.suffix.lower()
        else:
            name = waveform_name(report.parent.name, path.suffix.lower(), index=number)
        staged, link = stage_waveform(root.resolve(), checked['record'], wave, workspace=workspace,
                                      destination=None if historical else report.parent, staged=folder,
                                      name=name, node=node, sample=sample)
        files.update(staged)
        bundled[path.resolve()] = name
        links.append(link)
    if not links:
        links.append(('本轮自检未登记 DUT 波形。' if historical else '本例是设施自检，DUT 波形不适用。')
                     if case['selftest'] else '本轮未登记本例的 DUT 波形。')
    names = {'report.md', 'original.log', *bundled.values()}

    def portable_link(match):
        """Preserve code and provenance, but only make bundled local files clickable."""
        if match['fence']:
            return match[0]
        label, target = match['label'], match['target'].strip('<>')
        if target.startswith('#') or urlsplit(target).scheme:
            return match[0]
        filename = bundled.get((report.parent / target.split('#', 1)[0]).resolve())
        return f'[{label}]({filename})' if filename else f'{label}（原报告引用：`{target}`）'

    if historical:
        # The standalone debugger can compare a previously shared package with
        # the expected legacy bytes without changing either maintained artifact.
        prose = re.sub(r'^(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ \t]*(?=\n|$)'
                       r'|\[(?P<label>[^\]\n]+)\]\((?P<target><[^>\n]+>|[^()\s]+)\)',
                       portable_link, prose, flags=re.M | re.S)
    validate_case_links(prose, names, 'original.log')
    references = (f"- 交付波形：{'；'.join(links)}\n- 核验记录：`{case['status']}` / `{classification}`；"
                  f"`{run}`；`{node}`；[原运行的本例日志](original.log)。")
    if basis:
        references += (f"\n- 引理判据：`{basis['lemma']}@{basis['version']}`，目标 `{basis['target']}`，"
                       f"检查点 `{basis['checkpoint']}`，失败矩阵项 `{', '.join(basis['cells'])}`。")
    text = f"\n{prose}\n\n{references}\n"
    validate_reader_layout(text.strip())
    validate_case_links(text, names, 'original.log', viewers=view_urls(report.parent.relative_to(Path(workspace).resolve()), files))
    (folder / 'report.md').write_text(text, encoding='utf-8')
    (folder / 'original.log').write_bytes(case_log(checked, node))
    files.update({name: cached_digest(folder / name) for name in ('report.md', 'original.log')})
    return files


@contextmanager
def _lock_register(directory):
    """Serialize conflict checks and publication, including different names for one CASE."""
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('同一工程中已有另一个 CASE 正在发布；请等待其结束后重试。') from error
        yield
    finally:
        os.close(fd)


def _other_cases(root, report):
    """Reserve BUG/CASE pairs in both states; retain rather than replace history."""
    for state in ('open', 'closed'):
        directory = root / 'docs/bugs' / state
        for other in case_reports(directory):
            if other != report:
                if case_id(other) == case_id(report):
                    raise ValueError(f'{case_id(report)} 与 {other.relative_to(root)} 的编号重复；保留已有档。')
                yield other, other.parent != directory


@contextmanager
def publish_files(staged, folder, files, *, reuse=False):
    """Publish complete files without replacement; on failure remove only links we created."""
    linked = []
    try:
        for name, sha in files.items():
            target = direct_path(folder / name)
            if reuse and target.exists():
                if not target.is_file() or cached_digest(target) != sha:
                    raise ValueError(f'Existing review material differs; preserve it: {target}')
                continue
            os.link(staged / name, target)
            linked.append(target)
        yield
    except BaseException:
        for target in reversed(linked):
            if not target.is_symlink() and target.is_file() and target.samefile(staged / target.name):
                target.unlink()
        raise


def _write_case(workspace, project, dut, root, report, path, markdown, claimed, authorize, observations):
    """Commit the original bundle and then write its external receipt, without replacing files."""
    from .publication_records import original_receipt, read_origin

    folder = report.parent
    if folder.exists() or path.parent.exists() and any(path.parent.iterdir()):
        raise ValueError(f'{report.relative_to(root)} 已有文件或验收记录；保留原件，不覆盖。')
    prose, issue = parse_case_submission(markdown)
    for field in ISSUE_TEXT_FIELDS:
        if not isinstance(issue.get(field), str) or not issue[field].strip():
            raise ValueError(f'CASE 提交需要填写 {field}。')
    run = issue.get('run')
    node, = issue['nodeids']
    checked = archived_run(workspace, project, run)
    if observations is not None:
        observations.expand(issue, checked['record'], node)
    for other, canonical in _other_cases(root, report):
        try:
            bound = (read_origin(workspace, project, other, verify_files=False)['issue'] if canonical
                     else read_spec(direct_path(other), 'issue', required=False))
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
            # A broken unrelated report is diagnosed when that CASE is selected.
            continue
        if bound and bound.get('run') == run and node in bound.get('nodeids', []):
            raise ValueError(f'{node} 已在 {other.relative_to(root)} 登记为本轮 CASE；保留已有档。')
    folder.mkdir(exist_ok=False)
    try:
        with TemporaryDirectory(prefix='.case-', dir=folder) as temp:
            staged = Path(temp) / 'original'
            files = write_original_files(workspace, project, dut, report, prose, issue, checked, staged)
            if authorize:
                authorize([folder / name for name in files] + [path])
            saved = original_receipt(project, dut, report, checked['record'], issue, files, claimed)
            payload = (json.dumps(saved, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            with publish_files(staged, folder, files):
                path.parent.mkdir(parents=True, exist_ok=True)
                write_once(path, payload)
    except (ValueError, TypeError, KeyError, OSError, yaml.YAMLError):
        if not any(folder.iterdir()):
            folder.rmdir()
        raise
    return saved, checked['cases']['cases'][node]['status']


def export_case(workspace, project, dut, report, markdown=None, *, authorize=None, observations=None):
    """Publish at the official path; with no draft, recheck that same directory in place."""
    from .publication_records import check_origin_binding, origin_path, read_origin, verified_publications

    root = local_path(workspace, project, allow_root=True)
    report = direct_path(local_path(root, report))
    path = origin_path(root, report)
    folder = report.parent
    if folder.parent == root / 'docs/bugs/closed' and (markdown is not None or not path.is_file()):
        raise ValueError('新 CASE 只能发布在 docs/bugs/open 下。')
    claimed = hashlib.sha256(markdown.encode('utf-8')).hexdigest() if markdown is not None else None
    if path.exists():
        saved = read_origin(workspace, project, report)
        if saved['dut'] != dut or (claimed is not None and claimed != saved.get('submission_sha256')):
            raise ValueError(f'{folder.name}：不同内容不能覆盖已验收的 CASE。')
        # Check conflicts even when reopening an already accepted report.
        list(_other_cases(root, report))
        run, node = saved['issue']['run'], saved['case_identity']['nodeid']
        checked = archived_run(workspace, project, run, current=False, historical=True)
        check_origin_binding(saved, project, dut, checked['record'], report, node)
        if node not in checked['cases']['cases'] or (folder / 'original.log').read_bytes() != case_log(checked, node):
            raise ValueError(f'{folder}/original.log 与 {run} 的 {node} 不符；请恢复原始 CASE 和运行工件。')
        row = {**saved['issue'], 'path': report.relative_to(root).as_posix(), 'report_sha256': saved['files']['report.md']}
        verified_publications(workspace, project, checked['record'], row, node, originals=saved['files'])
        status = checked['cases']['cases'][node]['status']
    else:
        if markdown is None:
            raise ValueError('首次 export_case 需要包含 kind: issue 的 markdown；不要先写 report.md。')
        if authorize:
            authorize([folder, path], tree=True)
        folder.parent.mkdir(parents=True, exist_ok=True)
        with _lock_register(folder.parent):
            saved, status = _write_case(workspace, project, dut, root, report, path, markdown, claimed, authorize, observations)
    return {'ok': True, 'report': report.relative_to(root).as_posix(), 'directory': str(folder),
            'nodeid': saved['case_identity']['nodeid'], 'run': saved['case_identity']['original_run'], 'status': status,
            'waveforms': sorted(name for name in saved['files'] if name.endswith(WAVE_SUFFIXES)),
            'viewer_urls': view_urls(folder.relative_to(Path(workspace).resolve()), saved['files'])
                           if folder.parent.name == 'open' else []}

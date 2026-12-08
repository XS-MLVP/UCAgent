"""Publish one self-contained CASE at its maintained path with verified original evidence."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
import yaml

from .audit import ContractLoader, case_id, case_reports, contracts, read_spec, validate_rtl_issue
from .layout import project_layout
from .paths import cached_digest, direct_path, file_revision, local_path, write_once
from .runner import archived_run


MARKDOWN = MarkdownIt('commonmark').enable('table')
FOLLOWUP_FILES = frozenset({'reproduce.md', 'reproduce.log', 'fix.md', 'fix.log', 'candidate.diff'})


def review_note_title(report, dut, document):
    """Build the public title from the maintained report's CASE identity."""
    identifier = case_id(report)
    if not identifier:
        raise ValueError('Expected BUG-<id>-CASE-<id>-<description>/report.md for the selected case')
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
        raise ValueError(f'{document}.md: use exactly one top-level title: {title}')
    heading = headings[0]
    if heading == 0 or lines[heading - 1].strip() or len(lines) <= heading + 1 or lines[heading + 1].strip():
        raise ValueError(f'{document}.md: leave a blank line before and after the title')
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
            raise ValueError(f'{document}.md: close the YAML code block')
        found.append((token.map, data))
    if len(found) != 1:
        raise ValueError(f'{document}.md: expected exactly one YAML block with kind: {kind}')
    (start, end), data = found[0]
    prose_lines = lines[:start] + lines[end:]
    if not any(line.strip() for line in prose_lines[heading + 1:]):
        raise ValueError(f'{document}.md: add a readable account of the review or fix')
    if document == 'reproduce':
        cases = data.get('cases')
        if not isinstance(cases, dict) or cases.keys() != {node}:
            raise ValueError(f'reproduce.md: cases must contain only the selected nodeid {node}')
        row = cases[node]
        if not isinstance(row, dict) or row.get('verdict') not in ('rtl', 'verification', 'inconclusive'):
            raise ValueError(f'reproduce.md: classify {node} as rtl, verification or inconclusive')
        if type(row.get('same_failure')) is not bool:
            raise ValueError('reproduce.md: set same_failure to true or false')
        for field in ('first_mismatch', 'stimulus', 'oracle', 'sampling', 'next_action'):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f'reproduce.md: explain {field} for {node}')
    else:
        if 'nodeid' in data and data['nodeid'] != node:
            raise ValueError(f'fix.md: nodeid must be {node}')
        for field in ('expected', 'scope'):
            if not isinstance(data.get(field), str) or not data[field].strip():
                raise ValueError(f'fix.md: fill in {field} as shown in guide_doc/ut_bug_review.md')
    return '\n'.join(prose_lines), data


def validate_case_links(prose, names, logfile):
    """Accept only links to shipped files (or explicit external HTTP references)."""
    for block in MARKDOWN.parse(prose):
        for token in (block, *(block.children or ())):
            if token.type.startswith('html_'):
                raise ValueError('请在 CASE 交付记录使用 Markdown，不嵌入原始 HTML。')
            href = token.attrGet('href') or token.attrGet('src')
            if not href or href.startswith('#'):
                continue
            parsed = urlsplit(href)
            if parsed.scheme in ('http', 'https') and parsed.netloc:
                continue
            if parsed.scheme or parsed.netloc or parsed.query or unquote(parsed.path).removeprefix('./') not in names:
                raise ValueError(f'Link {href!r} is not in this CASE. Use [{logfile}]({logfile}) for the checked test output')


def case_log(checked, node, waveform_entries=()):
    """Derive a portable text log for exactly one node from the verified run."""
    record, case = checked['record'], checked['cases']['cases'][node]
    lines = [f"run: {record['run']}", f"nodeid: {node}", f"seed: {record['seed']}", f"status: {case['status']}"]
    for phase, row in case['phases'].items():
        lines.extend(['', f"[{phase}] {row['outcome']}"])
        if row.get('failure'):
            lines.append(row['failure'])
        for section in row.get('captured_diagnostics', {}).get('sections', ()):
            lines.extend([f"--- {section['name']} ---", section['text']])
            if section.get('truncated'):
                lines.append('[captured output truncated in signed run]')
        omitted = row.get('captured_diagnostics', {}).get('omitted_sections', 0)
        if omitted:
            lines.append(f'[{omitted} captured sections omitted in signed run]')
    for entry in waveform_entries:
        lines.extend(['', f"[waveform] {entry['waveform']} at {entry['at_time']}",
                      *(f'{name}: {value}' for name, value in sorted(entry['values'].items()))])
    return ('\n'.join(lines) + '\n').encode('utf-8')


def validate_reader_layout(prose):
    """Compare the human-facing document with the shipped case template, ignoring headings in code."""
    template = (Path(__file__).parent / 'templates/project/docs/bugs/issue_template.md.j2').read_text()
    template = template.split('\n## 机器关联\n', 1)[0].strip()
    sections = re.findall(r'^## (.+)$', template, re.M)
    visible = re.sub(r'^(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ \t]*$', '[code]', prose, flags=re.M | re.S)
    fragments = re.split(r'^## (.+)$', visible, flags=re.M)
    if fragments[1::2] != sections:
        raise ValueError('Case sections must follow docs/bugs/issue_template.md, in order: ' + '; '.join(sections))
    if any(not body.strip() for body in fragments[2::2]):
        raise ValueError('Empty case section: describe the evidence or explain the gap')
    labels = re.compile(r'^\*\*(.+?)\*\*：[ \t]*(\S[^\n]*)$', re.M)
    front = fragments[0]
    if (not re.match(r'^# \S', front) or len(re.findall(r'^# ', visible, re.M)) != 1
            or [k for k, _ in labels.findall(front)] != [k for k, _ in labels.findall(template.split('\n## ', 1)[0])]):
        raise ValueError('Case title and front matter must follow docs/bugs/issue_template.md')
    cells = re.compile(r'^\|[ \t]*([^|\n]+?)[ \t]*\|[ \t]*([^|\s][^\n]*)\|[ \t]*$', re.M)
    expected = cells.findall(template.split('\n## ', 3)[2])
    actual = cells.findall(fragments[4])
    if [k for k, _ in actual] != [k for k, _ in expected] or actual[0][1].strip() != '内容':
        raise ValueError('Case summary table must include the seven populated fields in template order')


def reader_report(report):
    """Read an existing draft or historical flat CASE for isolated debugging."""
    report = Path(report)
    if not case_id(report):
        raise ValueError('Select a BUG-<id>-CASE-<id>-<description> report')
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
        raise ValueError('A CASE submission needs exactly one kind: issue block')
    (start, end), issue = blocks[0]
    nodes = issue.get('nodeids')
    classification = issue.get('classification')
    if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], str) or '::' not in nodes[0]:
        raise ValueError("Select an issue bound to exactly one failing nodeid")
    if classification not in {'rtl', 'verification', 'unconfirmed', 'out-of-domain', 'ruled-out'}:
        raise ValueError("Select an issue with a valid classification")
    lines = text.splitlines()
    head = re.sub(r"(?m)^## 机器关联\s*\Z", "", '\n'.join(lines[:start]))
    prose = '\n'.join([head, *lines[end:]]).strip()
    validate_reader_layout(prose)
    return prose, issue


def write_original_files(workspace, project, dut, report, prose, issue, checked, folder, *, historical=False):
    """Stage only this node's original log, checked waveform and portable report in a new directory."""
    from .waveform import waveform_revision

    classification = issue['classification']
    run = issue['run']
    node, = issue['nodeids']
    case = checked['cases']['cases'].get(node)
    if (checked['record']['run'] != run or checked['record']['dut'] != dut or
            not case or case['status'] not in {'FAIL', 'ERROR', 'XPASS', 'INCOMPLETE'}):
        raise ValueError(f"No signed failure for {dut} / {node} in {run}")
    layout = project_layout(workspace, dut, project)
    root = layout['root']
    waves = sorted({row['path'] for row in case.get('waveforms', [])
                    if row['native_dut']['class'] == 'DUT' + layout['export_name']
                    and row['native_dut'] in case['native_duts']})
    sample = None
    if classification == 'rtl':
        _, requirements = contracts(workspace, dut, project)
        validate_rtl_issue(workspace, dut, project, checked, requirements, issue, report)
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
        resolved, revision = waveform_revision(root.resolve(), checked['record'], wave)
        with resolved.open('rb') as stream:
            header = stream.read(256)
        if not header or not (header[:1] in (b'\x00', b'\xfe') or header.lstrip().startswith(b'$')):
            raise ValueError(f"Unrecognized recorded waveform: {wave}")
        extension = 'vcd' if header.lstrip().startswith(b'$') else 'fst'
        name = ('waveform' if len(waves) == 1 else f'waveform-{index}') + '.' + extension
        copyfile(resolved, folder / name)
        if path.resolve(strict=True) != resolved or file_revision(resolved) != revision:
            raise ValueError(f"Waveform changed while copying: {wave}")
        files[name] = cached_digest(folder / name)
        expected = checked['record']['waveforms'][wave]
        if isinstance(expected, str) and files[name] != expected:
            raise ValueError(f"Copied waveform differs from its signed run: {wave}")
        bundled[resolved] = name
        links.append(f"[打开 {name}]({name})" + (f"，看时间戳 **{sample['at_time']}**" if sample else
                     ("" if historical else '（原轮已采集，未核对采样）')))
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
    references = (f"- 交付波形：{'；'.join(links)}\n- 核验记录：`{case['status']}` / `{classification}`；"
                  f"`{run}`；`{node}`；[原运行的本例日志](original.log)。")
    text = f"\n{prose}\n\n{references}\n"
    validate_reader_layout(text.strip())
    validate_case_links(text, names, 'original.log')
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
            raise ValueError('Another CASE publication is active in this project; retry after it finishes') from error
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


def _write_case(workspace, project, dut, root, report, path, markdown, claimed, authorize):
    """Commit the original bundle and then sign its external receipt, without replacing files."""
    from .case_history import original_receipt, read_origin

    folder = report.parent
    if folder.exists() or path.parent.exists() and any(path.parent.iterdir()):
        raise ValueError(f'{report.relative_to(root)} 已有文件或验收记录；保留原件，不覆盖。')
    prose, issue = parse_case_submission(markdown)
    for field in ('evidence', 'next_action'):
        if not isinstance(issue.get(field), str) or not issue[field].strip():
            raise ValueError(f'CASE submission needs {field}')
    run = issue.get('run')
    node, = issue['nodeids']
    checked = archived_run(workspace, project, run)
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
            saved = original_receipt(workspace, project, dut, report, checked['record'], issue, files, claimed)
            payload = (json.dumps(saved, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
            linked = []
            try:
                for name in files:
                    os.link(staged / name, folder / name)
                    linked.append(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                write_once(path, payload)
            except OSError:
                for name in linked:
                    if (folder / name).is_file() and (folder / name).samefile(staged / name):
                        (folder / name).unlink()
                raise
    except (ValueError, TypeError, KeyError, OSError, yaml.YAMLError):
        if not any(folder.iterdir()):
            folder.rmdir()
        raise
    return saved, checked['cases']['cases'][node]['status']


def export_case(workspace, project, dut, report, markdown=None, *, authorize=None):
    """Publish at the official path; with no draft, recheck that same directory in place."""
    from .case_history import check_origin_binding, origin_path, read_origin, verified_publications

    root = local_path(workspace, project, allow_root=True)
    report = direct_path(local_path(root, report))
    path = origin_path(root, report)
    folder = report.parent
    if folder.parent != root / 'docs/bugs/open':
        raise ValueError('Publish new CASEs only below docs/bugs/open')
    claimed = hashlib.sha256(markdown.encode('utf-8')).hexdigest() if markdown is not None else None
    if path.exists():
        saved = read_origin(workspace, project, report)
        if saved['dut'] != dut or (claimed is not None and claimed != saved['submission_sha256']):
            raise ValueError(f'{folder.name}：不同内容不能覆盖已验收的 CASE。')
        # Check conflicts even when reopening an already accepted report.
        list(_other_cases(root, report))
        run, node = saved['issue']['run'], saved['case_identity']['nodeid']
        checked = archived_run(workspace, project, run, current=False, historical=True)
        check_origin_binding(saved, project, dut, checked['record'], report, node)
        row = {'path': report.relative_to(root).as_posix(), 'report_sha256': saved['files']['report.md']}
        verified_publications(workspace, project, checked['record'], row, node, originals=saved['files'])
        status = checked['cases']['cases'][node]['status']
    else:
        if markdown is None:
            raise ValueError('首次 export_case 需要包含 kind: issue 的 markdown；不要先写 report.md。')
        if authorize:
            authorize([folder, path], tree=True)
        folder.parent.mkdir(parents=True, exist_ok=True)
        with _lock_register(folder.parent):
            saved, status = _write_case(workspace, project, dut, root, report, path, markdown, claimed, authorize)
    return {'ok': True, 'report': report.relative_to(root).as_posix(), 'directory': str(folder),
            'nodeid': saved['case_identity']['nodeid'], 'run': saved['case_identity']['original_run'], 'status': status,
            'waveforms': sorted(name for name in saved['files'] if name.startswith('waveform'))}

"""Resolve maintained CASEs and keep accepted evidence outside execution copies."""

import hashlib
import hmac
import json
from pathlib import Path

from .audit import case_id, case_reports, case_slug
from .case_pack import FOLLOWUP_FILES, reader_report, validate_case_links, validate_reader_layout
from .paths import cached_digest, direct_path as _direct, local_path, write_once
from .runner import _signature, archived_run


def select_history(workspace, project, dut, selectors, *, nodeid=None):
    """Resolve explicit CASE IDs against their own signed runs, independently of latest."""
    if (not isinstance(selectors, list) or not selectors or any(not isinstance(x, str) or not x.strip() for x in selectors)
            or len(set(selectors)) != len(selectors)):
        raise ValueError('请用 ut_review_cases 指定不同的 CASE，例如 [BUG-001-CASE-001]。')
    root = local_path(workspace, project, allow_root=True)
    reports = case_reports(root / 'docs/bugs/open')
    reserved = reports + case_reports(root / 'docs/bugs/closed')
    found, archives = {}, {}
    for selector in selectors:
        matches = [path for path in reports if case_id(path) and selector in {case_slug(path), case_id(path)}]
        if len(matches) != 1:
            if nodeid is not None and len(selectors) > 1:
                continue
            raise ValueError(f'{selector}：未找到唯一的在册 CASE；请核对 docs/bugs/open 下的编号或完整目录名。')
        path = matches[0]
        canonical = path.name == 'report.md'
        try:
            path = _direct(path)
            origin = read_origin(workspace, project, path, verify_files=False) if canonical else None
            issue = origin['issue'] if origin else reader_report(path)[1]
        except (OSError, ValueError, KeyError, TypeError):
            if nodeid is None or len(selectors) == 1:
                raise
            continue
        nodes = issue.get('nodeids')
        if nodeid is not None and nodes != [nodeid]:
            continue
        conflicts = [p for p in reserved if p != path and case_id(p) == case_id(path)
                     and (canonical or p in reports or p.name == 'report.md')]
        if conflicts:
            raise ValueError(f'{case_id(path)}：在册编号冲突：{path.relative_to(root)} / {conflicts[0].relative_to(root)}。')
        if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], str) or '::' not in nodes[0]:
            raise ValueError(f'{path.name}：需要登记唯一、完整的 pytest nodeid。')
        node, = nodes
        run = issue.get('run')
        if not isinstance(run, str):
            raise ValueError(f'{path.name}：没有登记原始签名运行。')
        if run not in archives:
            archives[run] = archived_run(workspace, project, run, current=False, historical=True)
        checked = archives[run]
        case = checked['cases']['cases'].get(node)
        if checked['record']['dut'] != dut or not case or case['status'] not in {'FAIL', 'ERROR', 'XPASS', 'INCOMPLETE'}:
            raise ValueError(f'{case_slug(path)}：{run} 中没有本 DUT 的原始失败 {node}。')
        if origin:
            check_origin_binding(origin, project, dut, checked['record'], path, node)
            verify_origin_files(workspace, path, origin)
        if node in found:
            raise ValueError(f'{path.name}：本次选择包含重复 nodeid，分别复核不同历史运行。')
        found[node] = (checked['record'], {**issue, 'path': path.relative_to(root).as_posix(),
                                           'report_sha256': origin['files']['report.md'] if origin else cached_digest(path)})
    return found


def case_key(original, node):
    """Keep attempts for different signed runs or parameterized nodes separate."""
    return hashlib.sha256(f'{original["signature"]}\n{node}'.encode()).hexdigest()


def case_folder(workspace, project, original, row):
    """Use the maintained CASE directory; only read old deliveries at their original path."""
    root = local_path(workspace, project, allow_root=True)
    report = _direct(local_path(root, row['path']))
    if report.name == 'report.md':
        return report.parent
    return _direct(root / 'docs/case-packs' / Path(original['run']).name / report.stem)


def _identity(project, original, report, node):
    return {'project': project, 'original_run': original['run'], 'original_signature': original['signature'],
            'nodeid': node, 'case': case_slug(report)}


def publication_path(workspace, project, original, row, node, action):
    """Address the signed follow-up receipt outside the reader directory."""
    if action not in {'reproduce', 'fix'}:
        raise ValueError('Unknown publication type')
    root = local_path(workspace, project, allow_root=True)
    report = Path(row['path'])
    if report.name == 'report.md':
        return _direct(origin_path(root, root / report).with_name(f'{action}.json'))
    return _direct(root / 'results/case-reviews' / case_key(original, node) / f'{action}.json')


def origin_path(root, report):
    """Locate the receipt for a canonical CASE, unchanged if the owner closes the CASE."""
    report = _direct(report)
    directory = report.parent.parent
    if (report.name != 'report.md' or not case_id(report) or
            directory not in (root / 'docs/bugs/open', root / 'docs/bugs/closed')):
        raise ValueError('Select docs/bugs/open/BUG-<id>-CASE-<id>-<description>/report.md')
    return _direct(root / 'results/case-reviews' / case_slug(report) / 'original.json')


def _file(folder, name):
    if not isinstance(name, str) or not name or Path(name).name != name or name in {'.', '..'}:
        raise ValueError(f'Invalid CASE filename: {name!r}')
    return _direct(folder / name)


def _read_signed(workspace, path, action):
    """Authenticate the exact contents of a stored CASE receipt."""
    if not path.is_file():
        raise ValueError(f'无效的 CASE 验收记录文件：{path}')
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f'无效的 CASE 验收记录：{path}')
    signature = data.pop('signature', '')
    if (not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(workspace, data)) or
            data.get('schema') != 1 or data.get('action') != action):
        raise ValueError(f'CASE 验收记录已修改或类型不符：{path}')
    return {**data, 'signature': signature}


def _verify_files(workspace, folder, files):
    """Require original regular files and their accepted fingerprints."""
    for name, expected in files.items():
        target = _file(folder, name)
        if not target.is_file() or cached_digest(target) != expected:
            raise ValueError(f'已交付 CASE 文件缺失或被改动：{target.relative_to(Path(workspace).resolve())}；保留已有内容并找回原件。')


def verify_origin_files(workspace, report, origin):
    """Check the portable original material and reject files outside the CASE contract."""
    folder = report.parent
    files = origin['files']
    _verify_files(workspace, folder, files)
    if any(p.name not in files.keys() | FOLLOWUP_FILES or p.is_symlink() or not p.is_file() for p in folder.iterdir()):
        raise ValueError(f'{folder.name}：CASE 目录含无关文件或链接；机器回执只保留在 results/。')
    prose = report.read_text(encoding='utf-8')
    validate_reader_layout(prose.strip())
    validate_case_links(prose, files, 'original.log')


def read_origin(workspace, project, report, *, verify_files=True):
    """Read the signed original CASE binding without requiring a Markdown machine appendix."""
    root = local_path(workspace, project, allow_root=True)
    path = origin_path(root, report)
    if not path.is_file():
        raise ValueError(f'{report.parent.name}：缺少原始 CASE 验收记录；用 UTProject(action="export_case") 发布。')
    origin = _read_signed(workspace, path, 'original')
    identity = origin['case_identity']
    if (identity['project'] != project or identity['case'] != case_slug(report) or
            identity['original_run'] != origin['issue']['run'] or [identity['nodeid']] != origin['issue']['nodeids'] or
            not {'report.md', 'original.log'} <= origin['files'].keys()):
        raise ValueError(f'{report.parent.name}：原始 CASE 验收记录不匹配。')
    if verify_files:
        verify_origin_files(workspace, report, origin)
    return origin


def original_receipt(workspace, project, dut, report, record, issue, files, submission_sha256):
    """Sign a freshly verified publication outside the directory shared with design."""
    node, = issue['nodeids']
    data = {'schema': 1, 'action': 'original', 'dut': dut, 'case_identity': _identity(project, record, report, node),
            'issue': issue, 'files': files, 'submission_sha256': submission_sha256}
    return {**data, 'signature': _signature(workspace, data)}


def check_origin_binding(origin, project, dut, original, report, node):
    """A result with the same run name but a different signature cannot back this CASE."""
    if origin['dut'] != dut or origin['case_identity'] != _identity(project, original, report, node):
        raise ValueError(f'{case_slug(report)}：CASE 的验收记录与原运行不匹配。')


def read_publication(workspace, project, original, row, node, action):
    """Verify an accepted publication without depending on scratch files or trusting prose."""
    path = publication_path(workspace, project, original, row, node, action)
    if not path.exists():
        return None
    data = _read_signed(workspace, path, action)
    if data['case_identity'] != _identity(project, original, row['path'], node):
        raise ValueError(f'CASE 验收记录不属于本例或已修改：{path.name}')
    if 'report_sha256' in row and data['report_sha256'] != row['report_sha256']:
        raise ValueError('在册报告与已验收复核不一致。')
    folder = case_folder(workspace, project, original, row)
    _verify_files(workspace, folder, data['files'])
    names = data['files'].keys()
    if not {'report.md', 'original.log', f'{action}.md', f'{action}.log'} <= names:
        raise ValueError(f'CASE 验收记录缺少本例报告或日志：{path}')
    for name, logfile in (('report.md', 'original.log'), (f'{action}.md', f'{action}.log')):
        prose = (folder / name).read_text(encoding='utf-8')
        if name == 'report.md':
            validate_reader_layout(prose.strip())
        validate_case_links(prose, names, logfile)
    if action == 'fix' and data['files'].get('candidate.diff') != data['execution']['patch_sha256']:
        raise ValueError('CASE 实编补丁与复验记录不一致。')
    return data


def verified_publications(workspace, project, original, row, node, *, originals=None):
    """Verify registered files and the accepted replay-to-fix chain, without execution copies."""
    replay = read_publication(workspace, project, original, row, node, 'reproduce')
    fixed = read_publication(workspace, project, original, row, node, 'fix')
    if fixed and (not replay or replay['decision'] != {'verdict': 'rtl', 'same_failure': True}
                  or fixed['execution']['baseline_run_signature'] != replay['execution']['run_signature']
                  or not replay['files'].items() <= fixed['files'].items()):
        raise ValueError('候选验收记录和原版复现不对应。')
    current = fixed or replay
    files = current['files'] if current else originals
    # No legacy delivery yet; never create one just to validate history.
    if files is None:
        return replay, fixed
    folder = case_folder(workspace, project, original, row)
    if originals and not originals.items() <= files.items():
        raise ValueError('CASE 复核文件与原始交付记录不一致。')
    if extra := sorted({p.name for p in folder.iterdir()} - files.keys()):
        raise ValueError(f'{row["path"]}：有未验收文件 {extra[:6]}；不得混入其他 CASE 或机器回执。')
    return replay, fixed


def accept_publication(workspace, project, original, row, node, action, files, execution, decision, *, report_sha):
    """Record files checked by the live execution gate, never a model-authored outcome alone."""
    path = publication_path(workspace, project, original, row, node, action)
    folder = case_folder(workspace, project, original, row)
    data = {'schema': 1, 'case_identity': _identity(project, original, row['path'], node), 'action': action,
            'files': {name: cached_digest(_file(folder, name)) for name in sorted(files)},
            'execution': execution, 'decision': decision,
            'report_sha256': report_sha}
    data['signature'] = _signature(workspace, data)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        if read_publication(workspace, project, original, row, node, action) != data:
            raise ValueError('此 CASE 已有不同的交付验收记录，不覆盖。')
        return data
    write_once(path, (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode())
    return read_publication(workspace, project, original, row, node, action)

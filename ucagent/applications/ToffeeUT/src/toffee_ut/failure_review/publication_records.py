"""Resolve maintained CASEs and keep accepted evidence outside execution copies."""

import hashlib
import json
from pathlib import Path
import re

from .report_index import CASE_CLASSIFICATIONS, case_id, case_reports, case_slug
from .report_documents import (FOLLOWUP_FILES, FOLLOWUP_OUTPUTS, case_fix_outcome, case_log, case_result, reader_report,
                               validate_case_links, validate_reader_layout)
from .waveform_views import replay_files, view_urls
from ..workspace.paths import cached_digest, direct_path as _direct, local_path, write_once
from ..simulation.pytest_runner import archived_run


CONFIRMED_RTL_DECISION = {'verdict': 'rtl', 'same_failure': True}


class PublicationEvidenceError(ValueError):
    """Give launch, review tools and stage checks the same recovery for incomplete publications."""

    next_action = ('请保留原件并恢复完整发布材料，不要补写。若无法恢复，独立复核或试修请操作者从 '
                   'ut_review_cases 移除此项后重启其余任务；如需重新验证，在新工作区运行，仍失败时另立 CASE。')
    followup_action = ('请保留原件并恢复完整发布材料，不要补写。完整交付仍需逐例核对。若仅跟进其余用例，'
                       '请操作者在原工程另设非空 ut_task、ut_task_stages: [follow_up_failed_cases]，保留获准的 '
                       'ut_case_followup，用 ut_followup_cases 指定本轮其余功能 FAIL 的精确 nodeid。'
                       '原问题仍未解决；如需重新验证，在新工作区运行，仍失败时另立 CASE。')

    def __init__(self, problem):
        """Include recovery in plain startup errors as well as structured diagnostics."""
        self.problem = problem
        super().__init__(problem + self.next_action)


def select_history(workspace, project, dut, selectors, *, nodeid=None):
    """Resolve explicit CASE IDs against their own recorded runs, independently of latest."""
    if (not isinstance(selectors, list) or not selectors or any(not isinstance(x, str) or not x.strip() for x in selectors)
            or len(set(selectors)) != len(selectors)):
        raise ValueError('请用 ut_review_cases 指定至少一个不重复的 CASE（例如 [BUG-001-CASE-001]）；'
                         '否则无法确定本轮复核对象。')
    root = local_path(workspace, project, allow_root=True)
    reports = case_reports(root / 'docs/bugs/open')
    closed = case_reports(root / 'docs/bugs/closed')
    reserved = reports + closed
    reports.extend(path for path in closed if path.name == 'report.md')
    found, archives = {}, {}
    for selector in selectors:
        matches = [path for path in reports if case_id(path) and selector in {case_slug(path), case_id(path)}]
        if len(matches) != 1:
            if nodeid is not None and len(selectors) > 1:
                continue
            raise ValueError(f'{selector}：未找到唯一的在册 CASE；请核对 docs/bugs/open 或 docs/bugs/closed 下的编号或完整目录名，'
                             '否则无法把结论绑定到原始运行。')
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
            raise ValueError(f'{case_id(path)}：在册编号冲突：{path.relative_to(root)} / {conflicts[0].relative_to(root)}；'
                             '请只保留一个当前在册 CASE，避免把两次运行混在一起。')
        if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], str) or '::' not in nodes[0]:
            raise ValueError(f'{path.name}：需要登记唯一、完整的 pytest nodeid；'
                             '请写明形如 tests/...::test_... 的原始节点。')
        node, = nodes
        run = issue.get('run')
        if not isinstance(run, str):
            raise ValueError(f'{path.name}：没有登记原始运行；请先导出可追溯的原始运行，'
                             '不能改用最新或临时结果。')
        if run not in archives:
            archives[run] = archived_run(workspace, project, run, current=False, historical=True)
        checked = archives[run]
        case = checked['cases']['cases'].get(node)
        if checked['record']['dut'] != dut or not case or case['status'] not in {'FAIL', 'ERROR', 'XPASS'}:
            raise ValueError(f'{case_slug(path)}：{run} 中没有本 DUT 的原始失败 {node}；'
                             '请核对运行编号、DUT 和节点，不能用其他运行或通过结果代替。')
        if origin:
            check_origin_binding(origin, project, dut, checked['record'], path, node)
            verify_origin_files(workspace, path, origin)
            if path.with_name('original.log').read_bytes() != case_log(checked, node):
                raise PublicationEvidenceError(f'{path.parent.name}/original.log 与 {run} 的 {node} 不符。')
        if node in found:
            raise ValueError(f'{path.name}：本次选择包含重复 nodeid，不同历史运行需分别复核；请去掉重复项。')
        found[node] = (checked['record'], {**issue, 'path': path.relative_to(root).as_posix(),
                                           'report_sha256': origin['files']['report.md'] if origin else cached_digest(path)})
    return found


def case_key(original, node):
    """Keep attempts for different run records or parameterized nodes separate."""
    return hashlib.sha256(f'{original["run"]}\n{node}'.encode()).hexdigest()


def case_folder(workspace, project, original, row):
    """Use the maintained CASE directory; only read old deliveries at their original path."""
    root = local_path(workspace, project, allow_root=True)
    report = _direct(local_path(root, row['path']))
    if report.name == 'report.md':
        return report.parent
    return _direct(root / 'docs/case-packs' / Path(original['run']).name / report.stem)


def _identity(project, original, report, node):
    """Identify a recording by its project, original run and exact CASE node."""
    return {'project': project, 'original_run': original['run'],
            'nodeid': node, 'case': case_slug(report)}


def publication_path(workspace, project, original, row, node, action):
    """Address the follow-up record outside the reader directory."""
    if action not in {'reproduce', 'fix'}:
        raise ValueError(f"发布记录的类型只能是 reproduce 或 fix，当前为 {action!r}。")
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
        raise ValueError('请选择 docs/bugs/open/BUG-<id>-CASE-<id>-<description>/report.md；'
                         '其他位置不是可验收的在册 CASE。')
    return _direct(root / 'results/case-reviews' / case_slug(report) / 'original.json')


def _file(folder, name):
    """Require a direct file within the published CASE directory."""
    if not isinstance(name, str) or not name or Path(name).name != name or name in {'.', '..'}:
        raise ValueError(f'无效的 CASE 文件名：{name!r}；只能引用本例目录下的直接文件，'
                         '不得包含路径分隔符或 ..。')
    return _direct(folder / name)


def _read_record(path, action):
    """Require the action-specific JSON objects before reading CASE fields."""
    if not path.is_file():
        raise PublicationEvidenceError(f'缺少有效的 CASE 验收记录文件：{path}。')
    try:
        data = json.loads(path.read_bytes())
    except ValueError as error:
        raise PublicationEvidenceError(f'{path}：CASE JSON 无效。') from error
    fields = ('issue',) if action == 'original' else ('execution', 'decision')
    if (not isinstance(data, dict) or data.get('schema') != 2 or data.get('action') != action
            or not all(isinstance(data.get(k), dict) for k in ('case_identity', 'files', *fields))):
        raise PublicationEvidenceError(f'{path}：需要 schema 2 的 {action} CASE 记录。')
    return data


def _verify_files(workspace, folder, files):
    """Require original regular files and their accepted fingerprints."""
    for name, expected in files.items():
        target = _file(folder, name)
        if not target.is_file() or cached_digest(target) != expected:
            raise PublicationEvidenceError(f'已交付 CASE 文件缺失或被改动：{target.relative_to(Path(workspace).resolve())}。')


def verify_origin_files(workspace, report, origin):
    """Check the portable original material and reject files outside the CASE contract."""
    folder = report.parent
    files = origin['files']
    _verify_files(workspace, folder, files)
    allowed = files.keys() | FOLLOWUP_FILES | replay_files(folder.name)
    if any(p.name not in allowed or p.is_symlink() or not p.is_file() for p in folder.iterdir()):
        raise ValueError(f'{folder.name}：CASE 目录含无关文件或链接；机器回执只保留在 results/，'
                         '请移走这些内容后再验收。')
    prose = report.read_text(encoding='utf-8')
    validate_reader_layout(prose.strip())
    validate_case_links(prose, files, 'original.log', viewers=view_urls(folder.relative_to(Path(workspace).resolve()), files))


def read_origin(workspace, project, report, *, verify_files=True):
    """Read the original CASE binding without requiring a Markdown machine appendix."""
    root = local_path(workspace, project, allow_root=True)
    path = origin_path(root, report)
    if not path.is_file():
        raise PublicationEvidenceError(f'{report.parent.name}：缺少原始 CASE 验收记录 {path}。')
    origin = _read_record(path, 'original')
    identity = origin['case_identity']
    if (identity.get('project') != project or identity.get('case') != case_slug(report) or
            origin['issue'].get('classification') not in CASE_CLASSIFICATIONS or
            not isinstance(origin.get('dut'), str) or not isinstance(identity.get('original_run'), str) or
            not isinstance(identity.get('nodeid'), str) or '::' not in identity['nodeid'] or
            identity['original_run'] != origin['issue'].get('run') or [identity['nodeid']] != origin['issue'].get('nodeids') or
            not {'report.md', 'original.log'} <= origin['files'].keys()):
        raise PublicationEvidenceError(f'{report.parent.name}：原始 CASE 验收记录与当前项目、运行或节点不匹配。')
    if verify_files:
        verify_origin_files(workspace, report, origin)
    return origin


def original_receipt(project, dut, report, record, issue, files, submission_sha256):
    """Record a checked publication and its reader files."""
    node, = issue['nodeids']
    data = {'schema': 2, 'action': 'original', 'dut': dut, 'case_identity': _identity(project, record, report, node),
            'issue': issue, 'files': files, 'submission_sha256': submission_sha256}
    return data


def check_origin_binding(origin, project, dut, original, report, node):
    """Require the CASE to name the same original run record."""
    if origin['dut'] != dut or origin['case_identity'] != _identity(project, original, report, node):
        raise PublicationEvidenceError(f'{case_slug(report)}：CASE 的验收记录与原运行编号不匹配，同名运行不能替代本 CASE。')


def read_publication(workspace, project, original, row, node, action):
    """Check a publication record without depending on scratch files or trusting prose."""
    path = publication_path(workspace, project, original, row, node, action)
    folder = case_folder(workspace, project, original, row)
    replays = replay_files(folder.name)
    if not path.exists():
        # No follow-up yet is normal; reader files without their receipt are not a fresh CASE.
        expected = FOLLOWUP_OUTPUTS[action] if action == 'fix' else (*FOLLOWUP_OUTPUTS[action], *replays)
        if Path(row['path']).name != 'report.md' or not any((folder / name).exists() for name in expected):
            return None
    data = _read_record(path, action)
    if data['case_identity'] != _identity(project, original, row['path'], node):
        raise PublicationEvidenceError(f'CASE 验收记录不属于本例或已被修改：{path}；请核对 {node} 和原运行编号。')
    if 'report_sha256' in row and data.get('report_sha256') != row['report_sha256']:
        raise PublicationEvidenceError(f'{row["path"]}：在册报告与已验收复核不一致，报告已被改动或指向另一版本。')
    _verify_files(workspace, folder, data['files'])
    names = data['files'].keys()
    note, log, *_ = FOLLOWUP_OUTPUTS[action]
    if not {'report.md', 'original.log', note, log} <= names:
        raise PublicationEvidenceError(f'CASE 验收记录缺少本例报告或日志：{path}；'
                                       f'需要本 nodeid 的 report.md、original.log 和本次 {action} 记录。')
    for name, logfile in (('report.md', 'original.log'), (note, log)):
        prose = (folder / name).read_text(encoding='utf-8')
        if name == 'report.md':
            validate_reader_layout(prose.strip())
            captures = names - replays
        else:
            captures = names & replays if action == 'reproduce' else set()
        validate_case_links(prose, names, logfile, viewers=view_urls(folder.relative_to(Path(workspace).resolve()), captures))
    execution, decision = data['execution'], data['decision']
    error = f'{path}：{node} 的结论、运行或日志不一致。'
    if (not all(isinstance(execution.get(k), dict) and execution[k].keys() == {node}
                for k in ('statuses', 'failures', 'phases', 'native_bound', 'native_seeds'))
            or not isinstance(execution.get('run'), str) or not re.fullmatch(r'results/[\w][\w.-]*', execution['run'])
            or type(execution.get('seed')) is not int or execution['seed'] != original.get('seed')
            or not isinstance(execution['phases'][node], dict) or not isinstance(execution['failures'][node], str)
            or not isinstance(execution.get('secondary_failures'), dict) or not execution['secondary_failures'].keys() <= {node}
            or not isinstance(execution['secondary_failures'].get(node, {}), dict)
            or type(execution['native_bound'][node]) is not bool):
        raise PublicationEvidenceError(error)
    status = execution['statuses'][node]
    text = (folder / log).read_text(encoding='utf-8')
    phases = {p: {'outcome': value} for p, value in execution['phases'][node].items()}
    failed = [p for p in ('setup', 'call', 'teardown') if execution['phases'][node].get(p) == 'failed']
    secondary = execution['secondary_failures'].get(node, {})
    if (not phases or not phases.keys() <= {'setup', 'call', 'teardown'}
            or set(secondary) != set(failed[1:]) or bool(failed) != bool(execution['failures'][node])
            or not prose.endswith(publication_conclusion(decision))):
        raise PublicationEvidenceError(error)
    for phase in failed:
        diagnostic = secondary.get(phase, execution['failures'][node])
        if not isinstance(diagnostic, str) or not diagnostic:
            raise PublicationEvidenceError(error)
        phases[phase]['failure'] = diagnostic
    if not text.startswith(case_result(execution['run'], node, execution['seed'], status, phases) + '\n'):
        raise PublicationEvidenceError(error)
    if row.get('rtl_lemma') and (action == 'fix' or decision.get('same_failure')):
        cells = row['rtl_lemma'].get('cells')
        if (not cells or not isinstance(cells, list) or not all(isinstance(c, str) for c in cells)
                or execution.get('lemma_comparisons', {}).get(node) != dict.fromkeys(cells, status)):
            raise PublicationEvidenceError(f'{row["path"]}：{node} 缺少原引理 CK 的同一矩阵项比较。')
    if action == 'reproduce':
        if (decision.keys() != CONFIRMED_RTL_DECISION.keys() or decision.get('verdict') not in ('verification', 'inconclusive', 'rtl')
                or type(decision.get('same_failure')) is not bool
                or (decision['same_failure'] and not failed)
                or (decision['verdict'] == 'rtl' and (decision != CONFIRMED_RTL_DECISION or status != 'FAIL'))):
            raise PublicationEvidenceError(error)
        if decision['verdict'] == 'rtl':
            basis = execution.get('rtl_basis')
            if not isinstance(basis, dict) or not all(isinstance(basis.get(key), str) and basis[key].strip()
                    for key in ('source', 'sha256', 'wave_run')) or basis['wave_run'] not in (original['run'], execution['run']):
                raise PublicationEvidenceError(f'{row["path"]}：{node} 的复核缺少判据来源或波形运行。')
            if 'checkpoint' in basis:
                rule = original.get('lemma_cards', {}).get(basis.get('lemma'))
                valid = (rule and rule['sha256'] == basis.get('card_sha256') and row.get('classification') == 'rtl'
                         and row.get('checkpoint') == basis['checkpoint'] and basis['checkpoint']
                         and row.get('rtl_lemma') == {k: v for k, v in basis.items() if k not in ('sha256', 'wave_run')}
                         and original['source_after'].get(basis['source']) == basis['sha256'])
            else:
                valid = (isinstance(basis.get('requirement'), str) and basis['requirement'].strip()
                         and original['source_after'].get('workspace:' + basis['source']) == basis['sha256']
                         and (basis['wave_run'] != original['run'] or
                              (row.get('classification') == 'rtl' and row.get('requirement') == basis['requirement'])))
            if not valid:
                raise PublicationEvidenceError(f'{row["path"]}：{node} 的复核缺少与原始输入和运行一致的独立规格或波形依据，不能试修。')
    elif (decision.keys() != {'outcome', 'scope', 'expected'} or not isinstance(execution.get('build'), dict)
          or execution['build'].get('returncode') != 0 or status not in ('PASS', 'FAIL') or decision.get('outcome') != case_fix_outcome(status)
          or not execution.get('baseline_run') or not execution.get('patch_sha256')):
        raise PublicationEvidenceError(error)
    if not text.endswith(execution_details(execution, node, execution.get('build') if action == 'fix' else None)):
        raise PublicationEvidenceError(error)
    if action == 'fix' or decision.get('verdict') == 'rtl':
        if (not execution['native_bound'][node] or execution['native_seeds'][node] != execution['seed']
                or execution['phases'][node] != {'setup': 'passed', 'call': 'failed' if status == 'FAIL' else 'passed',
                                               'teardown': 'passed'}):
            raise PublicationEvidenceError(error)
    if action == 'fix' and data['files'].get('candidate.diff') != execution['patch_sha256']:
        raise PublicationEvidenceError(f'{row["path"]}：CASE 实编补丁 candidate.diff 与复验记录不一致。')
    return data


def verified_publications(workspace, project, original, row, node, *, originals=None):
    """Verify registered files and the accepted replay-to-fix chain, without execution copies."""
    replay = read_publication(workspace, project, original, row, node, 'reproduce')
    fixed = read_publication(workspace, project, original, row, node, 'fix')
    if fixed and (not replay or replay['decision'] != CONFIRMED_RTL_DECISION
                  or fixed['execution']['baseline_run'] != replay['execution']['run']
                  or not replay['files'].items() <= fixed['files'].items()):
        raise PublicationEvidenceError(f'{row["path"]}：候选验收记录和原版复现不对应，请核对同一运行编号和 RTL 归因。')
    current = fixed or replay
    files = current['files'] if current else originals
    # No legacy delivery yet; never create one just to validate history.
    if files is None:
        return replay, fixed
    folder = case_folder(workspace, project, original, row)
    if originals and not originals.items() <= files.items():
        raise PublicationEvidenceError(f'{row["path"]}：CASE 复核文件与原始交付记录不一致。')
    if extra := sorted({p.name for p in folder.iterdir()} - files.keys()):
        raise ValueError(f'{row["path"]}：CASE 目录有未验收文件 {extra[:6]}；'
                         '请移走其他 CASE 或机器回执，保持交付只含已验收文件。')
    return replay, fixed


def execution_details(execution, node, build):
    """Keep native and rebuild facts in the reader log when scratch runs are removed."""
    details = f"\n[native] bound={execution['native_bound'][node]} seed={execution['native_seeds'][node]}\n"
    if 'rtl_basis' in execution:
        details += '[rtl] ' + json.dumps(execution['rtl_basis'], ensure_ascii=False, sort_keys=True) + '\n'
    if build:
        details += (f"[baseline] {execution.get('baseline_run')}\n"
                    f"[build] {build.get('id')} returncode={build.get('returncode')}\n"
                    f"build receipt sha256: {build.get('sha256')}\n"
                    f"compiled patch sha256: {execution.get('patch_sha256')}\n")
    return details


def publication_conclusion(decision):
    """Render the accepted decision as a reader-visible conclusion independent of scratch files."""
    if 'outcome' in decision:
        return (f"- 复验结论：`{decision['outcome']}`\n- 原断言预期：{decision.get('expected')}\n"
                f"- 本次范围：{decision.get('scope')}".rstrip() + '\n')
    return f"- 复核结论：`{decision.get('verdict')}`；同一失败：`{str(decision.get('same_failure')).lower()}`。\n"


def accept_publication(workspace, project, original, row, node, action, files, execution, decision, *, report_sha):
    """Record files checked by the live execution gate, never a model-authored outcome alone."""
    path = publication_path(workspace, project, original, row, node, action)
    folder = case_folder(workspace, project, original, row)
    data = {'schema': 2, 'case_identity': _identity(project, original, row['path'], node), 'action': action,
            'files': {name: cached_digest(_file(folder, name)) for name in sorted(files)},
            'execution': execution, 'decision': decision,
            'report_sha256': report_sha}
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        if read_publication(workspace, project, original, row, node, action) != data:
            raise ValueError('此 CASE 已有不同的交付验收记录；不覆盖已有证据，'
                             '请核对后保留原记录或另开新任务。')
        return data
    write_once(path, (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode())
    return read_publication(workspace, project, original, row, node, action)

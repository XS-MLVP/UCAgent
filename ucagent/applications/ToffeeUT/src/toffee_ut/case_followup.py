"""Bound review and candidate actions for UT follow-up and maintained standalone CASEs."""

import fcntl
import hashlib
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import Checker, UCTool

from .audit import case_slug, contracts, scan_current_issues
from .bug_review import review_decisions
from .case_history import (accept_publication, case_folder, case_key, publication_path, read_publication,
                           select_history, verified_publications)
from .case_pack import MARKDOWN, case_log, parse_review_note, review_note_title, validate_case_links
from .paths import cached_digest, local_path, write_once
from .review_execution import _inputs, _require_native, execute_review, verify_execution
from .review_intake import ReviewUnavailable, _direct, case_directory, load_review, prepare_review
from .runner import archived_run, current_run
from .waveform import WaveArgs, inspect_waveform


FIX_ACTIONS = frozenset({'prepare_fix', 'edit_rtl', 'fix', 'record_fix'})
REPLAY_ACTIONS = frozenset({'reproduce', 'replay_wave', 'record_reproduction', 'publish_reproduction'})
HISTORICAL_CASE = ('此 CASE 的旧报告和交付只读保留；如需另做调试，可用 prepare-review，'
                   '迁移在册材料前须由操作者决定。')


def _review_run(root, plan, execution):
    """Resolve a validated execution to its workspace and signed run record."""
    path = Path(execution['run'])
    run = (Path('results') / path.name).as_posix()
    work = (root / path).parent.parent
    for _ in Path(plan['project']).parts:
        work = work.parent
    return work, archived_run(work, plan['project'], run)


def _delivery_note(prose, names, logfile, wave_status=None):
    """Add the checked test evidence and validate links in the final Markdown."""
    public = prose.rstrip() + f'\n\n## 本次验证依据\n\n- [本例测试日志]({logfile})\n'
    if wave_status:
        public += f'- {wave_status}\n'
    validate_case_links(public, names, logfile)
    return public.encode('utf-8')


def _cases(workspace, project, dut, selected):
    """Discover eligible current failures from the signed run, not from generated prose."""
    checked = current_run(workspace, project, dut, full=True)
    original = checked['record']
    if original['dut'] != dut or not original['full_selection']:
        raise ValueError('Case follow-up requires the current signed full run for this DUT')
    _, requirements = contracts(workspace, dut, project)
    issues, problems = scan_current_issues(workspace, dut, project, checked, requirements,
                                           nodeids=None if selected is None else set(selected))
    if problems:
        raise ValueError('Correct the current CASE reports before review: ' + ' | '.join(problems[:4]))
    failing = {node for node, row in checked['cases']['cases'].items() if row['status'] == 'FAIL' and not row['selftest']}
    cases = {row['nodeids'][0]: row for row in issues if row['state'] == 'open'
             and len(row['nodeids']) == 1 and row['nodeids'][0] in failing}
    if missing := sorted((failing if selected is None else set(selected) & failing) - cases.keys()):
        raise ValueError(f'Write the current per-case reports before review: {missing[:4]}')
    if selected is not None:
        if not set(selected) <= cases.keys():
            raise ValueError('Every ut_followup_cases entry must be an exact current functional FAIL nodeid')
        cases = {node: cases[node] for node in selected}
    return original, cases


def selected_cases(workspace, project, dut, cfg, *, nodeid=None):
    """Independent tasks select historical CASEs; the UT tail uses its own full run."""
    if cfg.get_value('runtime_options.ut_review_standalone', False):
        pinned = cfg.get_value('runtime_options.ut_case_bindings', None)
        selectors = cfg.get_value('runtime_options.ut_review_cases', None)
        if pinned is not None and nodeid is not None:
            pinned = [binding for binding in pinned if binding[1] == nodeid]
            if not pinned:
                return {}
            selectors = [case_slug(Path(binding[2])) for binding in pinned]
        cases = select_history(workspace, project, dut, selectors, nodeid=nodeid)
        if pinned is not None and pinned != case_bindings(cases):
            raise ValueError('所选 CASE 的在册绑定在任务启动后改变。请重新核对并启动任务。')
        return cases
    selected = cfg.get_value('runtime_options.ut_followup_cases', None)
    if nodeid is not None and selected is not None and nodeid not in selected:
        return {}
    original, rows = _cases(workspace, project, dut, [nodeid] if nodeid is not None else selected)
    return {node: (original, row) for node, row in rows.items()}


def case_bindings(cases):
    """Pin an operator's selection for this task, including the exact maintained report bytes."""
    return [[original['signature'], node, row['path'], row['report_sha256']] for node, (original, row) in cases.items()]


def _review_root(workspace, original, node, mode):
    """Use a stable private directory per signed failure and authorized review mode."""
    return _direct(Path(workspace) / '.ucagent/toffee-ut-reviews' / case_key(original, node) / mode)


def _bound_plan(root, original, row, node, mode):
    """Reject copies unrelated to the current case even if their plans are internally valid."""
    plan = load_review(root)
    if (plan['original_signature'] != original['signature'] or plan['mode'] != mode or set(plan['nodes']) != {node}
            or plan['nodes'][node]['case'] != case_slug(row['path'])
            or plan['reports'][node] != row['report_sha256']):
        raise ValueError('Review workspace is not bound to the current case and mode')
    return plan


def _replace(path, content):
    """Write a private review file atomically without modifying other link names."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as fh:
        tmp = Path(fh.name)
        try:
            fh.write(content)
            fh.close()
            tmp.chmod(path.stat().st_mode & 0o777 if path.is_file() else 0o600)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def _replay(root, plan, node):
    """Accept a positive reproduction only when its raw first diagnostic matches."""
    execution = verify_execution(root, 'reproduce')
    return execution, review_decisions(root, plan, execution)[node]


def _check_accepted_rtl(accepted):
    if not accepted or accepted['decision'] != {'verdict': 'rtl', 'same_failure': True}:
        raise ValueError('先核对并发布本例的复现；只有证实同一首错且归因在 RTL 时才允许试修。')


def _prepare_case(workspace, project, dut, root, original, row, node, mode, accepted, *, preflight=False):
    """Create isolated execution inputs only after binding the maintained report and archived run."""
    report = _direct(local_path(workspace, (Path(project) / row['path']).as_posix()))
    if accepted:
        _check_accepted_rtl(accepted)
        if cached_digest(report) != accepted['report_sha256']:
            raise ValueError(f'{report.name}：在册报告和已验收复现不一致，保留旧版本，不以它授权试修。')
    # In particular, do not fall back to a freshly compiled DUT or to a
    # different latest run when the signed original can only be read.
    return prepare_review(workspace, project, dut, [report], root, mode, managed=True,
                          expected=(original['signature'], node, row.get('report_sha256')),
                          require_build=bool(accepted), preflight=preflight)


def check_case_start(workspace, project, dut, original, row, node, mode, accepted):
    """Check only existing prerequisites; neither replay nor candidate outputs are required."""
    if mode == 'reproduce' and accepted:
        return {'availability': 'accepted_reproduction'}
    if mode == 'fix':
        _check_accepted_rtl(accepted)
        fixed = read_publication(workspace, project, original, row, node, 'fix')
        if fixed:
            _outcome(mode, node, accepted, fixed)
            return {'availability': 'accepted_fix'}
    if Path(row['path']).name != 'report.md':
        if mode == 'fix':
            raise ValueError(HISTORICAL_CASE)
        return {'availability': 'historical_only', 'detail': HISTORICAL_CASE}
    root = _review_root(workspace, original, node, mode)
    try:
        return _prepare_case(workspace, project, dut, root, original, row, node, mode, accepted, preflight=True)
    except ReviewUnavailable as error:
        if mode == 'fix':
            raise
        return {'availability': error.availability, 'detail': str(error)}


def _fix_inputs(root, plan, node, accepted, workspace, project, row):
    """Bind edits and builds to the same verified replay and original build closure."""
    if accepted:
        _check_accepted_rtl(accepted)
        report = _direct(local_path(workspace, (Path(project) / row['path']).as_posix()))
        if cached_digest(report) != accepted['report_sha256']:
            raise ValueError(f'{report.name}：在册报告和已验收复现不一致。')
        replay = accepted['execution']
    else:
        replay, decision = _replay(root, plan, node)
        _check_accepted_rtl({'decision': {key: decision[key] for key in ('verdict', 'same_failure')}})
    if not plan['recipe'] or not plan['rtl_inputs']:
        raise ValueError('原 DUT 没有可核验的同配方构建记录；保留复现，不修改候选 RTL。')
    _require_native(plan, replay, baseline=True)
    _inputs(root / 'baseline', plan, side='baseline')
    _inputs(root / 'candidate', plan, side='candidate')
    return replay


def _outcome(mode, node, accepted, fixed):
    if fixed:
        execution = fixed['execution']
        if execution['baseline_run_signature'] != accepted['execution']['run_signature']:
            raise ValueError('候选验收记录和原版复现不对应。')
        result = 'targeted_pass' if execution['statuses'][node] == 'PASS' else 'still_failing'
    elif mode == 'fix' and accepted['decision']['verdict'] != 'rtl':
        result = 'no_rtl_fix'
    else:
        result = 'reproduction_only'
    return {'outcome': result, 'replay_run': accepted['execution']['run'],
            'fix_run': fixed['execution']['run'] if fixed else None}


def _candidate_patch(root, execution):
    """Embed what was actually built, not a model-supplied excerpt of unknown origin."""
    patch = _direct(local_path(root, execution['patch'])).read_text(encoding='utf-8')
    fence = '`' * max(3, 1 + max((len(m[0]) for m in re.finditer(r'`+', patch)), default=0))
    return f'\n\n## 本例实编改动\n\n{fence}diff\n{patch}{fence}\n'


def publication_outputs(workspace, project, original, row, node, action):
    """List exact public files and the persistent receipt for write-policy checks."""
    folder = case_folder(workspace, project, original, row)
    names = [f'{action}.md', f'{action}.log']
    if action == 'fix':
        names.append('candidate.diff')
    return [*(_direct(folder / name) for name in names), publication_path(workspace, project, original, row, node, action)]


def _deliver(workspace, project, root, plan, row, node, cfg, action, execution, decision):
    """Append one checked publication beside the immutable original report."""
    from .tools import require_writable

    project_root = local_path(workspace, project, allow_root=True)
    source = _direct(local_path(project_root, row['path']))
    private = root / case_directory(plan, node)
    original = {'run': plan['original_run'], 'signature': plan['original_signature']}
    public = case_folder(workspace, project, original, row)
    originals = {Path(name).name: sha for name, sha in plan['handoff_files'].items()
                 if (root / name).parent == private}
    name, logfile = action + '.md', action + '.log'
    note = _direct(private / name)
    report_hash = plan['reports'][node]
    if cached_digest(source) != report_hash:
        raise ValueError(f'{source.name}：在册报告在本次复核期间改变；保留旧原件，不发布混合证据。')
    work, checked = _review_run(root, plan, execution)
    prose, _ = parse_review_note(note.read_text(encoding='utf-8'), source, plan['dut'], node, action)
    entries, wave_status = [], None
    if action == 'reproduce':
        entries = decision.get('waveform_evidence', [])
        waves = checked['cases']['cases'][node].get('waveforms', [])
        if entries:
            wave_status = '已从本次复跑的波形重新核对所列信号的取值，见日志末尾。'
        elif not waves:
            wave_status = '本次复跑未登记本例波形。'
        elif not any((work / project / wave['path']).is_file() for wave in waves):
            wave_status = '本次复跑登记了波形，但文件已缺失。'
        else:
            wave_status = '本次记录未附经核对的复跑波形取值。'
        if not entries:
            wave_status += ' 用例日志能佐证测试比较结果，不能单独确认硬件采样沿。'
    available = set(originals) | {logfile}
    if action == 'fix':
        available.update({'reproduce.md', 'reproduce.log'})
    status = checked['cases']['cases'][node]['status']
    run = checked['record']['run']
    evidence = (f'运行：`{run}`；用例：`{node}`；种子：`{checked["record"]["seed"]}`；实际结果：`{status}`。')
    log = case_log(checked, node, entries)
    build = None
    outputs = {}
    if action == 'fix':
        ref = execution['build_receipt']
        path = _direct(local_path(work / project, ref['path']))
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != ref['sha256']:
            raise ValueError('本例实际构建记录在发布时被修改。')
        receipt = json.loads(raw)
        build = {key: receipt[key] for key in ('options', 'inputs', 'package_files', 'returncode')}
        build.update(id=path.parent.name, sha256=ref['sha256'])
        outputs['candidate.diff'] = _direct(local_path(root, execution['patch'])).read_bytes()
        if hashlib.sha256(outputs['candidate.diff']).hexdigest() != execution['patch_sha256']:
            raise ValueError('本例实际编译的 diff 在发布时被修改。')
        available.add('candidate.diff')
        evidence += (f' 候选构建：`{build["id"]}`；[实编改动](candidate.diff)。'
                     '只复验本例，未据此判定全量通过。')
        evidence += f'\n- 原断言预期：{decision["expected"]}\n- 本次范围：{decision["scope"]}'
        log += (f'\n[build] {build["id"]} returncode={build["returncode"]}\n'
                f'build receipt sha256: {build["sha256"]}\n'
                f'compiled patch sha256: {execution["patch_sha256"]}\n').encode()
    # Assign identities to the package from the checked run, not the writer.
    outputs.update({logfile: log, name: _delivery_note(prose, available, logfile, evidence + ('\n- ' + wave_status if wave_status else ''))})
    require_writable(workspace, cfg, publication_outputs(workspace, project, original, row, node, action))
    for name, sha in originals.items():
        target = _direct(public / name)
        if not target.is_file() or cached_digest(target) != sha:
            raise ValueError(f'Original material differs in {public}; preserve the existing delivery')
    copies = {}
    for filename, data in outputs.items():
        target = _direct(public / filename)
        if target.exists():
            if not target.is_file() or target.read_bytes() != data:
                raise ValueError(f'Existing review note differs; preserve it: {target}')
        else:
            copies[target] = data
    for target, data in copies.items():
        # Publish complete bytes, without replacing an existing name.
        write_once(target, data)
    # Persist only validated facts, not execution workspace paths or original keys.
    archived = {key: execution[key] for key in ('statuses', 'failures', 'phases', 'native_bound', 'native_seeds', 'seed', 'run_signature')}
    archived['run'] = checked['record']['run']
    if action == 'fix':
        archived.update({key: execution[key] for key in ('patch_sha256', 'changed_rtl', 'baseline_run_signature')}, build=build)
    fields = ('verdict', 'same_failure') if action == 'reproduce' else ('outcome', 'expected', 'scope')
    facts = {key: decision[key] for key in fields}
    return accept_publication(workspace, project, original, row, node, action, available | outputs.keys(),
                              archived, facts, report_sha=report_hash)


class FollowupArgs(BaseModel):
    """Constrain each review action to a current, explicitly named test case."""

    model_config = ConfigDict(extra='forbid')
    action: Literal['list', 'reproduce', 'replay_wave', 'record_reproduction', 'prepare_fix', 'edit_rtl', 'fix', 'record_fix',
                     'publish_reproduction', 'publish', 'check_format'] = Field(description='Select one action allowed by this workflow.')
    nodeid: str | None = None
    markdown: str | None = Field(default=None, min_length=1, max_length=80000)
    document: Literal['reproduce', 'fix'] | None = Field(default=None, description='Document type for check_format.')
    source: str | None = Field(default=None, description='Exact RTL path returned by the tool; edit_rtl only.')
    old: str | None = Field(default=None, min_length=1, max_length=20000, description='Text that appears exactly once in the candidate source.')
    new: str | None = Field(default=None, max_length=20000, description='Replacement text, edit_rtl only.')
    wave: dict[str, Any] | None = Field(default=None, description='WaveInfo arguments for replay_wave; omit nodeid, test_case_name and run.')


class ReviewUTCase(UCTool):
    """Manage a signed case review in the same mission that ran UT."""

    name: str = 'ReviewUTCase'
    description: str = ('List selected cases, check Markdown format, reproduce an exact nodeid with the original DUT, '
                        'record the review, optionally edit authorized candidate RTL and rebuild, '
                        'and publish checked notes beside report.md. '
                        'The tool prepares its own isolated copy. See Guide_Doc/ut-bug-review.md.')
    args_schema: type[BaseModel] = FollowupArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, action, nodeid=None, markdown=None, source=None, old=None, new=None, wave=None, document=None, run_manager=None):
        """Execute one scoped action; report input or tool errors without claiming completion."""
        try:
            args = FollowupArgs(action=action, nodeid=nodeid, markdown=markdown, source=source, old=old, new=new, wave=wave,
                                document=document)
            return self._dispatch(args)
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            if action == 'check_format':
                return {'ok': False, 'error_code': 'UT_REVIEW_FORMAT', 'error': str(error)[:2400],
                        'next_action': 'Use the title returned by list and the template in Guide_Doc/ut-bug-review.md, then check again.'}
            return {'ok': False, 'error': str(error)[:2400]}

    def _dispatch(self, args):
        """Resolve all workspace paths in trusted code; never accept a caller-provided output directory."""
        mode = self.cfg.get_value('runtime_options.ut_case_followup', 'none')
        if mode not in {'reproduce', 'fix'}:
            raise ValueError('Case follow-up is disabled for this mission')
        standalone = self.cfg.get_value('runtime_options.ut_review_standalone', False)
        if standalone and mode == 'fix' and self.cfg.get_value('runtime_options.ut_authorize_fix', False) is not True:
            raise ValueError('操作者须在启动时明确设置 ut_authorize_fix=true，不能由工具追加授权。')
        workspace = Path(self.workspace).resolve()
        node, action = args.nodeid, args.action
        if action != 'list' and node is None:
            raise ValueError('Select an exact nodeid returned by ReviewUTCase(action="list")')
        cases = selected_cases(workspace, self.project, self.dut, self.cfg, nodeid=None if action == 'list' else node)
        if action == 'list':
            cases_list = []
            for n, (original, row) in cases.items():
                replay = read_publication(workspace, self.project, original, row, n, 'reproduce')
                public = case_folder(workspace, self.project, original, row)
                status = {}
                if standalone:
                    status = check_case_start(workspace, self.project, self.dut, original, row, n, mode, replay)
                cases_list.append({'nodeid': n, 'classification': row['classification'], 'report': row['path'],
                                   'run': original['run'], 'seed': original['seed'],
                                   'delivery_directory': public.relative_to(workspace).as_posix(),
                                   'reproduce_title': review_note_title(row['path'], self.dut, 'reproduce'),
                                   **({'fix_title': review_note_title(row['path'], self.dut, 'fix')} if mode == 'fix' else {}),
                                   'accepted_reproduction': replay['decision'] if replay else None, **status})
            runs = sorted({case['run'] for case in cases_list})
            return {'ok': True, 'mode': mode, 'run': runs[0] if len(runs) == 1 else None, 'cases': cases_list}
        if node not in cases:
            raise ValueError('Select an exact nodeid returned by ReviewUTCase(action="list")')
        if action in FIX_ACTIONS and mode != 'fix':
            raise ValueError('仅获授权的试修任务可修改候选 RTL 或重编。')
        if action in REPLAY_ACTIONS and mode == 'fix' and standalone:
            raise ValueError('独立试修只使用已验收的复现；请用 toffee-ut:review 复核原版。')
        original, row = cases[node]
        if action == 'check_format':
            if args.document is None or args.markdown is None:
                raise ValueError('Supply document and markdown to check_format')
            if args.document == 'fix' and mode != 'fix':
                raise ValueError('Fix notes require fix mode')
            document = args.document
            if Path(row['path']).name != 'report.md':
                raise ValueError(HISTORICAL_CASE)
            folder = case_folder(workspace, self.project, original, row)
            parse_review_note(args.markdown, row['path'], self.dut, node, document)
            return {'ok': True, 'nodeid': node, 'path': (folder / (document + '.md')).relative_to(workspace).as_posix(),
                    'title': review_note_title(row['path'], self.dut, document)}
        root = _review_root(workspace, original, node, mode)
        lock_path = _direct(Path(workspace) / '.ucagent/toffee-ut-case-locks' / f'{case_key(original, node)}.lock')
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError('This CASE already has an active review action') from error
            return self._operate(workspace, root, original, row, mode, args)

    def _operate(self, workspace, root, original, row, mode, args):
        """Run one action while holding the per-case review lock."""
        node, action = args.nodeid, args.action
        project, dut = self.project, self.dut
        public = case_folder(workspace, project, original, row)
        delivered = public.relative_to(workspace).as_posix()
        accepted = read_publication(workspace, project, original, row, node, 'reproduce')
        fixed = read_publication(workspace, project, original, row, node, 'fix') if mode == 'fix' else None
        response = {'ok': True, 'nodeid': node, 'delivery_directory': delivered}
        if accepted and action == 'reproduce':
            return {**response, 'reused': True, **accepted['execution'], 'decision': accepted['decision']}
        if accepted and action in {'publish_reproduction', 'publish'}:
            if action == 'publish_reproduction' or mode != 'fix' or accepted['decision']['verdict'] != 'rtl' or fixed:
                return {**response, **_outcome(mode, node, accepted, fixed if action == 'publish' else None), 'delivery': delivered}
        if Path(row['path']).name != 'report.md':
            raise ValueError(HISTORICAL_CASE)
        if fixed and action in FIX_ACTIONS:
            raise ValueError('本 CASE 已有验收过的候选复验，不覆盖已有交付。')
        fix_action = action in FIX_ACTIONS
        if fix_action and self.cfg.get_value('runtime_options.ut_review_standalone', False):
            _check_accepted_rtl(accepted)
        if not root.exists() and action in {'reproduce', 'prepare_fix'}:
            if action == 'prepare_fix' and not accepted:
                raise ValueError('先复现并发布本例，确认相同首错后再开始试修。')
            _prepare_case(workspace, project, dut, root, original, row, node, mode, accepted)
        if not root.exists():
            first = 'prepare_fix' if mode == 'fix' and accepted else 'reproduce'
            raise ValueError(f'{node}：没有执行副本；先调用 ReviewUTCase(action="{first}", nodeid=...)。')
        plan = _bound_plan(root, original, row, node, mode)
        folder = root / case_directory(plan, node)
        response['review_root'] = root.relative_to(workspace).as_posix()
        if action == 'replay_wave':
            work, checked = _review_run(root, plan, verify_execution(root, 'reproduce'))
            run = checked['record']['run']
            wave = WaveArgs(test_case_name=node, run=run, **(args.wave or {}))
            return inspect_waveform(work, plan['project'], plan['dut'], wave)
        replay = None
        if fix_action or (action == 'publish' and mode == 'fix' and accepted and accepted['decision']['verdict'] == 'rtl'):
            replay = _fix_inputs(root, plan, node, accepted, workspace, project, row)
            if action == 'prepare_fix':
                return {**response, 'editable_rtl': list(plan['rtl_inputs']),
                        'candidate_directory': (root / 'candidate').relative_to(workspace).as_posix(),
                        'replay_run': replay['run'], 'original_failure': replay['failures'][node]}
        if action in {'reproduce', 'fix'}:
            try:
                result = verify_execution(root, action, baseline=replay)
            except (ValueError, OSError):
                result = execute_review(root, action, timeout=self.cfg.get_value('runtime_options.ut_timeout', 1200),
                                         cancelled=self.is_force_exit, progress=self.stream_queue.put, baseline=replay)
            return {**response, **result, 'editable_rtl': list(plan['rtl_inputs']) if mode == 'fix' else [],
                    'original_failure': plan['nodes'][node]['failure'],
                    'comparable_build': bool(plan['recipe'])}
        if action == 'edit_rtl':
            if args.source not in plan['rtl_inputs'] or args.old is None or args.new is None:
                raise ValueError('Supply source from editable_rtl plus old and new text')
            path = _direct(local_path(root / 'candidate', args.source))
            if path.stat().st_nlink != 1:
                raise ValueError('候选 RTL 不能是硬链接。')
            text = path.read_bytes().decode('utf-8')
            if text.count(args.old) != 1 or args.old == args.new:
                raise ValueError('The old text must have one match and the replacement must change it')
            _replace(path, text.replace(args.old, args.new, 1).encode('utf-8'))
        elif action in {'record_reproduction', 'record_fix'}:
            if args.markdown is None:
                raise ValueError('Provide Markdown using Guide_Doc/ut-bug-review.md')
            prefix = 'reproduce' if action == 'record_reproduction' else 'fix'
            if accepted and prefix == 'reproduce':
                raise ValueError('已交付的复核不能改写；可直接继续试修或查看原记录。')
            prose, data = parse_review_note(args.markdown, row['path'], dut, node, prefix)
            execution = verify_execution(root, prefix, baseline=replay)
            note = _direct(folder / (prefix + '.md'))
            names = {Path(p).name for p in plan['handoff_files']} | {prefix + '.log'}
            if prefix == 'fix':
                names.update({'reproduce.md', 'reproduce.log', 'candidate.diff'})
                data.update(nodeid=node, replay_run=replay['run'], fix_run=execution['run'],
                            outcome='targeted_pass' if execution['statuses'][node] == 'PASS' else 'still_failing')
                # Old callers may still submit the actual diff; normalize it to
                # the byte-verified tool output and never publish an invented one.
                actual = _direct(local_path(root, execution['patch'])).read_text(encoding='utf-8')
                lines = prose.splitlines(keepends=True)
                for token in reversed(MARKDOWN.parse(prose)):
                    if token.type == 'fence' and token.info.strip() == 'diff':
                        if token.content.rstrip('\n') != actual.rstrip('\n'):
                            raise ValueError('正文中的 diff 与本次实际编译的补丁不一致；删去手抄 diff，由工具嵌入。')
                        del lines[token.map[0]:token.map[1]]
                prose = ''.join(lines).rstrip() + _candidate_patch(root, execution)
            else:
                data['replay_run'] = execution['run']
            validate_case_links(prose, names, prefix + '.log')
            record = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
            _replace(note, (prose.rstrip() + '\n\n```yaml\n' + record + '```\n').encode('utf-8'))
        else:
            if not accepted:
                execution, decision = _replay(root, plan, node)
                accepted = _deliver(workspace, project, root, plan, row, node, self.cfg, 'reproduce', execution, decision)
                # When both steps happened in the same live task, the fix note
                # cites the live replay. A later task uses the accepted replay.
                replay = execution
            if action == 'publish' and mode == 'fix' and accepted['decision']['verdict'] == 'rtl':
                execution = verify_execution(root, 'fix', baseline=replay)
                prose, note = parse_review_note(_direct(folder / 'fix.md').read_text(encoding='utf-8'),
                                                row['path'], dut, node, 'fix')
                outcome = 'targeted_pass' if execution['statuses'][node] == 'PASS' else 'still_failing'
                expected = {'nodeid': node, 'fix_run': execution['run'], 'outcome': outcome}
                if (any(note.get(k) != v for k, v in expected.items()) or
                        Path(note.get('replay_run', '')).name != Path(replay['run']).name):
                    raise ValueError(f'{node}：修复记录须符合实际复验，写明原断言预期和本次所测、未测范围。')
                if not prose.rstrip().endswith(_candidate_patch(root, execution).rstrip()):
                    raise ValueError(f'{node}：修复记录缺少本例实际编译的 diff；重新调用 record_fix。')
                fixed = _deliver(workspace, project, root, plan, row, node, self.cfg, 'fix', execution, note)
            response.update(_outcome(mode, node, accepted, fixed), delivery=delivered)
            del response['review_root']
        return response


class ToffeeUTFollowupChecker(Checker):
    """Require checked, per-case notes before the managed follow-up stage completes."""

    def __init__(self, project, dut, cfg=None):
        """Bind the check to the workflow project and DUT."""
        super().__init__()
        self.project, self.dut = project, dut
        self.cfg = cfg

    def do_check(self, is_complete=False, **kwargs):
        """Revalidate the current run and all selected published records without writing files."""
        try:
            workspace = Path(self.workspace).resolve()
            mode = self.cfg.get_value('runtime_options.ut_case_followup')
            cases = selected_cases(workspace, self.project, self.dut, self.cfg)
            for node, (original, row) in cases.items():
                accepted, fixed = verified_publications(workspace, self.project, original, row, node)
                if not accepted:
                    raise ValueError(f'{row["path"]}：先核对并发布本例的复现记录。')
                if mode == 'fix' and accepted['decision']['verdict'] == 'rtl':
                    if not fixed:
                        raise ValueError(f'{row["path"]}：已确认原首错，但尚未发布经重编的本例复验。')
            return True, {'reviewed': list(cases)}
        except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
            return False, {'error_code': 'UT_CASE_EVIDENCE', 'error': str(error)[:2400],
                           'next_action': '用 ReviewUTCase(action="list") 核对本次 CASE，并按 Guide_Doc/ut-bug-review.md 处理。'}

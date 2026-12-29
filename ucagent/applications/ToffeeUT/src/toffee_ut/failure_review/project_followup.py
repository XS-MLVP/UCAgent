"""Select, reproduce and publish in-project CASEs under their original run and authority."""

from collections.abc import Callable
from dataclasses import dataclass
import fcntl
import hashlib
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any

import yaml

from ..workspace.paths import cached_digest, local_path
from ..simulation.pytest_runner import RunSourceStale, archived_run, current_run
from ..simulation.waveform import Observations, WaveArgs, inspect_waveform, validate_waveform_evidence
from .report_index import case_slug, scan_current_issues
from .report_documents import (
    FOLLOWUP_OUTPUTS, MARKDOWN, case_fix_outcome, case_log, followup_link_targets,
    parse_review_note, publish_files, review_note_title, validate_case_links,
)
from .waveform_views import replay_files, stage_waveform, view_urls, waveform_name
from .publication_records import (
    CONFIRMED_RTL_DECISION,
    PublicationEvidenceError,
    accept_publication,
    case_folder,
    case_key,
    execution_details,
    publication_conclusion,
    publication_path,
    read_publication,
    select_history,
)
from ..workspace.specifications import contracts
from .diagnosis import diagnostic_changes, replay_wave, review_decisions, rtl_review_basis
from .replay_and_rebuild import _inputs, _require_native, execute_review, verify_execution
from .review_workspace import ReviewUnavailable, _direct, case_directory, load_review, prepare_review


FIX_ACTIONS = frozenset({'prepare_fix', 'edit_rtl', 'fix', 'record_fix'})
REPLAY_ACTIONS = frozenset({'reproduce', 'replay_wave', 'record_reproduction', 'publish_reproduction'})
HISTORICAL_CASE = ('此 CASE 的旧报告和交付只读保留；如需另做调试，可用 prepare-review，'
                   '迁移在册材料前须由操作者决定。')


def _review_run(root, plan, execution):
    """Resolve a validated execution to its workspace and run record."""
    path = Path(execution['run'])
    run = (Path('results') / path.name).as_posix()
    work = (root / path).parent.parent
    for _ in Path(plan['project']).parts:
        work = work.parent
    return work, archived_run(work, plan['project'], run)


def _cases(workspace, project, dut, selected):
    """Discover eligible current failures from the run, not from generated prose."""
    checked = current_run(workspace, project, dut, full=True)
    original = checked['record']
    _, requirements = contracts(workspace, dut, project)
    issues, problems = scan_current_issues(workspace, dut, project, checked, requirements,
                                           nodeids=None if selected is None else set(selected), followup=True)
    if problems:
        raise ValueError('复核前先修正当前 CASE 报告：' + ' | '.join(problems[:4]))
    failing = {node for node, row in checked['cases']['cases'].items() if row['status'] == 'FAIL' and not row['selftest']}
    cases = {row['nodeids'][0]: row for row in issues if row['state'] == 'open'
             and len(row['nodeids']) == 1 and row['nodeids'][0] in failing}
    if missing := sorted((failing if selected is None else set(selected) & failing) - cases.keys()):
        raise PublicationEvidenceError(f'{original["run"]}：未找到以下功能失败节点的有效在册 CASE：{missing[:4]}。'
                                       '请核对 docs/bugs/open/ 下的逐例报告和原始验收记录。')
    if selected is not None:
        if not set(selected) <= cases.keys():
            raise ValueError('ut_followup_cases 的每一项都必须是当前功能失败用例的精确 nodeid；'
                             '请按 ReviewUTCase(action="list") 的结果选择，不能用历史、通过或设施失败项代替。')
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
            raise ValueError('所选 CASE 的在册绑定在任务启动后改变；请重新核对在册报告和运行编号并重启任务，'
                             '避免用旧授权验收新内容。')
        return cases
    selected = cfg.get_value('runtime_options.ut_followup_cases', None)
    if nodeid is not None and selected is not None and nodeid not in selected:
        return {}
    original, rows = _cases(workspace, project, dut, [nodeid] if nodeid is not None else selected)
    return {node: (original, row) for node, row in rows.items()}


def case_bindings(cases):
    """Pin an operator's selection for this task, including the exact maintained report bytes."""
    return [[original['run'], node, row['path'], row['report_sha256']]
            for node, (original, row) in cases.items()]


def _review_root(workspace, original, node, mode):
    """Use a stable private directory per recorded failure and selected review mode."""
    return _direct(Path(workspace) / '.ucagent/toffee-ut-reviews' / case_key(original, node) / mode)


def _bound_plan(root, original, row, node, mode):
    """Reject plans unrelated to the current case, run, or review mode."""
    plan = load_review(root)
    if (plan['original_run'] != original['run'] or plan['mode'] != mode or plan['seed'] != original['seed']
            or plan['source_identity'] != original['source_after']
            or plan.get('lemma_cards', {}) != original.get('lemma_cards', {})
            or set(plan['nodes']) != {node}
            or (plan['nodes'][node].get('rtl_lemma') and plan['nodes'][node]['rtl_lemma'] != row.get('rtl_lemma'))
            or plan['nodes'][node]['case'] != case_slug(row['path'])
            or plan['reports'][node] != row['report_sha256']):
        raise ValueError(f'{root}/review-plan.json 与 {node} 的原始运行不符；请按原 CASE 重新准备复核。')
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


def _check_accepted_rtl(decision):
    """Require the verified reproduction to identify the same RTL failure before admitting a fix."""
    if decision != CONFIRMED_RTL_DECISION:
        raise ValueError('先核对并发布本例的复现；只有证实同一首错且归因在 RTL 时才允许试修，'
                         '否则应记录为测试设施或非 RTL 问题。')


def _prepare_case(workspace, project, dut, root, original, row, node, mode, accepted, *, preflight=False):
    """Create isolated execution inputs only after binding the maintained report and archived run."""
    report = _direct(local_path(workspace, (Path(project) / row['path']).as_posix()))
    if accepted:
        _check_accepted_rtl(accepted['decision'])
        if cached_digest(report) != accepted['report_sha256']:
            raise ValueError(f'{report.name}：在册报告和已验收复现不一致；报告已改到另一版本，'
                             '请保留旧原件并重新复核，不能以它授权试修。')
    # In particular, do not fall back to a freshly compiled DUT or to a
    # different latest run when the recorded original can only be read.
    return prepare_review(workspace, project, dut, [report], root, mode, managed=True,
                          expected=(original['run'], node, row.get('report_sha256')),
                          require_build=bool(accepted), preflight=preflight)


def check_case_start(workspace, project, dut, original, row, node, mode, accepted):
    """Check only existing prerequisites; neither replay nor candidate outputs are required."""
    if Path(row['path']).is_relative_to('docs/bugs/closed'):
        if mode == 'fix':
            raise ValueError('已关闭的 CASE 只可读取原件，不能试修。')
        return {'availability': 'historical_only', 'detail': 'CASE 已关闭，只供查阅；请操作者改选开放 CASE 后重启复核。'}
    if mode == 'reproduce' and accepted:
        return {'availability': 'accepted_reproduction'}
    if mode == 'fix':
        _check_accepted_rtl(accepted['decision'] if accepted else None)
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
        _check_accepted_rtl(accepted['decision'])
        report = _direct(local_path(workspace, (Path(project) / row['path']).as_posix()))
        if cached_digest(report) != accepted['report_sha256']:
            raise ValueError(f'{report.name}：在册报告和已验收复现不一致。')
        replay = accepted['execution']
    else:
        replay, decision = _replay(root, plan, node)
        _check_accepted_rtl({key: decision[key] for key in CONFIRMED_RTL_DECISION})
    if not plan['recipe'] or not plan['rtl_inputs']:
        raise ValueError('原 DUT 没有可核验的同配方构建记录；保留复现，不修改候选 RTL，'
                         '请先补齐原始构建参数和 RTL 输入。')
    _require_native(plan, replay, baseline=True)
    _inputs(root / 'baseline', plan, side='baseline')
    _inputs(root / 'candidate', plan, side='candidate')
    return replay


def _outcome(mode, node, accepted, fixed):
    """Report the outcome bound to the accepted replay and candidate execution for this node."""
    if fixed:
        execution = fixed['execution']
        if execution['baseline_run'] != accepted['execution']['run']:
            raise ValueError('候选验收记录和原版复现不对应。')
        result = case_fix_outcome(execution['statuses'][node])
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
    receipt = publication_path(workspace, project, original, row, node, action)
    return [*(_direct(folder / name) for name in FOLLOWUP_OUTPUTS[action]), receipt]


def _deliver(workspace, project, root, plan, row, node, cfg, action, execution, decision):
    """Append one checked publication beside the immutable original report."""
    from ..workspace.write_permissions import require_writable

    project_root = local_path(workspace, project, allow_root=True)
    source = _direct(local_path(project_root, row['path']))
    private = root / case_directory(plan, node)
    original = {'run': plan['original_run'], 'seed': plan['seed'], 'source_after': plan['source_identity'],
                'lemma_cards': plan.get('lemma_cards', {})}
    public = case_folder(workspace, project, original, row)
    originals = {Path(name).name: sha for name, sha in plan['handoff_files'].items()
                 if (root / name).parent == private}
    name, logfile, *_ = FOLLOWUP_OUTPUTS[action]
    note = _direct(private / name)
    report_hash = plan['reports'][node]
    if cached_digest(source) != report_hash:
        raise ValueError(f'{source.name}：在册报告在本次复核期间改变；保留旧原件，不发布混合证据。')
    work, checked = _review_run(root, plan, execution)
    prose, saved = parse_review_note(note.read_text(encoding='utf-8'), source, plan['dut'], node, action)
    if (action == 'reproduce' and (saved['cases'][node] != decision or saved.get('replay_run') != execution['run'])
            or action == 'fix' and saved != decision):
        raise ValueError(f'{note}：复核结论已改变；请重新核对运行并记录结论。')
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
    available = followup_link_targets(originals, action)
    status = checked['cases']['cases'][node]['status']
    if status != execution['statuses'][node] or checked['record']['seed'] != execution['seed']:
        raise ValueError(f'{node} 的执行结果在发布期间变化；请重新复验。')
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
        build = {'id': path.parent.name, 'sha256': ref['sha256'], 'returncode': receipt['returncode']}
        outputs['candidate.diff'] = _direct(local_path(root, execution['patch'])).read_bytes()
        if hashlib.sha256(outputs['candidate.diff']).hexdigest() != execution['patch_sha256']:
            raise ValueError('本例实际编译的 diff 在发布时被修改。')
        evidence += (f' 候选构建：`{build["id"]}`；[实编改动](candidate.diff)。'
                     '只复验本例，未据此判定全量通过。')
    # Keep the independently checked source and run binding after replay files are removed.
    archived = {key: execution[key] for key in
                ('statuses', 'failures', 'secondary_failures', 'phases', 'native_bound', 'native_seeds', 'seed')}
    archived['run'] = run
    if execution.get('lemma_comparisons'):
        archived['lemma_comparisons'] = execution['lemma_comparisons']
    if action == 'fix':
        archived.update({key: execution[key] for key in ('patch_sha256', 'baseline_run')}, build=build)
    elif decision['verdict'] == 'rtl':
        archived['rtl_basis'] = rtl_review_basis(plan, node, decision, run)
    log += execution_details(archived, node, build).encode()
    paths = publication_outputs(workspace, project, original, row, node, action)
    if entries:
        sample, = entries
        wave = waveform_name(public.name, Path(sample['waveform']).suffix.lower(), replay=True)
        paths.extend([public / wave, public / (wave + '.json')])
    elif action == 'fix':
        # The accepted replay's optional attachments also belong to the complete fix receipt.
        replay = read_publication(workspace, project, original, row, node, 'reproduce')
        available.update(replay_files(public.name).intersection(replay['files']))
    require_writable(workspace, cfg, paths)
    validate_case_links(prose, available, logfile)
    for original_name, sha in originals.items():
        target = _direct(public / original_name)
        if not target.is_file() or cached_digest(target) != sha:
            raise ValueError(f'Original material differs in {public}; preserve the existing delivery')
    with TemporaryDirectory(prefix='.review-', dir=public) as temp:
        staged, files = Path(temp), {}
        if entries:
            files, link = stage_waveform(work / project, checked['record'], sample['waveform'], workspace=workspace,
                                         destination=public, staged=staged, name=wave, node=node, sample=sample)
            wave_status += ' ' + link
        evidence += ('\n- ' + wave_status if wave_status else '') + '\n' + publication_conclusion(decision)
        text = prose.rstrip() + f'\n\n## 本次验证依据\n\n- [本例测试日志]({logfile})\n- {evidence}'
        validate_case_links(text, available | files.keys(), logfile,
                            viewers=view_urls(public.relative_to(workspace), files))
        outputs.update({logfile: log, name: text.encode('utf-8')})
        for filename, data in outputs.items():
            (staged / filename).write_bytes(data)
            files[filename] = cached_digest(staged / filename)
        fields = CONFIRMED_RTL_DECISION if action == 'reproduce' else ('outcome', 'expected', 'scope')
        facts = {key: decision[key] for key in fields}
        with publish_files(staged, public, files, reuse=True):
            return accept_publication(workspace, project, original, row, node, action, available | files.keys(),
                                      archived, facts, report_sha=report_hash)


@dataclass(frozen=True)
class CaseFollowup:
    """Run CASE operations within one task's project, permissions and execution callbacks."""

    workspace: str
    project: str
    dut: str
    cfg: Any
    cancelled: Callable[[], bool]
    progress: Callable[[str], None]
    observations: Observations | None = None

    def execute(self, args):
        """Resolve all workspace paths in trusted code; never accept a caller-provided output directory."""
        mode = self.cfg.get_value('runtime_options.ut_case_followup', 'none')
        if mode not in {'reproduce', 'fix'}:
            raise ValueError('Case follow-up is disabled for this mission')
        standalone = self.cfg.get_value('runtime_options.ut_review_standalone', False)
        if standalone and mode == 'fix' and self.cfg.get_value('runtime_options.ut_authorize_fix', False) is not True:
            raise ValueError('操作者须在启动时明确设置 ut_authorize_fix=true，不能由工具追加授权。')
        workspace = Path(self.workspace).resolve()
        node, action = args.nodeid, args.action
        if action not in {'list', 'compare_batch'} and node is None:
            raise ValueError('Select an exact nodeid returned by ReviewUTCase(action="list")')
        if action == 'compare_batch' and (node is not None or standalone and mode == 'fix'
                                          or any(value is not None for value in (args.markdown, args.document,
                                                                                args.source, args.old, args.new, args.wave))):
            raise ValueError('compare_batch 仅在复核时按本次授权范围比较，只可指定 case_offset。')
        if action != 'compare_batch' and args.case_offset:
            raise ValueError('case_offset 仅用于 compare_batch。')
        cases = selected_cases(workspace, self.project, self.dut, self.cfg, nodeid=None if action == 'list' else node)
        if action == 'compare_batch':
            # A comparison is advisory. Never start an invocation or create a review
            # directory, lock, note or acceptance record just to inspect a batch.
            results, archives = [], {}
            page = sorted(cases)[args.case_offset:args.case_offset + 20]
            for n in page:
                original, row = cases[n]
                run = original['run']
                item = {'nodeid': n, 'report': row['path'], 'run': run, 'changes': []}
                results.append(item)
                try:
                    if Path(row['path']).is_relative_to('docs/bugs/closed') or Path(row['path']).name != 'report.md':
                        item.update(state='archived_only')
                        continue
                    root = _review_root(workspace, original, n, mode)
                    if run not in archives:
                        archives[run] = archived_run(workspace, self.project, run)
                    archive = archives[run]
                    if archive['record'] != original:
                        raise ValueError('原始运行在复核期间发生变化，请重新选择 CASE。')
                    accepted = read_publication(workspace, self.project, original, row, n, 'reproduce')
                    if not root.exists():
                        item.update(state='archived_only' if accepted else 'not_replayed')
                        continue
                    plan = _bound_plan(root, original, row, n, mode)
                    execution = verify_execution(root, 'reproduce')
                    work, checked = _review_run(root, plan, execution)
                    replay = checked['record']['run']
                    if accepted and accepted['execution']['run'] != replay:
                        raise ValueError('本次复跑与已验收的复跑不是同一轮，请分别核对。')
                    prior = plan['nodes'][n]
                    changes, diagnostic = diagnostic_changes(prior, execution, n)
                    item.update(replay_run=replay, changes=changes, status=execution['statuses'][n])
                    if changes:
                        item['diagnostic'] = diagnostic
                    if prior['status'] != item['status']:
                        changes.append('status')
                    if prior['declared_native_seed'] != execution['native_seeds'][n]:
                        changes.append('native_seed')
                    if prior['native_bound'] != execution['native_bound'][n]:
                        changes.append('native_binding')
                    if row['classification'] == 'rtl':
                        validate_waveform_evidence(workspace, self.project, self.dut, archive, [n], row['waveform_evidence'])
                        sample, = row['waveform_evidence']
                        at = sample['at_time']
                        # Instance filenames can rotate. Only an unambiguous replay
                        # capture for this exact node may be used automatically.
                        if len(archive['cases']['cases'][n]['native_duts']) != 1:
                            raise ValueError('原用例有多个实例，需逐例核对实例身份。')
                        query = WaveArgs(test_case_name=n, run=replay, signal_groups=sample['signal_groups'],
                                         begin_time=at, end_time=at + 1)
                        observed = inspect_waveform(work, self.project, self.dut, query)['timeline'][0]['values']
                        different = [name for name, value in sample['values'].items() if observed[name] != value]
                        item.update(at_time=at, changed_signals=different)
                        if different:
                            changes.append('waveform')
                    item['state'] = 'changed' if changes else 'matched'
                except RunSourceStale as error:
                    item.update(state='incomparable', changes=['inputs'], changed_inputs=list(error.changed[:12]))
                except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
                    item.update(state='incomparable', detail=str(error)[:450])
            end = args.case_offset + len(page)
            return {'ok': True, 'cases': results, 'total': len(cases), 'next_case_offset': end if end < len(cases) else None,
                    'note': 'Compare recorded observations only. Review each case and its transaction before publication.'}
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
        if Path(row['path']).is_relative_to('docs/bugs/closed'):
            raise ValueError('CASE 已关闭，只可读取原件。')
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
            _check_accepted_rtl(accepted['decision'] if accepted else None)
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
            return replay_wave(root, plan, node, verify_execution(root, 'reproduce'), args.wave, self.observations)
        replay = None
        baseline = (workspace, original, row) if accepted else None
        if fix_action or (action == 'publish' and mode == 'fix' and accepted and accepted['decision']['verdict'] == 'rtl'):
            replay = _fix_inputs(root, plan, node, accepted, workspace, project, row)
            if action == 'prepare_fix':
                return {**response, 'editable_rtl': list(plan['rtl_inputs']),
                        'candidate_directory': (root / 'candidate').relative_to(workspace).as_posix(),
                        'replay_run': replay['run'], 'original_failure': replay['failures'][node]}
        if action in {'reproduce', 'fix'}:
            try:
                result = verify_execution(root, action, baseline=baseline)
            except (ValueError, OSError):
                result = execute_review(root, action, timeout=self.cfg.get_value('runtime_options.ut_timeout', 1200),
                                         cancelled=self.cancelled, progress=self.progress, baseline=baseline)
            return {**response, **result, 'editable_rtl': list(plan['rtl_inputs']) if mode == 'fix' else [],
                    'original_rtl_requirement': plan['nodes'][node].get('rtl_requirement'),
                    'original_rtl_lemma': plan['nodes'][node].get('rtl_lemma'),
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
                raise ValueError('Provide Markdown using guide_doc/ut_bug_review.md')
            prefix = 'reproduce' if action == 'record_reproduction' else 'fix'
            if accepted and prefix == 'reproduce':
                raise ValueError('已交付的复核不能改写；可直接继续试修或查看原记录。')
            prose, data = parse_review_note(args.markdown, row['path'], dut, node, prefix)
            execution = verify_execution(root, prefix, baseline=baseline)
            if prefix == 'reproduce' and self.observations is not None and 'waveform_evidence' in data['cases'][node]:
                _, checked = _review_run(root, plan, execution)
                self.observations.expand(data['cases'][node], checked['record'], node)
            note = _direct(folder / (prefix + '.md'))
            names = followup_link_targets((Path(p).name for p in plan['handoff_files']), prefix)
            actual_fields = {'replay_run': replay['run'] if prefix == 'fix' else execution['run']}
            if prefix == 'fix':
                actual_fields.update(nodeid=node, fix_run=execution['run'], outcome=case_fix_outcome(execution['statuses'][node]))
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
            if any(data[k] != value for k, value in actual_fields.items() if k in data):
                raise ValueError(f'{node}：记录与实际执行不一致，请按本次结果填写或省略自动填写字段：{actual_fields}。')
            data.update(actual_fields)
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
                execution = verify_execution(root, 'fix', baseline=baseline)
                prose, note = parse_review_note(_direct(folder / 'fix.md').read_text(encoding='utf-8'),
                                                row['path'], dut, node, 'fix')
                outcome = case_fix_outcome(execution['statuses'][node])
                expected = {'nodeid': node, 'fix_run': execution['run'], 'outcome': outcome}
                if (any(note.get(k) != v for k, v in expected.items()) or
                        not isinstance(note.get('replay_run'), str) or
                        Path(note['replay_run']).name != Path(replay['run']).name):
                    raise ValueError(f'{node}：修复记录须符合实际复验，写明原断言预期和本次所测、未测范围。')
                if not prose.rstrip().endswith(_candidate_patch(root, execution).rstrip()):
                    raise ValueError(f'{node}：修复记录缺少本例实际编译的 diff；重新调用 record_fix。')
                fixed = _deliver(workspace, project, root, plan, row, node, self.cfg, 'fix', execution, note)
            response.update(_outcome(mode, node, accepted, fixed), delivery=delivered)
            del response['review_root']
        return response

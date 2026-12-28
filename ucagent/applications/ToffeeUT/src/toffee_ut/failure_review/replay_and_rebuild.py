"""Replay selected CASEs and audit isolated, output-bound RTL fix attempts."""

import configparser
import difflib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
from uuid import uuid4

from ucagent.util.test_tools import ucagent_lib_path

from ..simulation.dut_build import _input_snapshot, build_dut
from ..simulation.build_receipts import native_build_records, package_files, validate_package_receipts
from ..workspace.layout import project_layout
from ..workspace.paths import cached_digest, local_path, source_identity, write_json
from .review_workspace import editable_rtl, load_review, native_binding
from ..simulation.pytest_runner import archived_run, run_tests
from ..workspace.spec_sources import record_source_documents, source_record_path


def _direct(root, name):
    """Do not follow even an in-workspace alias between baseline, candidate and evidence."""
    path = local_path(root, name)
    if path != path.resolve() or (path.is_file() and path.stat().st_nlink != 1):
        raise ValueError(f'复核路径不能是链接：{path}。')
    return path


def _files(plan, *, baseline):
    """Translate the two recorded namespaces into one workspace-relative identity."""
    project = Path(plan['project'])
    result = {}
    for label, sha in plan['source_identity'].items():
        path = Path(label[10:]) if label.startswith('workspace:') else project / label
        if not baseline and path.is_relative_to(project / 'dut') and path != project / 'dut/__init__.py':
            continue
        if result.setdefault(path.as_posix(), sha) != sha:
            raise ValueError(f'来源身份中同一路径的摘要冲突：{path}。')
    return result


def _inputs(work, plan, *, side):
    """Check *all* copied files, including files outside source_identity's search directories."""
    baseline = side == 'baseline'
    expected = _files(plan, baseline=baseline)
    rtl = plan['rtl_inputs']
    project = Path(plan['project'])
    results = project / 'results'
    source_record, _ = source_record_path(work, plan['dut'], plan['project'])
    for name, sha in rtl.items():
        if expected.get(name) != sha or not editable_rtl(name, plan['recipe']):
            raise ValueError(f'可编辑的 RTL 不是原始构建输入：{name}。')
    seen = {}
    for directory, folders, names in os.walk(work):
        relative_dir = Path(directory).relative_to(work)
        if side != 'candidate' and relative_dir.is_relative_to(results):
            run_path = relative_dir.relative_to(results).parts
            if len(run_path) >= 2 and run_path[1] in {'.pytest-tmp', '.pytest_cache'}:
                folders.clear()
                continue
        for entry in [*folders, *names]:
            path = Path(directory) / entry
            st = path.lstat()
            name = path.relative_to(work).as_posix()
            if side == 'built' and path.is_relative_to(work / project / 'dut' / plan['dut']):
                # Picker can bundle versioned library aliases. They must still
                # point into this freshly built package, never to another DUT.
                if not (path.resolve().is_relative_to(work / project / 'dut' / plan['dut']) and
                        (path.is_dir() or path.is_file())):
                    raise ValueError(f'生成的原生包条目不是指向本次新构建包的安全文件：{name}。')
                continue
            if stat.S_ISDIR(st.st_mode):
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError(f'复核输入中出现不安全的链接或特殊文件：{path}。')
            if name not in expected:
                if side != 'candidate' and (Path(name).is_relative_to(results) or path == source_record
                                               or Path(name).is_relative_to(project / '.pytest_cache')):
                    continue
                raise ValueError(f'复核输入中出现未登记的文件：{name}。')
            sha = seen[name] = cached_digest(path)
            if sha != expected[name] and (baseline or name not in rtl):
                raise ValueError(f'原始复核输入已改变：{name}。')
    missing = expected.keys() - seen.keys()
    if missing:
        raise ValueError(f'缺少原始复核输入：{min(missing)}。')
    return seen


def _closure(work, plan):
    """Recompute the literal build closure from the original options, before compilation."""
    recipe = plan['recipe']
    if not recipe:
        raise ValueError('试修需要原始且可比较的原生构建配方。')
    sources = [_direct(work, n) for n in [recipe['source_file'], *recipe['filelist']]]
    includes = [_direct(work, n) for n in recipe['include_dirs']]
    return _input_snapshot(work, sources, includes, work / plan['project'])


def _patch(base, work, changed):
    """Generate a byte-preserving unified diff, including a missing final newline."""
    diff = []
    for name in sorted(changed):
        before, after = (_direct(side, name).read_bytes().splitlines(keepends=True) for side in (base, work))
        for line in difflib.diff_bytes(difflib.unified_diff, before, after,
                                       os.fsencode('a/' + name), os.fsencode('b/' + name)):
            diff.append(line if line.endswith(b'\n') else line + b'\n\\ No newline at end of file\n')
    return b''.join(diff)


def _candidate(root, plan):
    """Require a nonempty RTL-only edit and the same complete build input set as the baseline."""
    base, work = root / 'baseline', root / 'candidate'
    files = _inputs(work, plan, side='candidate')
    changed = {n: files[n] for n, old in plan['rtl_inputs'].items() if files[n] != old}
    if not changed:
        raise ValueError('候选没有改动任何获准的 RTL 输入。')
    original = _closure(base, plan)
    closure = _closure(work, plan)
    expected = {n: changed.get(n, sha) for n, sha in original['inputs'].items()}
    if (not changed.keys() <= expected.keys() or closure['inputs'] != expected
            or closure['include_directories'] != original['include_directories']):
        raise ValueError('候选构建输入闭包与原始配方不一致。')
    return files, changed, closure, _patch(base, work, changed)


def _worker(request, response, stop, parent):
    """Run pytest with an isolated import environment; cancel its process group on parent loss."""
    options = json.loads(Path(request).read_bytes())
    independent_sources = options.pop('independent_sources')
    if independent_sources:
        record_source_documents(options['workspace'], options['dut'], options['project'], independent_sources)
    result = run_tests(**options, python_paths=[ucagent_lib_path(), options['workspace']],
                       cancelled=lambda: Path(stop).exists() or os.getppid() != parent)
    write_json(response, result)


def _run(work, plan, attempt, expected, timeout, cancelled, progress):
    """Use a fresh process, never mutate the multi-session host's environment or sys.path."""
    project = plan['project']
    # File fingerprints do not include empty directories. Toffee restores its
    # own flat layout in the isolated copy; the copied toffee.toml is not edited.
    if (work / project / 'toffee.toml').is_file():
        from ..workspace.project_setup import toffee_project_api
        _, init = toffee_project_api()
        init(work / project)
    config = configparser.RawConfigParser()
    try:
        config.read(work / project / 'pytest.ini')
    except configparser.Error as error:
        raise ValueError(f'复制出的 pytest.ini 无效：{error}。') from error
    for entry in config.get('pytest', 'pythonpath', fallback='').split():
        if not (work / project / entry).resolve().is_relative_to(work):
            raise ValueError(f'pytest.ini 的导入路径指向复核工作区之外：{entry}。')
    request, response, stop = (attempt / n for n in ('request.json', 'response.json', 'cancelled'))
    # No keyword or marker filters: _inspect checks the archived selection against these exact nodes.
    backends = {dut['simulator'] for case in plan['nodes'].values() if case['native_bound']
                for dut in case['native_duts'] if 'simulator' in dut}
    if len(backends) > 1:
        raise ValueError('Selected original cases disagree on the DUT simulator')
    write_json(request, {'workspace': str(work), 'project': project, 'dut': plan['dut'], 'targets': list(plan['nodes']),
                         'simulator': next(iter(backends), None),
                         'expected_sources': expected, 'seed': plan['seed'], 'timeout': timeout,
                         'independent_sources': plan.get('independent_sources', {}),
                         'lemma_catalog': plan.get('lemma_cards', {}),
                         'line_coverage_required': plan['line_coverage_required']})
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', PYTHONPYCACHEPREFIX=str(attempt / 'pycache'))
    # run_tests normally preserves inherited PYTHONPATH for adopted suites. A
    # review uses the trusted roots of the running plugin and framework, with
    # installed dependencies only. This also works from a source checkout.
    entry = ('import sys; sys.path[:0]=sys.argv[1:3]; from toffee_ut.failure_review.replay_and_rebuild import _worker; '
             '_worker(*sys.argv[3:6],int(sys.argv[6]))')
    command = [sys.executable, '-I', '-B', '-c', entry, str(Path(__file__).resolve().parents[2]),
               ucagent_lib_path(), str(request), str(response), str(stop), str(os.getpid())]
    with (attempt / 'runner.log').open('xb') as log, subprocess.Popen(command, cwd=work, env=env, stdout=log,
                                                                    stderr=subprocess.STDOUT) as child:
        last_notice = time.monotonic()
        try:
            while child.poll() is None:
                if cancelled():
                    stop.touch(exist_ok=True)
                if time.monotonic() - last_notice >= 5:
                    progress(f'Executing the original selection; see {attempt.name}/runner.log')
                    last_notice = time.monotonic()
                time.sleep(0.1)
        finally:
            if child.poll() is None:
                stop.touch(exist_ok=True)
    if child.returncode or not response.is_file():
        raise ValueError(f'复核执行未正常结束；请查看 {attempt}/runner.log。')
    result = json.loads(response.read_bytes())
    if not isinstance(result, dict):
        raise ValueError(f'{response} 不是有效的执行结果；请检查 runner.log 后重试。')
    if result.get('ok') is not True:
        raise ValueError(f'{result.get("error", "执行未完成")}（attempt={attempt}，run={result.get("run")}）。')
    return result['run']


def _build_evidence(work, plan, closure):
    """Accept only this attempt's sole clean, current, output-bound native build."""
    layout = project_layout(work, plan['dut'], plan['project'])
    evidence = validate_package_receipts(work, layout)
    if evidence['credit'] != 'package-files' or len(evidence['receipts']) != 1:
        raise ValueError('本次尝试需要一份唯一且当前的 package-files 构建回执。')
    ref, = evidence['receipts']
    path = _direct(layout['root'], ref['path'])
    receipt = json.loads(path.read_bytes())
    actual_recipe = {k: v for k, v in receipt['options'].items() if k != 'export_name'}
    if ({'simulator': 'verilator', **actual_recipe} != {'simulator': 'verilator', **plan['recipe']}
            or any(receipt[k] != v for k, v in closure.items()) or cached_digest(path) != ref['sha256']):
        raise ValueError('重新构建的原生包与候选输入或原始配方不一致。')
    return ref


def _inspect(root, work, plan, run):
    """Re-read the selected run; match each fixture registration to actual package bytes."""
    project, seed = plan['project'], plan['seed']
    try:
        checked = archived_run(work, project, run)
    except ImportError as error:
        raise ValueError('无法核实运行；请修复 ToffeeUT 运行环境后重试。') from error
    record, cases = checked['record'], checked['cases']
    if (record['run'] != run or record['dut'] != plan['dut'] or record.get('lemma_cards', {}) != plan.get('lemma_cards', {})
            or record['extra_inputs'] != plan['extra_inputs'] or record['line_coverage_required'] != plan['line_coverage_required']
            or record['selection'] != {'targets': list(plan['nodes']), 'keyword': '', 'markers': ''}
            or type(cases['requested_seed']) is not int or type(record['seed']) is not int
            or cases['requested_seed'] != seed or record['seed'] != seed or cases['rootdir'] != str(work / project)
            or cases['deselected'] or cases['cases'].keys() != plan['nodes'].keys()):
        raise ValueError(f'复核必须严格运行已登记的原始选择、工程、DUT 和 seed：{run}。')
    layout = project_layout(work, plan['dut'], project)
    package = layout['root'] / 'dut' / plan['dut']
    assets = package_files(work, package) if package.is_dir() else {}
    wrapper = str((package / '__init__.py').resolve())
    expected_class = 'DUT' + layout['export_name']
    builds = native_build_records(checked['manifest'])
    statuses, failures, phases, native_bound, native_seeds, secondary = {}, {}, {}, {}, {}, {}
    lemma_comparisons = {}
    for node, row in cases['cases'].items():
        if row['selftest'] is not plan['nodes'][node]['selftest']:
            raise ValueError(f'复核改变了 {node} 的功能/自检角色。')
        statuses[node] = row['status']
        if basis := plan['nodes'][node].get('rtl_lemma'):
            comparisons = row['phases'].get('call', {}).get('comparisons', {})
            lemma_comparisons[node] = {cell: comparisons.get(cell) for cell in basis['cells']}
        phases[node] = {p: data['outcome'] for p, data in row['phases'].items()}
        failed = [p for p in ('setup', 'call', 'teardown') if phases[node].get(p) == 'failed']
        if any(not isinstance(row['phases'][p].get('failure'), str) or not row['phases'][p]['failure'].strip() for p in failed):
            raise ValueError(f'{run}：{node} 缺少失败诊断；请检查日志并重新复跑。')
        failures[node] = row['phases'][failed[0]]['failure'] if failed else ''
        if len(failed) > 1:
            secondary[node] = {p: row['phases'][p]['failure'] for p in failed[1:]}
        native_bound[node] = native_binding(
            row['native_duts'], builds, class_name=expected_class, source=wrapper, assets=assets)
        native_seeds[node] = row.get('declared_native_seed')
    if (all(value in {'FAIL', 'PASS'} for value in statuses.values()) and
            record['returncode'] != int('FAIL' in statuses.values())):
        raise ValueError(f'pytest 退出码 {record["returncode"]} 与已选用例结果冲突：{run}。')
    return {'run': (work / project / run).relative_to(root).as_posix(), 'statuses': statuses,
            'failures': failures, 'phases': phases, 'native_bound': native_bound, 'native_seeds': native_seeds,
            'secondary_failures': secondary, 'seed': seed, 'lemma_comparisons': lemma_comparisons}, record['source_after']


def _require_native(plan, summary, *, baseline):
    """Distinguish real selected FAIL/PASS transitions from skips, selftests and harness errors."""
    for node, original in plan['nodes'].items():
        status = summary['statuses'][node]
        if basis := original.get('rtl_lemma'):
            if summary.get('lemma_comparisons', {}).get(node) != dict.fromkeys(basis['cells'], status):
                raise ValueError(f"{node}：试修比较必须核对原引理 CK {basis['checkpoint']} 的同一矩阵项。")
        if (original['status'] != 'FAIL' or original['phase'] != 'call' or original['selftest'] is not False
                or summary['seed'] != plan['seed'] or any(p != 'call' and data.get('outcome') == 'failed'
                                                        for p, data in original['phases'].items())
                or (baseline and (not first_failure(original['failure']) or
                                  first_failure(original['failure']) != first_failure(summary['failures'][node])))
                or original.get('declared_native_seed') != plan['seed']
                or original.get('native_bound') is not True or not summary['native_bound'][node]
                or summary['native_seeds'][node] != plan['seed'] or status not in ({'FAIL'} if baseline else {'PASS', 'FAIL'})
                or summary['phases'][node] != {'setup': 'passed', 'call': 'passed' if status == 'PASS' else 'failed',
                                               'teardown': 'passed'}):
            raise ValueError(f'{node}：本次 {summary["run"]} 结果为 {status}，不满足试修比较所需的指定 seed 功能原生 '
                             f'DUT call {"FAIL" if baseline else "PASS 或 FAIL"} 条件；需要 setup/teardown 通过，'
                             f'call 阶段按预期失败或通过；本次失败诊断：{summary["failures"][node][-600:]}')


def first_failure(text):
    """Identify pytest's first exception block without absolute traceback paths."""
    extracted = re.search(r'(?m)^E[ \t]+\S[^\n]*(?:\nE[ \t]+[^\n]*)*', text)
    lines = [line[1:].strip() for line in extracted[0].splitlines()] if extracted else text.strip().splitlines()
    if not lines or lines == ['AssertionError']:
        return ()
    position = re.search(r'(?m)^([^\n]+\.py):(\d+): [A-Za-z_][\w.]*[ \t]*$', text)
    return (tuple(lines), (Path(position[1]).name, position[2]) if position else None)


def _control(root, action):
    """Locate the private current-attempt pointer for one public review action."""
    if action not in ('reproduce', 'fix'):
        raise ValueError('复核动作必须是 reproduce 或 fix。')
    return _direct(root, f'.ucagent/review-executions/{action}')


def _baseline(root, plan, publication):
    """Reopen the selected published replay or independently audit the current reproduction."""
    if publication is None:
        replay = verify_execution(root, 'reproduce')
    else:
        from .publication_records import CONFIRMED_RTL_DECISION, read_publication

        if not isinstance(publication, tuple) or len(publication) != 3 or len(plan['nodes']) != 1:
            raise ValueError('不能用手写 baseline 授权试修；请先复现并验收本例。')
        workspace, original, row = publication
        node, = plan['nodes']
        accepted = read_publication(workspace, plan['project'], original, row, node, 'reproduce')
        if (not accepted or accepted['decision'] != CONFIRMED_RTL_DECISION
                or original['run'] != plan['original_run'] or accepted['report_sha256'] != plan['reports'][node]):
            raise ValueError(f'{node}：请先验收同一原始运行的 RTL 复现。')
        replay = accepted['execution']
    _require_native(plan, replay, baseline=True)
    return replay


def _audit(root, plan, action, attempt, run, baseline=None):
    """Derive the comparable execution receipt from current inputs and independently checked outputs."""
    base = root / 'baseline'
    if action == 'reproduce':
        _inputs(base, plan, side='baseline')
        summary, sources = _inspect(root, base, plan, run)
        if sources != plan['source_identity']:
            raise ValueError('baseline 运行与原始来源不一致。')
        return summary
    if plan['mode'] != 'fix':
        raise ValueError('当前工作区未获准编译候选修改。')
    replay = _baseline(root, plan, baseline)
    files, changed, closure, patch = _candidate(root, plan)
    work = _direct(attempt, 'work')
    if _inputs(work, plan, side='built') != files:
        raise ValueError('本次尝试暂存的来源已与当前候选不一致。')
    if _direct(attempt, 'candidate.patch').read_bytes() != patch:
        raise ValueError('本次尝试记录的候选 RTL 差异已改变。')
    ref = _build_evidence(work, plan, closure)
    summary, sources = _inspect(root, work, plan, run)
    # Only the rebuilt package and declared RTL edits may differ, including
    # workspace:<project>/... aliases of ordinary project source entries.
    comparable = {}
    for label in plan['source_identity']:
        name = label[10:] if label.startswith('workspace:') else (Path(plan['project']) / label).as_posix()
        if name in files:
            comparable[label] = files[name]
    rebuilt = f'dut/{plan["dut"]}/'
    workspace_rebuilt = (Path(plan['project']) / rebuilt).as_posix() + '/'
    comparable_run = {k: v for k, v in sources.items() if not k.startswith((rebuilt, f'workspace:{workspace_rebuilt}'))}
    if comparable_run != comparable:
        raise ValueError('可比运行中出现了预期之外、缺失或已改变的非包来源。')
    _require_native(plan, summary, baseline=False)
    return {**summary, 'baseline_run': 'results/' + Path(replay['run']).name, 'build_receipt': ref,
            'changed_rtl': changed, 'patch': (attempt / 'candidate.patch').relative_to(root).as_posix(),
            'patch_sha256': hashlib.sha256(patch).hexdigest(),
            'targeted_pass': all(s == 'PASS' for s in summary['statuses'].values())}


def execute_review(workspace, action, *, timeout=1200, cancelled=lambda: False, progress=lambda _: None, baseline=None):
    """Launch a fresh attempt, exposing raw failures and invalidating earlier success before starting."""
    plan = load_review(workspace)
    root = Path(workspace).resolve()
    control = _control(root, action)
    if action == 'fix' and plan['mode'] != 'fix':
        raise ValueError('当前工作区未获准编译候选修改。')
    if type(timeout) is not int or not 1 <= timeout <= 14400:
        raise ValueError('复核超时必须是 1 到 14400 秒之间的整数。')
    lock = _direct(root, '.ucagent/review-execution.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('已有另一个复核执行正在进行；请等待其结束。') from error
        if action == 'fix':
            _baseline(root, plan, baseline)
            _candidate(root, plan)
        name = action + '-' + uuid4().hex
        attempt = _direct(root, 'attempts/' + name)
        attempt.mkdir(parents=True, exist_ok=False)
        control.mkdir(exist_ok=True, parents=True)
        # An append-only start marker invalidates old successes even when a new
        # attempt fails before it can produce a run/build/finished receipt.
        prior = sorted(control.glob('*.json'))
        seq = 1 + (int(prior[-1].stem) if prior else 0)
        start = {'attempt': name, 'original_run': plan['original_run'], 'nodes': list(plan['nodes'])}
        write_json(control / f'{seq:010d}.json', start)
        base = root / 'baseline'
        if cancelled():
            raise ValueError(f'复核已取消：{attempt}。')
        if action == 'reproduce':
            work, expected = base, plan['source_identity']
            _inputs(work, plan, side='baseline')
        else:
            files, _, closure, patch = _candidate(root, plan)
            (attempt / 'candidate.patch').write_bytes(patch)
            work = attempt / 'work'
            for directory in closure['include_directories']:
                local_path(work, directory).mkdir(parents=True, exist_ok=True)
            for path, sha in files.items():
                target = local_path(work, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(_direct(root / 'candidate', path), target)
                if cached_digest(target) != sha:
                    raise ValueError(f'暂存期间候选输入发生变化：{path}。')
            if _closure(work, plan) != closure:
                raise ValueError('暂存输入与候选构建闭包不一致。')
            result = build_dut(work, plan['dut'], plan['project'], **plan['recipe'], timeout=timeout,
                               cancelled=cancelled, progress=progress)
            if result.get('ok') is not True:
                raise ValueError(f'候选构建失败（attempt={attempt}）：{result.get("error")}（日志：{result.get("logs")}）。')
            if _inputs(work, plan, side='built') != files:
                raise ValueError('构建过程改动了暂存的验证或 RTL 输入。')
            # Reject an unrelated build before running it. The final audit checks again after execution.
            _build_evidence(work, plan, closure)
            expected = source_identity(work / plan['project'], work, plan['extra_inputs'])
        run = _run(work, plan, attempt, expected, timeout, cancelled, progress)
        summary = _audit(root, plan, action, attempt, run, baseline)
        write_json(_direct(root, f'.ucagent/review-executions/{name}.json'), {'summary': summary})
        return {'ok': True, **summary}


def verify_execution(workspace, action, *, baseline=None):
    """Re-audit the latest invocation, never trusting the current pointer, a cache or old success alone."""
    root = Path(workspace).absolute()
    plan = load_review(root)
    starts = sorted(_control(root, action).glob('*.json'))
    if not starts:
        raise ValueError(f'没有当前的 {action} 尝试；请先执行复核选择。')
    start = json.loads(_direct(root, starts[-1].relative_to(root).as_posix()).read_bytes())
    name = start.get('attempt') if isinstance(start, dict) else None
    if (not isinstance(name, str) or not re.fullmatch(action + r'-[0-9a-f]{32}', name)
            or start.get('original_run') != plan['original_run'] or start.get('nodes') != list(plan['nodes'])):
        raise ValueError(f'{starts[-1]} 与计划不符；请重新执行 {action}。')
    attempt = _direct(root, 'attempts/' + name)
    path = _direct(root, f'.ucagent/review-executions/{name}.json')
    if not path.is_file():
        raise ValueError(f'attempts/{name} 没有已核实的 {action} 执行；请查看尝试日志。')
    receipt = json.loads(path.read_bytes())
    response = json.loads(_direct(attempt, 'response.json').read_bytes())
    if not isinstance(response, dict) or response.get('ok') is not True or not isinstance(response.get('run'), str):
        raise ValueError(f'{attempt}/response.json 缺少成功执行的运行编号；请重新执行 {action}。')
    summary = _audit(root, plan, action, attempt, response['run'], baseline)
    if not isinstance(receipt, dict) or summary != receipt.get('summary'):
        raise ValueError(f'{path} 与实际运行结果不一致；请重新执行 {action}。')
    return {'ok': True, **summary}

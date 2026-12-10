"""Replay signed CASE selections and audit isolated, output-bound RTL fix attempts."""

import configparser
import difflib
import fcntl
import hashlib
import hmac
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

from .build import _input_snapshot, build_dut
from .build_receipts import package_files, validate_package_receipts
from .layout import project_layout
from .paths import cached_digest, local_path, source_identity, write_json
from .review_intake import load_review, native_binding, native_build_records
from .runner import _signature, archived_run, run_tests
from .sources import record_source_documents, source_record_path


def _direct(root, name):
    """Do not follow even an in-workspace alias between baseline, candidate and evidence."""
    path = local_path(root, name)
    if path != path.resolve() or (path.is_file() and path.stat().st_nlink != 1):
        raise ValueError(f'Review path must not be linked: {path}')
    return path


def _files(plan, *, baseline):
    """Translate the two signed namespaces into one physical workspace-relative identity."""
    project = Path(plan['project'])
    result = {}
    for label, sha in plan['source_identity'].items():
        path = Path(label[10:]) if label.startswith('workspace:') else project / label
        if not baseline and path.is_relative_to(project / 'dut') and path != project / 'dut/__init__.py':
            continue
        if result.setdefault(path.as_posix(), sha) != sha:
            raise ValueError(f'Conflicting signed aliases for {path}')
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
        if expected.get(name) != sha or Path(name).suffix not in {'.sv', '.v', '.svh', '.vh'}:
            raise ValueError(f'Editable RTL is not an original signed build input: {name}')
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
                    raise ValueError(f'Unsafe generated native package entry: {name}')
                continue
            if stat.S_ISDIR(st.st_mode):
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError(f'Unsafe link or special file in review inputs: {path}')
            if name not in expected:
                if side != 'candidate' and (Path(name).is_relative_to(results) or name == '.ucagent/toffee_ut.key'
                                              or path == source_record
                                              or Path(name).is_relative_to(project / '.pytest_cache')):
                    continue
                raise ValueError(f'Unexpected review input: {name}')
            sha = seen[name] = cached_digest(path)
            if sha != expected[name] and (baseline or name not in rtl):
                raise ValueError(f'Original review input changed: {name}')
    missing = expected.keys() - seen.keys()
    if missing:
        raise ValueError(f'Missing original review input: {min(missing)}')
    return seen


def _closure(work, plan):
    """Recompute the literal build closure from the original options, before compilation."""
    recipe = plan['recipe']
    if not recipe:
        raise ValueError('Fix requires the original comparable native build recipe')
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
        raise ValueError('No authorized candidate RTL input changed')
    original = _closure(base, plan)
    closure = _closure(work, plan)
    expected = {n: changed.get(n, sha) for n, sha in original['inputs'].items()}
    if (not changed.keys() <= expected.keys() or closure['inputs'] != expected
            or closure['include_directories'] != original['include_directories']):
        raise ValueError('Candidate build input closure differs from the original recipe')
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
        from .project import toffee_project_api
        _, init = toffee_project_api()
        init(work / project)
    config = configparser.RawConfigParser()
    try:
        config.read(work / project / 'pytest.ini')
    except configparser.Error as error:
        raise ValueError(f'Invalid copied pytest.ini: {error}') from error
    for entry in config.get('pytest', 'pythonpath', fallback='').split():
        if not (work / project / entry).resolve().is_relative_to(work):
            raise ValueError(f'pytest.ini imports outside the copied review workspace: {entry}')
    request, response, stop = (attempt / n for n in ('request.json', 'response.json', 'cancelled'))
    write_json(request, {'workspace': str(work), 'project': project, 'dut': plan['dut'], 'targets': list(plan['nodes']),
                         'expected_sources': expected, 'seed': plan['seed'], 'timeout': timeout,
                         'independent_sources': plan.get('independent_sources', {}),
                         'line_coverage_required': plan['line_coverage_required']})
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', PYTHONPYCACHEPREFIX=str(attempt / 'pycache'))
    # run_tests normally preserves inherited PYTHONPATH for adopted suites. A
    # review uses the trusted roots of the running plugin and framework, with
    # installed dependencies only. This also works from a source checkout.
    entry = ('import sys; sys.path[:0]=sys.argv[1:3]; from toffee_ut.review_execution import _worker; '
             '_worker(*sys.argv[3:6],int(sys.argv[6]))')
    command = [sys.executable, '-I', '-B', '-c', entry, str(Path(__file__).resolve().parents[1]),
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
        raise ValueError(f'Review runtime did not finish; inspect {attempt}/runner.log')
    result = json.loads(response.read_bytes())
    if result.get('ok') is not True:
        raise ValueError(f'{result.get("error", "Incomplete execution")} (attempt {attempt}; run {result.get("run")})')
    return result['run']


def _build_evidence(work, plan, closure):
    """Accept only this attempt's sole clean, current, output-bound native build."""
    layout = project_layout(work, plan['dut'], plan['project'])
    evidence = validate_package_receipts(work, layout)
    if evidence['credit'] != 'package-files' or len(evidence['receipts']) != 1:
        raise ValueError('A single current package-files build receipt is required for this attempt')
    ref, = evidence['receipts']
    path = _direct(layout['root'], ref['path'])
    receipt = json.loads(path.read_bytes())
    actual_recipe = {k: v for k, v in receipt['options'].items() if k != 'export_name'}
    if ({'simulator': 'verilator', **actual_recipe} != {'simulator': 'verilator', **plan['recipe']}
            or any(receipt[k] != v for k, v in closure.items()) or cached_digest(path) != ref['sha256']):
        raise ValueError('Rebuilt native package differs from the candidate inputs or original recipe')
    return ref


def _inspect(root, work, plan, run):
    """Re-read the explicit signed run; match each fixture registration to actual package bytes."""
    project, seed = plan['project'], plan['seed']
    try:
        checked = archived_run(work, project, run)
    except ImportError as error:
        raise ValueError('Cannot verify the signed run; repair the ToffeeUT runtime and retry') from error
    record, cases = checked['record'], checked['cases']
    if (not {'cases.json', 'manifest.json'} <= record['files'].keys() or record['dut'] != plan['dut']
            or record['extra_inputs'] != plan['extra_inputs'] or record['line_coverage_required'] != plan['line_coverage_required']
            or record['selection'] != {'targets': list(plan['nodes']), 'keyword': '', 'markers': ''}
            or cases['requested_seed'] != seed or record['seed'] != seed or cases['rootdir'] != str(work / project)
            or cases['deselected'] or cases['cases'].keys() != plan['nodes'].keys()):
        raise ValueError(f'Review must run exactly the signed original selection, project, DUT and seed: {run}')
    layout = project_layout(work, plan['dut'], project)
    package = layout['root'] / 'dut' / plan['dut']
    assets = package_files(work, package) if package.is_dir() else {}
    wrapper = str((package / '__init__.py').resolve())
    expected_class = 'DUT' + layout['export_name']
    native = {str((package / n).resolve()): sha for n, sha in assets.items() if not n.endswith('.xscfg')}
    builds = native_build_records(checked['manifest'])
    bound = any(n.endswith('.so') for n in assets) and any(
        build.get('name') == expected_class and build.get('files') == native for build in builds)
    statuses, failures, phases, native_bound, native_seeds = {}, {}, {}, {}, {}
    for node, row in cases['cases'].items():
        if row['selftest'] is not plan['nodes'][node]['selftest']:
            raise ValueError(f'Review changed the functional/selftest role of {node}')
        statuses[node] = row['status']
        phases[node] = {p: data['outcome'] for p, data in row['phases'].items()}
        failures[node] = next((row['phases'][p]['failure'] for p in ('setup', 'call', 'teardown')
                               if row['phases'].get(p, {}).get('failure')), '')
        native_bound[node] = bool(bound and native_binding(
            row['native_duts'], builds, class_name=expected_class, source=wrapper, assets=assets))
        native_seeds[node] = row.get('declared_native_seed')
    if (all(value in {'FAIL', 'PASS'} for value in statuses.values()) and
            record['returncode'] != int('FAIL' in statuses.values())):
        raise ValueError(f'Pytest exit status {record["returncode"]} conflicts with selected outcomes in {run}')
    return {'run': (work / project / run).relative_to(root).as_posix(), 'statuses': statuses,
            'failures': failures, 'phases': phases, 'native_bound': native_bound, 'native_seeds': native_seeds,
            'seed': seed, 'run_signature': record['signature']}, record['source_after']


def _require_native(plan, summary, *, baseline):
    """Distinguish real selected FAIL/PASS transitions from skips, selftests and harness errors."""
    for node, original in plan['nodes'].items():
        status = summary['statuses'][node]
        if (original['status'] != 'FAIL' or original['phase'] != 'call' or original['selftest'] is not False
                or original.get('declared_native_seed') != plan['seed']
                or original.get('native_bound') is not True or not summary['native_bound'][node]
                or summary['native_seeds'][node] != plan['seed'] or status not in ({'FAIL'} if baseline else {'PASS', 'FAIL'})
                or summary['phases'][node] != {'setup': 'passed', 'call': 'passed' if status == 'PASS' else 'failed',
                                               'teardown': 'passed'}):
            raise ValueError(f'{node}: {status} in {summary["run"]}; fix comparison requires a seeded functional '
                             f'native DUT call {"FAIL" if baseline else "PASS or FAIL"}: {summary["failures"][node][-600:]}')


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
        raise ValueError('Review action must be reproduce or fix')
    return _direct(root, f'.ucagent/review-executions/{action}')


def _audit(root, plan, action, attempt, run, baseline=None):
    """Derive the comparable execution receipt from current inputs and independently checked outputs."""
    base = root / 'baseline'
    if action == 'reproduce':
        _inputs(base, plan, side='baseline')
        summary, sources = _inspect(root, base, plan, run)
        if sources != plan['source_identity']:
            raise ValueError('Baseline run differs from the original signed sources')
        return summary
    if plan['mode'] != 'fix':
        raise ValueError('This workspace does not authorize candidate builds')
    replay = baseline if baseline is not None else verify_execution(root, 'reproduce')
    _require_native(plan, replay, baseline=True)
    files, changed, closure, patch = _candidate(root, plan)
    work = _direct(attempt, 'work')
    if _inputs(work, plan, side='built') != files:
        raise ValueError('Staged sources are stale for the current candidate')
    if _direct(attempt, 'candidate.patch').read_bytes() != patch:
        raise ValueError('The actual candidate RTL diff has changed since this attempt')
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
        raise ValueError('Comparable run has unexpected, missing or changed non-package sources')
    _require_native(plan, summary, baseline=False)
    return {**summary, 'baseline_run_signature': replay['run_signature'], 'build_receipt': ref,
            'changed_rtl': changed, 'patch': (attempt / 'candidate.patch').relative_to(root).as_posix(),
            'patch_sha256': hashlib.sha256(patch).hexdigest(),
            'targeted_pass': all(s == 'PASS' for s in summary['statuses'].values())}


def execute_review(workspace, action, *, timeout=1200, cancelled=lambda: False, progress=lambda _: None, baseline=None):
    """Launch a fresh attempt, exposing raw failures and invalidating earlier success before starting."""
    plan = load_review(workspace)
    root = Path(workspace).resolve()
    control = _control(root, action)
    if action == 'fix' and plan['mode'] != 'fix':
        raise ValueError('This workspace does not authorize candidate builds')
    if type(timeout) is not int or not 1 <= timeout <= 14400:
        raise ValueError('Review timeout must be an integer in 1..14400 seconds')
    # For a managed CASE, the caller may supply the already authenticated
    # accepted replay from the long-lived project. Old independent reviews
    # still verify the live reproduction in their own workspace.
    if action == 'fix':
        baseline = baseline if baseline is not None else verify_execution(root, 'reproduce')
        _require_native(plan, baseline, baseline=True)
        _candidate(root, plan)
    lock = _direct(root, '.ucagent/review-execution.lock')
    with lock.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Another review execution is active; wait for its result') from error
        name = action + '-' + uuid4().hex
        attempt = _direct(root, 'attempts/' + name)
        attempt.mkdir(parents=True, exist_ok=False)
        control.mkdir(exist_ok=True, parents=True)
        # An append-only start marker invalidates old successes even when a new
        # attempt fails before it can produce a run/build/finished receipt.
        prior = sorted(control.glob('*.json'))
        seq = 1 + (int(prior[-1].stem) if prior else 0)
        start = {'attempt': name, 'action': action, 'sequence': seq, 'plan': plan['signature']}
        write_json(control / f'{seq:010d}.json', {**start, 'signature': _signature(root, start)})
        base = root / 'baseline'
        if cancelled():
            raise ValueError(f'Review cancelled: {attempt}')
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
                    raise ValueError(f'Candidate input changed during staging: {path}')
            if _closure(work, plan) != closure:
                raise ValueError('Staged inputs differ from the candidate build closure')
            result = build_dut(work, plan['dut'], plan['project'], **plan['recipe'], timeout=timeout,
                               cancelled=cancelled, progress=progress)
            if result.get('ok') is not True:
                raise ValueError(f'Candidate build failed in {attempt}: {result.get("error")} (logs: {result.get("logs")})')
            if _inputs(work, plan, side='built') != files:
                raise ValueError('Build changed staged verification or RTL inputs')
            _build_evidence(work, plan, closure)
            expected = source_identity(work / plan['project'], work, plan['extra_inputs'])
        run = _run(work, plan, attempt, expected, timeout, cancelled, progress)
        summary = _audit(root, plan, action, attempt, run, baseline)
        receipt = {'kind': 'review-execution', 'attempt': name, 'action': action, 'plan': plan['signature'],
                   'run': run, 'summary': summary}
        receipt['signature'] = _signature(root, receipt)
        write_json(_direct(root, f'.ucagent/review-executions/{name}.json'), receipt)
        return {'ok': True, **summary}


def verify_execution(workspace, action, *, baseline=None):
    """Re-audit the latest invocation, never trusting the current pointer, a cache or old success alone."""
    root = Path(workspace).absolute()
    plan = load_review(root)
    starts = sorted(_control(root, action).glob('*.json'))
    if not starts:
        raise ValueError(f'No current {action} attempt; execute the review selection')
    start = json.loads(_direct(root, starts[-1].relative_to(root).as_posix()).read_bytes())
    signed = start.pop('signature', '')
    name = start['attempt']
    if (not isinstance(name, str) or not re.fullmatch(action + r'-[0-9a-f]{32}', name)
            or not hmac.compare_digest(signed, _signature(root, start)) or start['action'] != action
            or starts[-1].stem != f'{start["sequence"]:010d}' or start['plan'] != plan['signature']):
        raise ValueError('Invalid current review attempt')
    attempt = _direct(root, 'attempts/' + name)
    path = _direct(root, f'.ucagent/review-executions/{name}.json')
    if not path.is_file():
        raise ValueError(f'No verified {action} execution for attempts/{name}; inspect the attempt logs')
    receipt = json.loads(path.read_bytes())
    signature = receipt.pop('signature', None)
    if (not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(root, receipt))
            or receipt['kind'] != 'review-execution' or receipt['attempt'] != name or receipt['action'] != action
            or receipt['plan'] != plan['signature']):
        raise ValueError('Review execution receipt has changed or belongs to another plan')
    summary = _audit(root, plan, action, attempt, receipt['run'], baseline)
    if summary != receipt['summary']:
        raise ValueError('Review evidence no longer matches the signed execution')
    return {'ok': True, **summary}

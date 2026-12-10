"""Prepare an isolated review from original signed UT inputs and selected CASE reports."""

import hashlib
import hmac
import json
import keyword
from pathlib import Path
import re
import shutil

from ucagent.core.workspace.preparation import PICKER_SIMULATORS

from .audit import case_report_identity, case_slug, contracts, read_spec
from .build_receipts import package_files, validate_package_receipts
from .case_history import check_origin_binding, read_origin
from .case_pack import FOLLOWUP_FILES, reader_report, write_original_files
from .layout import project_layout
from .paths import cached_digest, direct_path as _direct, local_path, source_identity, write_json
from .project import check_layout
from .runner import RunSourceStale, _signature, archived_run


_RTL = {'.v', '.sv', '.vh', '.svh'}
_KEY = '.ucagent/toffee_ut.key'
_PLAN = 'review-plan.json'
_SOURCE_NEEDED = ('Supply the original source workspace, including its signed results/<run-id>, '
                  'and the maintained report.md for this CASE. A reader package alone cannot run tests.')


class ReviewUnavailable(ValueError):
    """A readable archive does not currently authorize a comparable execution."""

    def __init__(self, availability, message):
        super().__init__(message)
        self.availability = availability


def _relative(root, name):
    """Accept only unambiguous POSIX paths in a signed identity or selector."""
    path = local_path(root, name)
    if Path(name).as_posix() != name or any(ord(ch) < 32 for ch in name):
        raise ValueError(f'Expected a canonical relative path: {name!r}')
    return path


def _project_name(project, *, managed=False):
    """Keep the import package name identical on both sides of the review."""
    if managed and project == '.':
        return
    if not isinstance(project, str) or not re.fullmatch('[a-zA-Z_][a-zA-Z_0-9]*', project) or keyword.iskeyword(project):
        raise ValueError('Use a single project package identifier, e.g. ut_project')


def _pack_files(folder):
    """Fingerprint the flat reader package without following user-supplied links."""
    files = {}
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Unexpected entry in exported CASE folder: {path}')
        files[path.name] = cached_digest(path)
    return files


def _input_name(project, label):
    """Project and explicit workspace inputs share a single workspace-relative destination."""
    return label.removeprefix('workspace:') if label.startswith('workspace:') else (Path(project) / label).as_posix()


def native_build_records(manifest):
    """Return the signed native build records from artifacts and the explicit manifest index."""
    records = [row.get('build') for row in manifest.get('artifacts', ())
               if row.get('kind') == 'native' and isinstance(row.get('build'), dict)]
    index = manifest.get('native_builds', ())
    if not isinstance(index, (list, tuple)) or any(not isinstance(build, dict) for build in index):
        raise ValueError('manifest.native_builds must list native build records')
    records.extend(index)
    return records


def native_binding(native_duts, builds, *, class_name, source, assets):
    """Require one registration whose class, source, backend and package bytes agree.

    The actual Verilator registration carries a ``simulator`` key in addition to
    ``class`` and ``source``. Compare the backend only when both the registration
    and the signed build declare one; matching only the class name never
    establishes a comparable native run.
    """
    if not isinstance(native_duts, list) or len(native_duts) != 1 or not isinstance(native_duts[0], dict):
        return False
    identity = native_duts[0]
    simulator = identity.get('simulator')
    if (identity.get('class') != class_name or identity.get('source') != source
            or simulator is not None and simulator not in PICKER_SIMULATORS):
        return False
    native = {str((Path(source).parent / name).resolve()): sha
              for name, sha in assets.items() if not name.endswith('.xscfg')}
    for build in builds:
        if build.get('name') != class_name or build.get('files') != native:
            continue
        backend = build.get('simulator')
        if backend is not None and backend not in PICKER_SIMULATORS:
            continue
        # A manifest build may omit the backend; compare it only when both
        # registrations actually declare one. Class/source and package hashes
        # above remain mandatory in every case.
        if simulator is not None and backend is not None and backend != simulator:
            continue
        return True
    return False


def case_directory(plan, node):
    """Address this exact selected CASE in the isolated delivery copy."""
    return f"handoff/{Path(plan['original_run']).name}/{plan['nodes'][node]['case']}"


def prepare_review(workspace, project, dut, reports, output, mode='reproduce', *, managed=False, expected=None,
                   require_build=False, preflight=False):
    """Revalidate exact failures and copy only their signed inputs into a fresh workspace."""
    _project_name(project, managed=managed)
    if mode not in ('reproduce', 'fix') or not isinstance(reports, (list, tuple)) or not reports:
        raise ValueError('Select mode reproduce or fix and one or more maintained CASE reports or exported CASE folders')
    workspace, output = _direct(workspace), _direct(output)
    if managed:
        if not output.is_relative_to(workspace / '.ucagent/toffee-ut-reviews') or output == workspace / '.ucagent/toffee-ut-reviews':
            raise ValueError('Managed review must be under .ucagent/toffee-ut-reviews')
    elif output.is_relative_to(workspace) or workspace.is_relative_to(output):
        raise ValueError('Choose a new review workspace outside, and not containing, the source workspace')
    if not preflight and output.exists():
        raise ValueError(f'Choose a new, nonexistent review workspace: {output}')
    root = _direct(workspace / project)
    key = _direct(workspace / _KEY)
    if not root.is_dir() or not key.is_file():
        raise ValueError(_SOURCE_NEEDED)
    layout = project_layout(workspace, dut, project)
    selected, ids, runs = {}, set(), set()
    for argument in reports:
        given = _direct(argument)
        folder = given if given.is_dir() else given.parent if given.name in ('report.md', 'README.md') else None
        candidate = folder / 'report.md' if folder else given
        name = case_slug(candidate)
        identity = case_report_identity(candidate)
        if not identity:
            raise ValueError(f'Invalid CASE name: {given}. {_SOURCE_NEEDED}')
        open_dir = root / 'docs/bugs/open'
        report = _direct(open_dir / name / 'report.md') if folder else given
        if not report.is_file() or not folder:
            # Flat historical records are only consumed by this existing
            # debugging path; they are never moved or written by intake.
            flat = _direct(open_dir / (name + '.md'))
            report = flat if folder or flat.exists() else given
        if not report.is_file() or not given.exists():
            raise ValueError(f'Missing maintained CASE: {report}. {_SOURCE_NEEDED}')
        origin = read_origin(workspace, project, report) if report.name == 'report.md' else None
        report_sha = origin['files']['report.md'] if origin else cached_digest(report)
        if not folder and given != report and cached_digest(given) != report_sha:
            raise ValueError(f'Maintained CASE differs from {report}')
        issue = origin['issue'] if origin else read_spec(report, 'issue')
        run, nodes = issue.get('run'), issue.get('nodeids')
        if not isinstance(run, str) or not re.fullmatch(r'results/[a-zA-Z0-9][a-zA-Z0-9_.-]*', run):
            raise ValueError(f'{report}: expected a signed results/<run-id>')
        if folder and not origin and folder.parent.name != Path(run).name:
            raise ValueError(f'Exported CASE folder does not identify original run {run}')
        if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], str):
            raise ValueError(f'{report}: bind exactly one failing nodeid')
        node, pair = nodes[0], (identity['bug'], identity['case'])
        if node in selected or pair in ids:
            raise ValueError(f'Duplicate selected CASE or nodeid: {report.name} / {node}')
        for field in ('evidence', 'next_action'):
            if not isinstance(issue.get(field), str) or not issue[field].strip():
                raise ValueError(f'{report}: maintained issue requires {field}')
        ids.add(pair)
        runs.add(run)
        selected[node] = (report, report_sha, folder, issue, origin)
    if len(runs) != 1:
        raise ValueError('Select CASE reports from the same original signed run and seed')
    run, = runs
    _direct(root / run)
    if not (root / run / 'receipt.json').is_file():
        raise ValueError(f'Missing {project}/{run}/receipt.json. {_SOURCE_NEEDED}')
    if expected:
        # Old absolute paths are still meaningful as historical provenance,
        # but copying that provenance must never grant native reuse credit.
        historical = archived_run(workspace, project, run, current=False, historical=True)
        origin = Path(historical['cases']['rootdir'])
        if origin != root:
            message = f'{run}：这是迁移前的运行，只可读历史，不能按旧绝对路径复用。'
            saved = historical['record']
            try:
                same_inputs = source_identity(root, workspace, saved['extra_inputs']) == saved['source_after']
            except (OSError, ValueError):
                same_inputs = False
            if not same_inputs:
                raise ReviewUnavailable('incomparable', message + ' 原输入缺失或已改变；先找回原件。')
            recorded_at = origin
            for _ in Path(project).parts:
                recorded_at = recorded_at.parent
            try:
                build = validate_package_receipts(workspace, layout, recorded_at=recorded_at)
            except (OSError, ValueError) as error:
                raise ReviewUnavailable('historical_only', message + f' 原配方不可核验：{error}') from error
            if build['credit'] != 'historical-package-files':
                raise ReviewUnavailable('historical_only', message + ' 没有可核验的原构建配方。')
            raise ReviewUnavailable('rebuild_required', message + ' 可按原配方重建并签发新运行；不要改旧回执。')
    try:
        checked = archived_run(workspace, project, run, current=True)
    except RunSourceStale as error:
        if not expected:
            raise
        raise ReviewUnavailable('incomparable', f'{run}：原输入与当前工程不同（{", ".join(error.changed[:5])}）。'
                                '找回原测试、规格和原 DUT；否则只能保留历史，不把新运行当作原版。') from error
    check_layout(root)
    record, cases = checked['record'], checked['cases']
    if expected:
        signature, node, report_sha = expected
        if record['signature'] != signature or set(selected) != {node} or (report_sha and selected[node][1] != report_sha):
            raise ValueError('在册 CASE 或原运行在检查后改变；重新选择，不创建执行目录。')
    if not {'cases.json', 'manifest.json'} <= record['files'].keys():
        raise ValueError('Original receipt must sign both cases.json and manifest.json')
    seed, sources, extra = record['seed'], record['source_after'], record['extra_inputs']
    if (record['dut'] != dut or cases.get('rootdir') != str(root) or type(seed) is not int or not 1 <= seed < 2**31
            or type(cases.get('requested_seed')) is not int or seed != cases['requested_seed']):
        raise ValueError('Original case collection, DUT, project or requested seed does not match the signed run')

    native_class = 'DUT' + layout['export_name']
    package = root / 'dut' / dut
    wrapper = package / '__init__.py'
    assets = package_files(workspace, package) if wrapper.is_file() else {}
    if any(sources.get(f'dut/{dut}/{name}') != sha for name, sha in assets.items()):
        raise ValueError('Native package identity differs from the original signed sources')
    native_files = {str((package / name).resolve()): sha for name, sha in assets.items() if not name.endswith('.xscfg')}
    native_builds = native_build_records(checked['manifest'])
    bound_package = any(name.endswith('.so') for name in assets) and any(
        build.get('name') == native_class and build.get('files') == native_files for build in native_builds)
    registered = {}
    for node, (report, _, _, issue, origin) in sorted(selected.items()):
        if origin:
            check_origin_binding(origin, project, dut, record, report, node)
        row = cases['cases'].get(node)
        if not row or row['status'] not in {'FAIL', 'ERROR', 'XPASS', 'INCOMPLETE'}:
            raise ValueError(f'No signed original failure for {node} in {run}')
        test, separator, item = node.partition('::')
        test_path = _relative(root, test)
        allowed_tests = [root / path for path in layout['tests']]
        if (not separator or not item or not any(test_path.is_relative_to(p) for p in allowed_tests)
                or test not in sources):
            # Legacy independent reviews also allow actual shared self-tests.
            if (not separator or not item or test not in sources or not row['selftest']
                    or not test_path.is_relative_to(root / 'testbenches/shared/tests')):
                raise ValueError(f'{node}: test source must belong to the signed testbench identity')
        native_seed = row.get('declared_native_seed')
        if native_seed is not None and (type(native_seed) is not int or native_seed != seed):
            raise ValueError(f'{node}: declared native seed conflicts with original requested seed')
        phases = row['phases']
        # Match pytest's aggregate status precedence but keep every original
        # failing phase (including concurrent call and cleanup failures).
        failed = [p for p in ('setup', 'teardown', 'call') if phases.get(p, {}).get('outcome') == 'failed']
        if not failed and row['status'] != 'XPASS':
            raise ValueError(f'{node}: missing original failing phase')
        phase = next((p for p in ('setup', 'call', 'teardown') if p in failed), 'call')
        failure = phases[phase].get('failure', '')
        if any(not isinstance(phases[p].get('failure'), str) for p in failed):
            raise ValueError(f'{node}: missing original diagnostic for a failed phase')
        native_bound = bound_package and native_binding(
            row['native_duts'], native_builds, class_name=native_class,
            source=str(wrapper.resolve()), assets=assets)
        if issue.get('classification') == 'rtl' and (row['selftest'] or not native_bound):
            raise ValueError(f'{node}: RTL issue needs original per-case native evidence from dut/{dut}')
        registered[node] = {'case': case_slug(report), 'classification': issue.get('classification'), 'status': row['status'],
                            'selftest': row['selftest'], 'phase': phase, 'failure': failure,
                            'phases': {p: {k: v for k, v in data.items() if k in ('outcome', 'failure', 'wasxfail', 'strict_xpass')}
                                       for p, data in phases.items()},
                            'declared_native_seed': row.get('declared_native_seed'), 'native_bound': native_bound,
                            'native_duts': row['native_duts'], 'test_source': test, 'test_sha256': sources[test]}

    # Project inputs can also appear as explicit inventory/requirement inputs.
    # Coalesce only an identical path + digest, never a conflicting namespace.
    copies = {}
    private_hash = cached_digest(key)
    result_dir = root / 'results'
    for label, sha in sources.items():
        name = _input_name(project, label)
        path = _relative(workspace, name)
        actual = path.resolve()
        for location in (path, actual):
            relative = location.relative_to(workspace)
            if (any(p.startswith('.') and p not in {'.gitignore', '.gitkeep', '.gitattributes'} for p in relative.parts)
                    or location.suffix.lower() in {'.key', '.pem', '.p12', '.pfx'}
                    or location.stem.lower() in {'id_rsa', 'id_ed25519', 'credentials', 'secrets'}
                    or sha == private_hash):
                raise ValueError(f'Refusing private input in signed source identity: {label}')
            if 'results' in relative.parts[:-1] and location != result_dir / 'input_inventory.json':
                # Only an explicitly required specification may live under
                # results. Never import an archive/build directory as a spec.
                results = workspace.joinpath(*relative.parts[:relative.parts.index('results') + 1])
                subdir = location.relative_to(results).parts[0]
                if (name not in extra or location.suffix.lower() not in {'.md', '.pdf', '.rst', '.txt'}
                        or subdir.startswith('build-') or (results / subdir / 'receipt.json').exists()):
                    raise ValueError(f'Signed input would import source results: {label}')
        if not path.is_file() or (name in copies and copies[name] != sha):
            raise ValueError(f'Conflicting or missing signed input: {label}')
        if ((actual.is_relative_to(package.resolve()) and not path.is_relative_to(package)) or
                (actual.is_relative_to((root / 'dut').resolve()) and not path.is_relative_to(root / 'dut'))):
            raise ValueError(f'Input aliases the native package outside its declared location: {label}')
        copies[name] = sha

    try:
        evidence = validate_package_receipts(workspace, layout)
    except (ValueError, OSError) as error:
        if mode == 'fix' and (require_build or not managed):
            raise ReviewUnavailable('incomparable', f'{run}：原构建配方不可核验。{error}') from error
        # Reading and replaying the exact signed native bytes does not depend
        # on being able to rebuild them. Only candidate edits/rebuild do.
        evidence = {'credit': 'unavailable', 'receipts': []}
    recipe, rtl_inputs, include_tree = None, {}, []
    if evidence['credit'] == 'package-files':
        ref = evidence['receipts'][0]  # equivalent semantic recipes; validator rejects ambiguous contracts
        raw = _direct(_relative(root, ref['path'])).read_bytes()
        if hashlib.sha256(raw).hexdigest() != ref['sha256']:
            raise ValueError('Original build receipt changed during review preparation')
        build = json.loads(raw)
        recipe = {k: v for k, v in build['options'].items() if k != 'export_name'}
        if build['package_files'] != assets:
            raise ValueError('Build package differs from original signed native inputs')
        for name, sha in build['inputs'].items():
            path = _relative(workspace, name)
            if copies.get(name) != sha or path.is_relative_to(root / 'dut') or path.is_relative_to(result_dir):
                raise ValueError(f'Build input is not a signed source input: {name}; inventory the full closure and rerun')
            if path.suffix in _RTL:
                rtl_inputs[name] = sha
        # Flattening an aliased include tree could change how relative includes
        # resolve after relocation. Do not call that a comparable build recipe.
        if any(name != target for name, target in build['include_directories'].items()) or any(
                (workspace / name).resolve() != workspace / name
                for name in build['inputs']):
            raise ValueError('Build input closure must use direct paths for a relocatable recipe')
        include_tree = list(build['include_directories'])
    elif mode == 'fix' and (require_build or not managed):
        raise ReviewUnavailable('incomparable', 'Fix review requires a current package-files build receipt with the comparable structured recipe')

    if require_build and not rtl_inputs:
        raise ReviewUnavailable('incomparable', f'{run}：原配方未绑定可编辑的 RTL 输入。')
    _, requirements = contracts(workspace, dut, project)
    independent_sources = {}
    for row in requirements.values():
        if row['basis'] == 'confirmed':
            name = row['source'].split('#', 1)[0]
            if name not in copies:
                raise ValueError(f'Original run did not bind the independent source: {name}')
            independent_sources[name] = copies[name]
    if preflight:
        for report, _, _, _, origin in selected.values():
            if not origin:
                reader_report(report)
        return {'availability': 'replayable', 'comparable_build': bool(recipe and rtl_inputs)}

    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        for side in ('baseline', 'candidate'):
            target = output / side
            (target / project).mkdir(parents=True)
            for directory in include_tree:
                _relative(target, directory).mkdir(parents=True, exist_ok=True)
            for name, sha in sorted(copies.items()):
                source = _relative(workspace, name)
                if side == 'candidate' and source.is_relative_to(root / 'dut') and source != root / 'dut/__init__.py':
                    continue
                dest = _relative(target, name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with source.open('rb') as reader, dest.open('xb') as writer:
                    shutil.copyfileobj(reader, writer)
                dest.chmod(0o600 | (source.stat().st_mode & 0o111))
                if cached_digest(dest) != sha:
                    raise ValueError(f'Copied input differs from original signed bytes: {name}')
            if side == 'baseline' and source_identity(target / project, target, extra) != sources:
                raise ValueError('Copied baseline source identity differs from original signed run')

        handoff = {}
        for node, (report, report_sha, folder, issue, origin) in sorted(selected.items()):
            dest = output / 'handoff' / Path(run).name / registered[node]['case']
            if origin:
                files = origin['files']
                dest.mkdir(parents=True)
                for name, sha in files.items():
                    target = dest / name
                    shutil.copyfile(_direct(report.with_name(name)), target)
                    if cached_digest(target) != sha:
                        raise ValueError(f'CASE material changed during review preparation: {report.with_name(name)}')
            else:
                prose, bound = reader_report(report)
                if bound != issue:
                    raise ValueError(f'CASE binding changed during review preparation: {report}')
                files = write_original_files(workspace, project, dut, report, prose, issue, checked, dest, historical=True)
            if cached_digest(report) != report_sha:
                raise ValueError(f'CASE report changed during review preparation: {report}')
            if folder and folder != report.parent:
                supplied = _pack_files(folder)
                # Re-check only the original UT material; never import a previous review's conclusions.
                for later in FOLLOWUP_FILES:
                    supplied.pop(later, None)
                if not origin and 'README.md' in supplied and 'report.md' not in supplied:
                    supplied['report.md'] = supplied.pop('README.md')
                if files != supplied:
                    raise ValueError(f'Exported CASE folder differs from the verified original: {folder}')
            handoff.update({(dest / name).relative_to(output).as_posix(): sha for name, sha in files.items()})

        plan = {'schema_version': 2, 'dut': dut, 'project': project, 'mode': mode, 'original_run': run, 'seed': seed,
                 'original_signature': record['signature'], 'nodes': registered, 'source_identity': sources,
                 'extra_inputs': extra, 'independent_sources': independent_sources,
                 'line_coverage_required': record['line_coverage_required'],
                 'reports': {node: selection[1] for node, selection in selected.items()},
                'recipe': recipe, 'rtl_inputs': rtl_inputs, 'handoff_files': handoff,
                'expected_native': {'class': native_class, 'package': f'dut/{dut}', 'package_files': assets}}
        plan['signature'] = _signature(output, plan, create=True)
        write_json(output / _PLAN, plan)
    except BaseException:
        shutil.rmtree(output)
        raise
    return {'ok': True, 'workspace': str(output), 'project': project, 'dut': dut, 'mode': mode,
            'original_run': run, 'seed': seed, 'nodes': list(registered)}


def load_review(workspace):
    """Authenticate the immutable plan and its handoff and reject redirected review roots."""
    root = _direct(workspace)
    key, path = _direct(root / _KEY), _direct(root / _PLAN)
    if not key.is_file() or not path.is_file():
        raise ValueError('Missing signed review plan or workspace key; prepare a fresh review workspace')
    plan = json.loads(path.read_bytes())
    if not isinstance(plan, dict):
        raise ValueError('Invalid signed review plan')
    signature = plan.pop('signature', None)
    if not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(root, plan)):
        raise ValueError('Review plan signature does not match this workspace')
    if plan.get('schema_version') != 2 or plan.get('mode') not in ('fix', 'reproduce'):
        raise ValueError('Use prepare-review to prepare a new per-CASE workspace for this workflow version')
    # HMAC authenticates JSON mappings independent of insertion order. Restore
    # the canonical execution order even if someone reformats the plan file.
    plan['nodes'] = dict(sorted(plan['nodes'].items()))
    _project_name(plan['project'], managed=True)
    for side in ('baseline', 'candidate'):
        target = root / side
        project = _direct(target / plan['project'])
        if not project.is_dir():
            raise ValueError(f'Missing review project: {project}')
        for name in ('dut', 'results', f'dut/{plan["dut"]}'):
            _direct(project / name)
        _direct(target / _KEY)
        # The working copies were materialized as independent regular files.
        # Do not grant edit scope to a redirected (or hard-linked) RTL path.
        for label in plan['source_identity']:
            name = _input_name(plan['project'], label)
            dest = _direct(_relative(target, name))
            if side == 'candidate' and dest.is_relative_to(project / 'dut') and dest != project / 'dut/__init__.py':
                continue
            if not dest.is_file() or dest.stat().st_nlink != 1:
                raise ValueError(f'Missing or linked review input: {side}/{name}')
    for name, expected in plan['handoff_files'].items():
        path = _direct(_relative(root, name))
        if not path.is_relative_to(root / 'handoff') or not path.is_file() or cached_digest(path) != expected:
            raise ValueError(f'Verified reader handoff changed or missing: {name}')
    folders = {case_directory(plan, node) for node in plan['nodes']}
    files = set(plan['handoff_files'])
    if any(folder + '/report.md' not in files for folder in folders):
        raise ValueError('Missing signed report.md for a selected CASE')
    names = ('reproduce.md', 'fix.md') if plan['mode'] == 'fix' else ('reproduce.md',)
    notes = {f'{folder}/{name}' for folder in folders for name in names}
    dirs = folders | {str(Path(folder).parent) for folder in folders}
    for path in (root / 'handoff').rglob('*'):
        name = path.relative_to(root).as_posix()
        if (path.is_symlink() or not (name in dirs and path.is_dir() or name in files
                or name in notes and path.is_file() and path.stat().st_nlink == 1)):
            raise ValueError(f'Unexpected entry in verified reader handoff: {path}')
    return {**plan, 'signature': signature}

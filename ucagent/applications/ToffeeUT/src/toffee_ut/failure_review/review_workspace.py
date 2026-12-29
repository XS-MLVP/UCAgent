"""Prepare an isolated review from recorded UT inputs and selected CASE reports."""

import hashlib
import json
import keyword
from pathlib import Path
import re
import shutil

from ..workspace.specifications import contracts, read_spec
from .report_index import ISSUE_TEXT_FIELDS, case_report_identity, case_slug, validate_rtl_issue
from ..simulation.build_receipts import (
    matches_native_build,
    native_build_records,
    package_files,
    validate_package_receipts,
)
from .publication_records import check_origin_binding, read_origin
from .report_documents import FOLLOWUP_FILES, case_result, reader_report, write_original_files
from .waveform_views import WAVE_SUFFIXES, case_view, replay_files, view_urls
from ..workspace.layout import project_layout
from ..workspace.paths import cached_digest, direct_path as _direct, local_path, source_identity, write_json
from ..workspace.project_setup import check_layout
from ..simulation.pytest_runner import RunNotApplicable, RunSourceStale, archived_run


_RTL = {'.v', '.sv', '.vh', '.svh'}
_PLAN = 'review-plan.json'
_SOURCE_NEEDED = ('请提供原始来源工作区，包括已登记的 results/<run-id> 和本例维护中的 report.md；'
                  '单独的阅读副本不能运行测试。')


class ReviewUnavailable(ValueError):
    """A readable archive does not currently authorize a comparable execution."""

    def __init__(self, availability, message):
        """Expose the recoverable intake state alongside its operator diagnostic."""
        super().__init__(message)
        self.availability = availability


def _relative(root, name):
    """Accept only unambiguous POSIX paths in a recorded identity or selector."""
    path = local_path(root, name)
    if Path(name).as_posix() != name or any(ord(ch) < 32 for ch in name):
        raise ValueError(f'只接受规范的相对路径，当前值 {name!r} 不是规范写法（不能以 / 开头、不能包含 . 或 .. 段、不能有控制字符）。')
    return path


def _project_name(project, *, managed=False):
    """Keep the import package name identical on both sides of the review."""
    if managed and project == '.':
        return
    if not isinstance(project, str) or not re.fullmatch('[a-zA-Z_][a-zA-Z_0-9]*', project) or keyword.iskeyword(project):
        raise ValueError('工程包名必须是单一合法标识符，例如 ut_project。')


def _pack_files(folder):
    """Fingerprint the flat reader package without following user-supplied links."""
    files = {}
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'导出的 CASE 文件夹中出现了不允许的条目：{path}。请只保留该用例的正式材料。')
        files[path.name] = cached_digest(path)
    return files


def _input_name(project, label):
    """Project and explicit workspace inputs share a single workspace-relative destination."""
    return label.removeprefix('workspace:') if label.startswith('workspace:') else (Path(project) / label).as_posix()


def editable_rtl(name, recipe):
    """Restrict GSim edits to the one FIRRTL source in its build recipe."""
    if recipe and recipe.get('simulator') == 'gsim':
        return Path(name) == Path(recipe['source_file']) and Path(name).suffix == '.fir'
    return Path(name).suffix in _RTL


def native_binding(native_duts, builds, *, class_name, source, assets):
    """Require one registration whose class, source, backend and package bytes agree.

    Verilator omits the backend and port metadata from its build record.
    Vendor records carry both, so their package files must include the port metadata.
    """
    if not isinstance(native_duts, list) or len(native_duts) != 1 or not isinstance(native_duts[0], dict):
        return False
    identity = native_duts[0]
    if identity.get('source') != source or not any(name.endswith('.so') for name in assets):
        return False
    native = {str((Path(source).parent / name).resolve()): sha for name, sha in assets.items()}
    # Vendor manifests include port metadata; Verilator omits it.
    verilator = {name: sha for name, sha in native.items() if not name.endswith('.xscfg')}
    for build in builds:
        expected = verilator if build.get('simulator', 'verilator') == 'verilator' else native
        if build.get('files') == expected and matches_native_build(identity, build, {'class': class_name, 'source': source}):
            return True
    return False


def case_directory(plan, node):
    """Address this exact selected CASE in the isolated delivery copy."""
    return f"handoff/{Path(plan['original_run']).name}/{plan['nodes'][node]['case']}"


def prepare_review(workspace, project, dut, reports, output, mode='reproduce', *, managed=False, expected=None,
                   require_build=False, preflight=False):
    """Recheck exact failures and copy only their recorded inputs into a fresh workspace."""
    _project_name(project, managed=managed)
    if mode not in ('reproduce', 'fix') or not isinstance(reports, (list, tuple)) or not reports:
        raise ValueError('请选择 reproduce 或 fix 模式，并至少提供一个维护中的 CASE 报告或导出的 CASE 文件夹。')
    workspace, output = _direct(workspace), _direct(output)
    if managed:
        if not output.is_relative_to(workspace / '.ucagent/toffee-ut-reviews') or output == workspace / '.ucagent/toffee-ut-reviews':
            raise ValueError('托管复核的输出目录必须位于 .ucagent/toffee-ut-reviews 下。')
    elif output.is_relative_to(workspace) or workspace.is_relative_to(output):
        raise ValueError('请选择源工作区之外、且不包含源工作区的新目录作为复核工作区。')
    if not preflight and output.exists():
        raise ValueError(f'复核工作区必须是尚不存在的新目录：{output}。')
    root = _direct(workspace / project)
    if not root.is_dir():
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
            raise ValueError(f'CASE 名称无效：{given}。{_SOURCE_NEEDED}')
        open_dir = root / 'docs/bugs/open'
        report = _direct(open_dir / name / 'report.md') if folder else given
        if not report.is_file() or not folder:
            # Flat historical records are only consumed by this existing
            # debugging path; they are never moved or written by intake.
            flat = _direct(open_dir / (name + '.md'))
            report = flat if folder or flat.exists() else given
        if not report.is_file() or not given.exists():
            raise ValueError(f'找不到维护中的 CASE：{report}。{_SOURCE_NEEDED}')
        origin = read_origin(workspace, project, report) if report.name == 'report.md' else None
        report_sha = origin['files']['report.md'] if origin else cached_digest(report)
        if not folder and given != report and cached_digest(given) != report_sha:
            raise ValueError(f'维护中的 CASE 与 {report} 内容不一致；请保持原件与报告一致。')
        issue = origin['issue'] if origin else read_spec(report, 'issue')
        run, nodes = issue.get('run'), issue.get('nodeids')
        if not isinstance(run, str) or not re.fullmatch(r'results/[a-zA-Z0-9][a-zA-Z0-9_.-]*', run):
            raise ValueError(f'{report}：issue 必须登记一个已登记的 results/<run-id>。')
        if folder and not origin and folder.parent.name != Path(run).name:
            raise ValueError(f'导出的 CASE 文件夹无法对应原始 run {run}。')
        if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], str):
            raise ValueError(f'{report}：issue 必须只绑定一个失败 nodeid。')
        node, pair = nodes[0], (identity['bug'], identity['case'])
        if node in selected or pair in ids:
            raise ValueError(f'重复选择 CASE 或 nodeid：{report.name} / {node}。')
        for field in ISSUE_TEXT_FIELDS:
            if not isinstance(issue.get(field), str) or not issue[field].strip():
                raise ValueError(f'{report}：维护中的 issue 需要填写 {field}。')
        ids.add(pair)
        runs.add(run)
        selected[node] = (report, report_sha, folder, issue, origin)
    if len(runs) != 1:
        raise ValueError('所选用例必须来自同一个原始 run 和同一个 seed。')
    run, = runs
    _direct(root / run)
    if not (root / run / 'receipt.json').is_file():
        raise ValueError(f'缺少 {project}/{run}/receipt.json。{_SOURCE_NEEDED}')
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
            raise ReviewUnavailable('rebuild_required', message + ' 请操作者从本次复核中移除此例；'
                                    '如需重新验证，在单元测试任务按原配方重建并记录新运行，不替换原件。')
    try:
        checked = archived_run(workspace, project, run, current=True)
    except RunNotApplicable as error:
        if not expected:
            raise
        # A managed review is pinned to the original run; a fresh full run cannot replace it.
        if isinstance(error, RunSourceStale):
            detail = f'原输入与当前工程不同（{", ".join(error.changed[:5])}）。找回原测试、规格和原 DUT。'
        else:
            detail = '执行环境或原生构建输入与原运行不同。请操作者恢复原运行环境和原 DUT 包后重试。'
        raise ReviewUnavailable('incomparable', f'{run}：{detail}未恢复前只保留历史，不把新运行当作原版。') from error
    check_layout(root)
    record, cases = checked['record'], checked['cases']
    if expected:
        expected_run, node, report_sha = expected
        if record['run'] != expected_run or set(selected) != {node} or (report_sha and selected[node][1] != report_sha):
            raise ValueError('在册 CASE 或原运行在检查后改变；重新选择，不创建执行目录。')
    if not {'cases.json', 'manifest.json'} <= record['files'].keys():
        raise ValueError('原始回执必须同时包含 cases.json 和 manifest.json。')
    seed, sources, extra = record['seed'], record['source_after'], record['extra_inputs']
    if (record['dut'] != dut or cases.get('rootdir') != str(root) or type(seed) is not int or not 1 <= seed < 2**31
            or type(cases.get('requested_seed')) is not int or seed != cases['requested_seed']):
        raise ValueError('原始用例集合、DUT、工程或请求 seed 与运行不一致。')

    native_class = 'DUT' + layout['export_name']
    package = root / 'dut' / dut
    wrapper = package / '__init__.py'
    assets = package_files(workspace, package) if wrapper.is_file() else {}
    if any(sources.get(f'dut/{dut}/{name}') != sha for name, sha in assets.items()):
        raise ValueError('原生包标识与原始来源不一致；请使用原件中的 dut 包。')
    native_builds = native_build_records(checked['manifest'])
    registered = {}
    for node, (report, _, _, issue, origin) in sorted(selected.items()):
        if origin:
            check_origin_binding(origin, project, dut, record, report, node)
        row = cases['cases'].get(node)
        if not row or row['status'] not in {'FAIL', 'ERROR', 'XPASS'}:
            raise ValueError(f'{run} 中没有 {node} 的已登记原始失败。')
        test, separator, item = node.partition('::')
        test_path = _relative(root, test)
        allowed_tests = [root / path for path in layout['tests']]
        if (not separator or not item or not any(test_path.is_relative_to(p) for p in allowed_tests)
                or test not in sources):
            # Legacy independent reviews also allow actual shared self-tests.
            if (not separator or not item or test not in sources or not row['selftest']
                    or not test_path.is_relative_to(root / 'testbenches/shared/tests')):
                raise ValueError(f'{node}：测试来源必须属于已登记的测试环境身份。')
        native_seed = row.get('declared_native_seed')
        if native_seed is not None and (type(native_seed) is not int or native_seed != seed):
            raise ValueError(f'{node}：声明的原生 seed 与原始请求 seed 冲突。')
        phases = row['phases']
        # Match pytest's aggregate status precedence but keep every original
        # failing phase (including concurrent call and cleanup failures).
        failed = [p for p in ('setup', 'call', 'teardown') if phases.get(p, {}).get('outcome') == 'failed']
        if not failed and row['status'] != 'XPASS':
            raise ValueError(f'{node}：原始记录缺少失败阶段。')
        phase = failed[0] if failed else 'call'
        failure = phases[phase].get('failure', '')
        if any(not isinstance(phases[p].get('failure'), str) or not phases[p]['failure'].strip() for p in failed):
            raise ValueError(f'{node}：失败阶段缺少原始诊断。')
        native_bound = native_binding(
            row['native_duts'], native_builds, class_name=native_class,
            source=str(wrapper.resolve()), assets=assets)
        if issue.get('classification') == 'rtl' and (row['selftest'] or not native_bound):
            raise ValueError(f'{node}：判定为 RTL 问题时，必须提供 dut/{dut} 的逐例原生证据。')
        registered[node] = {'case': case_slug(report), 'classification': issue.get('classification'), 'status': row['status'],
                            'selftest': row['selftest'], 'phase': phase, 'failure': failure,
                            'phases': {p: {k: v for k, v in data.items() if k in ('outcome', 'failure', 'wasxfail', 'strict_xpass')}
                                       for p, data in phases.items()},
                            'declared_native_seed': row.get('declared_native_seed'), 'native_bound': native_bound,
                            'native_duts': row['native_duts'], 'test_source': test, 'test_sha256': sources[test]}

    # Project inputs can also appear as explicit inventory/requirement inputs.
    # Coalesce only an identical path + digest, never a conflicting namespace.
    copies = {}
    result_dir = root / 'results'
    for label, sha in sources.items():
        name = _input_name(project, label)
        path = _relative(workspace, name)
        actual = path.resolve()
        for location in (path, actual):
            relative = location.relative_to(workspace)
            if (any(p.startswith('.') and p not in {'.gitignore', '.gitkeep', '.gitattributes'} for p in relative.parts)
                    or location.suffix.lower() in {'.key', '.pem', '.p12', '.pfx'}
                    or location.stem.lower() in {'id_rsa', 'id_ed25519', 'credentials', 'secrets'}):
                raise ValueError(f'来源身份中拒绝包含私有输入：{label}。')
            if 'results' in relative.parts[:-1] and location != result_dir / 'input_inventory.json':
                # Only an explicitly required specification may live under
                # results. Never import an archive/build directory as a spec.
                results = workspace.joinpath(*relative.parts[:relative.parts.index('results') + 1])
                subdir = location.relative_to(results).parts[0]
                if (name not in extra or location.suffix.lower() not in {'.md', '.pdf', '.rst', '.txt'}
                        or subdir.startswith('build-') or (results / subdir / 'receipt.json').exists()):
                    raise ValueError(f'输入会把原始 results 内容当作规格导入：{label}。')
        if not path.is_file() or (name in copies and copies[name] != sha):
            raise ValueError(f'输入冲突或缺失：{label}。')
        if ((actual.is_relative_to(package.resolve()) and not path.is_relative_to(package)) or
                (actual.is_relative_to((root / 'dut').resolve()) and not path.is_relative_to(root / 'dut'))):
            raise ValueError(f'输入经别名指向声明位置之外的原生包：{label}。')
        copies[name] = sha

    try:
        evidence = validate_package_receipts(workspace, layout)
    except (ValueError, OSError) as error:
        if mode == 'fix' and (require_build or not managed):
            raise ReviewUnavailable('incomparable', f'{run}：原构建配方不可核验。{error}') from error
        # Reading and replaying the exact recorded native bytes does not depend
        # on being able to rebuild them. Only candidate edits/rebuild do.
        evidence = {'credit': 'unavailable', 'receipts': []}
    recipe, rtl_inputs, include_tree = None, {}, []
    if evidence['credit'] == 'package-files':
        ref = evidence['receipts'][0]  # equivalent semantic recipes; validator rejects ambiguous contracts
        raw = _direct(_relative(root, ref['path'])).read_bytes()
        if hashlib.sha256(raw).hexdigest() != ref['sha256']:
            raise ValueError('复核准备期间原始构建回执发生变化；请保留原件并重新准备。')
        build = json.loads(raw)
        recipe = {k: v for k, v in build['options'].items() if k != 'export_name'}
        if build['package_files'] != assets:
            raise ValueError('构建包与原始原生输入不一致。')
        for name, sha in build['inputs'].items():
            path = _relative(workspace, name)
            if copies.get(name) != sha or path.is_relative_to(root / 'dut') or path.is_relative_to(result_dir):
                raise ValueError(f'构建输入不是已登记的来源输入：{name}；请盘点完整输入闭包后重跑。')
            if editable_rtl(name, recipe):
                rtl_inputs[name] = sha
        # Flattening an aliased include tree could change how relative includes
        # resolve after relocation. Do not call that a comparable build recipe.
        if any(name != target for name, target in build['include_directories'].items()) or any(
                (workspace / name).resolve() != workspace / name
                for name in build['inputs']):
            raise ValueError('可迁移的构建配方要求输入闭包使用直接路径，不能通过别名或链接目录。')
        include_tree = list(build['include_directories'])
    elif mode == 'fix' and (require_build or not managed):
        raise ReviewUnavailable('incomparable', '试修复核要求存在当前有效的 package-files 构建回执，且配方可比较。')

    if require_build and not rtl_inputs:
        raise ReviewUnavailable('incomparable', f'{run}：原配方未绑定可编辑的 RTL 输入。')
    _, requirements = contracts(workspace, dut, project)
    independent_sources = {}
    confirmed_requirements = {}
    for row in requirements.values():
        if row['basis'] == 'confirmed':
            name = row['source'].split('#', 1)[0]
            if name not in copies:
                raise ValueError(f'原始运行没有绑定独立来源：{name}。')
            independent_sources[name] = copies[name]
            confirmed_requirements[row['id']] = name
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
                    raise ValueError(f'复制后的输入与原始字节不一致：{name}。')
            if side == 'baseline' and source_identity(target / project, target, extra) != sources:
                raise ValueError('复制出的 baseline 来源身份与原始运行不一致。')

        handoff = {}
        for node, (report, report_sha, folder, issue, origin) in sorted(selected.items()):
            dest = output / 'handoff' / Path(run).name / registered[node]['case']
            if issue.get('classification') == 'rtl':
                # A prior label cannot stand in for the original node's recorded observation.
                try:
                    basis = validate_rtl_issue(workspace, dut, project, checked, requirements, issue, report)
                except (ValueError, OSError):
                    # Still allow an inconclusive review or a fresh verified replay observation.
                    pass
                else:
                    if basis:
                        registered[node]['rtl_lemma'] = basis
                    else:
                        registered[node]['rtl_requirement'] = issue['requirement']
            if origin:
                files = origin['files']
                dest.mkdir(parents=True)
                for name, sha in files.items():
                    target = dest / name
                    shutil.copyfile(_direct(report.with_name(name)), target)
                    if cached_digest(target) != sha:
                        raise ValueError(f'复核准备期间 CASE 材料发生变化：{report.with_name(name)}。')
            else:
                prose, bound = reader_report(report)
                if bound != issue:
                    raise ValueError(f'复核准备期间 CASE 绑定发生变化：{report}。')
                files = write_original_files(workspace, project, dut, report, prose, issue, checked, dest, historical=True)
            if cached_digest(report) != report_sha:
                raise ValueError(f'复核准备期间 CASE 报告发生变化：{report}。')
            if folder and folder != report.parent:
                supplied = _pack_files(folder)
                # Re-check only the original UT material; never import a previous review's conclusions.
                for later in FOLLOWUP_FILES | replay_files(folder.name):
                    supplied.pop(later, None)
                if not origin and 'README.md' in supplied and 'report.md' not in supplied:
                    supplied['report.md'] = supplied.pop('README.md')
                if files != supplied:
                    raise ValueError(f'导出的 CASE 文件夹与已核实的原件不一致：{folder}。')
            if origin and not managed:
                # An independent handoff has a different signing root and URL. Derive its views
                # from verified observations, never re-sign user-supplied metadata or change the source.
                files = dict(files)
                for name in sorted(files):
                    if not name.endswith(WAVE_SUFFIXES) or name + '.json' not in files:
                        continue
                    verified = 'rtl_requirement' in registered[node] or 'rtl_lemma' in registered[node]
                    sample = issue['waveform_evidence'][0] if verified else None
                    old_url, = view_urls(report.parent.relative_to(workspace), [name, name + '.json'])
                    url, payload = case_view(output, dest, name, node, sample)
                    meta, copy = dest / (name + '.json'), dest / 'report.md'
                    meta.write_bytes(payload)
                    text = copy.read_text(encoding='utf-8').replace(f']({old_url})', f']({url})')
                    copy.write_text(text, encoding='utf-8')
                    files.update({meta.name: cached_digest(meta), copy.name: cached_digest(copy)})
            handoff.update({(dest / name).relative_to(output).as_posix(): sha for name, sha in files.items()})

        plan = {'schema_version': 3, 'dut': dut, 'project': project, 'mode': mode, 'original_run': record['run'], 'seed': seed,
                 'nodes': registered, 'source_identity': sources,
                 'extra_inputs': extra, 'independent_sources': independent_sources,
                 'confirmed_requirements': confirmed_requirements,
                 'lemma_cards': record.get('lemma_cards', {}),
                 'line_coverage_required': record['line_coverage_required'],
                 'reports': {node: selection[1] for node, selection in selected.items()},
                'recipe': recipe, 'rtl_inputs': rtl_inputs, 'handoff_files': handoff,
                'expected_native': {'class': native_class, 'package': f'dut/{dut}', 'package_files': assets}}
        write_json(output / _PLAN, plan)
    except BaseException:
        shutil.rmtree(output)
        raise
    return {'ok': True, 'workspace': str(output), 'project': project, 'dut': dut, 'mode': mode,
            'original_run': run, 'seed': seed, 'nodes': list(registered)}


def load_review(workspace, *, selected=None):
    """Check plan inputs and handoff, and reject redirected review roots."""
    root = _direct(workspace)
    path = _direct(root / _PLAN)
    retry = '请从原始 CASE 用 prepare-review 重新准备工作区。'
    try:
        plan = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise ValueError(f'{path} 缺失或 JSON 无效；{retry}') from error
    if (not isinstance(plan, dict) or plan.get('schema_version') != 3 or plan.get('mode') not in ('fix', 'reproduce')
            or not isinstance(plan.get('original_run'), str) or not re.fullmatch(r'results/[\w][\w.-]*', plan['original_run'])
            or not isinstance(plan.get('dut'), str) or not plan['dut'].isidentifier()
            or type(plan.get('seed')) is not int or not 1 <= plan['seed'] < 2**31
            or type(plan.get('line_coverage_required')) is not bool or not isinstance(plan.get('extra_inputs'), list)
            or not all(isinstance(plan.get(k), dict) for k in ('nodes', 'reports', 'source_identity', 'handoff_files',
                                                               'rtl_inputs', 'independent_sources', 'confirmed_requirements'))
            or not plan['nodes'] or plan['nodes'].keys() != plan['reports'].keys() or not plan['source_identity']
            or 'recipe' not in plan or (plan['recipe'] is not None and not isinstance(plan['recipe'], dict))):
        raise ValueError(f'{path}：需要 schema_version 3、原始 run、seed、节点和来源清单；{retry}')
    recipe = plan['recipe']
    if recipe is not None and (not isinstance(recipe.get('source_file'), str)
                               or not all(isinstance(recipe.get(k), list) for k in ('include_dirs', 'filelist'))):
        raise ValueError(f'{path}：recipe 缺少 source_file、include_dirs 或 filelist；{retry}')
    for node, row in plan['nodes'].items():
        if (not isinstance(row, dict) or '::' not in node or not isinstance(row.get('case'), str)
                or not case_report_identity(Path(row['case']) / 'report.md') or Path(row['case']).name != row['case']
                or not isinstance(row.get('failure'), str) or type(row.get('selftest')) is not bool
                or not isinstance(row.get('phases'), dict) or not row['phases']
                or not all(isinstance(p, dict) and isinstance(p.get('outcome'), str) and isinstance(p.get('failure', ''), str)
                           for p in row['phases'].values())
                or row.get('phase') not in ('setup', 'call', 'teardown') or type(row.get('native_bound')) is not bool
                or not isinstance(row.get('native_duts'), list)
                or not all(isinstance(identity, dict) for identity in row['native_duts'])
                or row['native_bound'] and len(row['native_duts']) != 1
                or row.get('status') not in ('FAIL', 'ERROR', 'XPASS')):
            raise ValueError(f'{path}：{node} 缺少 CASE 或原始失败信息；{retry}')
    plan['nodes'] = dict(sorted(plan['nodes'].items()))
    _project_name(plan.get('project'), managed=True)
    for side in ('baseline', 'candidate'):
        target = root / side
        project = _direct(target / plan['project'])
        if not project.is_dir():
            raise ValueError(f'缺少复核工程目录：{project}。')
        for name in ('dut', 'results', f'dut/{plan["dut"]}'):
            _direct(project / name)
        # The working copies were materialized as independent regular files.
        # Do not grant edit scope to a redirected (or hard-linked) RTL path.
        for label in plan['source_identity']:
            name = _input_name(plan['project'], label)
            dest = _direct(_relative(target, name))
            if side == 'candidate' and dest.is_relative_to(project / 'dut') and dest != project / 'dut/__init__.py':
                continue
            if selected is not None and dest.relative_to(root).as_posix() not in selected:
                raise ValueError(f"Select {side}/{name} from the complete prepare-review workspace.")
            if not dest.is_file() or dest.stat().st_nlink != 1:
                raise ValueError(f'复核输入缺失或为链接文件：{side}/{name}；请从原件重新准备。')
    for name, expected in plan['handoff_files'].items():
        if selected is not None and name not in selected:
            raise ValueError(f"Select {name} from the complete prepare-review handoff.")
        path = _direct(_relative(root, name))
        if not path.is_relative_to(root / 'handoff') or not path.is_file() or cached_digest(path) != expected:
            raise ValueError(f'已核实的阅读材料发生变化或缺失：{name}。')
    folders = {case_directory(plan, node) for node in plan['nodes']}
    files = set(plan['handoff_files'])
    for node, row in plan['nodes'].items():
        folder = case_directory(plan, node)
        if not {folder + '/report.md', folder + '/original.log'} <= files:
            raise ValueError(f'{node} 缺少 report.md 或 original.log；{retry}')
        log = (root / folder / 'original.log').read_text(encoding='utf-8')
        header = case_result(plan['original_run'], node, plan['seed'], row['status'], row['phases'])
        if not log.startswith(header) or row['failure'] != row['phases'].get(row['phase'], {}).get('failure', ''):
            raise ValueError(f'{folder}/original.log 与计划的 run、nodeid、seed 或失败不符；{retry}')
    names = ('reproduce.md', 'fix.md') if plan['mode'] == 'fix' else ('reproduce.md',)
    notes = {f'{folder}/{name}' for folder in folders for name in names}
    dirs = folders | {str(Path(folder).parent) for folder in folders}
    for path in (root / 'handoff').rglob('*'):
        name = path.relative_to(root).as_posix()
        if (path.is_symlink() or not (name in dirs and path.is_dir() or name in files
                or name in notes and path.is_file() and path.stat().st_nlink == 1)):
            raise ValueError(f'已核实的阅读材料目录中出现意外条目：{path}。')
    return plan

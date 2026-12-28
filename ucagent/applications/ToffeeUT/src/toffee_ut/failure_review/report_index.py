"""Find registered failure reports and validate their links to the current recorded test run."""

from pathlib import Path
import re

import yaml

from ..workspace.layout import project_layout
from ..workspace.paths import direct_path
from ..workspace.specifications import compared_cells, read_spec, verification_scope


CASE_REPORT_PATTERN = re.compile(
    r"^BUG-(?P<bug>[0-9]{2,})-CASE-(?P<case>[0-9]{2,})-(?P<description>[^\s/\\\x00-\x1f\x7f]+)$")
CASE_CLASSIFICATIONS = ('rtl', 'verification', 'unconfirmed', 'out-of-domain', 'ruled-out')
ISSUE_TEXT_FIELDS = ('evidence', 'next_action')


def case_slug(path):
    """Return the canonical directory name or the stem of a pre-existing flat report."""
    path = Path(path)
    if path.name == 'report.md':
        return path.parent.name
    return path.stem if path.suffix == '.md' else ''


def case_report_identity(path):
    """Parse the BUG/CASE pair from the report's directory (or legacy filename)."""
    match = CASE_REPORT_PATTERN.fullmatch(case_slug(path))
    if match is None:
        return None
    return {field: match.group(field) for field in ("bug", "case", "description")}


def case_id(path):
    """Identify a numbered CASE independently of the symptom in its path."""
    if identity := case_report_identity(path):
        return f"BUG-{identity['bug']}-CASE-{identity['case']}"
    return None


def case_reports(directory):
    """Find direct CASEs, including incomplete directories and read-only flat history."""
    directory = direct_path(directory)
    canonical = set(directory.glob('*/report.md'))
    canonical.update(path / 'report.md' for path in directory.glob('BUG-*-CASE-*-*')
                     if (path.is_dir() or path.is_symlink()) and case_id(path / 'report.md'))
    return sorted(canonical | {path for path in directory.glob('*.md') if path.is_symlink() or path.is_file()})


def validate_rtl_issue(workspace, dut, project, checked, requirements, issue, path):
    """Validate an independent FC or the exact failed property, plus the original waveform."""
    from ..simulation.build_receipts import matches_native_build, native_build_records, selected_wrapper
    from ..simulation.waveform import validate_waveform_evidence
    nodes = issue["nodeids"]
    cases = checked['cases']['cases']
    if not nodes or any(cases.get(node, {}).get('status') != 'FAIL'
                        or cases[node]['phases'].get('call', {}).get('outcome') != 'failed' for node in nodes):
        raise ValueError(f"RTL 归因要求所列节点确实发生断言失败；setup/teardown 错误或非 FAIL 结果不能据此定性：{path}")
    basis = None
    if 'checkpoint' in issue:
        key = issue['checkpoint']
        cards = checked['record'].get('lemma_cards', {})
        if 'requirement' in issue or not isinstance(key, str) or not cards:
            raise ValueError(f'{path}: 引理归因只填 checkpoint，需有同轮已加载的引理记录。')
        scope = verification_scope(workspace, dut, project, valid_lemma_ids=cards)
        ck = scope.checkpoints.get(key, {})
        rule = cards.get(ck.get('lemma'))
        if not rule or ck.get('status') == 'deferred':
            raise ValueError(f'{path}: {key} 不是本轮已实例化的实测引理 CK。')
        wrapper = selected_wrapper(scope.layout)
        builds = native_build_records(checked['manifest'])
        for node in nodes:
            if not any(matches_native_build(identity, build, wrapper)
                       for identity in cases[node]['native_duts'] for build in builds):
                raise ValueError(f'{path}: {node} 缺少本 DUT 的原生构建证据。')
            failed = sorted(cell for cell, value in compared_cells(scope.matrix, cases[node]).items()
                            if value == 'FAIL' and scope.matrix[cell]['checkpoint'] == key)
            if not failed:
                raise ValueError(f'{path}: {node} 没有 {key} 对应的 ut_check FAIL，不能用同节点其他失败归因。')
            # Static candidates may cover several nodes. Only single-node CASEs can be replayed.
            if len(nodes) == 1:
                basis = {'checkpoint': key, 'lemma': ck['lemma'], 'target': ck['target'], 'cells': failed,
                         'source': scope.layout['verification_spec'], 'card_sha256': rule['sha256'],
                         'pack': rule['pack'], 'pack_version': rule['pack_version'], 'version': rule['version']}
        if 'rtl_lemma' in issue and issue['rtl_lemma'] != basis:
            raise ValueError(f'{path}: 引理版本、目标或失败矩阵项与本轮记录不一致。')
    elif requirements.get(issue.get('requirement'), {}).get('basis') != 'confirmed':
        raise ValueError(f'RTL 归因需要已确认的 requirement 或实测失败的引理 checkpoint；缺证据时标 unconfirmed：{path}')
    validate_waveform_evidence(workspace, project, dut, checked, nodes, issue.get("waveform_evidence"))
    return basis


def scan_current_issues(workspace, dut, project, checked, requirements, *, nodeids=None, followup=False):
    """Validate current attribution, returning valid issues and actionable case-report problems.

    A current failure needs a recorded CASE directory per exact nodeid. Flat records
    stay readable as history but cannot publish a new failing-node delivery.
    """
    root = project_layout(workspace, dut, project)["root"]
    cases = checked["cases"]["cases"]
    current = checked["record"]["run"]
    failures = {node for node, case in cases.items()
                if case["status"] in {"FAIL", "ERROR", "XPASS", "INCOMPLETE"}}
    bugs_root = root / "docs/bugs"
    issues, problems, unbound = [], [], []
    registered = {}
    from .publication_records import (PublicationEvidenceError, check_origin_binding, read_origin,
                                      verified_publications, verify_origin_files)

    reports = {state: case_reports(bugs_root / state) for state in ("open", "closed")}
    identities = {}
    for path in (*reports['open'], *reports['closed']):
        if identifier := case_id(path):
            identities.setdefault(identifier, []).append(path)
    for state, paths in reports.items():
        directory = bugs_root / state
        for path in paths:
            canonical = path.parent != directory
            relative = path.relative_to(root).as_posix()
            try:
                if canonical:
                    origin = read_origin(workspace, project, path, verify_files=False)
                    issue = origin['issue']
                else:
                    issue = read_spec(direct_path(path), "issue", required=False)
            except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
                if followup and isinstance(error, PublicationEvidenceError):
                    if nodeids is None:
                        raise
                    # Published Markdown has no trusted node binding. Defer this error until
                    # all intact receipts have had a chance to account for the selection.
                    unbound.append(error.problem)
                elif nodeids is None:
                    detail = error.problem if isinstance(error, PublicationEvidenceError) else str(error)
                    problems.append(f'{relative}：{detail}')
                continue
            if issue is None:
                # Historical notes cannot classify this workflow's current run.
                continue
            nodes = issue.get("nodeids", [])
            if nodeids is not None and not (isinstance(nodes, list) and any(
                    isinstance(node, str) and node in nodeids for node in nodes)):
                continue
            if issue.get("classification") not in CASE_CLASSIFICATIONS:
                raise ValueError(f"问题分类无效：{path}；请从 {'、'.join(CASE_CLASSIFICATIONS)} 中选择。")
            if not isinstance(nodes, list) or not nodes or any(not isinstance(node, str) for node in nodes):
                raise ValueError(f"问题记录需要非空的 nodeids 列表，且每项都是精确 nodeid：{path}")
            if any(node not in cases for node in nodes):
                if issue.get("run") == current:
                    raise ValueError(f"问题记录引用了当前运行中不存在的节点：{path}")
                continue
            if issue.get("run") != current:
                # Older runs, including old-style multi-node reports, are history only.
                continue
            for field in ISSUE_TEXT_FIELDS:
                if not isinstance(issue.get(field), str) or not issue[field].strip():
                    raise ValueError(f"问题记录缺少非空的 {field}：{path}")
            if state == "closed" and any(node in failures for node in nodes):
                raise ValueError(f"当前失败不能由已关闭的问题记录定性：{path}")
            identity = case_report_identity(path)
            record = {**issue, "path": relative, "state": state}
            if canonical:
                try:
                    if len(identities[case_id(path)]) > 1:
                        other = next(p for p in identities[case_id(path)] if p != path)
                        raise ValueError(f'{case_id(path)} 与 {other.relative_to(root)} 使用了同一个 BUG/CASE 编号；'
                                         "请为每份当前报告分配唯一编号。")
                    check_origin_binding(origin, project, dut, checked['record'], path, nodes[0])
                    verify_origin_files(workspace, path, origin)
                    record['report_sha256'] = origin['files']['report.md']
                    verified_publications(workspace, project, checked['record'], record, nodes[0], originals=origin['files'])
                except (ValueError, KeyError, TypeError, OSError) as error:
                    # A follow-up needs the typed recovery; delivery still collects all issues.
                    if followup and isinstance(error, PublicationEvidenceError):
                        raise
                    detail = error.problem if isinstance(error, PublicationEvidenceError) else str(error)
                    problems.append(f'{relative}：{detail}')
                    continue
            if state == "open" and any(node in failures for node in nodes):
                if len(nodes) != 1:
                    problems.append(
                        f"{relative}：当前失败节点的开放报告只能绑定一个 nodeid；"
                        "请为每个精确 nodeid 分别发布 BUG-<2+ digits>-CASE-<2+ digits>-<description>/report.md")
                    continue
                node = nodes[0]
                if not canonical:
                    problems.append(
                        f"{relative}：该条目是只读的历史记录，不能用于本次交付；请为失败节点 {node} 新建 "
                        "BUG-<2+ digits>-CASE-<2+ digits>-<无空白的描述>/report.md，并保留原记录作为历史")
                    continue
                if node in registered:
                    problems.append(
                        f"{relative}：失败节点 {node} 已由 {registered[node]} 登记为本轮开放的当前分类；"
                        "同一 nodeid 在当前运行只能保留一份报告")
                    continue
                registered[node] = relative
            if issue["classification"] == "rtl":
                validate_rtl_issue(workspace, dut, project, checked, requirements, issue, path)
            if identity is not None:
                record.update(identity)
            issues.append(record)
    if unbound and (missing := sorted((nodeids & failures) - registered.keys())):
        raise PublicationEvidenceError(
            f'{current}：未找到以下节点的有效在册 CASE：{missing[:4]}。无法核对的原始验收记录：' + ' | '.join(unbound[:4]))
    return issues, problems


def current_issues(workspace, dut, project, checked, requirements, *, nodeids=None):
    """Validate current issue attribution and per-node WaveInfo evidence, optionally for selected nodes."""
    return scan_current_issues(workspace, dut, project, checked, requirements, nodeids=nodeids)[0]


def rca_hypotheses(root, dut, run, cases):
    """Read optional cross-CASE hypotheses; no annotation can certify a cause or alter a verdict."""
    path = root / f'docs/bugs/{dut}-root-causes.md'
    try:
        if not direct_path(path).exists():
            return {}, []
        index = read_spec(path, 'rca', dut)
        if index.get('run') != run or not isinstance(index.get('hypotheses'), list):
            raise ValueError('run 必须对应当前全量，hypotheses 必须是列表。')
    except (ValueError, OSError, yaml.YAMLError, RecursionError) as error:
        return {}, [f'{path.name}: {str(error)[:500]}']
    hypotheses, warnings = {}, []
    fields = {'id', 'hypothesis', 'evidence', 'next_action'}
    for number, row in enumerate(index['hypotheses'], 1):
        if (not isinstance(row, dict) or row.keys() != fields | {'related_cases'}
                or not all(isinstance(row[k], str) and row[k].strip() for k in fields)
                or not re.fullmatch(r'RCA-[\w.-]+', row['id']) or row['id'] in hypotheses):
            warnings.append(f'{path.name} #{number}: 需唯一 RCA- 编号、hypothesis、evidence、next_action 和 related_cases。')
            continue
        related = row['related_cases']
        if (not isinstance(related, list) or len(related) < 2
                or not all(isinstance(key, str) and key in cases for key in related)
                or len(set(related)) != len(related)):
            warnings.append(f'{path.name} #{number}: 请引用至少两个不同的本轮开放功能失败 CASE。')
            continue
        hypotheses[row['id']] = row
    return hypotheses, warnings

"""Gate comprehensive, review, triage and final delivery on current recorded evidence.

Each rule owns only its stage-specific criteria. Shared facts come from one
delivery projection, so a completed workflow never becomes a hardware PASS and
older full statistics stay separate from contradictory targeted results.
"""

from pathlib import Path

from ...workspace.specifications import REVIEW_KEYS_WITH_RUN, read_spec
from .coverage_model import functional_coverage_blocker
from ...workspace.paths import local_path, review_source
from ...verification_report.rendering import (SUMMARY_JSON, WORKSPACE_README_START, machine_summary,
                                              render_summary, render_workspace_readme, validate_report,
                                              validate_workspace_readme)
from ...workspace.project_setup import inspect_inputs


def _stage_in_scope(ctx, stage_name):
    """An unrestricted task includes every stage here; an explicit selection includes only its members."""
    if ctx.enabled_stages is None:
        return True
    return stage_name in ctx.enabled_stages


def _delivery(ctx):
    """Read the delivery projection once for the calling phase."""
    from ...verification_report.summary import delivery_data

    return delivery_data(ctx.workspace, ctx.dut, ctx.project,
                         lemma_catalog=ctx.lemma_catalog if ctx.lemma_packs else None,
                         documents=ctx.documents, rtl_dirs=ctx.rtl_dirs, document_mode=ctx.document_mode,
                         line_coverage_required=ctx.line_coverage_required,
                         thresholds=ctx.thresholds, seed=ctx.seed)


def _delivery_facts(data):
    """Return the shared delivery facts used by a passing triage, review or final check."""
    facts = {"run": data["run"], "verification_status": data["status"], "tests": data["tests"],
             "checkpoints_for_review": data['checkpoints_for_review'][:12],
             "failures": len(data["failing_nodes"]), "issues": len(data["issues"]),
             "matrix_gaps": sorted(data['matrix_gaps'], key=lambda row: row['status'] != 'planned')[:12],
             "targeted_conflicts": data.get("targeted_conflicts", [])[:12]}
    warnings = data.get("assertion_warnings") or {}
    if warnings:
        facts["assertion_warnings"] = {k: v for k, v in list(warnings.items())[:12]}
        facts["assertion_warnings_total"] = len(warnings)
    return facts


def _blocking_report_problems(ctx, data):
    """Only a missing static review may be ignored, and only if neither static stage is in scope."""
    if _stage_in_scope(ctx, 'static_bug_analysis') or _stage_in_scope(ctx, 'static_bug_validation'):
        return data['problems']
    return [problem for problem in data['problems'] if problem != 'static_review_missing']


def _native_coverage_failure(ctx, data):
    """Distinguish a missing required run from an unfinished review of existing counters."""
    problems = [problem for problem in data['problems'] if problem.startswith('native_line_coverage_')]
    if not problems:
        return None
    if 'native_line_coverage_run_required' in problems:
        error = '当前全量执行时没有请求必需的原生行覆盖，现有计数不能用于本次验收。'
        action = '启用原生行覆盖后调用 RunToffee() 取得新的完整运行，再按实际计数审阅。'
    else:
        error = '原生覆盖率证据不完整：可能尚未采集、审阅未完成、低于目标，或仍有必补缺口。'
        action = ('用 CoverageInfo 核对本次运行的计数、目标和缺口，按 guide_doc/ut_coverage.md 补齐必测项；'
                  '如果只是审阅文档需要更新，请复用当前全量运行，不要为此重跑测试。')
    return ctx.failure(f'UT_{ctx.phase.upper()}_NATIVE_COVERAGE', error, action,
                       artifact=f"{ctx.project}/{data['run']}/manifest.json",
                       observed={'run': data['run'], 'problems': problems},
                       expected='当前全量运行要求的每项原生覆盖率指标都已采集并完成审阅。')


def _triage_failure(ctx, data):
    """Require valid source claims and one current CASE report per failing node."""
    if data.get('specification_issues'):
        return ctx.failure(**data['specification_issues'][0])
    if data["issue_problems"]:
        return ctx.failure(
            "UT_TRIAGE_CASE_REPORT_INVALID",
            "当前失败节点对应的 CASE 报告存在格式或绑定问题，无法证明这些失败已被逐例记录。"
            "问题可能包括多节点共用一份报告、编号重复、历史条目被当作本轮记录等。",
            "已发布的材料缺失或不一致时，请操作者恢复原件，不得补写验收记录。尚未发布的失败节点按 "
            "guide_doc/ut_results.md 用 UTProject(action=\"export_case\", report=..., markdown=...) 逐例发布，"
            "再执行 Check。ut_followup_cases 只限制后续跟进，不能缩小本轮交付范围。",
            artifact=f"{ctx.project}/docs/bugs/open",
            observed={"run": data["run"], "problems": [p[:600] for p in data["issue_problems"][:8]]},
            expected="每个当前失败 nodeid 都对应一份有效、处于 open 状态的 CASE 报告。")
    if data["unclassified_failures"]:
        nodes = data["unclassified_failures"]
        return ctx.failure(
            "UT_TRIAGE_UNCLASSIFIED_FAILURES",
            "当前运行中有失败用例尚未归入任何有效的 CASE 报告，因此无法进入逐例复核。",
            "按 guide_doc/ut_results.md 为本次运行中的每个失败用例发布或刷新 CASE 报告，"
            "记录原始运行、首错和依据，再执行 Check。",
            artifact=f"{ctx.project}/docs/bugs/open",
            observed={"run": data["run"], "count": len(nodes), "nodeids": nodes[:12]},
            expected="每个当前失败 nodeid 都已归入一份当前 open 的 CASE 报告。")
    return None


def _conflict_failure(ctx, data):
    """Refuse a full PASS claim that current recorded targeted evidence contradicts."""
    return ctx.failure(
        "UT_DELIVERY_TARGET_CONFLICT",
        "同一源码、原生构建和种子下，后执行的登记定向运行出现了 FAIL/ERROR，"
        "与已发布的全量 PASS 相矛盾；旧全量统计不能覆盖这次定向失败。",
        "分开保留全量与定向结果，先查清并处理列出的定向失败；再用 RunToffee() 取得能覆盖同一选择的"
        "新全量登记结果。不要通过改写或重新定性旧全量来绕过这条冲突。",
        artifact=f"{ctx.project}/{data['run']}/manifest.json",
        observed={"full_run": data["run"], "conflicts": data["targeted_conflicts"][:12]},
        expected="同一源码、原生构建和种子下，定向结果与全量结果一致。")


def _matrix_failure(ctx, data):
    """Keep a mandatory matrix gap visible as unfinished verification."""
    return ctx.failure(
        "UT_DELIVERY_MATRIX_GAP",
        "验证矩阵仍有必测缺口或未执行比较的 planned 单元。",
        "按 guide_doc/ut_contracts.md 核对矩阵 id 与场景，用 ut_check 比较独立预期和实测值，复跑全量后 Check。",
        artifact=f"{ctx.project}/{ctx.layout['verification_spec']}",
        observed={"run": data["run"], "gaps": data["matrix_gaps"][:12]},
        expected="每个 planned 单元都有当前原生比较，active 场景没有 gap。")


def _contract_check_failure(ctx, data):
    """Block unexecuted or uncertain required invariants/guarantees while allowing triaged FAIL delivery."""
    blocking = [gap for gap in data.get("contract_check_gaps", []) if gap.get("status") != "FAIL"]
    if not blocking:
        return None
    return ctx.failure(
        "UT_DELIVERY_CONTRACT_CHECK_GAP",
        "设计规格声明的必验不变量或通道 Guarantee 尚未执行检查或结果不确定。",
        "在真实 DUT 功能用例中调用 ut_contract_check(id, condition=...) 检查 ST-* 或 CH-*:guarantee，复跑全量后 Check。",
        artifact=f"{ctx.project}/{ctx.layout['design_spec']}",
        observed={"run": data["run"], "gaps": blocking[:12]},
        expected="每个必验不变量和通道 Guarantee 都有当前原生 PASS 或已归因的 FAIL 检查。")


def _bug_grouping_hints(ctx, data):
    """Warn (non-blocking) when one open BUG ID spans distinct requirements, operations, or scenarios."""
    by_bug = {}
    for issue in data.get("issues", []):
        if issue.get("state") == "open" and issue.get("bug"):
            by_bug.setdefault(issue["bug"], []).append(issue)
    candidates = {bug: items for bug, items in by_bug.items() if len(items) > 1}
    if not candidates:
        return []
    case_details = data.get("case_details", {})
    scenarios = getattr(ctx, "scenarios", None) or {}
    hints = []
    for bug, items in sorted(candidates.items()):
        reqs = sorted({item["requirement"] for item in items if item.get("requirement")})
        sc_set = set()
        cases = []
        for item in items:
            if item.get("case"):
                cases.append(f"BUG-{bug}-CASE-{item['case']}")
            for node in item.get("nodeids") or ():
                sc_set.update(case_details.get(node, {}).get("scenarios") or ())
        sc_list = sorted(sc_set)
        ops = sorted({op for sc in sc_list for op in (scenarios.get(sc, {}).get("operations") or ())})
        if len(reqs) > 1 or len(ops) > 1 or (not ops and len(sc_list) > 1):
            hints.append({
                "bug": f"BUG-{bug}",
                "cases": sorted(cases),
                "requirements": reqs,
                "operations": ops,
                "scenarios": sc_list,
                "hint": ("同一 BUG 编号跨多个独立要求、操作或场景；若属不同子模块/责任位置、"
                         "核心操作或失效模式，请拆分 BUG 编号（根因未确认时宁拆勿并，跨例关联写入 RCA）。"),
            })
    return hints


def triage(ctx):
    """Attribute every current full-run failure to one current CASE report.

    Comprehensive audits this phase for scope and conflicts. Review and final
    call _triage_failure on their own delivery data. Passing triage gives no DUT verdict.
    """
    base = ctx.audit('tests')
    if not base.get("ok"):
        return base
    data = _delivery(ctx)
    failure = _triage_failure(ctx, data)
    if failure:
        return failure
    extra = {}
    hints = _bug_grouping_hints(ctx, data)
    if hints:
        extra["bug_grouping_hints"] = hints
    return ctx.success(**_delivery_facts(data),
                       **extra,
                       contract_check_gaps=sorted(
                           data.get("contract_check_gaps", []),
                           key=lambda row: row.get("status") == "FAIL")[:12],
                       unclassified_failures=data["unclassified_failures"][:12],
                       scope={"full_selection": data["full_selection"],
                              "missing_scenarios": data["missing_scenarios"][:12],
                              "unregistered_cases": data["unregistered_cases"][:12]},
                       note="triage 只核对失败归属和覆盖范围，不代表硬件行为已通过。")


def comprehensive(ctx):
    """Require one complete current full selection with no conflicting targeted evidence."""
    triaged = ctx.audit("triage")
    if not triaged["ok"]:
        return {**triaged, "phase": ctx.phase}
    scope = triaged["scope"]
    if not scope["full_selection"] or scope["missing_scenarios"] or scope["unregistered_cases"]:
        return ctx.failure(
            "UT_COMPREHENSIVE_SCOPE_INCOMPLETE",
            "comprehensive 需要一次覆盖全部 active 场景并带原生 DUT 身份的全量选择；"
            "当前运行仍是部分选择，或缺少场景、原生用例登记。",
            "先补齐下列范围缺口，再用 RunToffee() 执行完整的 DUT 选择，然后重新执行 Check。",
            artifact=f"{ctx.project}/{triaged['run']}/manifest.json",
            observed={"run": triaged["run"], **scope},
            expected="一次全量选择，执行所有 active 场景且每个场景都有已登记的原生 DUT。")
    if any(triaged["tests"].get(kind, 0) for kind in ("ERROR", "XPASS")):
        return ctx.failure(
            "UT_COMPREHENSIVE_INFRA_FAILURE",
            "当前全量运行中出现 ERROR 或 XPASS：前者通常是环境、fixture 或测试设施问题，"
            "后者说明预期失败的用例实际通过，两者都不能计入正常验证结果。",
            "修复对应的环境、fixture 或意外通过问题后，重跑受影响的选择并取得新的全量证据，再执行 Check。",
            artifact=f"{ctx.project}/{triaged['run']}/manifest.json",
            observed={"run": triaged["run"], "tests": triaged["tests"]},
            expected="当前全量运行中不再有 ERROR 或 XPASS 结果。")
    if triaged["targeted_conflicts"]:
        return _conflict_failure(ctx, triaged)
    if any(row['status'] == 'planned' for row in triaged['matrix_gaps']):
        return _matrix_failure(ctx, triaged)
    if failure := _contract_check_failure(ctx, triaged):
        return failure
    extra = {"bug_grouping_hints": triaged["bug_grouping_hints"]} if triaged.get("bug_grouping_hints") else {}
    return ctx.success(**{key: triaged[key] for key in (
        "run", "verification_status", "tests", "failures", "issues",
        "matrix_gaps", "targeted_conflicts", "checkpoints_for_review")}, **extra, scope=scope,
        note="已核对批次对账、全量范围和定向冲突；通过本检查不代表硬件行为通过。")


def _stage_review_failure(ctx, data):
    """Return the defect in the review's record for this exact recorded run, if any."""
    path = ctx.root / f"docs/reviews/{ctx.dut}-stage-evidence.md"
    if not path.is_file():
        return ctx.failure(
            "UT_REVIEW_EVIDENCE_MISSING",
            "review 阶段还没有 stage-evidence 审阅记录，无法说明本轮证据被谁、依据什么检查过。",
            f"按 guide_doc/ut_stages.md 在 {path.relative_to(ctx.root).as_posix()} 记录本次审阅，"
            "写明运行、来源、观察和后续动作后再执行 Check。",
            artifact=path.relative_to(Path(ctx.workspace).resolve()).as_posix(),
            expected="一条包含 run、source、observation 和 next_action 的 stage_evidence 审阅记录。")
    review = read_spec(path, "stage_evidence", ctx.dut)
    reviews = review.get("reviews")
    if not isinstance(reviews, dict):
        return ctx.failure(
            "UT_REVIEW_EVIDENCE_INVALID",
            "stage-evidence 文档里的 reviews 字段不是映射，审阅条目无法按名称读取。",
            "把每条审阅放到 reviews 映射下，键为审阅名称、值为条目对象，再执行 Check。",
            artifact=path.relative_to(Path(ctx.workspace).resolve()).as_posix(),
            expected="reviews: {review: {run, source, observation, next_action}}。")
    entry = reviews.get("review")
    if (not isinstance(entry, dict) or entry.keys() != REVIEW_KEYS_WITH_RUN
            or not all(isinstance(value, str) and value.strip() for value in entry.values())):
        return ctx.failure(
            "UT_REVIEW_EVIDENCE_INVALID",
            "review 审阅条目缺失，或含有 run/source/observation/next_action 之外的字段，或某个字段为空。",
            "只保留 run、source、observation 和 next_action 四个字段，并把每一项写成非空字符串。",
            artifact=path.relative_to(Path(ctx.workspace).resolve()).as_posix(),
            expected="一条正好包含 run、source、observation 和 next_action 的审阅条目。")
    review_source(ctx.workspace, path, entry["source"])
    if entry["run"] != data["run"]:
        return ctx.failure(
            "UT_REVIEW_RUN_MISMATCH",
            "审阅条目引用的运行不是当前全量运行，无法证明本次交付依据的是这份结果。",
            "当前全量仍然适用时，把审阅条目改为引用该运行；否则先用 RunToffee() 取得新的全量证据，"
            "再更新审阅条目。",
            artifact=path.relative_to(Path(ctx.workspace).resolve()).as_posix(),
            observed={"recorded_run": entry["run"], "current_run": data["run"]},
            expected="审阅条目引用当前精确全量运行。")
    return None


def _review_selected_specifications(ctx):
    """Aggregate the group, checkpoint, matrix and mapping gates selected for this task."""
    checks = (("groups", "dut_function_grouping"), ("checkpoints", "check_point_design"),
              ("refine", "functional_specification_refine"), ("line_map", "functional_line_mapping_gap_analysis"),
              ("specification_review", "functional_specification_review"))
    results, failures = {}, []
    for phase, stage in checks:
        if not _stage_in_scope(ctx, stage):
            results[phase] = {"state": "not_applicable", "reason": "该阶段不在本次任务选择的范围内。"}
            continue
        result = ctx.audit(phase)
        if result.get("ok"):
            results[phase] = {"state": "ok"}
            continue
        if phase == 'line_map' and result.get('error_code') == 'UT_LINE_MAP_NO_DOCUMENTS':
            results[phase] = {"state": "not_applicable", "reason": "输入清单里没有需要映射的原始文档。"}
            continue
        detail = {"phase": phase, "error_code": result.get("error_code"),
                  "error": str(result.get("error", ""))[:600],
                  "next_action": str(result.get("next_action", ""))[:600]}
        if result.get("detail"):
            detail["detail"] = str(result["detail"])[:600]
        results[phase] = {"state": "failed", **{key: value for key, value in detail.items() if key != "phase"}}
        failures.append(detail)
    if failures:
        return results, ctx.failure(
            "UT_REVIEW_AGGREGATE_FAILED",
            "review 需要汇总的当前合同产物中至少有一项未通过，具体失败阶段列在 observed.phases 与 observed.failures 中；"
            "缺少任何一项都会使本轮审阅不完整。",
            "按 guide_doc/ut_stages.md 修复列出的分组、检查点、细化或行映射产物，"
            "只处理失败阶段对应的当前合同文件，然后执行 Check。",
            artifact=f"{ctx.project}/docs",
            observed={"phases": results, "failures": failures[:8]},
            expected="当前合同下所有适用的分组、检查点、矩阵和行映射检查都通过。")
    return results, None


def review(ctx):
    """Review the whole UT run and the selected specifications; this is not the per-CASE review workflow."""
    base = ctx.audit('tests')
    if not base.get("ok"):
        return base
    data = _delivery(ctx)
    if failure := _stage_review_failure(ctx, data):
        return failure
    aggregated, failure = _review_selected_specifications(ctx)
    if failure:
        return failure
    failure = _triage_failure(ctx, data)
    if failure:
        return failure
    if failure := _native_coverage_failure(ctx, data):
        return failure
    problems = _blocking_report_problems(ctx, data)
    if not data["full_selection"] or data["missing_scenarios"] or data["unregistered_cases"] or problems:
        return ctx.failure(
            "UT_REVIEW_SCOPE_INCOMPLETE",
            "review 需要一次完整的当前全量运行、合法的原生登记、覆盖所有 active 场景，且不能带有结构性缺口；"
            "当前材料至少缺少其中一项，审阅范围因此不成立。",
            "逐项修复列出的范围或结构问题；需要新证据时先用 RunToffee() 取得当前全量，"
            "再更新审阅条目并执行 Check。",
            artifact=f"{ctx.project}/{data['run']}/manifest.json",
            observed={"run": data["run"], "full_selection": data["full_selection"],
                      "missing_scenarios": data["missing_scenarios"][:12],
                      "unregistered_cases": data["unregistered_cases"][:12],
                       "problems": problems},
            expected="一次当前全量运行，且每个 active 场景都有已完成登记的原生用例。")
    if data.get("matrix_gaps"):
        return _matrix_failure(ctx, data)
    if failure := _contract_check_failure(ctx, data):
        return failure
    if data.get("targeted_conflicts"):
        return _conflict_failure(ctx, data)
    if blocker := functional_coverage_blocker(data, ctx.project, "review"):
        return blocker
    if ctx.random_required:
        random = ctx.audit("random")
        if not random.get("ok"):
            return ctx.failure(
                "UT_REVIEW_RANDOM_INCOMPLETE",
                "随机策略的审阅尚未完成，无法确认每个声明策略都在当前节点上真实执行过。",
                random.get("next_action") or "逐个核对 random.strategies 与当前随机节点；确实不适用的场景写明理由。",
                artifact=f"{ctx.project}/{data['run']}/manifest.json",
                observed={"phase": "random", "error_code": random.get("error_code"),
                          "error": str(random.get("error", ""))[:600],
                          **({"detail": str(random["detail"])[:600]} if random.get("detail") else {})},
                expected="每个已声明场景都有当前执行过的随机节点，或有理由充分的不适用处置。")
    if _stage_in_scope(ctx, "static_bug_validation"):
        static = ctx.audit("static_validation")
        if not static.get("ok"):
            static_path = ctx.root / f"docs/reviews/{ctx.dut}-static-review.md"
            return ctx.failure(
                "UT_REVIEW_STATIC_INCOMPLETE",
                "静态疑点验证尚未完成，无法判断这些疑点是否会在合法输入下出现。",
                static.get("next_action") or "用当前证据逐个定性静态疑点，并为仍未排除的疑点给出下一次实验。",
                artifact=static_path.relative_to(Path(ctx.workspace).resolve()).as_posix(),
                observed={"phase": "static_validation", "error_code": static.get("error_code"),
                          "error": str(static.get("error", ""))[:600],
                          **({"detail": str(static["detail"])[:600]} if static.get("detail") else {})},
                expected="每个静态疑点都已结合当前证据定性，并留下下一次实验。")
    else:
        aggregated["static_validation"] = {
            "state": "not_applicable", "reason": "该阶段不在本次任务选择的范围内。"}
    return ctx.success(**_delivery_facts(data), aggregation=aggregated,
                       note="已汇总适用的合同和登记证据；通过本检查不代表硬件行为通过。")


def final(ctx):
    """Check optional prerequisites, then require full-run evidence and matching reports.

    A partial task that omits the delivery stage does not run this gate. Selecting that stage
    (record_and_report_bugs in ut.yaml) requires the full active scenario population, even if
    other stages were omitted. A completed delivery may report a DUT FAIL.
    """
    base = ctx.audit('tests')
    if not base.get("ok"):
        return base
    prerequisite_phases = []
    if _stage_in_scope(ctx, 'functional_specification_review'):
        prerequisite_phases.append('specification_review')
    if _stage_in_scope(ctx, 'static_bug_analysis'):
        prerequisite_phases.append('static')
    if _stage_in_scope(ctx, 'static_bug_validation'):
        prerequisite_phases.append('static_validation')
    if ctx.random_required:
        prerequisite_phases.append("random")
    for phase in prerequisite_phases:
        result = ctx.audit(phase)
        if not result.get("ok"):
            return ctx.failure(
                "UT_FINAL_PHASE_INCOMPLETE",
                f"交付前的前置阶段 {phase} 尚未完成，因此不能把本轮结果当作最终结论。",
                result.get("next_action") or "先完成该阶段要求的证据，再重新执行交付检查。",
                artifact=f"{ctx.project}/{ctx.dut}",
                observed={"phase": phase, "error_code": result.get("error_code"),
                          "error": str(result.get("error", ""))[:600],
                          **({"detail": str(result["detail"])[:600]} if result.get("detail") else {})},
                expected=f"{phase} 阶段的检查在当前产物上通过。")
    if ctx.build_options is not None:
        build = ctx.audit("wrapper")
        if not build.get("ok"):
            return ctx.failure(
                "UT_FINAL_BUILD_MISMATCH",
                f"当前原生构建与登记的输入不一致：{str(build.get('error', ''))[:600]}；"
                "无法确认测试跑在本次要交付的设计和构建参数上。",
                "保留现有构建包和构建记录；按 guide_doc/ut_project.md 核对登记配方与当前输入，"
                "需要时请负责人授权重新构建，再执行交付检查。",
                artifact=f"{ctx.project}/dut/{ctx.dut}",
                observed={"phase": "wrapper", "error_code": build.get("error_code"),
                          "error": str(build.get("error", ""))[:600]},
                expected="当前原生包与每一项已登记的构建输入一致。")

    # From here on, verify the actual full selection and its deliverables for every final audit.
    data = _delivery(ctx)
    failure = _triage_failure(ctx, data)
    if failure:
        return failure
    if data.get("targeted_conflicts"):
        return _conflict_failure(ctx, data)
    if data.get("matrix_gaps"):
        return _matrix_failure(ctx, data)
    if failure := _contract_check_failure(ctx, data):
        return failure
    if failure := _native_coverage_failure(ctx, data):
        return failure
    problems = _blocking_report_problems(ctx, data)
    if not data["full_selection"] or data["missing_scenarios"] or problems:
        return ctx.failure(
            "UT_FINAL_SCOPE_INCOMPLETE",
            "交付材料还没有基于一次完整的 DUT 全量运行，或仍缺少场景和原生 DUT 证据，"
            "无法说明本轮实际覆盖了哪些行为。",
            "先补齐列出的范围或结构缺口，取得当前全量证据，再对该运行调用 "
            "UTProject(action='summary') 更新交付材料。",
            artifact=f"{ctx.project}/{data['run']}/manifest.json",
            observed={"run": data["run"], "full_selection": data["full_selection"],
                      "missing_scenarios": data["missing_scenarios"][:12],
                       "problems": problems},
            expected="一次当前全量运行，覆盖所有 active 场景并带有原生 DUT 证据。")
    open_verification_issues = [issue for issue in data['issues']
                                if issue['state'] == 'open' and issue['classification'] == 'verification']
    failing_nodes = set(data['failing_nodes'])
    failed_selftests = sorted(node for node in failing_nodes if data['case_details'][node]['selftest'])
    if (failed_selftests or any(data['tests'].get(key) for key in ('ERROR', 'XPASS'))
            or any(failing_nodes.intersection(issue['nodeids']) for issue in open_verification_issues)):
        return ctx.failure(
            "UT_FINAL_VERIFICATION_FAILURE",
            "交付前仍有验证设施类失败（selftest 失败、ERROR、XPASS 或已登记为 verification 的当前失败）；"
            "这类问题来自环境、fixture、参考模型或测试代码，不属于 DUT 缺陷，不能直接交付。",
            "修复对应的环境、fixture、oracle 或验证代码问题，重跑受影响的选择；"
            "用 RunToffee(refresh=true) 复验全量后再 Check。自检失败不能归因于 DUT。",
            artifact=f"{ctx.project}/{data['run']}/manifest.json",
            observed={"run": data["run"], "tests": data["tests"],
                      "failed_selftests": failed_selftests[:12],
                      "verification_issues": [issue['path'] for issue in open_verification_issues][:12]},
            expected="当前交付中不再有自检失败、ERROR、XPASS 或开放状态的 verification 类失败。")
    if blocker := functional_coverage_blocker(data, ctx.project, "final"):
        return blocker

    report = local_path(ctx.workspace, (Path(ctx.project) / "docs/Report.md").as_posix())
    machine = local_path(ctx.workspace, (Path(ctx.project) / SUMMARY_JSON).as_posix())
    machine_matches = False
    if machine.is_file():
        expected = machine_summary(data)
        with machine.open("rb") as stream:
            machine_matches = stream.read(len(expected) + 1) == expected
    if not machine_matches:
        return ctx.failure(
            "UT_FINAL_SUMMARY_STALE",
            f"当前运行缺少 {SUMMARY_JSON}，或其中的机器摘要与本次证据不一致，"
            "交付材料无法追溯到同一份登记结果。",
            "对当前运行调用 UTProject(action='summary') 重新生成机器摘要，然后执行 Check。",
            artifact=(Path(ctx.project) / SUMMARY_JSON).as_posix(),
            observed={"run": data["run"]},
            expected="机器摘要就是当前证据的交付投影，摘要与本次运行一致。")
    try:
        validate_report(report.read_bytes(), ctx.dut, expected_summary=render_summary(data).encode('utf-8'))
    except (OSError, ValueError) as error:
        return ctx.failure(
            "UT_FINAL_SUMMARY_STALE",
            f"交付报告缺失、格式错误或与当前证据不一致。{str(error)[:800]}",
            "按诊断修正报告标题或标记，调用 UTProject(action='summary') 更新摘要，然后执行 Check。",
            artifact=(Path(ctx.project) / "docs/Report.md").as_posix(),
            observed={"run": data["run"]},
            expected="报告中的受维护区块是当前证据渲染出的最新摘要。")
    try:
        readme = local_path(ctx.workspace, 'README.md').read_bytes()
        if WORKSPACE_README_START.encode() in readme:
            inventory = inspect_inputs(ctx.workspace, ctx.dut, ctx.project, layout=ctx.layout)
            expected = render_workspace_readme(ctx.dut, ctx.project, ctx.layout, inventory)
            validate_workspace_readme(readme, ctx.dut, ctx.project, expected_text=expected)
    except (OSError, ValueError) as error:
        return ctx.failure(
            "UT_FINAL_NAVIGATION_INVALID", f"工作区 README.md 缺失或导航与当前工程不符。{str(error)[:800]}",
            "调用 UTProject(action='scaffold') 生成工作区目录说明，再执行 Check。",
            artifact="README.md", expected="工作区入口列出当前工程、规格、用例和报告路径。")
    return ctx.success(**_delivery_facts(data),
                       note="工作流交付完成不代表所有硬件行为都已通过。")

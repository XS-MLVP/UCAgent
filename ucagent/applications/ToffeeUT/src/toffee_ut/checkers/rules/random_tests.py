"""Accept one random strategy per declared scenario: a justified exemption or a verified run.

The recorded seed must match the case declaration; neither alone proves the native DUT used it.
An executed FAIL needs the same RTL attribution as an API test and retains its FAIL verdict.
"""

from ...simulation.build_receipts import identities_match_run, package_native_identities, selected_wrapper
from ...workspace.paths import review_source
from ...workspace.testbench_analysis import non_verifying_cases, weak_assertion_cases
from .execution import current_case_nodes, rtl_failure_problem, run_observation


_SELECTOR_KEYS = ("scenario", "operation", "hazard", "tier")


def _strategy_selector(row):
    """Return (kind, value) when exactly one supported selector key is present."""
    if not isinstance(row, dict):
        return None
    present = [key for key in _SELECTOR_KEYS if key in row]
    if len(present) != 1:
        return None
    key = present[0]
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    return key, value


def _group_scenarios(ctx, kind, value, *, matrix=None, ck_by_id=None):
    """Resolve one scenario/operation/hazard/tier selector to its declared scenarios."""
    if kind == "scenario":
        return {value} if value in ctx.scenarios else None
    if kind == "tier":
        if value not in {"L0", "L1", "L2", "L3"}:
            return None
        return {name for name, row in ctx.scenarios.items() if row.get("tier") == value}
    section = "operations" if kind == "operation" else "hazards"
    items = ctx.design.get(section)
    if not isinstance(items, list) or not any(isinstance(item, dict) and item.get("id") == value for item in items):
        return None
    if section == "hazards":
        from ...workspace.specifications import cell_hazards

        matched = {name for name, row in ctx.scenarios.items() if value in cell_hazards(None, row)}
        if matrix:
            for row in matrix.values():
                sc_name = row["scenario"]
                ck_row = (ck_by_id or {}).get(row["checkpoint"])
                if value in cell_hazards(row, ctx.scenarios.get(sc_name), ck_row):
                    matched.add(sc_name)
        return matched
    matched = {name for name, row in ctx.scenarios.items() if value in (row.get(section) or ())}
    if matrix:
        matched.update(row["scenario"] for row in matrix.values() if value in (row.get(section) or ()))
    return matched


def _random_case_problem(ctx, matched_scenarios, checked, case, label=None):
    """Describe why one random strategy's cited node is not current evidence, or return None."""
    if isinstance(matched_scenarios, str):
        label = label or f"scenario={matched_scenarios}"
        matched_scenarios = {matched_scenarios}
    elif label is None:
        label = str(sorted(matched_scenarios)[:3])
    if case is None or checked is None:
        return ("该 nodeid 不在当前结果中（可能已过期、来自其他 run 或未执行）")
    if case.get("selftest") is not False:
        return "该用例被标记为 selftest，不能提供功能随机证据"
    if not matched_scenarios.intersection(case.get("scenarios") or ()):
        return f"该用例没有声明 {label} 对应的场景（要求至少覆盖 {sorted(matched_scenarios)[:6]} 之一）"
    if "random" not in (case.get("roles") or ()):
        return "该用例缺少 random 标记"
    if not case.get("native_duts"):
        return "该用例没有 native DUT 注册"
    wrapper = selected_wrapper(ctx.layout)
    owned = package_native_identities(case['native_duts'], ctx.root, ctx.dut)
    if not owned or not identities_match_run(owned, checked, wrapper):
        return (f"native DUT 身份与 {wrapper['class']}、包来源 {wrapper['source']} 或本次登记构建不一致；"
                "外 DUT、旧构建或不存在的源码不能作为本 DUT 的随机证据")
    if case.get("status") not in {"PASS", "FAIL"}:
        return f"该用例状态为 {case.get('status')}，不是 PASS 或已归因 FAIL"
    if case.get("declared_native_seed") != checked["record"].get("seed"):
        return (f"用例声明的 native seed={case.get('declared_native_seed')} 与运行 seed="
                f"{checked['record'].get('seed')} 不一致")
    return None


def random(ctx):
    """Cover every declared scenario via explicit scenario entries or operation/hazard/tier groups.

    First validate the review and selector coverage (explicit scenario entries override groups;
    disagreeing groups covering the same scenario are rejected). Then verify each cited execution
    and check any FAIL against the same RTL evidence required for API tests.
    """
    path = ctx.root / f"docs/reviews/{ctx.dut}-stage-evidence.md"
    artifact = f"{ctx.project}/docs/reviews/{ctx.dut}-stage-evidence.md"
    if not path.is_file():
        return ctx.failure(
            "UT_RANDOM_REVIEW_MISSING",
            "随机测试审阅文件缺失；没有审阅记录就无法证明每个场景的随机策略、观察来源与下一步，"
            "不满足随机验证的证据目标。",
            "在 stage evidence 审阅中写入 observation、source、next_action 和每个场景一条策略后 Check；"
            "阅读 guide_doc/ut_stages.md。",
            artifact=artifact,
            expected={"strategies": "每个场景一个 tested nodeid 或有理由的 not-applicable"},
        )
    from ...workspace.specifications import REVIEW_KEYS_WITH_RUN, REVIEW_TEXT_FIELDS, read_spec

    review = read_spec(path, "stage_evidence", ctx.dut)
    reviews = review.get("reviews")
    entry = reviews.get('random') if isinstance(reviews, dict) else None
    if not isinstance(entry, dict):
        return ctx.failure(
            "UT_RANDOM_REVIEW_MISSING",
            "审阅文件存在，但没有 random 条目；缺失条目无法承载随机策略与证据，"
            "不满足随机验证的审阅目标。",
            "添加 observation、source、next_action 以及逐场景 strategies 后 Check。",
            artifact=artifact,
            expected={"entry": "reviews.random"},
        )
    missing_text = [field for field in REVIEW_TEXT_FIELDS
                    if not isinstance(entry.get(field), str) or not entry[field].strip()]
    if missing_text:
        return ctx.failure(
            "UT_RANDOM_REVIEW_INVALID",
            "随机审阅缺少必填字段：" + ", ".join(missing_text)
            + "。缺少来源、观察或下一步就无法判断随机证据是否独立且可复核。",
            "引用独立来源，说明随机证据显示了什么，并给出下一步动作。",
            artifact=artifact, observed={"missing_fields": missing_text},
            expected={"fields": list(REVIEW_TEXT_FIELDS)},
        )
    allowed = REVIEW_KEYS_WITH_RUN | {'strategies'}
    unknown = sorted(set(entry) - allowed)
    if unknown:
        return ctx.failure(
            "UT_RANDOM_REVIEW_INVALID",
            "随机审阅使用了不支持的字段：" + ", ".join(unknown)
            + "。未定义的字段不会被解析，可能掩盖应写入 source/observation/next_action 的内容。",
            "仅使用 source、observation、next_action 以及可选的 run、strategies 字段。",
            artifact=artifact, observed={"unsupported_fields": unknown},
            expected={"fields": sorted(allowed)},
        )
    review_source(ctx.workspace, path, entry["source"])

    strategies = entry.get("strategies")
    if not isinstance(strategies, list) or not strategies:
        return ctx.failure(
            "UT_RANDOM_STRATEGY_INCOMPLETE",
            "随机审阅缺少 strategies 列表；请按场景或 operation/hazard/tier 组覆盖全部已声明场景。",
            "为每个场景或分组添加 tested / 带理由的 not-applicable 记录。",
            artifact=artifact,
            observed={"strategies": None if not isinstance(strategies, list) else 0,
                      "scenarios": len(ctx.scenarios)},
            expected={"strategies": "覆盖全部已声明场景的 scenario 或 operation/hazard/tier 策略"},
        )
    seen_selectors = set()
    explicit_covered = set()
    group_assignments = {}
    matrix = None
    ck_by_id = None
    if any((sel := _strategy_selector(row)) and sel[0] in {"operation", "hazard"} for row in strategies):
        from ...workspace.specifications import matrix_cells, resolve_checkpoints

        matrix = matrix_cells(ctx.root, ctx.dut, ctx.scenarios, ctx.design, plan=ctx.verification_optional)
        ck_rows, _ = resolve_checkpoints(ctx.design, ctx.verification_optional)
        ck_by_id = {row["id"]: row for row in ck_rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    recorded = current_case_nodes(ctx)
    cases_by_run = {}
    tested_groups = []
    for row in strategies:
        selector = _strategy_selector(row)
        if selector is None:
            return ctx.failure(
                "UT_RANDOM_STRATEGY_INVALID",
                "随机策略条目必须且只能填写 scenario、operation、hazard 或 tier 之一。",
                "修正策略选择键，并填写 status（tested 或 not-applicable）及相应 nodeid/reason。",
                artifact=artifact,
                expected={"selector_keys": list(_SELECTOR_KEYS)},
            )
        kind, value = selector
        if selector in seen_selectors:
            return ctx.failure(
                "UT_RANDOM_STRATEGY_INCOMPLETE",
                f"随机策略中重复出现 {kind}={value}；同一选择器只能登记一次。",
                "合并或移除重复的策略条目。",
                artifact=artifact, observed={"selector": f"{kind}={value}"},
            )
        seen_selectors.add(selector)
        matched = _group_scenarios(ctx, kind, value, matrix=matrix, ck_by_id=ck_by_id)
        if not matched:
            return ctx.failure(
                "UT_RANDOM_STRATEGY_INVALID",
                f"随机策略选择器 {kind}={value} 未声明或未匹配任何已声明场景。",
                "使用已声明的场景/操作/并发 ID 或有效层级（L0–L3），并确认存在匹配的场景。",
                artifact=artifact, observed={"selector": f"{kind}={value}"},
            )
        label = f"{kind}={value}"
        status = row.get("status")
        if status == "not-applicable":
            if not isinstance(row.get("reason"), str) or not row["reason"].strip():
                return ctx.failure(
                    "UT_RANDOM_NOT_APPLICABLE_UNJUSTIFIED",
                    f"随机策略 {label} 声称不适用，但没有给出理由；无理由的豁免会绕过随机验证目标。",
                    "说明该范围输入域或 oracle 的具体限制，或引用一个当前 tested node。",
                    artifact=artifact, observed={"selector": label},
                    expected={"reason": "具体限制说明"},
                )
            signature = ("not-applicable", None)
        elif status == "tested":
            node = row.get("nodeid")
            if not isinstance(node, str) or not node:
                return ctx.failure(
                    "UT_RANDOM_STRATEGY_INVALID",
                    f"随机策略 {label} 没有精确的 tested nodeid；没有节点身份就无法核对当前执行证据。",
                    "引用 RunToffee 为该范围产生的精确当前 nodeid。",
                    artifact=artifact, observed={"selector": label},
                    expected={"nodeid": "精确的当前 pytest 节点身份"},
                )
            checked, case = recorded.get(node, (None, None))
            problem = _random_case_problem(ctx, matched, checked, case, label)
            if problem:
                return ctx.failure(
                    "UT_RANDOM_EVIDENCE_INVALID",
                    f"随机策略 {label} 需要当前同 seed、原生注册的真实 DUT PASS 或已归因的 RTL FAIL；"
                    f"当前引用不满足：{problem}。因此该范围的随机证据没有达到可接受标准。",
                    "用当前 build 和任务 seed 重新 RunToffee() 执行该范围，保留 random 标记与场景身份，"
                    "再引用新的 nodeid；阅读 guide_doc/ut_stages.md。",
                    artifact=artifact,
                    observed={"selector": label, "nodeid": node,
                              "found": case is not None,
                              "status": case.get("status") if case else None,
                              "selftest": case.get("selftest") if case else None,
                              "native": bool(case.get("native_duts")) if case else None,
                              "seed": checked["record"].get("seed") if checked else None,
                              "declared_native_seed": case.get("declared_native_seed") if case else None},
                    expected={"case": "当前同 seed、非 selftest、带 native DUT 的随机用例"},
                )
            run = checked["record"]["run"]
            if "run" in entry and entry["run"] != run:
                return ctx.failure(
                    "UT_RANDOM_RUN_MISMATCH",
                    "引用的随机节点不属于审阅记录中声明的 run；跨 run 引用会让策略与执行证据错配。",
                    "使用被引用随机节点所属的 run，或在审阅使用多个 run 时省略 run。",
                    artifact=artifact, observed={"recorded_run": entry["run"], "node_run": run, "nodeid": node,
                                                 "seed": checked["record"].get("seed")},
                    expected={"run": "被引用节点的 run，或多 run 时省略"},
                )
            _, cases = cases_by_run.setdefault(run, (checked, {}))
            cases[node] = case
            signature = ("tested", node)
        else:
            return ctx.failure(
                "UT_RANDOM_STRATEGY_INVALID",
                f"随机策略 {label} 的处置未知：{status!r}；只有 tested 或 not-applicable 能被接受。",
                "使用 status=tested 加当前 nodeid，或 status=not-applicable 加理由。",
                artifact=artifact, observed={"selector": label, "status": status},
                expected={"status": ["tested", "not-applicable"]},
            )
        if kind == "scenario":
            explicit_covered.update(matched)
        else:
            if status == "tested":
                tested_groups.append((label, matched, node, checked, case))
            for sc in matched:
                prev = group_assignments.setdefault(sc, (label, signature))
                if prev[0] == "CONFLICT":
                    continue
                if prev[1] != signature:
                    # Explicit scenario entries may resolve an overlap below.
                    group_assignments[sc] = ("CONFLICT", (prev[0], label))

    conflicts = sorted(sc for sc, (src, _) in group_assignments.items()
                       if src == "CONFLICT" and sc not in explicit_covered)
    if conflicts:
        return ctx.failure(
            "UT_RANDOM_STRATEGY_CONFLICT",
            f"以下场景被多个分组策略覆盖且结论不一致：{conflicts[:12]}。",
            "为冲突场景补充显式 scenario 条目裁定，或统一相关分组的处置与 nodeid。",
            artifact=artifact, observed={"conflicts": conflicts[:12]},
        )
    covered = explicit_covered | set(group_assignments)
    missing = sorted(set(ctx.scenarios) - covered)
    if missing:
        return ctx.failure(
            "UT_RANDOM_STRATEGY_INCOMPLETE",
            f"随机审阅尚未覆盖以下已声明场景：{missing[:12]}。",
            "为剩余场景补充 scenario 或 operation/hazard/tier 分组策略。",
            artifact=artifact,
            observed={"missing_scenarios": missing[:12], "strategies": len(strategies), "scenarios": len(ctx.scenarios)},
            expected={"strategies": "覆盖全部已声明场景"},
        )

    for label, matched, node, checked, case in tested_groups:
        remaining = matched - explicit_covered
        if not remaining or remaining == matched:
            continue
        problem = _random_case_problem(ctx, remaining, checked, case, label)
        if problem:
            return ctx.failure(
                "UT_RANDOM_EVIDENCE_INVALID",
                f"显式 scenario 覆盖了分组 {label} 的部分场景后，剩余场景 {sorted(remaining)[:6]} "
                f"不再被所引用的随机节点覆盖：{problem}。",
                "为剩余场景补充覆盖它们的随机 nodeid，或拆出显式 scenario 策略后再 Check。",
                artifact=artifact,
                observed={"selector": label, "nodeid": node, "remaining_scenarios": sorted(remaining)[:12]},
                expected={"case": "当前同 seed、非 selftest、带 native DUT 且覆盖剩余场景的随机用例"},
            )

    all_nodes = {node: case for _, cases in cases_by_run.values() for node, case in cases.items()}
    vacuous = non_verifying_cases(ctx.workspace, ctx.project, all_nodes)
    if vacuous:
        return ctx.failure(
            'UT_RANDOM_EVIDENCE_INVALID', f'空体、常量断言或仅失败占位不能作为随机验证结果：{vacuous[0]}。',
            '实现随机激励和独立比较，用同一 seed 重跑列出的节点后再 Check。',
            artifact=artifact, observed={'vacuous_nodes': vacuous[:12], 'vacuous_total': len(vacuous)})
    weak = weak_assertion_cases(ctx.workspace, ctx.project, all_nodes, blocking_only=True)
    if weak:
        first_node, first_hits = next(iter(weak.items()))
        return ctx.failure(
            'UT_RANDOM_EVIDENCE_INVALID',
            f'随机用例存在永真、自比较、恒真契约或静默吞错断言：{first_node}（{first_hits[0]["kind"]}，'
            f'{first_hits[0]["source"]}）：{first_hits[0]["message"]}',
            '修复列出的弱断言，用同一 seed 重跑列出的节点后再 Check。',
            artifact=artifact,
            observed={'weak_assertions': {k: v[:4] for k, v in list(weak.items())[:12]}, 'weak_total': len(weak)})
    for checked, cases in cases_by_run.values():
        if error := rtl_failure_problem(ctx, checked, cases):
            return ctx.failure(
                "UT_RANDOM_EVIDENCE_INVALID",
                error,
                "修复引用的随机失败证据后 Check；阅读 guide_doc/ut_results.md 和 guide_doc/ut_stages.md。",
                artifact=artifact, observed=run_observation(checked, cases),
                expected={"failure": "当前已归因的 RTL 失败，或无失败信用的 PASS"},
            )
    warn_map = weak_assertion_cases(ctx.workspace, ctx.project, all_nodes, blocking_only=False)
    warnings = {k: [i for i in v if not i["blocking"]] for k, v in warn_map.items()}
    warnings = {k: v[:6] for k, v in warnings.items() if v}
    extra = {'assertion_warnings': {k: v for k, v in list(warnings.items())[:12]},
             'assertion_warnings_total': len(warnings)} if warnings else {}
    return ctx.success(runs=sorted(cases_by_run), strategies=len(strategies),
                       tested=sum(len(cases) for _, cases in cases_by_run.values()), **extra)

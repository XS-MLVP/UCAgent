"""Accept one random strategy per declared scenario: a justified exemption or a verified run.

The recorded seed must match the case declaration; neither alone proves the native DUT used it.
An executed FAIL needs the same RTL attribution as an API test and retains its FAIL verdict.
"""

from ...simulation.build_receipts import identities_match_run, package_native_identities, selected_wrapper
from ...workspace.paths import review_source
from ...workspace.testbench_analysis import non_verifying_cases
from .execution import current_case_nodes, rtl_failure_problem, run_observation


def _random_case_problem(ctx, scenario, checked, case):
    """Describe why one random strategy's cited node is not current evidence, or return None."""
    if case is None or checked is None:
        return ("该 nodeid 不在当前结果中（可能已过期、来自其他 run 或未执行）")
    if case.get("selftest") is not False:
        return "该用例被标记为 selftest，不能提供功能随机证据"
    if scenario not in (case.get("scenarios") or ()):
        return f"该用例没有声明场景 {scenario}"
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
    """Count every declared scenario once: not-applicable with a reason, or tested on an exact node.

    First validate the review and its scenario coverage. Then verify each cited execution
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

    # Count and membership together require exactly one strategy per declared scenario.
    strategies = entry.get("strategies")
    if (not isinstance(strategies, list) or len(strategies) != len(ctx.scenarios)
            or {row.get("scenario") for row in strategies if isinstance(row, dict)} != set(ctx.scenarios)):
        return ctx.failure(
            "UT_RANDOM_STRATEGY_INCOMPLETE",
            "随机审阅必须为每个已声明场景给出且仅给出一条策略；当前策略数量或场景集合不一致，"
            "会遗漏或有重复地覆盖场景。",
            "为每个场景添加一条 tested 或有理由的 not-applicable 记录，并保持场景唯一。",
            artifact=artifact,
            observed={"strategies": len(strategies) if isinstance(strategies, list) else None,
                      "scenarios": len(ctx.scenarios)},
            expected={"strategies": "每个已声明场景恰好一条记录"},
        )
    # An exemption needs a written reason; its technical merits are a review judgment.
    recorded = current_case_nodes(ctx)
    cases_by_run = {}
    for row in strategies:
        scenario, status = row.get("scenario"), row.get("status")
        if status == "not-applicable":
            if not isinstance(row.get("reason"), str) or not row["reason"].strip():
                return ctx.failure(
                    "UT_RANDOM_NOT_APPLICABLE_UNJUSTIFIED",
                    f"场景 {scenario} 声称随机测试不适用，但没有给出理由；无理由的豁免会绕过该场景的随机验证目标。",
                    "说明随机激励为何不能为该场景增加验证，或引用一个当前 tested node。",
                    artifact=artifact, observed={"scenario": scenario},
                    expected={"reason": "该场景输入域或 oracle 的具体限制"},
                )
            continue
        if status != "tested":
            return ctx.failure(
                "UT_RANDOM_STRATEGY_INVALID",
                f"场景 {scenario} 的随机测试处置未知：{status!r}；只有 tested 或 not-applicable 能被接受。",
                "使用 status=tested 加当前 nodeid，或 status=not-applicable 加理由。",
                artifact=artifact, observed={"scenario": scenario, "status": status},
                expected={"status": ["tested", "not-applicable"]},
            )
        node = row.get("nodeid")
        if not isinstance(node, str) or not node:
            return ctx.failure(
                "UT_RANDOM_STRATEGY_INVALID",
                f"场景 {scenario} 没有精确的 tested nodeid；没有节点身份就无法核对当前执行证据。",
                "引用 RunToffee 为该场景产生的精确当前 nodeid。",
                artifact=artifact, observed={"scenario": scenario},
                expected={"nodeid": "精确的当前 pytest 节点身份"},
            )
        checked, case = recorded.get(node, (None, None))
        problem = _random_case_problem(ctx, scenario, checked, case)
        if problem:
            return ctx.failure(
                "UT_RANDOM_EVIDENCE_INVALID",
                f"场景 {scenario} 需要当前同 seed、原生注册的真实 DUT PASS 或已归因的 RTL FAIL；"
                f"当前引用不满足：{problem}。因此该场景的随机证据没有达到可接受标准。",
                "用当前 build 和任务 seed 重新 RunToffee() 执行该场景，保留 random 标记与场景身份，"
                "再引用新的 nodeid；阅读 guide_doc/ut_stages.md。",
                artifact=artifact,
                observed={"scenario": scenario, "nodeid": node,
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

    vacuous = non_verifying_cases(ctx.workspace, ctx.project,
                                  (node for _, cases in cases_by_run.values() for node in cases))
    if vacuous:
        return ctx.failure(
            'UT_RANDOM_EVIDENCE_INVALID', f'空体、常量断言或仅失败占位不能作为随机验证结果：{vacuous[0]}。',
            '实现随机激励和独立比较，用同一 seed 重跑列出的节点后再 Check。',
            artifact=artifact, observed={'vacuous_nodes': vacuous[:12], 'vacuous_total': len(vacuous)})
    for checked, cases in cases_by_run.values():
        if error := rtl_failure_problem(ctx, checked, cases):
            return ctx.failure(
                "UT_RANDOM_EVIDENCE_INVALID",
                error,
                "修复引用的随机失败证据后 Check；阅读 guide_doc/ut_results.md 和 guide_doc/ut_stages.md。",
                artifact=artifact, observed=run_observation(checked, cases),
                expected={"failure": "当前已归因的 RTL 失败，或无失败信用的 PASS"},
            )
    return ctx.success(runs=sorted(cases_by_run), strategies=len(strategies),
                       tested=sum(len(cases) for _, cases in cases_by_run.values()))

"""Check native coverage without confusing stale records with uncovered behavior."""

from ...simulation.pytest_runner import RunNotApplicable, RunSourceStale, current_run
from ..results import failure


def _failure(kind, error, action, *, artifact=None, **observed):
    """Return the bounded repair contract shared by coverage and handoff checks."""
    return failure("line_coverage", "UT_STAGE_EVIDENCE_MISSING", error, action,
                   issue_kind=kind, observed=observed, artifact=artifact)


def check(workspace, dut, project, *, thresholds=None, seed=None):
    """Read only current evidence and return one bounded, actionable diagnosis."""
    from ...simulation.native_coverage import coverage_data

    index = f"{project}/results/{dut}-runs.json"
    try:
        checked = current_run(workspace, project, dut, full=True, seed=seed)
        data = coverage_data(workspace, project, dut, checked, thresholds=thresholds, line_coverage_required=True)
    except RunSourceStale as error:
        return _failure(
            "run_required",
            f"当前全量运行已对不上现有输入：{len(error.changed)} 个输入在运行后发生变化，"
            "这份回执不能再作为本阶段的原生计数依据。",
            "先核对列出的输入变更。把 run ID 和观察写进 docs/reviews（规格改动写进 docs/spec），"
            "改完后用 RunToffee() 取得当前全量，再只更新审阅；定向对比可选，不需要先有被接受的基线审阅。",
            artifact=index,
            changed_inputs=list(error.changed[:12]), changed_total=len(error.changed))
    except RunNotApplicable as error:
        return _failure(
            "run_required",
            "当前没有可用于本阶段的全量运行：它不满足此次任务的 seed、构建或完整选择条件，"
            f"无法据此核对原生计数。（{str(error)[:600]}）",
            "确认任务 seed 和构建后，用 RunToffee() 取得当前全量证据；"
            "不需要先有被接受的基线审阅或 coverage_batch，取得后再复核这次运行。",
            artifact=index, detail=str(error)[:600])
    except FileNotFoundError as error:
        return _failure(
            "run_required",
            f"找不到当前全量的索引或运行记录（{error.filename or index}），"
            "没有可复用的当前证据，本阶段无法核对原生计数与审阅。",
            "用 RunToffee() 取得当前全量证据，或复用一份适用的完整运行，再复核它；"
            "不需要先有被接受的基线审阅或 coverage_batch。",
            artifact=str(error.filename or index))
    except (ValueError, KeyError, TypeError, OSError) as error:
        return _failure(
            "run_invalid",
            f"当前运行证据与登记记录不一致，无法作为本阶段依据：{str(error)[:900]}",
            "先核对列出的回执或工件再决定是否重跑，保留失败的证据；"
            "不要用改动过的计数或另一份运行代替实际零点。")
    return check_review(checked["record"]["run"], data["review"], targets=data.get("targets"))


def check_review(run, review, *, targets=None):
    """Give the stage and handoff the same diagnosis for a validated coverage review."""
    if review["state"] == "complete":
        return {"ok": True, "phase": "line_coverage",
                "targets": targets or {},
                "note": "结构证据已核对；这道门通过不代表行为一定正确。"}
    kind = review.get("issue_kind", "review_invalid")
    actions = {
        'run_required': '启用原生行覆盖后调用 RunToffee() 取得新的完整运行，再按实际计数审阅。',
        "review_missing": "在当前允许的审阅文档中为这次运行补写 line_coverage 审阅，沿用登记回执里的计数；"
                          "缺少逐零点处置，本阶段无法确认哪些未命中仍需补测。",
        "review_stale": "先用本次运行的实际零点对照现有审阅，把本次 run ID 和处置更新到审阅文档，"
                        "不要改登记回执；这只是文档修订，不需要重跑。",
        "selector_mismatch": "用 CoverageInfo 针对当前构建重新解析被点名的选择器；"
                             "只有当某条路径唯一对应同一批零点时才改路径，否则按实际零点修正 metric/build/source/line/point。",
        "review_incomplete": "分批审阅剩余的零点组，逐组给出 gap、justified 或 optional 和独立理由；"
                             "仍无依据的组保留为 gap，不能省略或凭计数直接标成已覆盖。",
        "coverage_gaps": "用 CoverageInfo 定位可处理的未命中点并核对未达目标，用精确用例验证行为；"
                         "需要新的全量证据时仍可调用 RunToffee()，Verilator 还支持定向增量。",
        "coverage_metric_not_collected": "先核对已登记原生构建的指标采集设置，再调用 RunToffee() 补齐缺失计数；"
                                         "覆盖目标未达到也可以先跑全量，若所需采集确实无法提供，请升级给环境维护者。",
    }
    result = _failure(kind, review.get("error", "原生覆盖仍有未处理的必验缺口"),
                      actions.get(kind, "先按列出的字段或来源修正审阅，保留当前计数；不要用改动过的计数代替实际零点。"),
                      run=run, unreviewed=review.get("unreviewed_by_metric", {}),
                      gap_points=review.get("gap_points"), gap_groups=len(review.get("gaps", ())),
                      targets=targets or {})
    where = review.get("location")
    if where:
        result["location"] = where
    return result


def line_coverage(ctx):
    """Run the native coverage gate for one integration context with its resolved policy."""
    if ctx.line_coverage_required is False:
        return ctx.success(required=False, state='not_required')
    return check(ctx.workspace, ctx.dut, ctx.project, thresholds=ctx.thresholds, seed=ctx.seed)

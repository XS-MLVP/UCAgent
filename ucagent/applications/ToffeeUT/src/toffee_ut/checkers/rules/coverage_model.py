"""Check functional coverage definitions and sampling, then compare the full run with its goals."""

from pathlib import Path

from ...workspace.specifications import coverage_targets, matrix_cells
from ...workspace.testbench_analysis import collect_test_files, collected_scenarios, coverage_implementation
from ..results import failure


_MODEL_GUIDE = "guide_doc/ut_coverage.md"


def _model_artifact(ctx):
    """Name the declared coverage-model location without assuming a single file layout."""
    path = ctx.root / ctx.layout["bench"]
    if (path / "coverage").exists():
        return f"{ctx.project}/{ctx.layout['bench']}/coverage"
    return f"{ctx.project}/{ctx.layout['bench']}/coverage.py"


def coverage_batch_items(ctx, *, model=None):
    """Reconcile the design checkpoint IDs (and optional hazards) with declarations."""
    cells = matrix_cells(ctx.root, ctx.dut, ctx.scenarios, ctx.design, plan=ctx.verification_optional)
    source = {row['checkpoint'] for row in cells.values()}
    required = coverage_targets(cells, ctx.requirements)
    if model is None:
        model = coverage_implementation(ctx.layout, check_sampling=False)
    # An explicit scope disposition completes the definition review, never a runtime hit.
    missing = required - model['checkpoints']
    from ...workspace.specifications import HAZARD_EXCLUDED_STATUSES

    hazards = ctx.design.get("hazards")
    hazard_ids = ({row["id"] for row in hazards
                   if isinstance(row, dict) and isinstance(row.get("id"), str)
                   and row.get("status") not in HAZARD_EXCLUDED_STATUSES}
                  if isinstance(hazards, list) else set())
    required_hazards = set()
    if hazard_ids:
        for row in cells.values():
            if row["status"] == "planned" and ctx.requirements[row["requirement"]]["basis"] == "confirmed":
                for hz in row.get("hazards") or ():
                    if hz in hazard_ids:
                        required_hazards.add(hz)
    covered_hazards = set()
    for hz in required_hazards:
        if hz in model["checkpoints"]:
            covered_hazards.add(hz)
            continue
        if any(hz in (row.get("hazards") or ()) and row["checkpoint"] in model["checkpoints"]
               for row in cells.values()):
            covered_hazards.add(hz)
    return {"source": sorted(source), "generated": sorted(source - missing),
            "missing": sorted(missing), "unknown": sorted(model['checkpoints'] - source - hazard_ids),
            "required_hazards": sorted(required_hazards),
            "missing_hazards": sorted(required_hazards - covered_hazards),
            "artifact": _model_artifact(ctx)}


def coverage_groups(ctx):
    """Require valid behavior groups and an implemented Toffee coverage group model."""
    base = ctx.audit("groups")
    if not base.get("ok"):
        return {**base, "phase": ctx.phase}
    model = coverage_implementation(ctx.layout, check_sampling=False)
    if not model["groups"]:
        artifact = _model_artifact(ctx)
        return ctx.failure("UT_COVERAGE_GROUPS_MISSING",
                           "DUT 验证模型里没有真正声明的 Toffee 覆盖组；只有类型注解或名称引用不算定义。",
                           f"在 {artifact} 中用 CoverGroupDef(...) 或 CoverGroup/SignalCoverGroup 的声明式覆盖类"
                           f"定义覆盖组，然后重新 Check。需要格式说明时阅读 {_MODEL_GUIDE}。",
                           artifact=artifact, observed={"groups": False},
                           expected={"groups": "一个实际构造的 CoverGroupDef 或声明式覆盖类"})
    return ctx.success(groups=len(ctx.design["behavior_groups"]), model=_model_artifact(ctx))


def coverage_points(ctx, *, model=None):
    """Require cover points and explicit links for confirmed planned checks."""
    base = ctx.audit("checkpoints")
    if not base.get("ok"):
        return {**base, "phase": ctx.phase}
    if model is None:
        model = coverage_implementation(ctx.layout, check_sampling=False)
    items = coverage_batch_items(ctx, model=model)
    if not model["groups"] or not model["points"]:
        missing = [name for name, present in (("groups", model["groups"]), ("points", model["points"]))
                   if not present]
        return ctx.failure("UT_COVERAGE_POINTS_MISSING",
                           f"DUT 覆盖模型缺少实际声明的部分：{', '.join(missing)}；只有注解或名称引用不算定义。",
                           f"在 {items['artifact']} 中用 CoverPointDef/Bin 或声明式覆盖点类补齐，"
                           f"然后重新 Check。需要格式说明时阅读 {_MODEL_GUIDE}。",
                           artifact=items["artifact"], observed={"missing": missing},
                           expected={"points": "一个实际构造的 CoverPointDef 或声明式覆盖点类"})
    if items["missing"] or items['unknown']:
        return ctx.failure("UT_COVERAGE_CHECKPOINTS_MISSING",
                           f"缺少覆盖关联的 CK：{items['missing'][:12]}；未声明的 CK：{items['unknown'][:12]}。",
                           f"按 {_MODEL_GUIDE} 在对应点或交叉的 description 开头用 [CK-A, CK-B] 声明实际 ID，再 Check。",
                           artifact=items["artifact"],
                           observed={"missing_checkpoints": items["missing"][:12], "missing_total": len(items["missing"]),
                                     "unknown_checkpoints": items['unknown'][:12], "declared_checkpoints": len(items["source"])},
                           expected={"checkpoint_links": "已确认且有 planned 单元的 CK 需显式关联正式覆盖点或交叉"})
    if items["missing_hazards"]:
        return ctx.failure("UT_COVERAGE_HAZARDS_MISSING",
                           f"以下已确认并发/例外项（hazards）缺少关联覆盖定义：{items['missing_hazards'][:12]}。",
                           f"按 {_MODEL_GUIDE} 在对应覆盖点或交叉的 description 开头声明 [CK-...] 或 [HZ-...]，再 Check。",
                           artifact=items["artifact"],
                           observed={"missing_hazards": items["missing_hazards"][:12]})
    extras = {"hazards": len(items["required_hazards"])} if items["required_hazards"] else {}
    return ctx.success(checkpoints=len(items["source"]), model=items["artifact"], **extras)


def coverage_checks(ctx):
    """Apply the same definition check after the batch has reconciled its CK list."""
    return coverage_points(ctx)


def coverage_integration(ctx):
    """Answer the parent question: definitions exist and one sampling entry is statically tied to them."""
    model = coverage_implementation(ctx.layout)
    definitions = coverage_points(ctx, model=model)
    if not definitions["ok"]:
        return definitions
    sampling = model["sampling_state"]
    if sampling == "confirmed":
        return {**definitions, "wired": True, "sampling": sampling}
    if sampling == "declared":
        return {**definitions, "wired": True, "sampling": sampling,
                "unconfirmed": model["unconfirmed"],
                "sampling_note": "静态只看到采样接口，需在后续当前运行中核对实际命中；本阶段不宣称已采样。"}
    return ctx.failure("UT_COVERAGE_SAMPLING_UNWIRED",
                       "静态检查没有发现接到覆盖组上的采样入口：没有同一个覆盖组既完成 bind 又登记到 "
                       "Execution(coverage=[...])，也没有在该覆盖组上做手工或回调采样。",
                       "把同一个覆盖组实例用 bind(trigger=..., fields=...) 或 bind(pins=..., sample=...) 绑定后交给 "
                       "Execution(coverage=[...])；或在真实事务消费路径对该覆盖组调用 sample()。然后重新 Check。"
                       f"需要格式说明时阅读 {_MODEL_GUIDE}。",
                       artifact=definitions["model"], observed={"wired": False, "sampling": "missing"},
                       expected={"sampling_entry": "同一个覆盖组完成绑定和执行登记，或手工/回调采样"})


def refine_tests(ctx):
    """Require current functional-coverage targets and a source-linked refinement review."""
    from ...workspace.specifications import REVIEW_KEYS_WITH_RUN, read_spec
    from ...verification_report.summary import delivery_data
    from ...workspace.paths import review_source

    base = ctx.audit("tests")
    if not base.get("ok"):
        return {**base, "phase": ctx.phase}
    tests = collect_test_files(ctx.root, ctx.layout["tests"])
    names = {name for path in tests for name in collected_scenarios(path, project=ctx.root)}
    data = delivery_data(ctx.workspace, ctx.dut, ctx.project, seed=ctx.seed)
    # A collection hook may assign scenario membership at runtime; the recorded functional
    # nodeids are the authority, while the literal scan keeps the no-run check usable.
    executed = {name for name, row in data["scenarios"].items() if row["nodeids"]}
    missing = sorted({name for name, row in ctx.scenarios.items() if row.get("status") == "active"}
                     - names - executed)
    if missing:
        return ctx.failure("UT_REFINE_SCENARIOS_MISSING",
                           "以下 active 场景既没有可静态确认的测试模板，也没有当前执行节点："
                           + ", ".join(missing[:12])
                           + "。未覆盖场景无法证明其断言与完成义务已被实现，因此不满足补测目标。",
                           "为缺失场景添加真实测试入口（包括可静态确定的 pytest.param(marks=...)），"
                           "并用 RunToffee() 在当前 run 上执行后 Check；阅读 guide_doc/ut_results.md。",
                           observed={"missing_scenarios": missing[:12], "missing_total": len(missing),
                                     "run": data["run"], "seed": data["requested_seed"]},
                           expected={"scenarios": "每个 active 场景至少有一个字面模板或当前执行节点"})
    unregistered = [node for node, case in data["case_details"].items()
                    if not case["selftest"] and not case["native_duts"]]
    problems = [name for name, failed in (
        ("full_selection", not data["full_selection"]),
        ("missing_scenarios", bool(data["missing_scenarios"])),
        ("unregistered_cases", bool(data["unregistered_cases"])),
        ("unregistered_active_cases", bool(unregistered))) if failed]
    missing_cells = [gap['id'] for gap in data['matrix_gaps'] if gap['status'] == 'planned']
    if problems or missing_cells:
        return ctx.failure("UT_REFINE_RUN_INCOMPLETE",
                           "补测要求 current full selection、全部 active 场景与已注册原生 DUT 的执行证据；"
                           "以下条件未满足，当前结果不能证明覆盖闭环。",
                           "按 guide_doc/ut_contracts.md 核对原生注册和矩阵 id 对应的 ut_check，再用 RunToffee() 复跑全量。",
                           artifact=f"{ctx.project}/{data['run']}/manifest.json",
                           observed={"run": data["run"], "seed": data["requested_seed"],
                                      "problems": problems,
                                      "missing_cells": missing_cells[:12],
                                     "missing_scenarios": data["missing_scenarios"][:12],
                                     "unregistered_nodes": unregistered[:12]},
                           expected={"run": "当前同 seed 全量运行且每个 active 场景都有原生执行"})
    blocker = functional_coverage_blocker(data, ctx.project, ctx.phase)
    if blocker is not None:
        return blocker
    review_path = ctx.root / f"docs/reviews/{ctx.dut}-stage-evidence.md"
    artifact = f"{ctx.project}/docs/reviews/{ctx.dut}-stage-evidence.md"
    if not review_path.is_file():
        return ctx.failure("UT_REFINE_REVIEW_MISSING",
                           "缺少针对当前 run 的 refine_tests 审阅；没有审阅记录就无法证明断言与完成义务"
                           "已被实际复核，不满足补测阶段的证据目标。",
                           "在 stage evidence 审阅中记录当前 run、source、observation 与 next_action 后 Check。",
                           artifact=artifact, observed={"run": data["run"], "seed": data["requested_seed"]})
    review = read_spec(review_path, "stage_evidence", ctx.dut)
    reviews = review.get("reviews")
    entry = reviews.get(ctx.phase) if isinstance(reviews, dict) else None
    if not isinstance(entry, dict) or entry.get("run") != data["run"]:
        return ctx.failure("UT_REFINE_REVIEW_STALE",
                           "refine_tests 审阅未指向当前 run；旧 run 的审阅不能证明当前结果已被复核。",
                           "按当前 run 更新 run、source、observation 与 next_action 后 Check。",
                           artifact=artifact,
                           observed={"run": data["run"], "seed": data["requested_seed"],
                                     "recorded_run": entry.get("run") if isinstance(entry, dict) else None})
    if extra := entry.keys() - REVIEW_KEYS_WITH_RUN:
        return ctx.failure("UT_REFINE_REVIEW_INVALID",
                           "refine_tests 只接受 run、source、observation、next_action；"
                           "不支持的字段不会被解析，可能掩盖应写入正式字段的证据。",
                           "移除不支持的键，并保留当前 run 的 source、observation、next_action 后 Check。",
                           artifact=artifact,
                           observed={"fields": sorted(extra), "seed": data["requested_seed"]})
    if any(not isinstance(entry.get(field), str) or not entry[field].strip()
           for field in ('observation', 'next_action')):
        return ctx.failure("UT_REFINE_REVIEW_INVALID",
                           "审阅必须实际描述复核过的断言与完成义务，不能只写标签；"
                           "observation 与 next_action 需要非空内容。",
                           "在 observation 中说明已检查的断言和完成义务，并给出 next_action 后 Check。",
                           artifact=artifact, observed={"run": data["run"], "seed": data["requested_seed"]})
    review_source(ctx.workspace, review_path, entry.get("source"))
    return ctx.success(run=data["run"], coverage=data["functional_coverage"].get("coverage"), review=artifact)


def functional_coverage_blocker(data, project, phase):
    """Block advancement on the same current functional coverage used by the report."""
    coverage = data["functional_coverage"]
    if coverage["covered"]:
        return None
    groups = coverage["groups"]
    unmet = [group for group in groups if not group["covered"]]
    state = coverage.get("state")
    missing = coverage.get("missing_checkpoints", [])
    unknown = coverage.get('unknown_checkpoints', [])
    if state == "missing_report":
        error = "本次全量的 manifest.json 没有登记功能覆盖报告。"
        repair = "核对正式覆盖组是否参与真实 DUT 采样并发布结果。"
    elif state == "empty_report":
        error = "本次全量的功能覆盖报告没有覆盖组。"
        repair = "检查覆盖组登记、采样入口及是否误用 capture=False。"
    elif state == "group_count_mismatch":
        error = f"manifest.json 的 functional_groups 缺失或与报告中的 {len(groups)} 个覆盖组不一致。"
        repair = "保留原件，核对该轮功能覆盖的采集和汇总。"
    elif state == "invalid_collection":
        unmet = [group for group in groups if not group['collection_complete'] or group['has_illegal']]
        error = "本次全量的功能覆盖采集不完整或有非法命中，覆盖率百分比不能证明达标。"
        repair = "检查下列组的 collection_complete 和 has_illegal，定位采集中断或非法命中的条件并核对原始记录。"
    elif state == "missing_checkpoints":
        error = f"本轮无有效命中的必测 CK：{missing[:12]}；覆盖项引用了未声明的 CK：{unknown[:12]}。"
        repair = ("核对正式点或交叉的 description 开头的 [CK-A]、采样来源和有效条件。普通 bin 需达到 at_least；"
                  "指定 bin 时只认该项，weight=0 的诊断项不计。若真实缺陷阻断命中，保留原始失败和缺口。")
    else:
        error = "本次全量运行尚未达到功能覆盖率目标，未覆盖的分组不能作为通过依据。"
        repair = "读取本轮功能覆盖报告，修正采样位置或用合法用例补齐未覆盖的分组与取值。"
    next_action = (f"{repair}按 guide_doc/ut_coverage.md 复验受影响用例，"
                   "用 RunToffee(refresh=true) 独立执行新全量，再执行 Check。")
    return failure(phase, "UT_FUNCTIONAL_COVERAGE_INCOMPLETE", error, next_action,
                   artifact=(Path(project) / data["run"] / "manifest.json").as_posix(),
                   observed={"run": data["run"], "coverage": coverage.get("coverage"),
                              "state": state, "missing_checkpoints": missing[:12], "missing_total": len(missing),
                              "unknown_checkpoints": unknown[:12],
                             "unmet_total": len(unmet),
                             "unmet_groups": [{**group, "instance": group["instance"][:160]}
                                              for group in unmet[:12]]})

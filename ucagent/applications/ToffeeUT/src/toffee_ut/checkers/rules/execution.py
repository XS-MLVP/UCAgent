"""Check selftests, API cases, templates and batches; verify RTL FAIL attribution for functional tests."""

from itertools import islice
from pathlib import Path

from ...simulation.build_receipts import identities_match_run, selected_wrapper
from ...workspace.specifications import compared_cells, matrix_cells
from ...workspace.testbench_analysis import (
    collect_test_files,
    collected_scenarios,
    non_verifying_cases,
    non_verifying_tests,
)
from ...simulation.pytest_runner import current_case_runs
from ..results import CONTRACT_ERRORS


_ENVIRONMENT_GUIDE = "guide_doc/ut_environment.md"
_RESULTS_GUIDE = "guide_doc/ut_results.md"
_API_GUIDE = "guide_doc/ut_basic_api.md"


def _matching_cases(ctx, *, role, selftest, exclusions=None, unavailable=None):
    """Match both role and population, keeping excluded cases out of acceptance."""
    matched = []
    unresolved = []
    for checked, cases in current_case_runs(ctx.workspace, ctx.project, ctx.dut, seed=ctx.seed,
                                            exclusions=exclusions, unresolved=unresolved):
        for node, case in cases.items():
            tagged = role in (case.get("roles") or ())
            if case.get("selftest") is selftest and tagged:
                matched.append((checked, node, case))
            elif exclusions is not None:
                if type(case.get("selftest")) is not bool:
                    reason = "invalid_receipt"
                else:
                    reason = "selftest" if case["selftest"] else f"no_{role}_marker"
                exclusions.setdefault(reason, {"run": checked["record"]["run"], "nodeid": node})
    for entry in unresolved:
        if "roles" not in entry or (entry["selftest"] is selftest and role in entry["roles"]):
            if unavailable is None:
                raise ValueError(f"{entry['run']} 的 {role} 节点 {entry['nodeid']} 无法核验，请恢复原件或定向复跑。")
            unavailable.append({key: entry[key] for key in ("nodeid", "run", "seed", "result")})
    return matched


def _recorded_cases(ctx):
    """Yield current recorded functional cases without assuming a literal source marker."""
    for checked, batch in current_case_runs(ctx.workspace, ctx.project, ctx.dut, seed=ctx.seed):
        for node, case in batch.items():
            if case.get("selftest") is False:
                yield checked, node, case


def current_case_nodes(ctx):
    """Index all current recorded cases by their full pytest node ID, using this task's seed."""
    return {node: (checked, case)
            for checked, cases in current_case_runs(ctx.workspace, ctx.project, ctx.dut, seed=ctx.seed)
            for node, case in cases.items()}


def _selftest_gate(ctx, *, role, subject, guide, matched=None):
    """Require a current, executed and non-vacuous PASS for every matching selftest."""
    if matched is None:
        matched = _matching_cases(ctx, role=role, selftest=True)
    if not matched:
        return ctx.failure(
            f"UT_{role.upper()}_SELFTEST_MISSING",
            f"没有与本阶段 {role} 证据角色关联的当前 {subject} 自检；仅有角色标记、场景声明或其他阶段的旧结果，"
            f"都不能证明本阶段自检真的执行过，因此不满足“当前自检通过”的推进目标。",
            f"为该 {subject} 自检同时添加 @pytest.mark.selftest 与 @pytest.mark.{role}，"
            f"用 RunToffee(targets=[...]) 执行它的节点后重新 Check；阅读 {guide}。",
            observed={"role": role, "matching_cases": 0},
            expected={"selftest": True, "role": role, "status": "PASS"},
        )
    failing = [(node, case.get("status")) for _, node, case in matched if case.get("status") != "PASS"]
    if failing:
        return ctx.failure(
            f"UT_{role.upper()}_SELFTEST_FAILED",
            f"本阶段要求每个 {role} 角色的当前 {subject} 自检都真实 PASS；列出的节点仍非 PASS，"
            f"说明环境或自检尚未修复，不能把失败或未执行状态记为阶段完成。",
            f"修复所列 {role} 节点的环境或自检后，用 RunToffee(targets=[...]) 重跑这些节点再 Check；阅读 {guide}。",
            observed={"failing": [{"nodeid": node, "status": status} for node, status in failing[:12]],
                      "failing_total": len(failing)},
            expected={"status": "每个当前同角色 selftest 均为 PASS"},
        )
    vacuous = non_verifying_cases(ctx.workspace, ctx.project,
                                  {node: case for _, node, case in matched})
    if vacuous:
        return ctx.failure(
            f"UT_{role.upper()}_SELFTEST_VACUOUS",
            f"通过的自检不能依赖空体或仅常量比较：{vacuous[0]}。这种函数体没有真实激励和独立检查，"
            f"无法证明环境/模型/Mock 可用，不符合本阶段的自检目标。",
            f"在列出的自检中实现真实激励、独立检查和完成义务，再用 RunToffee(targets=[...]) 重跑；阅读 {guide}。",
            observed={"vacuous_nodes": vacuous[:12], "vacuous_total": len(vacuous)},
            expected={"body": "已执行的 fixture 或真实比较，而不是占位或常量断言"},
        )
    return ctx.success(role=role, cases=len(matched))


def env_selftest(ctx):
    """Require the current environment selftests to PASS."""
    return _selftest_gate(ctx, role="envcheck", subject="environment", guide=_ENVIRONMENT_GUIDE)


def mock_tests(ctx):
    """Require every current Mock component selftest to PASS."""
    return _selftest_gate(ctx, role="mockcheck", subject="Mock component", guide=_ENVIRONMENT_GUIDE)


def model_fixture(ctx):
    """Require every current reference-model selftest to PASS without hiding a failure."""
    return _selftest_gate(ctx, role="modelcheck", subject="reference-model", guide=_ENVIRONMENT_GUIDE)


def _case_state(ctx):
    """Read active test entries and current functional cases, excluding known empty bodies."""
    tests = collect_test_files(ctx.root, ctx.layout["tests"])
    names = {name for path in tests for name in collected_scenarios(path, project=ctx.root)}
    empty = {(path.relative_to(ctx.root).as_posix(), name)
             for path in tests
             for name in non_verifying_tests(path, project=ctx.root)}
    cases = {}
    for checked, node, case in _recorded_cases(ctx):
        filename, _, identity = node.partition("::")
        if (filename, identity.split("[", 1)[0]) in empty:
            continue
        cases[node] = (checked, case)
    return names, cases


def case_batch_items(ctx, *, cases=None, missing_cells=None):
    """Batch active scenarios, collecting missing cell IDs for targeted feedback when requested."""
    if cases is None:
        _, cases = _case_state(ctx)
    wrapper = selected_wrapper(ctx.layout)
    cells = matrix_cells(ctx.root, ctx.dut, ctx.scenarios, ctx.design)
    active = {name for name, row in ctx.scenarios.items() if row['status'] == 'active'}
    executed, compared = set(), set()
    for checked, case in cases.values():
        if (checked['record'].get('dut') == ctx.dut and case['status'] in {'PASS', 'FAIL', 'UNCERTAIN'}
                and case['phases'].get('call', {}).get('outcome') in {'passed', 'failed'}
                and identities_match_run(case.get('native_duts'), checked, wrapper)):
            executed.update(case.get('scenarios') or ())
            compared.update(compared_cells(cells, case))
    # A scenario may span several nodes. Even a gap-only active scenario still needs a native run.
    missing = {key: row['scenario'] for key, row in cells.items() if row['status'] == 'planned' and key not in compared}
    if missing_cells is not None:
        missing_cells.update(missing)
    return sorted(active), sorted((active & executed).difference(missing.values()))


def _component_link(node, component):
    """Match a component against whole underscore-delimited name suffixes, not substrings."""
    want = tuple(part for part in component.split("_") if part)
    if not want:
        return False
    path, _, identity = node.partition("::")
    names = [Path(path).stem]
    names.extend(part.split("[", 1)[0] for part in identity.split("::"))
    for name in names:
        tokens = tuple(part for part in name.split("_") if part)
        if tokens[-len(want):] == want:
            return True
        if tokens[-1:] in {("test",), ("check",)} and tokens[:-1][-len(want):] == want:
            return True
    return False


def mock_batch_items(ctx, *, matched=None):
    """Return Mock component stems and those with a current passing mockcheck selftest."""
    from ...workspace.paths import verification_sources

    source = sorted(path.stem for path in verification_sources(ctx.root, ctx.layout["bench"])
                    if "tests" not in path.relative_to(ctx.root).parts and "mock" in path.stem)
    if matched is None:
        matched = _matching_cases(ctx, role="mockcheck", selftest=True)
    completed = [name for name in source
                 if any(case.get("status") == "PASS" and _component_link(node, name) for _, node, case in matched)]
    return source, completed


def mock_batch(ctx):
    """Accept the batch only when a real Mock component and its passing selftest both exist."""
    matched = _matching_cases(ctx, role="mockcheck", selftest=True)
    source, completed = mock_batch_items(ctx, matched=matched)
    if not source:
        return ctx.failure(
            "UT_MOCK_BATCH_NO_COMPONENTS",
            "声明的 DUT testbench 下没有 Mock 组件源码；只有 mockcheck 自检、场景标记或 adapter 通过，"
            "不能证明存在真实被替代的组件，因而不满足 Mock 批次的验收目标。",
            "不需要 Mock 时禁用相应阶段；否则在 DUT 环境中加入所需的 producer/consumer 组件及其 mockcheck 自检。"
            f"阅读 {_ENVIRONMENT_GUIDE}。",
            observed={"components": 0},
            expected={"component": "名称可识别 Mock 的验证源文件"},
        )
    gate = _selftest_gate(ctx, role="mockcheck", subject="Mock component", guide=_ENVIRONMENT_GUIDE, matched=matched)
    if not gate["ok"]:
        return gate
    missing = sorted(set(source) - set(completed))
    if missing:
        return ctx.failure(
            "UT_MOCK_BATCH_INCOMPLETE",
            "以下已发现的 Mock 组件缺少各自的当前 PASS mockcheck 自检："
            + ", ".join(missing[:12])
            + "。其他组件的通过或旧的 selftest 结果不能替代该组件自身的验证，因此不满足逐组件验收目标。",
            "用 RunToffee(targets=[...]) 运行所列组件的 mockcheck 自检；节点名必须整名对应组件"
            "（例如 mock_bus -> test_mock_bus，mock_a 不能由 test_mock_ab 满足），失败时修复组件或自检。"
            f"阅读 {_ENVIRONMENT_GUIDE}。",
            observed={"missing_components": missing[:12], "missing_total": len(missing),
                      "components": len(source)},
            expected={"coverage": "每个组件名出现在一个当前 PASS 的 selftest nodeid 中"},
        )
    return ctx.success(components=len(source), cases=gate["cases"])


def templates(ctx):
    """Require one collected entry per active scenario and reject silent empty templates."""
    phase = "templates"
    base = ctx.audit("environment")
    if not base.get("ok"):
        return {**base, "phase": phase}
    tests = collect_test_files(ctx.root, ctx.layout["tests"])
    if not tests:
        return ctx.failure(
            "UT_TEMPLATE_SOURCES_MISSING",
            "声明的测试路径和 pytest 命名选项下没有 Python 测试文件；没有测试入口就无法建立场景模板，"
            "不满足模板阶段的验收目标。",
            "用项目已登记的 pytest 命名选项在测试路径下创建场景模板后重新 Check。",
            artifact=f"{ctx.project}/{ctx.layout['tests'][0]}",
            expected={"files": "至少一个被收集的测试源文件"},
        )
    names = {name for path in tests for name in collected_scenarios(path, project=ctx.root)}
    # A collection hook can assign scenario markers at runtime. With no recorded run the
    # literal declaration scan above remains the offline check; with a current recorded
    # run, its functional scenarios are authoritative and do not require re-running code.
    try:
        names.update(tag for _, _, case in _recorded_cases(ctx) for tag in (case.get("scenarios") or ()))
    except CONTRACT_ERRORS:
        pass
    active = {name for name, row in ctx.scenarios.items() if row.get("status") == "active"}
    missing = sorted(active - names)
    if missing:
        return ctx.failure(
            "UT_TEMPLATE_SCENARIOS_MISSING",
            "以下 active 场景既没有可静态确认的场景声明，也没有当前节点可证其测试入口："
            + ", ".join(missing[:12])
            + "。缺少入口就无法承载该场景的刺激、预期和完成条件，因此不满足模板目标。",
            "为缺失场景添加真实场景标记（包括可静态确定的 pytest.param(marks=pytest.mark.scenario(...))），"
            "并保留显式失败占位或实现真实验证体；若由 collection hook 动态赋标，先用当前收集/执行产生节点证据，"
            "再 Check。",
            observed={"missing_scenarios": missing[:12], "missing_total": len(missing)},
            expected={"scenario_markers": "每个 active 场景至少有一个字面声明或当前节点"},
        )
    silent = []
    for path in tests:
        for name, line in non_verifying_tests(path, project=ctx.root, allow_failure_only=True).items():
            silent.append(f"{path.relative_to(ctx.root).as_posix()}::{name}:{line}")
    if silent:
        return ctx.failure(
            "UT_TEMPLATE_SILENT_EMPTY",
            f"已收集模板的函数体为空或只含常量断言：{silent[0]}。这种模板没有真实刺激与比较，"
            "会静默通过而不验证任何行为，因此不满足模板可执行性要求。",
            "实现该模板的激励与独立比较，或保留显式的 "
            "assert False, \"Not implemented\" 占位直到实现。阅读 guide_doc/ut_contracts.md。",
            artifact=silent[0].rsplit(":", 1)[0],
            observed={"silent_templates": sorted(silent)[:12], "silent_total": len(silent)},
            expected={"body": "显式失败占位或真实验证体"},
        )
    return ctx.success(scenarios=len(active), templates=len(tests))


def case_batch(ctx):
    """Require every active scenario to have current functional execution with a native DUT."""
    phase = "case_batch"
    base = ctx.audit("tests")
    if not base.get("ok"):
        return {**base, "phase": phase}
    names, cases = _case_state(ctx)
    active = {name for name, row in ctx.scenarios.items() if row['status'] == 'active'}
    # Scenario membership can be assigned by a collection hook; the current recorded case
    # already carries that runtime membership, so a missing literal entry alone is not proof.
    executed = {tag for _, case in cases.values() for tag in (case.get("scenarios") or ())}
    missing_templates = sorted(active - names - executed)
    if missing_templates:
        return ctx.failure(
            "UT_CASE_BATCH_SCENARIOS_MISSING",
            "以下 active 场景既没有可静态确认的测试入口，也没有当前可证的执行节点："
            + ", ".join(missing_templates[:12])
            + "。缺少入口就无法在本批次实现并执行该场景，因此不满足分批执行目标。",
            "实现缺失场景的测试入口，并用 RunToffee(targets=[...]) 对受影响节点执行后重新 Check。",
            observed={"missing_scenarios": missing_templates[:12],
                      "missing_total": len(missing_templates)},
            expected={"scenario_markers": "每个 active 场景至少有一个字面声明或当前节点"},
        )
    unknown = sorted(executed - ctx.scenarios.keys())
    if unknown:
        return ctx.failure(
            "UT_CASE_BATCH_UNKNOWN_SCENARIO",
            "已执行功能用例引用了未声明的场景标识：" + ", ".join(unknown[:12])
            + "。执行结果必须能回到当前验证规格中的场景，否则无法判定它验证了哪个目标。",
            "修正场景标记，或把目标场景加入验证规格，然后重跑受影响节点。",
            observed={"unknown_scenarios": unknown[:12]},
            expected={"scenario_links": "仅限验证规格中声明的场景 ID"},
        )
    wrapper = selected_wrapper(ctx.layout)
    unregistered = [node for node, (checked, case) in cases.items()
                    if checked['record'].get('dut') != ctx.dut
                    or not identities_match_run(case.get('native_duts'), checked, wrapper)]
    if unregistered:
        return ctx.failure(
            "UT_CASE_BATCH_NATIVE_MISSING",
            f"以下功能用例缺少本 DUT（{wrapper['source']}）在当前运行中的原生注册：" + ", ".join(unregistered[:12])
            + "。没有原生 DUT 身份就无法证明该结果来自本 DUT 的真实执行，不满足功能执行目标。",
            "为列出节点注册 native fixture 后重跑，并保留登记 manifest 身份。",
            observed={"unregistered_nodes": unregistered[:12], "unregistered_total": len(unregistered)},
            expected={"native_duts": "每个功能用例标识本 DUT 生成的类"},
        )
    missing_cells = {}
    _, completed = case_batch_items(ctx, cases=cases, missing_cells=missing_cells)
    missing = sorted(active.difference(completed))
    if missing:
        return ctx.failure(
            "UT_CASE_BATCH_RUN_INCOMPLETE",
            "以下 active 场景缺少本 DUT 的执行或必验项比较：" + ", ".join(missing[:12]),
            "按 guide_doc/ut_contracts.md 核对场景内的 ut_check，使用本任务种子调用 RunToffee(targets=[...]) 复跑。",
            observed={"missing_scenarios": missing[:12], "missing_total": len(missing),
                      "missing_cells": sorted(missing_cells)[:12], "missing_cells_total": len(missing_cells),
                      "seed": ctx.seed},
            expected={"execution": "每个 active 场景都有当前同 seed 的原生功能用例，且已比较其全部 planned 单元"},
        )
    return ctx.success(scenarios=len(active), cases=len(cases))


def rtl_failure_problem(ctx, checked, cases):
    """Can API or random tests use these FAILs as evidence? Return the first reason they cannot.

    Each failing call must use this DUT's build and have its own open RTL CASE for a linked
    requirement. scan_current_issues verifies the report and the cited waveform observations.
    Accepting the evidence never changes the test's recorded FAIL.
    """
    from ...failure_review.report_index import scan_current_issues

    record = checked.get("record", {})
    if record.get("dut") != ctx.dut:
        return ("当前运行属于另一个 DUT；请为本 DUT 调用 RunToffee。执行证据不能跨 DUT 复用，"
                f"当前 run={record.get('run')}，seed={record.get('seed')}。")
    failures = {node: case for node, case in cases.items() if case.get("status") == "FAIL"}
    if not failures:
        return None
    for node, case in failures.items():
        if case.get("phases", {}).get("call", {}).get("outcome") != "failed":
            return (f"功能 FAIL 必须是 call 阶段实际断言失败，当前 call 结果不是 failed：{node}；"
                    f"selftest={case.get('selftest')}，seed={record.get('seed')}。")
        scenarios = case.get("scenarios") or ()
        if not scenarios or any(tag not in ctx.scenarios for tag in scenarios):
            return (f"功能 FAIL 需要已声明的场景身份，当前为 {list(scenarios)[:12]!r}：{node}；"
                    f"seed={record.get('seed')}。")
    issues, problems = scan_current_issues(ctx.workspace, ctx.dut, ctx.project, checked,
                                           ctx.requirements, nodeids=set(failures))
    if problems:
        return "推进前修复当前失败节点的 CASE 报告：" + " | ".join(problems[:6])
    for node, case in failures.items():
        related = [issue for issue in issues if node in issue["nodeids"]]
        if any(issue["classification"] == "verification" for issue in related):
            return (f"推进前修复当前验证基础设施失败，验证侧问题不能算作 RTL FAIL：{node}；"
                    f"seed={record.get('seed')}。")
        linked = {ctx.scenarios[tag]["requirement"] for tag in case["scenarios"]}
        if not any(issue["state"] == "open" and issue["classification"] == "rtl"
                   and issue["requirement"] in linked for issue in related):
            return ("功能 FAIL 需要其已确认 requirement 的当前 open RTL issue，以及逐节点已验证的 WaveInfo 证据："
                    + node + f"；seed={record.get('seed')}。")
    return None


def run_observation(checked, cases):
    """Describe the same bounded set of run facts in API and random failure diagnostics."""
    return {'run': checked['record']['run'], 'seed': checked['record'].get('seed'),
            'nodes': [{'nodeid': node, 'status': case.get('status'), 'selftest': case.get('selftest'),
                       'native': bool(case.get('native_duts'))} for node, case in islice(cases.items(), 12)]}


def _missing_api_evidence(ctx, reasons):
    """Report observed exclusions without claiming an unrelated run was an API attempt."""
    guidance = {
        "no_run": "还没有发布运行记录",
        "incomplete": "最近一次执行未完成，先核对该次运行日志",
        "seed_mismatch": f"有运行的 seed 与任务 seed={ctx.seed} 不符",
        "dut_mismatch": "有回执属于其他 DUT",
        "runtime_changed": "Python 或 Toffee 运行环境已变化",
        "source_changed": "测试或依赖已变化",
        "build_changed": "原生构建文件已变化，先核对当前 DUT 包和构建配方",
        "invalid_receipt": "运行证据无法核验，保留原件并核对回执与用例记录",
        "selftest": "自检不能替代真实 DUT 事务",
        "no_api_marker": "有功能节点未标记 @pytest.mark.api，仅给真实基础事务添加该标记",
    }
    # The compact Check view may omit nested maps. Include locations in the message too.
    details = []
    for key, example in reasons.items():
        location = [example.get("run"), example.get("nodeid"), example.get("status")]
        if key == "source_changed":
            location.extend(example["changed"][:2])
        elif key == "seed_mismatch":
            location.append(f"seed={example['seed']}")
        where = " ".join(filter(None, location))
        details.append(guidance[key] + (f"（{where[:240]}）" if where else ""))
    return ctx.failure(
        "UT_API_TESTS_MISSING",
        "没有可验收的当前 API 用例。" + "。".join(details),
        f"按 {_API_GUIDE} 核对一个真实事务的 api 和 scenario 标记，"
        "用任务 seed 调用 RunToffee(targets=[\"项目相对路径::用例名\"]) 定向执行后再 Check。",
        observed={"matching_cases": 0, "seed": ctx.seed, "reasons": reasons},
        expected={"role": "api", "selftest": False, "status": "PASS 或严格归因的 FAIL"},
    )


def _native_comparison(checked, case, wrapper):
    """Require ordered call-phase activity bound to this case's verified DUT instance."""
    evidence = case["phases"]["call"].get("native_comparison")
    if not isinstance(evidence, dict) or set(evidence) != {"instance", "drive", "input", "sample", "output", "compare", "method"}:
        return False
    if (not all(isinstance(evidence[k], str) and evidence[k].strip() for k in ("instance", "input", "output"))
            or not all(type(evidence[k]) is int for k in ("drive", "sample", "compare"))
            or not 0 < evidence["drive"] < evidence["sample"] < evidence["compare"]
            or evidence["method"] not in ("assert", "scoreboard")):
        return False
    return identities_match_run([identity for identity in case["native_duts"]
                                 if isinstance(identity, dict) and identity.get("instance") == evidence["instance"]], checked, wrapper)


def api_tests(ctx):
    """Accept API PASS, or an RTL FAIL with the established strict attribution evidence."""
    exclusions = {}
    unavailable = []
    matched = _matching_cases(ctx, role="api", selftest=False, exclusions=exclusions, unavailable=unavailable)
    if not matched:
        return _missing_api_evidence(ctx, exclusions)
    if unavailable:
        first = unavailable[0]
        return ctx.failure(
            "UT_API_EVIDENCE_UNAVAILABLE",
            f"有 {len(unavailable)} 个当前 API 节点的执行证据无法核验，首个为 "
            f"{first['run']} 的 {first['nodeid']}（记录结果 {first['result']}）。",
            "保留运行目录，恢复原始工件或用同一 seed 调用 RunToffee(targets=[...]) 定向复跑受影响节点。"
            "无法确定全量节点时重新运行 RunToffee(refresh=true)，然后 Check。",
            observed={"unavailable": unavailable[:12], "total": len(unavailable)},
        )
    wrapper = selected_wrapper(ctx.layout)
    problems = []
    for checked, node, case in matched:
        run = checked["record"]["run"]
        status = case.get("status")
        if status not in {"PASS", "FAIL"}:
            problems.append({"nodeid": node, "run": run, "problem": "status", "observed": status})
            continue
        if case.get("phases", {}).get("call", {}).get("outcome") not in {"passed", "failed"}:
            problems.append({"nodeid": node, "run": run, "problem": "call_not_executed",
                             "observed": case.get("phases", {}).get("call", {}).get("outcome")})
            continue
        scenarios = case.get("scenarios") or ()
        if not scenarios or any(tag not in ctx.scenarios for tag in scenarios):
            problems.append({"nodeid": node, "run": run, "problem": "scenario_link",
                             "observed": list(scenarios)[:12]})
            continue
        if not identities_match_run(case.get('native_duts'), checked, wrapper):
            problems.append({"nodeid": node, "run": run, "problem": "native_build",
                             "observed": [identity.get("class") for identity in (case.get("native_duts") or ())
                                          if isinstance(identity, dict)][:12],
                             "expected": wrapper})
    if problems:
        repairs = {
            "status": "核对 setup、call 和 teardown 的首错，修复设施错误或未执行的节点。",
            "call_not_executed": "确认 fixture 正常交出环境并实际执行测试正文。",
            "scenario_link": "用 @pytest.mark.scenario 关联验证规格中已声明的场景 ID。",
            "native_build": "核对根 fixture 在复位前用 toffee_register_dut 登记的类、包路径和仿真后端与本轮构建一致。",
        }
        kinds = {item["problem"] for item in problems}
        repair = "".join(action for kind, action in repairs.items() if kind in kinds)
        return ctx.failure(
            "UT_API_TESTS_INVALID",
            f"有 {len(problems)} 个 API 节点不符合执行状态、场景或原生构建要求。"
            f"本 DUT 的包入口为 {wrapper['source']}。"
            f"首个问题为 {problems[0]['nodeid']} 的 {problems[0]['problem']}。",
            repair + f"按 {_API_GUIDE} 用 RunToffee(targets=[...]) 定向复验受影响节点后 Check。",
            observed={"problems": problems[:12], "problem_total": len(problems),
                      "seed": ctx.seed},
            expected={"case": "当前已执行且关联已声明场景与本 DUT build 的 API 用例"},
        )
    vacuous = non_verifying_cases(ctx.workspace, ctx.project,
                                  {node: case for _, node, case in matched})
    if vacuous:
        return ctx.failure(
            "UT_API_TESTS_VACUOUS",
            "通过或失败的 API 用例不能依赖空体、空泛、仅常量或仅失败占位：" + vacuous[0]
            + "。这种测试体没有真实事务与比较，不能作为 API 验证结果。",
            "在列出的 API 用例中实现真实激励、比较与完成义务，重跑后再 Check。",
            observed={"vacuous_nodes": vacuous[:12], "vacuous_total": len(vacuous)},
            expected={"body": "已执行事务与独立比较"},
        )
    if not any(ctx.scenarios[tag]["status"] == "active" for _, _, case in matched for tag in case["scenarios"]):
        return ctx.failure(
            "UT_API_ACTIVE_SCENARIO_MISSING",
            "当前 API 用例只关联了暂缓或范围外的场景，尚未验证 active 场景。",
            f"按 {_API_GUIDE} 选择一个 active 场景，执行真实事务并用 RunToffee 定向复验后 Check。",
            observed={"scenarios": sorted({tag for _, _, case in matched for tag in case["scenarios"]})[:12]},
        )
    cases_by_run = {}
    for checked, node, case in matched:
        _, cases = cases_by_run.setdefault(checked['record']['run'], (checked, {}))
        cases[node] = case
    for checked, cases in cases_by_run.values():
        if error := rtl_failure_problem(ctx, checked, cases):
            return ctx.failure(
                "UT_API_TESTS_INVALID",
                error,
                "修复列出的 API 失败证据后 Check；阅读 "
                f"{_RESULTS_GUIDE} 和 guide_doc/ut_stages.md。",
                observed=run_observation(checked, cases),
                expected={"failure": "当前已归因的 RTL 失败，或无失败信用的 PASS"},
            )
    missing = [{"nodeid": node, "run": checked["record"]["run"]} for checked, node, case in matched
               if not _native_comparison(checked, case, wrapper)]
    if missing:
        return ctx.failure(
            "UT_API_TRANSACTION_MISSING",
            f"{missing[0]['run']} 的 {missing[0]['nodeid']} 缺少同一 DUT 在测试正文中的驱动、采样和比较证据。",
            f"按 {_API_GUIDE} 驱动真实输入，采样响应并与独立预期比较，完成后用 RunToffee 定向复跑并 Check。",
            observed={"nodes": missing[:12], "total": len(missing)},
        )
    return ctx.success(cases=len(matched))

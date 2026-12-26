"""Structural checks for the DUT package, fixture, environment, API, model and reviews.

The checks read maintained source, project metadata and recorded native receipts only.
They never import, compile or execute project code. Actual sampling, cleanup and
behavior remain the responsibility of the later RunToffee and self-test stages.
"""

import ast
from pathlib import Path

from ...workspace import environment_sources
from ...workspace.dut_fixture_binding import fixture_returns_dut
from ...workspace.paths import review_source
from ...workspace.pytest_fixtures import registered_fixtures, select_dut_fixture


def _recorded_native(ctx, selected):
    """Accept recorded ownership only from the selected fixture definition, never a same-named peer."""
    from ...simulation.build_receipts import identities_match_run, package_native_identities, selected_wrapper
    from ...simulation.pytest_runner import current_case_runs

    selected_source = selected.path.resolve()
    for checked, cases in current_case_runs(ctx.workspace, ctx.project, ctx.dut, seed=ctx.seed):
        for case in cases.values():
            provenance = case.get("fixture_native")
            identities = provenance.get(selected.name) if isinstance(provenance, dict) else None
            if not isinstance(identities, list):
                continue
            definitions = case.get("fixture_definitions")
            definitions = definitions.get(selected.name) if isinstance(definitions, dict) else None
            if not isinstance(definitions, list) or not any(
                    isinstance(item, dict) and item.get("name") == selected.node.name
                    and isinstance(item.get("source"), str)
                    and Path(item["source"]).resolve() == selected_source for item in definitions):
                continue
            owned = package_native_identities(identities, ctx.root, ctx.dut)
            if owned and identities_match_run(owned, checked, selected_wrapper(ctx.layout)):
                return True
    return False


def _relative(root, path):
    """Format a bounded project-relative artifact name for diagnostics."""
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return str(path)


def wrapper(ctx):
    """Verify the native package export and the declared build-evidence level."""
    from ...simulation.build_receipts import latest_build_failure, validate_package_receipts

    native = ctx.root / "dut" / ctx.dut / "__init__.py"
    artifact = _relative(ctx.root, native)
    if not native.is_file():
        failure = latest_build_failure(ctx.workspace, ctx.layout, ctx.build_options)
        if failure:
            return ctx.failure(**failure)
        if native.parent.exists():
            return ctx.failure("UT_WRAPPER_PACKAGE_MISSING", f"原生包目录已存在，但缺少 {artifact}。",
                               "请操作者核对构建日志并归档残留目录，再按当前配方重新构建。", artifact=artifact)
        return ctx.failure("UT_WRAPPER_PACKAGE_MISSING", f"dut/{ctx.dut}/__init__.py 不存在，未登记原生 DUT 包（{artifact}）。",
                           "在 dut/ 下构建或采纳真实 DUT 包；不要用 Python 替身代替原生包。",
                           artifact=artifact)
    if not native.resolve().is_relative_to(Path(ctx.workspace).resolve()):
        return ctx.failure("UT_WRAPPER_PACKAGE_ESCAPE",
                           f"原生 DUT 包指向所选工作区之外：{artifact}。",
                           "把登记的包恢复到工作区内，再重跑 wrapper 检查。",
                           artifact=artifact)
    export = "DUT" + ctx.layout["export_name"]
    if export not in environment_sources.module_exports(native):
        return ctx.failure("UT_WRAPPER_EXPORT_MISSING", f"原生包没有导出 {export}。",
                           f"构建或采纳导出 {export} 的包；保留其现有原生构建方式。",
                           artifact=artifact, expected=export)
    try:
        evidence = validate_package_receipts(ctx.workspace, ctx.layout, expected_options=ctx.build_options)
    except (ValueError, KeyError, TypeError, OSError) as error:
        return ctx.failure("UT_WRAPPER_BUILD_EVIDENCE", str(error),
                           "保留全部构建回执。按 guide_doc/ut_project.md 修复所列输入或构建方式；"
                           "按原配方重新构建后再检查 wrapper。",
                           artifact=artifact)
    return ctx.success(build_evidence=evidence, export=export, artifact=artifact)


def fixture(ctx):
    """Verify that the root DUT fixture declares a real exposed instance.

    This is an early declaration check only: it reads the public fixture name
    and requires the fixture's own scope to return or yield an object. It does
    not prove teardown ownership or that ``Finish`` actually ran, so success
    reports ``evidence="declaration"`` and ``cleanup="unverified"``.
    """
    conftest = ctx.root / "conftest.py"
    artifact = _relative(ctx.root, conftest)
    if not conftest.is_file():
        return ctx.failure("UT_FIXTURE_ROOT_MISSING",
                           "项目根 conftest.py 不存在，无法登记 fixture。",
                           "在根 conftest.py 中登记 DUT fixture，或用明确的 pytest_plugins 模块登记。",
                           artifact=artifact)
    catalog = registered_fixtures(ctx.root)
    selected = select_dut_fixture(catalog)
    if selected is None:
        return ctx.failure("UT_FIXTURE_DUT_MISSING",
                           "没有 fixture 构造、登记或释放真实 DUT。",
                           "在根 conftest.py 定义原生 DUT fixture，或通过明确的 pytest_plugins 模块注册。",
                           artifact=artifact,
                           observed={"fixtures": sorted({item.name for item in catalog})[:12]})
    source = _relative(ctx.root, selected.path)
    if selected.empty:
        return ctx.failure("UT_FIXTURE_EMPTY", f"DUT fixture {selected.name} 只有占位实现。",
                           "构造并暴露真实 DUT，不要留下空壳。",
                           artifact=source, observed={"fixture": selected.name})
    if not selected.exposes_value:
        return ctx.failure("UT_FIXTURE_NO_INSTANCE",
                           f"DUT fixture {selected.name} 在自身作用域内没有 return 或 yield 实际实例。",
                           "让 fixture 返回或 yield 构造好的 DUT；内部 def/class/lambda 中的 return/yield 不算。",
                           artifact=source, observed={"fixture": selected.name})
    return ctx.success(fixture=selected.name, artifact=source,
                       evidence="declaration", cleanup="unverified",
                       checked="根 conftest.py 注册、公开 fixture 名与 fixture 作用域内的暴露值",
                       not_checked="teardown 归属与 DUT Finish 的实际调用")


def wrapper_integration(ctx):
    """Verify only that the selected fixture links to the export or current recorded native build."""
    native = ctx.root / "dut" / ctx.dut / "__init__.py"
    artifact = _relative(ctx.root, native)
    if not native.is_file():
        return ctx.failure("UT_WRAPPER_INTEGRATION_PACKAGE_MISSING",
                           f"原生 DUT 包初始化文件不存在：{artifact}。",
                           "先恢复登记的原生包，再检查 fixture 与包的关联。",
                           artifact=artifact)
    catalog = registered_fixtures(ctx.root)
    selected = select_dut_fixture(catalog)
    if selected is None:
        return ctx.failure("UT_WRAPPER_INTEGRATION_FIXTURE_MISSING",
                           "没有可用于关联的根 DUT fixture。",
                           "保留一个根 DUT fixture；其注册、生命周期和种子检查由 fixture 阶段负责。",
                           artifact=_relative(ctx.root, ctx.root / "conftest.py"))
    export = "DUT" + ctx.layout["export_name"]
    if fixture_returns_dut(selected, catalog, ctx.layout):
        return ctx.success(export=export, association="fixture", selected_fixture=selected.name)
    if _recorded_native(ctx, selected):
        return ctx.success(export=export, association="recorded-native", selected_fixture=selected.name)
    return ctx.failure("UT_WRAPPER_FIXTURE_UNASSOCIATED",
                       f"所选 fixture {selected.name} 没有指向 {export} 的静态 return/yield 路径，"
                       "也没有本轮的用例记录该 fixture 持有匹配的类、包来源和原生构建清单。",
                       "把 fixture 绑定到真实登记的原生 DUT 包，或复用本 DUT 本轮使用该 fixture 取得的登记原生证据。",
                       artifact=_relative(ctx.root, selected.path),
                       observed={"selected_fixture": selected.name, "export": export})


def _source_problem(ctx, sources, code, *, review=None):
    """Report syntax errors or a bounded, path-then-line ordered list of concrete placeholders."""
    locations = []
    for path in sources:
        relative = _relative(ctx.root, path)
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=relative)
        except SyntaxError as error:
            where = f'{relative}:{error.lineno}' if error.lineno else relative
            return ctx.failure(code, f'Python 语法错误：{where}：{error.msg}',
                               '修复所列文件的语法错误后重新 Check。', artifact=relative,
                               line=error.lineno, column=error.offset, detail=error.msg[:400])
        locations.extend((relative, line, marker) for line, marker in environment_sources.placeholder_lines(tree))
        if review is not None and len(review) < 5:
            for point in environment_sources.width_review_points(tree, relative):
                review.append(point)
                if len(review) == 5:
                    break
    if not locations:
        return None
    locations.sort()
    shown = [f'{name}:{line}' for name, line, _ in locations[:5]]
    details = ', '.join(shown)
    if len(locations) > 5:
        details += f', ... (+{len(locations) - 5} more)'
    markers = ', '.join(sorted({marker for _, _, marker in locations}))
    return ctx.failure(code, f'环境源码仍含未实现标记 {markers}：{details}',
                       '实现所列环境或事务路径，清除占位后重新 Check。', artifact=locations[0][0],
                       line=locations[0][1], observed={'locations': shown, 'total': len(locations)})


def _width_review(points):
    """Keep possible multi-configuration differences advisory until controls exercise them."""
    if not points:
        return {}
    return {'width_review': points,
            'next_action': '同一字段有不同的固定位宽。核对它们是否分别属于独立规格和特定构建；'
                           '不要把旧构建的缺位作为初始化或自检前提。用合规快照和仅恢复位翻错的对照检查比较路径，'
                           '见 guide_doc/ut_environment.md。'}


def bundle(ctx):
    """Require a real Toffee Bundle binding with at least one declared field."""
    environment = ctx.root / ctx.layout["environment"]
    artifact = _relative(ctx.root, environment)
    if not environment.is_file():
        return ctx.failure("UT_BUNDLE_ENVIRONMENT_MISSING", f"声明的环境文件不存在：{artifact}。",
                           "先实现 DUT 环境，再通过 Bundle 绑定端口。",
                           artifact=artifact)
    sources = list(environment_sources.environment_paths(ctx.layout))
    review = []
    if problem := _source_problem(ctx, sources, 'UT_BUNDLE_INCOMPLETE', review=review):
        return problem
    binding = environment_sources.bundle_binding(sources)
    if binding in {'constructor', 'subclass'}:
        return ctx.success(binding=binding, artifact=artifact, **_width_review(review))
    if binding == 'empty':
        return ctx.failure("UT_BUNDLE_EMPTY", "Bundle 构造时没有任何已声明端口字段。",
                           "在 Bundle 上声明实际 DUT 字段、方向和位宽，不要只绑定空壳。",
                           artifact=artifact)
    return ctx.failure("UT_BUNDLE_MISSING", "没有 Toffee Bundle 绑定 DUT 端口。",
                       "通过 Toffee Bundle 绑定实际 DUT 端口；字段方向与归属保留在环境实现中。",
                       artifact=artifact)


def mock(ctx):
    """Require a non-placeholder Mock component when the optional Mock stage is reached."""
    components = {f'{path}::{name}' for path, name in environment_sources.component_definitions(ctx.layout, ('mock',))}
    if not components:
        return ctx.failure("UT_MOCK_MISSING", "没有为本 DUT 提供非占位 Mock 组件。",
                           "实现明确需要的上游产生方或消费方；合同不需要上游替身时关闭 ut_mock_components。",
                           artifact=ctx.layout["bench"])
    return ctx.success(components=sorted(components)[:12])


def mock_fixture(ctx):
    """Require a root Mock fixture that exposes the implemented stand-in per case."""
    conftest = ctx.root / "conftest.py"
    artifact = _relative(ctx.root, conftest)
    if not conftest.is_file():
        return ctx.failure("UT_MOCK_FIXTURE_ROOT_MISSING",
                           "项目根 conftest.py 不存在，无法登记 Mock fixture。",
                           "在根 conftest.py 或明确的 pytest_plugins 模块中加入 Mock fixture。",
                           artifact=artifact)
    candidates = [item for item in registered_fixtures(ctx.root) if 'mock' in item.name.lower()]
    for item in candidates:
        if not item.empty and item.exposes_value:
            return ctx.success(fixture=item.name, artifact=_relative(ctx.root, item.path))
    if candidates:
        return ctx.failure("UT_MOCK_FIXTURE_EMPTY",
                           f"Mock fixture {candidates[0].name} 没有提供实际替身值。",
                           "在 fixture 中创建并暴露已实现替身，不要留下空壳。",
                           artifact=_relative(ctx.root, candidates[0].path),
                           observed={"fixture": candidates[0].name})
    return ctx.failure("UT_MOCK_FIXTURE_MISSING", "没有根 fixture 注册 Mock 组件。",
                       "在根 conftest.py 注册当前 Mock fixture；组件实现可放在职责模块中。",
                       artifact=artifact)


def environment_impl(ctx):
    """Verify the env fixture and a live interaction path for the declared interface."""
    missing = [name for name in ("conftest.py", "pytest.ini") if not (ctx.root / name).is_file()]
    environment = ctx.root / ctx.layout["environment"]
    if not environment.is_file():
        missing.append(ctx.layout["environment"])
    for test in ctx.layout["tests"]:
        if not (ctx.root / test).exists():
            missing.append(test)
    if missing:
        return ctx.failure("UT_ENVIRONMENT_INPUTS_MISSING",
                           "环境阶段缺少输入文件：" + ", ".join(sorted(missing)),
                           "先恢复声明的工程文件；本阶段不要求验证场景。",
                           artifact=_relative(ctx.root, environment), observed={"missing": sorted(missing)})
    sources = list(environment_sources.environment_paths(ctx.layout))
    review = []
    if problem := _source_problem(ctx, sources, 'UT_ENVIRONMENT_INCOMPLETE', review=review):
        return problem
    env_fixture = next((item for item in registered_fixtures(ctx.root) if item.name == 'env'), None)
    if env_fixture is None:
        return ctx.failure("UT_ENVIRONMENT_FIXTURE_MISSING",
                           "没有根 'env' fixture 登记事务环境。",
                           "在根 conftest.py 加入 env fixture，并在所有路径上清理其执行资源。",
                           artifact=_relative(ctx.root, ctx.root / "conftest.py"))
    if env_fixture.empty or not env_fixture.exposes_value:
        return ctx.failure("UT_ENVIRONMENT_FIXTURE_EMPTY",
                           "env fixture 只有占位实现，或没有暴露环境实例。",
                           "创建环境，并在用例结束后暴露其事务 API。",
                           artifact=_relative(ctx.root, env_fixture.path))
    if environment_sources.has_interaction(sources):
        return ctx.success(fixture="env", artifact=_relative(ctx.root, environment), **_width_review(review))
    return ctx.failure("UT_ENVIRONMENT_INTERACTION",
                       "没有实现 Execution、driver、monitor、scoreboard 或组合求值路径。",
                       "按本接口通过适用的 Toffee 组件或 Execution/CombStable 路径连接 DUT。",
                       artifact=_relative(ctx.root, environment))


def api(ctx):
    """Require a public transaction entry and verify alignment with declared Design Spec operations."""
    environment = ctx.root / ctx.layout["environment"]
    if not environment.is_file():
        return ctx.failure("UT_API_ENVIRONMENT_MISSING", f"声明的环境文件不存在：{ctx.layout['environment']}。",
                           "先实现环境或事务模块，再添加其 API。",
                           artifact=ctx.layout["environment"])
    sources = list(environment_sources.environment_paths(ctx.layout))
    if problem := _source_problem(ctx, sources, 'UT_API_INCOMPLETE'):
        return problem
    methods = environment_sources.transaction_methods(ctx.root, sources)
    if not methods:
        return ctx.failure("UT_API_MISSING", "环境没有实现公共事务方法。",
                           "提供稳定 API，区分请求发出、接受、响应和完成；不要暴露原始引脚或 step。",
                           artifact=_relative(ctx.root, environment))
    extras = {}
    design = None
    design_path = ctx.root / ctx.layout["design_spec"]
    if design_path.is_file():
        from ...workspace.specifications import read_spec

        design = read_spec(design_path, "design", ctx.dut, required=False)
    operations = design.get("operations") if isinstance(design, dict) else None
    if isinstance(operations, list) and operations:
        import re

        method_set = set(methods)
        corpus = "\n".join(path.read_text(encoding="utf-8") for path in sources)
        missing_bound = []
        unmapped = []
        for op in operations:
            if not isinstance(op, dict) or not isinstance(op.get("id"), str):
                continue
            explicit_api = op.get("api")
            if isinstance(explicit_api, str) and explicit_api.strip():
                method_name = explicit_api.strip().rsplit(".", 1)[-1]
                if explicit_api.strip() not in method_set and method_name not in method_set:
                    missing_bound.append({"operation": op["id"], "api": explicit_api})
                continue
            normalized = op["id"].lower().removeprefix("op_").removeprefix("op-").replace("-", "_")
            if not re.search(rf"\b{re.escape(op['id'])}\b", corpus) and normalized not in method_set:
                unmapped.append(op["id"])
        if missing_bound:
            return ctx.failure(
                "UT_API_OPERATION_MISSING",
                f"以下业务操作声明的事务 API 方法在环境中未实现：{missing_bound[:12]}。",
                "对照设计规格板块 4 的 operations 清单，在环境事务 API 中补齐对应方法后重新 Check。",
                artifact=_relative(ctx.root, environment),
                observed={"missing_operations": missing_bound[:12], "methods": methods[:12]})
        extras["operations_declared"] = len(operations)
        if unmapped:
            extras["unmapped_operations"] = unmapped[:12]
    return ctx.success(methods=methods[:12], **extras)


def model(ctx):
    """Require a non-placeholder independent model, oracle or checker implementation."""
    names = ("model", "checker", "oracle", "predictor", "expected", "reference")
    for path, _ in environment_sources.component_definitions(ctx.layout, names):
        return ctx.success(model=path)
    return ctx.failure("UT_MODEL_MISSING", "DUT 测试平台下没有非占位的独立模型、预期计算或 checker。",
                       "实现独立的预期结果或性质，放在名为 model、checker、oracle 等文件中，或给相应类或函数起这类名字；不要从实际输出反推预期。",
                       artifact=f"{ctx.layout['bench']}/model.py")


def _review(ctx, phase):
    """Read the maintained stage-evidence entry for one optional human review."""
    path = ctx.root / "docs/reviews" / f"{ctx.dut}-stage-evidence.md"
    artifact = _relative(ctx.root, path)
    if not path.is_file():
        return ctx.failure("UT_ENV_REVIEW_MISSING", f"没有阶段证据文档：{artifact}。",
                           f"在 {artifact} 中记录 {phase} 的来源、观察和下一步，再请求人工批准。",
                           artifact=artifact)
    from ...workspace.specifications import REVIEW_TEXT_FIELDS, read_spec

    review = read_spec(path, "stage_evidence", ctx.dut)
    entry = review.get("reviews", {}).get(phase) if isinstance(review.get("reviews"), dict) else None
    if not isinstance(entry, dict):
        return ctx.failure("UT_ENV_REVIEW_ENTRY_MISSING",
                           f"阶段证据文档没有 {phase} 复核条目。",
                           f"补充 {phase} 条目，写明实际来源、观察和下一步。",
                           artifact=artifact)
    missing = [name for name in REVIEW_TEXT_FIELDS
               if not isinstance(entry.get(name), str) or not entry[name].strip()]
    if missing:
        return ctx.failure("UT_ENV_REVIEW_INVALID",
                           f"{phase} 复核缺少非空字段：{', '.join(missing)}。",
                           f"为 {phase} 记录实际观察、独立来源和下一步。",
                           artifact=artifact, observed={"missing": missing})
    extra = sorted(entry.keys() - REVIEW_TEXT_FIELDS)
    if extra:
        return ctx.failure("UT_ENV_REVIEW_INVALID",
                           f"{phase} 复核含有不支持的字段：{', '.join(extra)}。",
                           f"{phase} 只保留 observation、source 和 next_action。",
                           artifact=artifact, observed={"unsupported": extra})
    try:
        review_source(ctx.workspace, path, entry["source"])
    except (OSError, ValueError) as error:
        return ctx.failure("UT_ENV_REVIEW_SOURCE",
                           f"{phase} 复核引用的来源不可用或指向自身：{entry['source']}。",
                           f"在 {phase} 复核中引用工作区内存在的独立文件。",
                           artifact=artifact, observed={"source": entry["source"]}, detail=str(error)[:600])
    return ctx.success(review=artifact, human_approval="independent")


def env_spec_review(ctx):
    """Verify the optional environment-contract review record without claiming approval."""
    return _review(ctx, "env_spec_review")


def env_review(ctx):
    """Verify the optional environment-implementation review record without claiming approval."""
    return _review(ctx, "env_review")

"""Reusable audits of one input inventory, contract, test layout or implementation."""

import ast
import json

from ...workspace.testbench_analysis import collect_test_files, non_verifying_tests, weak_assertion_issues
from ...workspace.paths import cached_digest, local_path
from ...simulation.dut_build import BuildInputError, check_build_inventory
from ...workspace.project_setup import check_layout
from ...workspace.pdf_documents import validate_pdfs
from ...workspace.spec_sources import InputChanged


def inputs(ctx):
    """Check that the input inventory still describes this DUT and its actual source files."""
    path = ctx.root / "results/input_inventory.json"
    inventory = json.loads(path.read_bytes()) if path.is_file() else None
    try:
        scope = check_build_inventory(ctx.workspace, ctx.root, ctx.build_options, inventory, ctx.rtl_dirs)
    except BuildInputError as error:
        return ctx.failure(**error.diagnostic)
    if not path.is_file():
        return ctx.failure("UT_INPUT_INVENTORY_MISSING", f"缺少输入清单 {path}。",
                           "请先调用 UTProject(action='inspect') 盘点输入。", artifact=str(path))
    if not isinstance(inventory, dict):
        raise ValueError(
            f"{path} 的输入清单必须是对象（至少包含 dut、project、documents、rtl），实际为 {type(inventory).__name__}。"
            "清单读不出本任务的 DUT 和源文件，后续规格与仿真就没有共同依据。"
            "请调用 UTProject(action='inspect') 重新生成输入清单。"
        )
    if not inventory.get("rtl"):
        return ctx.failure(
            "UT_INPUT_RTL_MISSING",
            f"{path} 的 rtl 字段为空，没有登记本 DUT 的任何 RTL 源文件。"
            "没有 RTL 就无法建立测试对象，也无法证明构建针对的是这份设计。",
            "配置 ut_rtl_dirs 后调用 UTProject(action='inspect') 重新盘点输入。",
            artifact=str(path))
    if (inventory.get("dut"), inventory.get("project")) != (ctx.dut, ctx.project):
        return ctx.failure(
            "UT_INPUT_TASK_MISMATCH",
            f"输入清单属于其他任务：{path} 记录 dut={inventory.get('dut')!r}、"
            f"project={inventory.get('project')!r}，当前检查 dut={ctx.dut!r}、project={ctx.project!r}。"
            "使用其他任务的清单会把验证对象和依据错配，后续结果不能归到本设计。",
            "对当前任务调用 UTProject(action='inspect') 重新盘点；不要覆盖或移动原清单。",
            artifact=str(path))
    for field in ("documents", "rtl"):
        hashes = inventory[field]
        if not isinstance(hashes, dict):
            raise ValueError(
                f"{path} 的 {field} 必须是“工作区相对路径 → SHA-256”对象，实际为 {type(hashes).__name__}。"
                "缺少逐文件哈希就无法核对输入是否仍与登记版本一致。"
                "请调用 UTProject(action='inspect') 重新生成清单。"
            )
        for name, expected in hashes.items():
            actual = cached_digest(local_path(ctx.workspace, name))
            if actual != expected:
                error = InputChanged(name, expected, actual, document=field == 'documents')
                return ctx.failure('UT_INPUT_CHANGED', str(error), error.next_action, artifact=name)
    if failure := ctx.selection_failure(inventory):
        return failure
    validate_pdfs(ctx.workspace, inventory)
    check_layout(ctx.root)
    if not (ctx.root / 'pytest.ini').is_file():
        return ctx.failure(
            "UT_PYTEST_CONFIG_MISSING",
            f"工程根目录缺少 {ctx.root / 'pytest.ini'}。"
            "没有 pytest.ini 就无法固定测试发现、标记和插件设置，用例可能整批漏跑或按不同规则收集，"
            "运行证据也就不可比。",
            "用 UTProject(action='scaffold') 生成项目 pytest 配置，或按现有工程约定补上 pytest.ini。",
            artifact=str(ctx.root / 'pytest.ini'))
    return ctx.success(**scope)


def design(ctx):
    """Check design obligations and their sources, independently of the scenario plan."""
    return ctx.success(requirement_count=len(ctx.requirements))


def plan(ctx):
    """Check declared scenarios and dispositions against the design requirements."""
    return ctx.success(scenario_count=len(ctx.scenarios))


def environment(ctx):
    """Validate the Toffee project boundaries and the presence of registered pytest assets."""
    check_layout(ctx.root)
    for name in ("conftest.py", "pytest.ini", ctx.layout["environment"], *ctx.layout["tests"]):
        if not (ctx.root / name).exists():
            return ctx.failure(
                "UT_ENV_ARTIFACT_MISSING",
                f"登记的测试环境位置 {name} 不存在（应位于工程根 {ctx.root} 下）。"
                "workspace.json、conftest.py、pytest.ini 或测试路径指向了缺失文件，"
                "环境与用例无法按登记加载，后续审计会读取错误的位置。",
                "恢复该登记路径，或修正 workspace.json 的 environment/tests 与工程布局后重试。",
                artifact=name)
    return ctx.success()


def tests(ctx):
    """Reject known unimplemented bodies in the registered pytest sources without running tests."""
    layout = environment(ctx)
    if not layout['ok']:
        return layout
    sources = collect_test_files(ctx.root, ctx.layout['tests'])
    if not sources:
        return ctx.failure(
            "UT_TEST_SOURCES_MISSING",
            "登记的测试路径下没有匹配到任何 Python 测试文件。"
            "这样即使阶段显示通过，也没有真正可执行的用例，无法证明发生过验证。",
            "按工程的 pytest 命名规则，在登记的位置添加用例后重跑该阶段。")
    warnings = []
    for path in sources:
        name = path.relative_to(ctx.root).as_posix()
        tree = ast.parse(path.read_bytes(), filename=name)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Assert) and isinstance(node.test, ast.Constant) and not node.test.value
                    and isinstance(node.msg, ast.Constant) and node.msg.value == "Not implemented"):
                return ctx.failure(
                    "UT_TEST_UNIMPLEMENTED",
                    f"{name}:{node.lineno} 仍是未实现的占位断言（Unimplemented placeholder，assert False，"
                    "消息为 \"Not implemented\"）。"
                    "这种占位没有真实激励、独立比较和完成条件，即使能被收集也不算验证。",
                    "按场景实现实际激励、独立比较和完成条件后重跑；未实现前不要计入通过。",
                    artifact=name, line=node.lineno)
        empty = non_verifying_tests(path, project=ctx.root, tree=tree)
        if empty:
            test, line = next(iter(empty.items()))
            return ctx.failure(
                "UT_TEST_UNIMPLEMENTED",
                f"{name}:{line}::{test} 是空体、仅常量比较或仅失败占位，没有真实激励和独立比较。"
                "它会被 pytest 收集，却产生不了有效验证，因此不能计入已测。",
                "实现该用例的激励、独立比较和结束条件后重跑；保留真实失败，不要用空体或必失败断言占位。",
                artifact=name, line=line, nodeid=f"{name}::{test}")
        findings = weak_assertion_issues(path, project=ctx.root, tree=tree)
        blocking = [item for item in findings if item["blocking"]]
        if blocking:
            first = blocking[0]
            return ctx.failure(
                "UT_TEST_WEAK_ASSERTION",
                f"{name}:{first['line']}::{first['test']} 存在永真、自比较、恒真契约或静默吞错断言（{first['kind']}）：{first['message']}",
                "按 guide_doc/ut_contracts.md 与 guide_doc/ut_environment.md 修复列出的断言（锚定独立预期或前拍基准值 pre，确保非空且不吞错），重跑后 Check。",
                artifact=name, line=first["line"], nodeid=f"{name}::{first['test']}",
                observed={"weak_assertions": [{**item, "file": name} for item in blocking[:12]],
                          "weak_total": len(blocking)},
                expected={"assertions": "独立、有基准、可证伪、非空洞且不吞错的真实断言"})
        warnings.extend({**item, "file": name} for item in findings if not item["blocking"])
    extra = {"assertion_warnings": warnings[:20], "assertion_warnings_total": len(warnings)} if warnings else {}
    return ctx.success(**extra)

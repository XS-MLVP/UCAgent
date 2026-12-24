"""Resolve the active DUT from schema2 metadata without changing an existing suite."""

import json
from pathlib import Path
import re
import tomllib

from .paths import local_path


def has_layout(root, *, includes=None):
    """Distinguish existing source/configuration from inputs staged for a new project."""
    return any((includes is None or includes(root / name)) and
               ((root / name).exists() or (root / name).is_symlink()) for name in
               ('workspace.json', 'toffee.toml', 'testbenches', 'env', 'env.py', 'tests', 'conftest.py', 'pytest.ini'))


def preserve_source_layout(source, dut_name, includes):
    """Choose the same input root for Launch validation and workspace staging."""
    return (has_layout(source, includes=includes)
            or any(includes(path) and path.is_dir()
                   for path in (source / dut_name, source / f"{dut_name}_RTL"))
            or (includes(source / ".ucagent/runtime_config.json")
                and (source / ".ucagent/runtime_config.json").is_file())
            or any(includes(child / marker) and (child / marker).is_file()
                   for child in source.iterdir() if includes(child) and child.is_dir()
                   for marker in ("workspace.json", "toffee.toml", "ucv.json")))


def validate_dut_name(dut):
    """Require a ToffeeUT project identifier before selecting any project paths."""
    if not isinstance(dut, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", dut) or dut == "shared":
        raise ValueError(
            f"DUT 名称 {dut!r} 不能用于建立工程：必须是以字母或下划线开头、仅含字母/数字/下划线的标识符，"
            "且不能使用保留名 shared。名称非法时无法解析测试台和源码目录，后续检查会找不到本设计。"
            "请改用本次模块的合法标识符后重试。")


def project_registration(dut, metadata):
    """Select the testbench from the active project's metadata or the DUT name."""
    row = {}
    if metadata is not None:
        value = json.loads(metadata.read_text())
        if not isinstance(value, dict) or value.get("schema") != 2 or not isinstance(value.get("duts"), dict):
            schema = value.get("schema") if isinstance(value, dict) else type(value).__name__
            duts = value.get("duts") if isinstance(value, dict) else None
            raise ValueError(
                f"{metadata} 的结构不符合要求：需要 schema 为 2 且 duts 为按 DUT 名称索引的对象，"
                f"实际 schema={schema!r}、duts={type(duts).__name__ if duts is not None else '缺失'}。"
                "缺少这层登记就无法确定测试台、环境和规格文件，后续审计与构建都对不上本工程。"
                "请修正 workspace.json，或用工程脚手架重新生成登记。")
        if dut not in value["duts"] or not isinstance(value["duts"][dut], dict):
            available = sorted(value["duts"])[:30]
            raise ValueError(
                f"{metadata} 未登记 DUT {dut!r}，因此无法解析它的测试台、环境和规格文件。"
                f"当前已登记：{available}。"
                "请确认 DUT 名称，或在 workspace.json 的 duts 中补上该 DUT 的登记后重试。")
        if value.get("fixtures") != "conftest.py":
            raise ValueError(
                f"{metadata} 的 fixtures 字段必须为 'conftest.py'，实际为 {value.get('fixtures')!r}。"
                "否则用例无法从工程根 conftest.py 取得 DUT 夹具，后续环境与运行阶段都会失败。"
                "请把该字段改为 'conftest.py'，并保留已有的夹具定义。")
        row = value["duts"][dut]
        required = {"testbench", "environment", "tests", "design_spec", "verification_spec"}
        if not required <= set(row):
            raise ValueError(
                f"{metadata} 中 DUT {dut!r} 的登记不完整：需要显式声明 "
                "testbench、environment、tests、design_spec 和 verification_spec，"
                f"实际缺少 {sorted(required - set(row))}。"
                "缺少这些字段就无法定位验证源码和约定文档，审计不能继续。请补齐对应字段。")
    bench = row.get("testbench", dut.lower())
    if not isinstance(bench, str) or not bench.isidentifier() or bench == "shared":
        raise ValueError(
            f"DUT {dut!r} 的 testbench 标识 {bench!r} 不合法：必须是标识符且不能为 shared。"
            "测试台名称决定验证源码目录，非法名称会让后续路径无法解析。"
            "请在 workspace.json 中修正 testbench，或让默认名称可用。")
    return row, bench


def project_layout(workspace, dut, project="ut_project", *, included=None):
    """Use declared testbench, environment, specifications and export names when present."""
    validate_dut_name(dut)
    root = local_path(workspace, project, allow_root=True)
    metadata = local_path(workspace, (Path(project) / "workspace.json").as_posix())
    visible = included if included is not None else lambda path: True
    registered = visible(metadata) and metadata.is_file()
    row, bench = project_registration(dut, metadata if registered else None)
    grouped = (visible(root / 'testbenches') and (root / 'testbenches').exists()) or any(
        isinstance(path, str) and Path(path).is_relative_to('testbenches')
        for path in (row.get('environment'),))
    base = Path('testbenches') / bench if grouped else Path('.')
    env = base / ('env.py' if grouped or (visible(root / base / 'env.py') and (root / base / 'env.py').is_file()) else 'env/__init__.py')
    result = {"root": root, "dut": dut, "testbench": bench, "registered": registered, "bench": base.as_posix(),
              "environment": row.get("environment", env.as_posix()),
              "tests": row.get("tests", [(base / 'tests').as_posix()]),
              "design_specs": row.get("design_spec", [f"docs/spec/design/{dut}.md"]),
              "verification_specs": row.get("verification_spec", [f"docs/spec/verification/{dut}.md"])}
    for kind in ("design", "verification"):
        key = kind + "_specs"
        label = "设计" if kind == "design" else "验证"
        if isinstance(result[key], str):
            result[key] = [result[key]]
        paths = result[key]
        if not isinstance(paths, list) or not paths or any(not isinstance(path, str) for path in paths):
            raise ValueError(
                f"{kind}_spec 必须是非空的工程相对路径列表，实际为 {paths!r}。"
                f"否则无法定位维护中的{label}规格，需求和场景检查会失去依据。"
                "请改为相对路径字符串列表后重试。")
        for path in paths:
            local_path(workspace, (Path(project) / path).as_posix())
            if not Path(path).is_relative_to(f"docs/spec/{kind}") or ".." in Path(path).parts:
                raise ValueError(
                    f"{kind}_spec 中的路径 {path!r} 超出了 docs/spec/{kind} 目录。"
                    f"{label}规格必须留在该目录内，否则输入盘点、审阅与运行记录会指向不受维护的文档。"
                    f"请把文件放入 docs/spec/{kind}/ 下并更新登记。")
        primary = next((path for path in paths if path.endswith(".md")), None)
        if primary is None:
            raise ValueError(
                f"{kind}_spec 需要至少一个 .md 文档来承载维护中的{label}约定，实际为 {paths!r}。"
                "没有 Markdown 主文档就无法解析 requirements/scenarios，后续阶段会缺少可核对依据。"
                "请补充 Markdown 规格并登记。")
        result[kind + "_spec"] = primary
    if not isinstance(result["tests"], list) or not result["tests"]:
        raise ValueError(
            f"workspace.json 的 tests 必须是非空的工程相对路径列表，实际为 {result['tests']!r}。"
            "否则无法确定要审计的 pytest 源码，空用例或整批漏跑都无法发现。"
            "请登记测试目录或文件后重试。")
    for path in [result["environment"], *result["tests"]]:
        if not isinstance(path, str) or not Path(path).is_relative_to(base):
            raise ValueError(
                f"DUT {dut!r} 的 environment 或 tests 路径 {path!r} 不在声明的验证源码树 {base.as_posix()} 内。"
                f"审计会用该目录界定 Python 源码，指向树外会让环境和用例对不上登记。"
                f"请把路径调整到 {base.as_posix()} 及其子目录内。")
        local_path(root, path)
    toml = root / 'toffee.toml'
    if visible(toml) and (toml.exists() or toml.is_symlink()):
        if toml.is_symlink():
            raise ValueError(
                f"工程根目录的 {toml} 是符号链接（实际为链接，预期为普通文件）。"
                "构建与包定位会因此跟随到工程外的文件，无法证明构建来自本工程。"
                "请改为普通文件；如需沿用现有包，请保留原配置并修正登记。")
        with toml.open('rb') as stream:
            package = tomllib.load(stream).get('dut_package')
        if package not in ('dut', f'dut/{dut}'):
            raise ValueError(
                f"{toml} 的 dut_package 为 {package!r}，与本 DUT 不符：应为 'dut' 或 'dut/{dut}'。"
                "构建产物将无法归到当前 DUT，wrapper 阶段无法确认使用的是哪份包。"
                "请保留现有包并修正 dut_package，或先解决登记冲突再接入。")
    config = local_path(workspace, (Path(project) / "ucv.json").as_posix())
    native = {}
    if visible(config) and config.is_file():
        value = json.loads(config.read_text())
        if not isinstance(value, dict) or not isinstance(value.get("duts"), dict):
            raise ValueError(
                f"{config} 的结构不符合要求：需要包含以 DUT 名称索引的 duts 对象，"
                f"实际为 {type(value).__name__}。"
                "没有它就无法确定原生 top 和导出名，后续 wrapper 构建证据无法绑定到本 DUT。"
                "请修正 ucv.json，或删除损坏文件后重新登记。")
        if dut not in value["duts"]:
            raise ValueError(
                f"{config} 未登记 DUT {dut!r}，因此不能猜测它的原生 top 或 export_name。"
                "错误的名称会让构建导出和测试对象不匹配。"
                "请在 ucv.json 的 duts 中补充该 DUT 配置，或确认 DUT 名称后重试。")
        native = value["duts"][dut]
        if not isinstance(native, dict):
            raise ValueError(
                f"{config} 中 DUT {dut!r} 的配置必须是对象（可含 top、export_name），"
                f"实际为 {type(native).__name__}。"
                "否则无法读取原生名称，wrapper 构建无法对到本 DUT。请修正该条目。")
    result.update(top=native.get("top", dut), export_name=native.get("export_name", dut))
    for name in ("top", "export_name"):
        if not isinstance(result[name], str) or not result[name].isidentifier():
            raise ValueError(
                f"{config} 中 DUT {dut!r} 的 {name} 必须是以字母或下划线开头的标识符，"
                f"实际为 {result[name]!r}。"
                f"非法的 {name} 无法用于原生构建和包导出。请修正后重试。")
    return result

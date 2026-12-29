"""Bind Web Launch file roles to the staged paths used by the UT workflow."""

import json
from pathlib import Path

from ucagent import read_workspace_identity

from .layout import preserve_source_layout, project_registration, validate_dut_name
from .paths import direct_path, has_content, local_path, write_json


TEXT_SPEC_SUFFIXES = frozenset({".md", ".txt", ".rst"})
DOCUMENT_SUFFIXES = TEXT_SPEC_SUFFIXES | {".pdf"}
MAIN_SUFFIXES = frozenset({".v", ".sv", ".fir"})
RTL_SUFFIXES = MAIN_SUFFIXES | {".vh", ".svh", ".scala"}
_SELECTION = ".ucagent/toffee_ut_launch_inputs.json"


def _selected_paths(root, categories, *, check_content=False):
    """Require usable files for each business role and keep supplemental files out of discovery."""
    roles = {"main_verilog": [], "rtl_extra": [], "requirement": [], "spec": []}
    for name, role in categories.items():
        if role in ("misc", "config"):
            continue
        if not isinstance(role, str) or role not in roles:
            raise ValueError(f"ToffeeUT 无法识别 {name} 的输入标签 {role!r}，请重新选择输入。")
        path = direct_path(local_path(root, name))
        if not path.is_file():
            raise ValueError(f"找不到标记为 {role} 的输入文件 {name}，请恢复输入后重试。")
        if role in ("requirement", "spec"):
            if path.suffix.lower() not in DOCUMENT_SUFFIXES:
                raise ValueError(f"不支持标记为 {role} 的资料 {name}，请提供 .md、.txt、.rst 或 .pdf 文件。")
        elif path.suffix.lower() == ".f":
            raise ValueError(f"ToffeeUT 不展开文件列表 {name}，请将它标为 Other Source，并逐个选择实际的 RTL 源文件。")
        elif path.suffix not in (MAIN_SUFFIXES if role == "main_verilog" else RTL_SUFFIXES):
            raise ValueError(f"不支持标记为 {role} 的 RTL 输入 {name}，主文件须为 .v、.sv 或 .fir，"
                             "附加源码还可使用 .vh、.svh 或 .scala。")
        if check_content and not has_content(path):
            raise ValueError(f"标记为 {role} 的文件 {name} 为空，请补充有效内容后重试。")
        roles[role].append(name)
    if len(roles["main_verilog"]) != 1 or len(roles["requirement"]) != 1:
        raise ValueError("ToffeeUT requires exactly one Main RTL and exactly one Verification Needs file.")
    return {"main_verilog": roles["main_verilog"][0],
            "rtl_paths": roles["main_verilog"] + roles["rtl_extra"],
            "document_paths": roles["requirement"] + roles["spec"]}


def configured_inputs(cfg):
    """Read the same optional path lists during Web validation and task initialization."""
    documents = cfg.get_value("runtime_options.ut_documents", None)
    rtl_dirs = cfg.get_value("runtime_options.ut_rtl_dirs", None)
    for key, value in (("ut_documents", documents), ("ut_rtl_dirs", rtl_dirs)):
        if value is not None and (not isinstance(value, list) or any(not isinstance(item, str) for item in value)):
            raise ValueError(f"runtime_options.{key} must be null or a list of workspace-relative paths")
    return documents, rtl_dirs


def check_selection(option, observed, expected):
    """Allow equivalent file and directory selectors only when their file sets agree."""
    if set(observed) != set(expected):
        raise ValueError(f"runtime_options.{option} 与 Web Launch 输入标签冲突，"
                         f"选定 {expected[:10]}，实际盘点 {sorted(observed)[:10]}。请核对配置和输入路径。")


def validate_launch_source(*, source, dut_name, categories, output, cfg=None):
    """Reject invalid Web selections during preview without preparing the task."""
    validate_dut_name(dut_name)
    # Only metadata copied to the active project can override the default testbench.
    source = Path(source)
    selected = {source / name for name in categories}
    included = selected | {parent for path in selected for parent in path.parents}
    prefix = Path(".") if preserve_source_layout(source, dut_name, included.__contains__) else Path(dut_name)
    metadata = Path(output or "ut_project") / "workspace.json"
    registration = None
    if metadata.is_relative_to(prefix):
        name = metadata.relative_to(prefix).as_posix()
        if name in categories:
            registration = direct_path(local_path(source, name))
    project_registration(dut_name, registration)
    selected_paths = _selected_paths(source, categories, check_content=True)
    if cfg is None:
        return
    documents, rtl_dirs = configured_inputs(cfg)
    # Only selected files will exist in the task. Directory selectors must include
    # copied extras but must never discover unselected siblings in the source tree.
    staged = {prefix / name for name in categories}
    for option, selectors, key, suffixes in (
            ("ut_rtl_dirs", rtl_dirs, "rtl_paths", RTL_SUFFIXES),
            ("ut_documents", documents, "document_paths", DOCUMENT_SUFFIXES)):
        if selectors is None:
            continue
        observed = set()
        for value in selectors:
            path = Path(value)
            if (not value.strip() or path.is_absolute() or ".." in path.parts or "\x00" in value
                    or "\\" in value or (not path.parts and option == "ut_documents")):
                raise ValueError(f"runtime_options.{option} 需要工作区相对路径，请核对 {value!r}。")
            matches = [item for item in staged if item.is_relative_to(path)]
            if not matches:
                raise ValueError(f"runtime_options.{option} 的路径 {value!r} 不在选定文件中，请核对复制后的工作区路径。")
            for item in matches:
                suffix = item.suffix.lower() if option == "ut_documents" else item.suffix
                if suffix in suffixes:
                    observed.add(item.as_posix())
                elif item == path:
                    raise ValueError(f"runtime_options.{option} 不支持文件 {value!r}，请核对输入类型。")
        check_selection(option, observed, [(prefix / name).as_posix() for name in selected_paths[key]])
    if cfg.get_value("runtime_options.ut_native_build_recipe", None) is not None:
        _check_main_source((prefix / selected_paths["main_verilog"]).as_posix(),
                           cfg.get_value("runtime_options.ut_native_build_recipe.source_file", None))
    return {key: [(prefix / item).as_posix() for item in value] if isinstance(value, list)
            else (prefix / value).as_posix() for key, value in selected_paths.items()}


def save_launch_inputs(ctx):
    """Persist actual destinations since raw and established projects have different layouts."""
    if not ctx.source_categories:
        return
    categories = {}
    for name, role in ctx.source_categories.items():
        if role in ("misc", "config"):
            continue
        if name not in ctx.copied:
            raise ValueError(f"Selected {role} input was not staged intact: {name}. Check the DUT layout.")
        categories[ctx.copied[name].relative_to(ctx.workspace).as_posix()] = role
    _selected_paths(ctx.workspace, categories, check_content=True)
    write_json(direct_path(local_path(ctx.workspace, _SELECTION)), {"dut": ctx.dut_name, "files": categories})


def launch_inputs(workspace, dut):
    """Load the task's explicit selection on every entry, including CLI inspection and resume."""
    path = direct_path(local_path(workspace, _SELECTION))
    if not path.exists():
        if (read_workspace_identity(workspace) or {}).get("has_source_selection"):
            raise ValueError(f"缺少 Web Launch 输入清单 {_SELECTION}，请恢复原始清单或重新创建任务。")
        return None
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or data.get("dut") != dut or not isinstance(data.get("files"), dict):
        raise ValueError(f"{_SELECTION} 与当前 DUT {dut} 不匹配或格式错误，请核对启动时选择的任务。")
    return _selected_paths(workspace, data["files"])


def check_main_source(workspace, dut, source_file):
    """Do not let a recipe or a tool call replace the operator-selected top source."""
    selection = launch_inputs(workspace, dut)
    if selection:
        _check_main_source(selection["main_verilog"], source_file)


def _check_main_source(main, source_file):
    """Compare the recipe against the staged main file, including its directory."""
    if source_file != main:
        raise ValueError(f"构建参数 source_file={source_file!r} 与 Web Launch 选择的 Main RTL "
                         f"{main!r} 冲突，请核对任务的构建配方。")

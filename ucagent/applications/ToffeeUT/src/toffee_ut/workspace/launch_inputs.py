"""Bind Web Launch file roles to the staged paths used by the UT workflow."""

import json
from pathlib import Path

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


def validate_launch_source(*, source, dut_name, categories, output):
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
    _selected_paths(source, categories, check_content=True)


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
        return None
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or data.get("dut") != dut or not isinstance(data.get("files"), dict):
        raise ValueError(f"{_SELECTION} 与当前 DUT {dut} 不匹配或格式错误，请核对启动时选择的任务。")
    return _selected_paths(workspace, data["files"])


def check_main_source(workspace, dut, source_file):
    """Do not let a recipe or a tool call replace the operator-selected top source."""
    selection = launch_inputs(workspace, dut)
    if selection and source_file != selection["main_verilog"]:
        raise ValueError(f"构建参数 source_file={source_file!r} 与 Web Launch 选择的 Main RTL "
                         f"{selection['main_verilog']!r} 冲突，请核对任务的构建配方。")

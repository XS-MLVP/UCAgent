"""Toffee project integration and non-destructive UT-specific input registration."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .launch_inputs import DOCUMENT_SUFFIXES, RTL_SUFFIXES, TEXT_SPEC_SUFFIXES, check_selection, launch_inputs
from .layout import has_layout, project_layout
from .paths import cached_digest, direct_path, file_revision, has_content, local_path, write_once


WORKSPACE_README_MARKER = "<!-- toffee-ut-workspace-readme:start -->"


def toffee_project_api():
    """Require a consistent public project interface and its checker dependencies."""
    try:
        import toffee
        from toffee.project import check_project, init_project
    except ImportError as error:
        raise ValueError(
            f"Toffee 工程检查需要一致的 uc-toffee>=2.5.0,<3 环境，但导入 toffee.project 失败：{error}。"
            "请让运维人员修复 Toffee 工程环境后重试。"
        ) from error
    required = ("Agent", "Bundle", "Driver", "Monitor", "Scoreboard")
    missing = [name for name in required if not hasattr(toffee, name)]
    if missing:
        raise ValueError(
            f"Toffee 的工程检查需要公开导出 {', '.join(missing)}，"
            f"但实际从 {toffee.__file__} 加载的 toffee 缺少这些名字。"
            "请让运维人员修复 uc-toffee>=2.5.0,<3 工程环境后重试。"
        )
    return check_project, init_project


def check_layout(root):
    """Run Toffee's no-import structural check and report the actual diagnostics."""
    check, _ = toffee_project_api()
    report = check(root)
    if not report.ok:
        diagnostics = [str(item) for item in report.diagnostics[:8]]
        raise ValueError(
            f"Toffee 工程检查未通过：{root} 的目录或配置不符合 Toffee 结构约定，"
            "后续 fixture、环境和构建都无法按登记加载。"
            "下面保留检查器给出的原始诊断，请逐条修正所指的文件或字段后重试；"
            "不要删除或跳过工程检查：\n- "
            + "\n- ".join(diagnostics))
    return report


def original_documents(workspace, layout, documents):
    """Exclude the maintained design and verification contracts from a path-keyed inventory."""
    if not isinstance(documents, dict):
        raise ValueError("results/input_inventory.json 的 documents 必须是工作区相对路径到值的映射。")
    maintained = {(layout['root'] / layout[key]).resolve() for key in ('design_spec', 'verification_spec')}
    return {name: value for name, value in documents.items()
            if local_path(workspace, name).resolve() not in maintained}


def line_map_documents(documents, inventory):
    """Select inventoried documents with physical text lines, preserving their recorded hashes."""
    texts = {name: identity for name, identity in documents.items() if Path(name).suffix.lower() in TEXT_SPEC_SUFFIXES}
    texts.update({entry["text"]: entry["sha256"] for entry in inventory.get("pdf_text", {}).values()})
    return texts


def inspect_inputs(workspace, dut, project="ut_project", documents=None, rtl_dirs=None, mode="auto", *, layout=None, projected=None, selection=None):
    """Discover real inputs; document existence selects preparation, not specification trust."""
    root = Path(workspace).resolve()
    if layout is None:
        layout = project_layout(root, dut, project)
    if mode not in {"auto", "provided", "derive"}:
        raise ValueError("runtime_options.ut_document_mode 的资料模式只能是 auto、provided 或 derive。")
    if projected is None:
        selection = launch_inputs(root, dut)

    def inputs(value, *, allow_root=False):
        """Enumerate logical destinations paired with their actual readable sources."""
        path = local_path(root, value, allow_root=allow_root)
        if projected is not None:
            matches = [(name, source) for name, source in projected.items() if name.is_relative_to(path)]
            return path, bool(matches), matches
        paths = path.rglob("*") if path.is_dir() else [path]
        return path, path.exists(), ((item, item) for item in paths)
    if selection:
        if documents is None:
            documents = selection["document_paths"]
        if rtl_dirs is None:
            rtl_dirs = selection["rtl_paths"]
    inventory = local_path(root, (Path(project) / 'results/input_inventory.json').as_posix())
    if projected is not None:
        inventory = projected.get(inventory)
    if inventory is not None and inventory.is_file():
        saved = json.loads(inventory.read_text())
        if not isinstance(saved, dict) or saved.get('dut') != dut or saved.get('project') != project:
            raise ValueError('现有 input_inventory.json 不属于所选 DUT/工程；不要覆盖或移动原登记。')
        for field in ("document_paths", "rtl_paths"):
            if field not in saved:
                raise ValueError(f"results/input_inventory.json 缺少 {field}。")
            paths = saved[field]
            if paths is not None:
                if not isinstance(paths, list):
                    raise ValueError(f"results/input_inventory.json 的 {field} 必须是路径列表或 null。")
                for path in paths:
                    local_path(root, path, allow_root=field == "rtl_paths")
        if documents is None:
            documents = saved["document_paths"]
        if rtl_dirs is None:
            rtl_dirs = saved["rtl_paths"]
    # Preserve automatic discovery as well as explicit directory and file selections.
    registered = {"document_paths": documents, "rtl_paths": rtl_dirs}
    if documents is None:
        candidates = [f"{dut}/README.md", f"{dut}/Doc", f"{dut}_Doc", "inputs/docs",
                      *[(Path(project) / path).as_posix() for path in layout["design_specs"]]]
    else:
        candidates = documents
    files = {}
    for value in candidates:
        path, exists, paths = inputs(value)
        exact = projected.get(path) if projected is not None else path
        if documents is not None and exact is not None and exact.is_file() and path.suffix.lower() not in DOCUMENT_SUFFIXES:
            raise ValueError(f"不支持指定的资料 {value}，请提供 .md、.txt、.rst 或 .pdf 文件。")
        for logical, item in paths:
            resolved = item.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError(f"Input symlink escapes workspace: {item}")
            if (logical.resolve() == root / "README.md" and item.is_file()
                    and WORKSPACE_README_MARKER in item.read_text(encoding="utf-8")):
                continue
            if logical.resolve().is_relative_to(layout["root"] / "results/documents"):
                continue
            if not item.is_file() or item.suffix.lower() not in DOCUMENT_SUFFIXES:
                continue
            if not has_content(item):
                if item.suffix.lower() == ".pdf":
                    raise ValueError(f"{item} 是空 PDF，请提供完整资料后重新盘点。")
                if documents is not None and path == logical:
                    raise ValueError(f"指定的资料 {value} 为空，请补充有效内容后重新盘点。")
                continue
            files[logical.relative_to(root).as_posix()] = item
        if documents is not None and not exists:
            raise FileNotFoundError(f"Explicit document not found: {value}")
    found = {}
    for name, item in original_documents(root, layout, files).items():
        if item.suffix == ".md" and "<!-- toffee-ut:unfilled -->" in item.read_text():
            continue
        found[name] = cached_digest(item)
    sources = {}
    selectors = rtl_dirs if rtl_dirs is not None else [f"{dut}_RTL", dut, f"{project}/rtl"]
    for value in selectors:
        path, exists, paths = inputs(value, allow_root=True)
        exact = projected.get(path) if projected is not None else path
        if rtl_dirs is not None and exact is not None and exact.is_file() and path.suffix not in RTL_SUFFIXES:
            raise ValueError(f"不支持指定的 RTL 输入 {value}，请提供 .v、.sv、.vh、.svh、.scala 或 .fir 文件。")
        for logical, item in paths:
            if not item.resolve().is_relative_to(root):
                raise ValueError(f"RTL 符号链接指向工作区外：{item}。")
            if item.is_file() and item.suffix in RTL_SUFFIXES:
                if not has_content(item):
                    raise ValueError(f"RTL 输入 {item.relative_to(root)} 为空，请提供完整源码后重新盘点。")
                sources[logical.relative_to(root).as_posix()] = cached_digest(item)
        if rtl_dirs is not None and not exists:
            raise FileNotFoundError(f"找不到指定的 RTL 输入：{value}。")
    if selection:
        check_selection("ut_documents", found, selection["document_paths"])
        check_selection("ut_rtl_dirs", sources, selection["rtl_paths"])
        registered = selection
    if mode == "provided" and not found:
        raise ValueError("provided 模式要求至少提供一份非空文档。")
    return {"dut": dut, "project": project, "testbench": layout["testbench"], "bench": layout['bench'],
            "document_mode": "provided" if (mode == "provided" or mode == "auto" and found) else "derive",
            "documents": found, "rtl": sources,
            "environment": layout["environment"], "tests": layout["tests"],
            "design_spec": layout["design_spec"], "verification_spec": layout["verification_spec"], **registered}


def scaffold(workspace, dut, project="ut_project", native_package=None, *, authorize=lambda paths: None):
    """Use Toffee's init for a new layout; add only UT contracts to an existing layout."""
    root = Path(workspace).resolve()
    layout = project_layout(root, dut, project)
    target = layout["root"]
    if target.resolve() != target:
        raise ValueError("请使用工程的原始路径，不要使用符号链接。")
    check, init = toffee_project_api()
    established = has_layout(target)
    if established:
        check_layout(target)
    package_parts = [target.name]
    parent = target.parent
    while (parent / "__init__.py").is_file():
        package_parts.insert(0, parent.name)
        parent = parent.parent
    package = ".".join(package_parts)
    template_root = Path(__file__).resolve().parents[1] / "templates/project"
    renderer = Environment(loader=FileSystemLoader(template_root), undefined=StrictUndefined,
                           keep_trailing_newline=True, autoescape=False)
    context = {"DUT": dut, "TESTS": ' '.join(layout['tests'])}
    inventory = inspect_inputs(root, dut, project, layout=layout)
    created, preserved = [], []
    pending = {}
    # Toffee owns the verification source tree. These are UT contracts and
    # runner settings only; no alternative Python scaffold is rendered here.
    for source in sorted(template_root.rglob("*")):
        if not source.is_file() or source.suffix != ".j2":
            continue
        relative = source.relative_to(template_root).as_posix()
        rendered_name = renderer.from_string(relative[:-3]).render(context)
        if layout["registered"]:
            continue
        destination = local_path(root, (Path(project) / rendered_name).as_posix())
        if destination.exists() or destination.is_symlink():
            preserved.append(destination.relative_to(root).as_posix())
            continue
        pending[destination] = renderer.get_template(relative).render(context)
    metadata = target / "workspace.json"
    if layout["registered"]:
        preserved.extend((path.relative_to(root).as_posix() for path in
                          (metadata, target / "ucv.json", target / "conftest.py", target / "pytest.ini") if path.exists()))
    elif not metadata.exists():
        environment = layout["environment"]
        if (target / layout['bench'] / 'env').is_dir():
            environment = (Path(layout['bench']) / 'env/__init__.py').as_posix()
        pending[metadata] = json.dumps({"schema": 2, "fixtures": "conftest.py", "duts": {dut: {
            "testbench": layout["testbench"], "environment": environment,
            "tests": layout["tests"], "design_spec": layout["design_spec"],
            "verification_spec": layout["verification_spec"]}}}, indent=2) + "\n"
    from ..verification_report.rendering import (
        WORKSPACE_README_START, render_report_template, render_workspace_readme,
        validate_report, validate_workspace_readme,
    )

    report = direct_path(local_path(root, (Path(project) / "docs/Report.md").as_posix()))
    if report.exists():
        validate_report(report.read_bytes(), dut)
    else:
        pending[report] = render_report_template(dut)
        validate_report(pending[report], dut)
    workspace_readme = direct_path(local_path(root, "README.md"))
    workspace_update = None
    readme_revision = file_revision(workspace_readme) if workspace_readme.exists() else None
    readme_bytes = workspace_readme.read_bytes() if readme_revision is not None else None
    navigation_ready = readme_bytes is None or WORKSPACE_README_START.encode() in readme_bytes
    if navigation_ready:
        expected = render_workspace_readme(dut, project, layout, inventory)
        validate_workspace_readme(expected, dut, project, expected_text=expected)
        if readme_bytes != expected.encode("utf-8"):
            workspace_update = expected.encode("utf-8")
    if readme_bytes is not None and workspace_update is None:
        preserved.append("README.md")
    if not established and native_package is None and (root / dut / "__init__.py").is_file():
        native_package = dut
    link = local_path(root, (Path(project) / "dut" / dut).as_posix())
    native = None
    if native_package:
        native = local_path(root, native_package)
        if not (native / "__init__.py").is_file():
            raise ValueError("原生包目录中必须有 Picker 的 __init__.py。")
        if (link.exists() or link.is_symlink()) and link.resolve() != native.resolve():
            raise ValueError("指定的原生包与工程现有 DUT 冲突，本次没有替换任何文件。")
    new_link = native is not None and not link.exists() and not link.is_symlink()
    folders = []
    if not established:
        # Stage only the Toffee-owned skeleton to obtain its actual write set.
        # No adopted sources or DUT bytes are copied into this temporary area.
        with TemporaryDirectory(prefix='toffee-ut-init-') as scratch:
            skeleton = init(scratch).root
            if not check(skeleton).ok:
                raise ValueError('Toffee init 生成的布局未通过 Toffee check；未修改工程。')
            for source in sorted(skeleton.rglob('*')):
                dest = local_path(target, source.relative_to(skeleton).as_posix())
                if dest.exists() or dest.is_symlink():
                    raise ValueError(f'保留现有文件：Toffee 骨架路径已被占用 {dest}')
                if source.is_dir():
                    folders.append(dest)
                else:
                    pending[dest] = source.read_text(encoding='utf-8')
    authorize([*folders, *pending, *([workspace_readme] if workspace_update is not None else []),
               *([link] if new_link else [])])
    if workspace_update is not None:
        current_revision = file_revision(workspace_readme) if workspace_readme.exists() else None
        if workspace_readme.is_symlink() or current_revision != readme_revision:
            raise ValueError("README.md 在生成期间发生变化，请保留当前内容并重新调用 UTProject(action=\"scaffold\")。")
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=False)
        created.append(folder.relative_to(root).as_posix())
    for destination, contents in pending.items():
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x") as stream:
            stream.write(contents)
        created.append(destination.relative_to(root).as_posix())
    if workspace_update is not None:
        if readme_revision is None:
            # Create-only publication preserves a README added after authorization.
            write_once(workspace_readme, workspace_update)
        else:
            with NamedTemporaryFile(dir=root, delete=False) as stream:
                staged = Path(stream.name)
                try:
                    stream.write(workspace_update)
                    stream.close()
                    if workspace_readme.is_symlink() or file_revision(workspace_readme) != readme_revision:
                        raise ValueError("README.md 在生成期间发生变化，请保留当前内容并重新调用 UTProject(action=\"scaffold\")。")
                    staged.chmod(workspace_readme.stat().st_mode & 0o777)
                    staged.replace(workspace_readme)
                finally:
                    staged.unlink(missing_ok=True)
        created.append("README.md")
    if new_link:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(native, target_is_directory=True)
        created.append(link.relative_to(root).as_posix())
    check_layout(target)
    validate_report((target / "docs/Report.md").read_bytes(), dut)
    if navigation_ready:
        validate_workspace_readme(workspace_readme.read_bytes(), dut, project)
    return {"project": project, "package": package, "created": created, "preserved": preserved,
            "adopted": layout["registered"], "testbench": layout["testbench"],
            "design_spec": layout["design_spec"], "verification_spec": layout["verification_spec"],
            "workspace_readme": "README.md" if navigation_ready else None,
            "next_action": "Complete design and verification specs, then implement the DUT environment and scenarios."}


def package_root(project):
    """Find the import root of a standalone project or an existing suites.* package."""
    parent = Path(project).resolve().parent
    while (parent / "__init__.py").is_file():
        parent = parent.parent
    return parent

"""Toffee project integration and non-destructive UT-specific input registration."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .launch_inputs import DOCUMENT_SUFFIXES, RTL_SUFFIXES, TEXT_SPEC_SUFFIXES, launch_inputs
from .layout import project_layout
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
            "缺少该接口就无法运行 Toffee 的结构检查，工程会绕过工程边界校验。"
            "如装有旧的 pytoffee 或 toffee-test，请先移除冲突发行版，再执行 "
            "`python -m pip install --force-reinstall --no-cache-dir 'uc-toffee[runner]>=2.5.0,<3'`。"
        ) from error
    required = ("Agent", "Bundle", "Driver", "Monitor", "Scoreboard")
    missing = [name for name in required if not hasattr(toffee, name)]
    if missing:
        raise ValueError(
            f"Toffee 的工程检查需要公开导出 {', '.join(missing)}，"
            f"但实际从 {toffee.__file__} 加载的 toffee 缺少这些名字。"
            "混装的旧发行版会让工程结构检查失效或行为不一致。"
            "请移除旧的 pytoffee 或 toffee-test，再执行 "
            "`python -m pip install --force-reinstall --no-cache-dir 'uc-toffee[runner]>=2.5.0,<3'`。"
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


def has_layout(root, *, includes=None):
    """Distinguish existing source/configuration from inputs staged for a new project."""
    return any((includes is None or includes(root / name)) and
               ((root / name).exists() or (root / name).is_symlink()) for name in
               ('workspace.json', 'toffee.toml', 'testbenches', 'env', 'env.py', 'tests', 'conftest.py', 'pytest.ini'))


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


def inspect_inputs(workspace, dut, project="ut_project", documents=None, rtl_dirs=None, mode="auto", *, layout=None):
    """Discover real inputs; document existence selects preparation, not specification trust."""
    root = Path(workspace).resolve()
    if layout is None:
        layout = project_layout(root, dut, project)
    if mode not in {"auto", "provided", "derive"}:
        raise ValueError("资料模式只能是 auto、provided 或 derive。")
    selection = launch_inputs(root, dut)
    if selection:
        if documents is None:
            documents = selection["document_paths"]
        if rtl_dirs is None:
            rtl_dirs = selection["rtl_paths"]
    inventory = local_path(root, (Path(project) / 'results/input_inventory.json').as_posix())
    if inventory.is_file():
        saved = json.loads(inventory.read_text())
        if not isinstance(saved, dict) or saved.get('dut') != dut or saved.get('project') != project:
            raise ValueError('现有 input_inventory.json 不属于所选 DUT/工程；不要覆盖或移动原登记。')
        if documents is None:
            if 'document_paths' in saved:
                documents = saved['document_paths']
            else:
                documents = list(original_documents(root, layout, saved['documents'])) or None
        if rtl_dirs is None:
            rtl_dirs = saved['rtl_paths'] if 'rtl_paths' in saved else list(saved['rtl']) or None
    # Preserve automatic discovery as well as explicit directory and file selections.
    registered = {"document_paths": documents, "rtl_paths": rtl_dirs}
    if documents is None:
        candidates = [f"{dut}/README.md", f"{dut}/Doc", f"{dut}_Doc", "inputs/docs",
                      *[(Path(project) / path).as_posix() for path in layout["design_specs"]]]
    else:
        candidates = documents
    # Existing flat DUT workspaces remain usable without relocating their inputs.
    flat_rtl = any((root / f"{dut}{suffix}").is_file() for suffix in (".v", ".sv", ".fir"))
    if documents is None and flat_rtl:
        candidates.extend(["README.md", "Doc"])
    files = {}
    for value in candidates:
        path = local_path(root, value)
        if documents is not None and path.is_file() and path.suffix.lower() not in DOCUMENT_SUFFIXES:
            raise ValueError(f"不支持指定的资料 {value}，请提供 .md、.txt、.rst 或 .pdf 文件。")
        paths = path.rglob("*") if path.is_dir() else [path]
        for item in paths:
            resolved = item.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError(f"Input symlink escapes workspace: {item}")
            if (resolved == root / "README.md" and item.is_file()
                    and WORKSPACE_README_MARKER in item.read_text(encoding="utf-8")):
                continue
            if resolved.is_relative_to(layout["root"] / "results/documents"):
                continue
            if not item.is_file() or item.suffix.lower() not in DOCUMENT_SUFFIXES:
                continue
            if not has_content(item):
                if item.suffix.lower() == ".pdf":
                    raise ValueError(f"{item} 是空 PDF，请提供完整资料后重新盘点。")
                if documents is not None and path == item:
                    raise ValueError(f"指定的资料 {value} 为空，请补充有效内容后重新盘点。")
                continue
            files[item.relative_to(root).as_posix()] = item
        if documents is not None and not path.exists():
            raise FileNotFoundError(f"Explicit document not found: {value}")
    found = {}
    for name, item in original_documents(root, layout, files).items():
        if item.suffix == ".md" and "<!-- toffee-ut:unfilled -->" in item.read_text():
            continue
        found[name] = cached_digest(item)
    sources = {}
    selectors = rtl_dirs if rtl_dirs is not None else [f"{dut}_RTL", dut, f"{project}/rtl"]
    if rtl_dirs is None and flat_rtl:
        selectors = [*selectors, *(path.name for path in sorted(root.iterdir())
                     if path.is_file() and path.suffix in RTL_SUFFIXES)]
    for value in selectors:
        path = local_path(root, value, allow_root=True)
        if rtl_dirs is not None and path.is_file() and path.suffix not in RTL_SUFFIXES:
            raise ValueError(f"不支持指定的 RTL 输入 {value}，请提供 .v、.sv、.vh、.svh、.scala 或 .fir 文件。")
        for item in path.rglob("*") if path.is_dir() else [path]:
            if not item.resolve().is_relative_to(root):
                raise ValueError(f"RTL 符号链接指向工作区外：{item}。")
            if item.is_file() and item.suffix in RTL_SUFFIXES:
                if not has_content(item):
                    raise ValueError(f"RTL 输入 {item.relative_to(root)} 为空，请提供完整源码后重新盘点。")
                sources[item.relative_to(root).as_posix()] = cached_digest(item)
        if rtl_dirs is not None and not path.exists():
            raise FileNotFoundError(f"找不到指定的 RTL 输入：{value}。")
    if selection:
        for option, observed, expected in (("ut_documents", found, selection["document_paths"]),
                                            ("ut_rtl_dirs", sources, selection["rtl_paths"])):
            if set(observed) != set(expected):
                raise ValueError(f"runtime_options.{option} 与 Web Launch 输入标签冲突，"
                                 f"选定 {expected[:10]}，实际盘点 {sorted(observed)[:10]}。请核对配置和输入路径。")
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

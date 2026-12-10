"""Toffee project integration and non-destructive UT-specific input registration."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .layout import project_layout
from .paths import digest, local_path, write_json


def toffee_project_api():
    """Require a consistent public project interface and its checker dependencies."""
    try:
        import toffee
        from toffee.project import check_project, init_project
    except ImportError as error:
        raise ValueError(
            "Project setup requires a consistent uc-toffee>=2.4,<3 installation; "
            f"the toffee.project import failed: {error}. Remove legacy/conflicting "
            "pytoffee or toffee-test distributions if installed, then reinstall with "
            "`python -m pip install --force-reinstall --no-cache-dir 'uc-toffee[runner]>=2.4,<3'`."
        ) from error
    required = ("Agent", "Bundle", "Driver", "Monitor", "Scoreboard")
    missing = [name for name in required if not hasattr(toffee, name)]
    if missing:
        raise ValueError(
            "Toffee's project checker requires public exports "
            f"{', '.join(missing)}; loaded toffee from {toffee.__file__}. "
            "Remove legacy/conflicting pytoffee or toffee-test distributions if installed, "
            "then reinstall with `python -m pip install --force-reinstall --no-cache-dir "
            "'uc-toffee[runner]>=2.4,<3'`."
        )
    return check_project, init_project


def check_layout(root):
    """Run Toffee's no-import structural check and report the actual diagnostics."""
    check, _ = toffee_project_api()
    report = check(root)
    if not report.ok:
        raise ValueError('Toffee 工程检查未通过：' + '; '.join(str(item) for item in report.diagnostics[:8]))
    return report


def has_layout(root):
    """Distinguish existing source/configuration from inputs staged for a new project."""
    return any((root / name).exists() or (root / name).is_symlink() for name in
               ('workspace.json', 'toffee.toml', 'testbenches', 'env', 'env.py', 'tests', 'conftest.py', 'pytest.ini'))


def original_documents(workspace, layout, documents):
    """Exclude the maintained design and verification contracts from a path-keyed inventory."""
    if not isinstance(documents, dict):
        raise ValueError("results/input_inventory.json: documents must be a mapping of workspace-relative paths")
    maintained = {(layout['root'] / layout[key]).resolve() for key in ('design_spec', 'verification_spec')}
    return {name: value for name, value in documents.items()
            if local_path(workspace, name).resolve() not in maintained}


def inspect_inputs(workspace, dut, project="ut_project", documents=None, rtl_dirs=None, mode="auto"):
    """Discover real inputs; document existence selects preparation, not specification trust."""
    root = Path(workspace).resolve()
    layout = project_layout(root, dut, project)
    if mode not in {"auto", "provided", "derive"}:
        raise ValueError("document mode must be auto, provided or derive")
    inventory = local_path(root, (Path(project) / 'results/input_inventory.json').as_posix())
    if inventory.is_file():
        saved = json.loads(inventory.read_text())
        if saved.get('dut') != dut or saved.get('project') != project:
            raise ValueError('现有 input_inventory.json 不属于所选 DUT/工程；不要覆盖或移动原登记。')
        if documents is None:
            if 'document_paths' in saved:
                documents = saved['document_paths']
            else:
                documents = list(original_documents(root, layout, saved['documents'])) or None
        if rtl_dirs is None:
            rtl_dirs = saved.get('rtl_paths', list(saved['rtl']) or None)
    # Keep explicitly registered selectors relative; discovered defaults remain
    # discoverable until the first real inventory is written.
    registered = {key: paths for key, paths in (('document_paths', documents), ('rtl_paths', rtl_dirs)) if paths is not None}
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
        paths = path.rglob("*") if path.is_dir() else [path]
        for item in paths:
            if not item.resolve().is_relative_to(root):
                raise ValueError(f"Input symlink escapes workspace: {item}")
            if item.is_file() and item.suffix.lower() in {".md", ".txt", ".pdf", ".rst"} and item.stat().st_size:
                files[item.relative_to(root).as_posix()] = item
        if documents is not None and not path.exists():
            raise FileNotFoundError(f"Explicit document not found: {value}")
    found = {}
    for name, item in original_documents(root, layout, files).items():
        if item.suffix == ".md" and "<!-- toffee-ut:unfilled -->" in item.read_text():
            continue
        found[name] = digest(item)
    sources = {}
    selectors = rtl_dirs if rtl_dirs is not None else [f"{dut}_RTL", dut, f"{project}/rtl"]
    if rtl_dirs is None and flat_rtl:
        selectors = [*selectors, *(path.name for path in sorted(root.iterdir())
                     if path.is_file() and path.suffix in {".v", ".sv", ".vh", ".svh", ".scala", ".fir"})]
    for value in selectors:
        path = local_path(root, value, allow_root=True)
        for item in path.rglob("*") if path.is_dir() else [path]:
            if not item.resolve().is_relative_to(root):
                raise ValueError(f"RTL symlink escapes workspace: {item}")
            if item.is_file() and item.suffix in {".v", ".sv", ".vh", ".svh", ".scala", ".fir"}:
                sources[item.relative_to(root).as_posix()] = digest(item)
        if rtl_dirs is not None and not path.exists():
            raise FileNotFoundError(f"Explicit RTL input not found: {value}")
    if mode == "provided" and not found:
        raise ValueError("provided mode requires at least one nonempty document")
    return {"dut": dut, "project": project, "testbench": layout["testbench"], "bench": layout['bench'],
            "document_mode": "provided" if (mode == "provided" or mode == "auto" and found) else "derive",
            "documents": found, "rtl": sources,
            "environment": layout["environment"], "tests": layout["tests"],
            "design_spec": layout["design_spec"], "verification_spec": layout["verification_spec"], **registered}


def save_inventory(path, inventory):
    """Preserve unchanged registration bytes so inspection does not stale signed runs."""
    if path.is_file():
        previous = json.loads(path.read_text())
        if all(key in inventory and inventory[key] == value for key, value in previous.items()):
            return
    write_json(path, inventory)


def scaffold(workspace, dut, project="ut_project", native_package=None, *, authorize=lambda paths: None):
    """Use Toffee's init for a new layout; add only UT contracts to an existing layout."""
    root = Path(workspace).resolve()
    layout = project_layout(root, dut, project)
    target = layout["root"]
    if target.resolve() != target:
        raise ValueError('Choose the original project path, not a symbolic link')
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
    template_root = Path(__file__).parent / "templates/project"
    renderer = Environment(loader=FileSystemLoader(template_root), undefined=StrictUndefined,
                           keep_trailing_newline=True, autoescape=False)
    context = {"DUT": dut, "TESTS": ' '.join(layout['tests'])}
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
    if not established and native_package is None and (root / dut / "__init__.py").is_file():
        native_package = dut
    link = local_path(root, (Path(project) / "dut" / dut).as_posix())
    native = None
    if native_package:
        native = local_path(root, native_package)
        if not (native / "__init__.py").is_file():
            raise ValueError("native_package must contain a Picker __init__.py")
        if (link.exists() or link.is_symlink()) and link.resolve() != native.resolve():
            raise ValueError("The requested native package conflicts with the existing project DUT; nothing was replaced")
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
    authorize([*folders, *pending, *([link] if new_link else [])])
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=False)
        created.append(folder.relative_to(root).as_posix())
    for destination, contents in pending.items():
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x") as stream:
            stream.write(contents)
        created.append(destination.relative_to(root).as_posix())
    if new_link:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(native, target_is_directory=True)
        created.append(link.relative_to(root).as_posix())
    check_layout(target)
    return {"project": project, "package": package, "created": created, "preserved": preserved,
            "adopted": layout["registered"], "testbench": layout["testbench"],
            "design_spec": layout["design_spec"], "verification_spec": layout["verification_spec"],
            "next_action": "Complete design and verification specs, then implement the DUT environment and scenarios."}


def package_root(project):
    """Find the import root of a standalone project or an existing suites.* package."""
    parent = Path(project).resolve().parent
    while (parent / "__init__.py").is_file():
        parent = parent.parent
    return parent

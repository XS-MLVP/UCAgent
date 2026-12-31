"""Parse the current project sources without requiring a complete simulation build."""

from pathlib import Path
from shlex import join
from tempfile import TemporaryDirectory

from ..component import Fill, load_description, load_fill_as_include
from ..resources import base_source_root, uvm_home
from ._layout import work_dir
from .dut import plan_dut, resolve_dut_ports
from .env import plan_project_env
from .tb import render_tb_top
from .test import plan_test_sources, sync_test_paths


def check_project_syntax(description: Path, *, wired: bool = False, testplan: Path | None = None) -> None:
    from pyslang import DiagnosticEngine, Driver

    description = description.resolve()
    project = description.parent
    document = load_description(description)

    def read_draft_fill(path: Path, field: str, filename: str) -> Fill:
        target = path.parent / filename
        if path == description and not target.exists() and not target.is_symlink():
            return Fill(Path(filename), "")
        return load_fill_as_include(path, field, filename, relative_to=project)

    env = plan_project_env(description, document, read_fill=read_draft_fill, draft=True, testplan=testplan)
    dut = plan_dut(description, document["tb"], env.agents, allow_pending_ports=not wired)
    ports = resolve_dut_ports(description, dut, env.agents) if wired else None
    top_fill = read_draft_fill(description, "tb.top_fill", dut.top_fill.as_posix()) if dut.top_fill else None

    sources = dict(env.sources)
    planned_fills = set(env.coverage_fills)
    if testplan is not None:
        plan_file = testplan
        testplan = load_description(plan_file)
        if not isinstance(testplan, dict):
            raise ValueError(f"{plan_file}: Test plan must be a YAML mapping")
        if testplan.get("testpoints"):
            config = sync_test_paths(description, plan_file, document.get("tests", {}), work_dir(description, document))
            tests = plan_test_sources(plan_file, description, env, config, draft=True)
            sources.update(tests.sources)
            planned_fills.update(tests.fill_paths)
    sources[Path("tb_top.sv")] = render_tb_top(
        env, dut_module=dut.module if wired else None, ports=ports, top_fill=top_fill, include_tests=False,
    )

    bases = base_source_root()
    base_dirs = [bases / "agent", bases / "env"]
    base_packages = [base / f"uc_{base.name}_base_pkg.sv" for base in base_dirs]
    with TemporaryDirectory(prefix="ucuvmgen-sv-syntax-") as directory:
        generated = Path(directory)
        for path, source in sources.items():
            target = generated / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")
        for path in planned_fills:
            if not path.exists() and path.is_relative_to(project):
                target = generated / path.relative_to(project)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch(exist_ok=True)
        roots = [generated / name for name in sources if name.suffix == ".sv"]
        agent_dirs = sorted({path.parent for path in roots if path.name.endswith("_agent_pkg.sv")})
        includes = [uvm_home() / "src", *base_dirs, generated, *agent_dirs, project]

        driver = Driver()
        driver.addStandardArgs()
        argv = [
            "slang",
            *(f"+incdir+{path}" for path in includes),
            *map(str, base_packages),
            "-F", str(dut.filelist.resolve()),
            *map(str, roots),
        ]
        if not driver.parseCommandLine(join(argv)) or not driver.processOptions() or not driver.parseAllSources():
            raise ValueError(f"{dut.filelist}: Could not read the project SystemVerilog file list")
        errors = [error for tree in driver.syntaxTrees for error in tree.diagnostics if error.isError()]
        if errors:
            detail = DiagnosticEngine.reportAll(driver.sourceManager, errors[:8]).strip()
            raise ValueError(f"Project SystemVerilog syntax check failed\n{detail}")

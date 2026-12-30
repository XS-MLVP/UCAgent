"""Validate a reusable Agent independently of a testbench."""

from pathlib import Path
from tempfile import TemporaryDirectory

from ..component import Fill, load_fill_as_include, load_nonempty_fill
from ..resources import uvm_home
from .agent import AgentPlan, plan_agent
from .interface import read_interface_signals


def _read_implemented_fill(description: Path, field: str, filename: str) -> Fill:
    load_nonempty_fill(description, field, filename)
    return load_fill_as_include(description, field, filename)


def _check_syntax(plan: AgentPlan, project: Path) -> frozenset[str]:
    from pyslang import DiagnosticEngine, SourceManager, SyntaxTree

    library = uvm_home() / "src"
    source_manager = SourceManager()
    with TemporaryDirectory(prefix="ucuvmgen-agent-syntax-") as directory:
        generated = Path(directory)
        for include_dir in (generated, project, library):
            source_manager.addUserDirectories(str(include_dir))

        roots = []
        for name, source in plan.sources.items():
            path = generated / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
            if path.suffix == ".sv":
                roots.append(str(path))

        tree = SyntaxTree.fromFiles(roots, source_manager)
        errors = [diagnostic for diagnostic in tree.diagnostics if diagnostic.isError()]
        if errors:
            raise ValueError(DiagnosticEngine.reportAll(source_manager, errors[:8]).strip())

    interface = f"{plan.interface_type}.sv"
    return read_interface_signals(plan.sources[interface], interface, (project, library))


def check_agent(description: Path) -> tuple[str, str] | None:
    """Return the first Agent or syntax diagnostic, if validation fails."""
    try:
        plan = plan_agent(description, read_fill=_read_implemented_fill)
    except (OSError, RuntimeError, ValueError) as error:
        return "agent", str(error)

    try:
        signals = _check_syntax(plan, description.resolve().parent)
    except (OSError, RuntimeError, ValueError) as error:
        return "syntax", str(error)

    unknown = plan.driven_signals - signals
    if unknown:
        names = ", ".join(sorted(unknown))
        return "agent", f"{description}: interface.drives references undeclared interface signals: {names}"
    return None

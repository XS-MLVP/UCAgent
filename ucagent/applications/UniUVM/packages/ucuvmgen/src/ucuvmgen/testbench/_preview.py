"""Build the testbench reference sources and project-owned Agent previews."""

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Literal

from ..component import load_description
from ..output import generated_source, validate_preview_files, write_components
from ..agent._preview import obsolete_agent_preview_files, plan_agent_preview
from ._layout import work_dir
from .env import validate_env_description
from .tb import TestbenchPlan, obsolete_tb_outputs, plan_tb, plan_tb_preview, tb_top_skeleton


PreviewCategory = Literal["preview", "preview_wiring", "preview_implementation"]


def _plan_project_preview(
    description: Path, *, testplan: Path,
) -> TestbenchPlan:
    bench = plan_tb(description, draft=True, testplan=testplan)
    return include_agent_previews(description.resolve(), load_description(description), bench)


def include_agent_previews(description: Path, document: dict, bench: TestbenchPlan) -> TestbenchPlan:
    project = description.parent
    agents = validate_env_description(description, document)
    root = work_dir(description, document)
    preview = root / "preview"
    sources = {preview / path: source for path, source in bench.sources.items()}
    inputs = list(bench.input_files)
    obsolete = list(obsolete_tb_outputs(bench, project / preview))

    # Reused Agents always appear in the assembled preview. Own only the previews in the project Agent library.
    library = project / root / "agents"
    specs = dict.fromkeys((project / agent.spec).resolve() for agent in agents)
    for spec in specs:
        if not spec.is_relative_to(library):
            continue
        plan = plan_agent_preview(spec)
        output = spec.parent / "preview"
        prefix = output.relative_to(project)
        sources.update({prefix / name: source for name, source in plan.sources.items()})
        inputs.extend(plan.input_files)
        obsolete.extend(obsolete_agent_preview_files(plan, output))

    return TestbenchPlan(sources, tuple(inputs), tuple(path.relative_to(project) for path in obsolete))


def refresh_testbench_preview(
    description: Path, *, testplan: Path, check_path: Callable[[Path], None] | None = None,
) -> list[Path]:
    """Refresh project and local Agent previews for a wired testbench."""
    if testplan is None:
        raise ValueError("Refreshing the preview requires an explicit test plan path.")
    project = description.resolve().parent
    plan = _plan_project_preview(description, testplan=testplan)
    sources = {project / path: source for path, source in plan.sources.items()}
    obsolete = tuple(project / path for path in plan.obsolete)
    if check_path is not None:
        for path in (*sources, *obsolete):
            check_path(path)
    return write_components(sources, input_files=plan.input_files, obsolete=obsolete)


def validate_wired_preview(description: Path, *, testplan: Path) -> None:
    plan = _plan_project_preview(description, testplan=testplan)
    project = description.resolve().parent
    validate_preview_files(
        {project / path: source for path, source in plan.sources.items()},
        (project / path for path in plan.obsolete),
    )


def _preview_category(path: Path, preview: Path, coverage: Path) -> PreviewCategory:
    if path == preview / "rtl.f":
        return "preview_wiring"
    if path == coverage or path.is_relative_to(preview / "tests"):
        return "preview_implementation"
    return "preview"


def preview_diagnostics(
    description: Path, *, testplan: Path | None,
) -> Iterator[tuple[PreviewCategory, str]]:
    description = description.resolve()
    project = description.parent
    document = load_description(description)
    bench = plan_tb_preview(description, document, testplan=testplan, discover_plan=False)
    plan = include_agent_previews(description, document, bench)
    preview = work_dir(description, document) / "preview"
    coverage = preview / "env" / f"{document['name']}_coverage.svh"
    for path, source in plan.sources.items():
        target = project / path
        category = _preview_category(path, preview, coverage)
        if not target.is_file():
            yield category, f"Preview file is missing: {target}. Refresh the preview."
            continue
        actual = target.read_bytes()
        expected = generated_source(source)
        if actual == expected.encode("utf-8"):
            continue
        if category == "preview_implementation" and testplan is None:
            # Planned comments and bins may depend on a plan supplied during generation.
            continue
        if path == preview / "tb_top.sv" and tb_top_skeleton(actual.decode("utf-8", errors="replace")) == tb_top_skeleton(expected):
            category = "preview_wiring"
        yield category, f"Preview file is out of sync with its inputs: {target}. Refresh the preview."

    for path in plan.obsolete:
        yield _preview_category(path, preview, coverage), f"Preview contains an obsolete generated file: {project / path}. Refresh the preview."

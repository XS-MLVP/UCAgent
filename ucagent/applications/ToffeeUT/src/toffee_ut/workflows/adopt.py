"""Scope a handoff for a verification project that already exists."""

from pathlib import Path

from ucagent import PluginWorkflow

from ..workspace.paths import local_path
from ..workspace.project_setup import check_layout
from ._task_scope import adoption_report_path, stage_catalog, validate_task_selection


def get_workflow(root):
    """Register the handoff stages and their optional skills."""
    return PluginWorkflow(
        manual_launch=False,
        name="adopt", in_place_for=("ut",), config_file=root / "workflows/adopt.yaml", template_context_factory=prepare_context,
        guide_doc_paths=(root / "guide_doc",), skill_paths=(root / "skills",),
    )


def prepare_context(cfg, context):
    """Prepare a read-only project handoff without scaffolding or changing verification inputs."""
    root = local_path(context["WORKSPACE"], context["OUT"], allow_root=True)
    if not root.is_dir():
        raise ValueError("Task adoption needs an existing project; select its path with --output")
    check_layout(root)
    catalog = stage_catalog()
    task = cfg.get_value("runtime_options.ut_task", "")
    validate_task_selection(task, cfg.get_value("runtime_options.ut_task_stages", None), catalog)
    report = local_path(context["WORKSPACE"], adoption_report_path(context["OUT"], context["DUT"]))
    return {"UT_TASK": task or "明确用户这次想解决的问题和验收条件",
            "ADOPTION_REPORT": report.relative_to(Path(context["WORKSPACE"]).resolve()).as_posix(),
            "UT_STAGE_CATALOG": "\n".join(f"{name}: {row['description']}" for name, row in catalog.items())}

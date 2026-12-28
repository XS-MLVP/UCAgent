"""Reproduce selected CASEs already recorded in the operator's UT project."""

from ucagent import PluginWorkflow

from ._project_failure_review import prepare_case_context


def get_workflow(root):
    """Register in-project reproduction and its stage definition."""
    return PluginWorkflow(
        manual_launch=False,
        name="review", in_place_for=("ut",), config_file=root / "workflows/review.yaml",
        guide_doc_paths=(root / "guide_doc",), template_context_factory=prepare_context,
    )


def prepare_context(cfg, context):
    """Bind the selected CASEs to reproduction-only authority."""
    return prepare_case_context(cfg, context, mode='reproduce')

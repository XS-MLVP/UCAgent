"""Try an authorized candidate fix for reproduced CASEs in an existing UT project."""

from ucagent import PluginWorkflow

from ._project_failure_review import prepare_case_context


def get_workflow(root):
    """Register candidate verification and its stage definition."""
    return PluginWorkflow(
        manual_launch=False,
        name="fix", in_place_for=("ut",), config_file=root / "workflows/fix.yaml",
        guide_doc_paths=(root / "guide_doc",), template_context_factory=prepare_context,
    )


def prepare_context(cfg, context):
    """Require operator opt-in and an accepted RTL reproduction for each selected CASE."""
    return prepare_case_context(cfg, context, mode='fix')

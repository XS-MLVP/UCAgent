"""Generic Diff-Driven single-module incremental UT workflow."""

from pathlib import Path

from ucagent import PluginWorkflow

from ..incremental.lifecycle import (
    INPUT_BUNDLES,
    OPTIONAL_INPUTS,
    PROJECT,
    IncrementalPreparation,
    stage_incremental_sources,
)


def get_workflow(root):
    return PluginWorkflow(
        name="incremental",
        config_file=root / "workflows/incremental.yaml",
        purpose="Diff an accepted baseline UT (inputs/baseline) against updated RTL, updated specs, or an "
                "optional verification supplement (inputs/extra_spec.md), incrementally evolve docs/spec, env, "
                "and tests in an isolated working copy, and publish a refreshed self-contained baseline.",
        manual_launch=False,
        optional_inputs=OPTIONAL_INPUTS,
        input_bundles=INPUT_BUNDLES,
        prepare_workspace=stage_incremental_sources,
        preparation_schema=IncrementalPreparation,
        guide_doc_paths=(root / "guide_doc",),
        template_context_factory=prepare_context,
    )


def prepare_context(cfg, context):
    """Keep incremental output fixed; RunToffee reads saved document_paths from input_inventory.json."""
    if context["OUT"] != PROJECT:
        raise ValueError("Incremental UT requires --output ut_project")
    return {}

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
    """Validate incremental output path without mutating frozen config; RunToffee reads saved input_inventory.json."""
    from ..workspace.paths import local_path

    out = str(context.get("OUT") or "").strip()
    if not out or out in (".", "./"):
        raise ValueError("Incremental UT requires a dedicated project output directory (e.g. --output ut_project)")
    if context.get("WORKSPACE"):
        local_path(context["WORKSPACE"], out, allow_root=False)
    return {}

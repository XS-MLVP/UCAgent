"""Resolve the bundled DVSpec dependency for CLI, plugin and subprocess imports."""

from ucagent.core.plugins import load_plugin

load_plugin("dvspec", check_dependencies=False)

from dvspec import DESIGN_TEMPLATE, PLAN_TEMPLATE
from dvspec.knowledge import load_catalog, lookup
from dvspec.model_views import (
    design_scaffold,
    group_anchor,
    marker,
    model_files,
    render_views,
)
from dvspec.model_yaml import dump_model
from dvspec.verification_model import VerificationModel, draft_model, parse_model

__all__ = [
    "DESIGN_TEMPLATE", "PLAN_TEMPLATE", "VerificationModel", "design_scaffold", "draft_model", "dump_model",
    "group_anchor", "load_catalog", "lookup", "marker", "model_files", "parse_model", "render_views",
]

"""Resolve the bundled DVSpec dependency for CLI, plugin and subprocess imports."""

from ucagent.core.plugins import load_plugin

load_plugin("dvspec", check_dependencies=False)

from dvspec import DESIGN_TEMPLATE, PLAN_TEMPLATE
from dvspec.knowledge import load_catalog, lookup
from dvspec.model_views import (
    csr_appendix,
    design_scaffold,
    group_anchor,
    is_generated,
    marker,
    model_files,
    render_views,
    seal_document,
)
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.package import Package, authored_body, design_navigation, load_package, validate_package
from dvspec.planning import plan_audit
from dvspec.revision import Revision, RevisionRecord, RevisionReview, apply_revision, revision_impact, validate_revision
from dvspec.verification_model import MODEL_VERSION, Source, SourceId, VerificationModel, draft_model, parse_model

__all__ = [
    "DESIGN_TEMPLATE", "PLAN_TEMPLATE", "MODEL_VERSION", "Source", "SourceId", "load_yaml_record",
    "VerificationModel", "design_scaffold", "draft_model", "dump_model",
    "csr_appendix", "group_anchor", "load_catalog", "lookup", "marker", "model_files", "parse_model", "render_views",
    "authored_body", "design_navigation", "is_generated", "load_package", "plan_audit", "seal_document", "validate_package",
    "Package", "Revision", "RevisionRecord", "RevisionReview", "apply_revision", "revision_impact", "validate_revision",
]

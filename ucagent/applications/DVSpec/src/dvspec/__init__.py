"""Portable DVSpec resources and core APIs, independent of any workflow."""

from pathlib import Path

SPEC = Path(__file__).resolve().parent / "spec"
ROOT = SPEC.parents[2]
README = ROOT / "README.md"
INTEGRATION = ROOT / "docs/integration.md"
API = ROOT / "docs/api.md"
DESIGN_TEMPLATE = SPEC / "Design/design_document_zh.md"
PLAN_TEMPLATE = SPEC / "Verification/verification_plan_zh.md"

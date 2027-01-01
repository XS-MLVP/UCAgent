"""RTL2Spec plugin for evidence-backed XiangShan and generic RTL documents."""

from ._distribution import __version__

__all__ = ["validate_generic_evidence", "generate_documents", "revise_documents", "publish_revision"]


def __getattr__(name):
    """Expose the Python entry points without loading the agent during CLI discovery."""
    if name == "validate_generic_evidence":
        from .generic_evidence import validate_generic_evidence

        return validate_generic_evidence
    if name == "generate_documents":
        from .launch import generate_documents

        return generate_documents
    if name in {"revise_documents", "publish_revision"}:
        from . import revision_task

        return getattr(revision_task, name)
    raise AttributeError(name)

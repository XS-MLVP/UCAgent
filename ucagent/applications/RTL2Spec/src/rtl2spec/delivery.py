"""Apply RTL2Spec's edit protection to standard DVSpec projections."""

import hashlib

from ._standard import VerificationModel, render_views


class ModelViewError(ValueError):
    """Identify a projection that cannot be verified or safely replaced."""

    def __init__(self, filename, message):
        """Keep the affected filename available for the stage diagnostic."""
        self.filename = filename
        super().__init__(f"{filename}{message}")


def stamped(body: str) -> str:
    """Detect edits before replacing or handing off a generated document."""
    checksum = hashlib.sha256(body.encode()).hexdigest()
    return f"{body}\n<!-- rtl2spec-view:{checksum} -->\n"


def render_delivery(model: VerificationModel, raw: str, *, preview: bool = False) -> dict[str, str]:
    """Bind the generated plan and index to the producer's delivery contract."""
    return {
        name: stamped(content.removesuffix("\n"))
        for name, content in render_views(model, raw, preview=preview).items()
    }

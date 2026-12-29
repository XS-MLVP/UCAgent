"""Content-based URLs for bundled server UI resources."""

from hashlib import sha256
from pathlib import Path


_STATIC = Path(__file__).resolve().with_name("static")


def static_asset_url(path: str) -> str:
    """Bind a template's bundled asset to its bytes, including in editable installs."""
    digest = sha256((_STATIC / path).read_bytes()).hexdigest()[:16]
    return f"/static/{path}?v={digest}"

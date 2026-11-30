"""Public Python API for the UCAgent framework."""

from .api import PUBLIC_API_NAMES as _PUBLIC_API_NAMES, resolve as _resolve
from .version import __author__, __description__, __email__, __version__, banner, SOURCE_TREE_RUNTIME

__all__ = [
    "__version__",
    "__author__",
    "__email__",
    "__description__",
    "banner",
    "SOURCE_TREE_RUNTIME",
    *_PUBLIC_API_NAMES,
]


def __getattr__(name):
    """Load only declared public symbols, without hiding implementation errors."""
    if name not in _PUBLIC_API_NAMES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = _resolve(name)
    globals()[name] = value
    return value


def __dir__():
    """List public exports together with normal package attributes."""
    return sorted(set(globals()) | set(__all__))

"""Independent Toffee 2 verification workflow and project automation."""

from ._distribution import __version__


def __getattr__(name):
    """Expose read-only evidence verification without loading tool dependencies at discovery."""
    if name == "has_native_run":
        from .evidence import has_native_run

        return has_native_run
    if name == "verify_native_regression":
        from .evidence import verify_native_regression

        return verify_native_regression
    raise AttributeError(name)

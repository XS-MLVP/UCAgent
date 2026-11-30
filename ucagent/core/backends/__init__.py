#coding=utf-8

"""Agent backend package."""

from ucagent.core.backends.base import AgentBackendBase
from ucagent.core.backends.blank import BlankBackend
from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
from ucagent.util.config import Config


def get_backend_class(cfg: Config) -> type[AgentBackendBase]:
    """Resolve the configured backend class without constructing a model client."""
    from importlib import import_module
    backend = cfg.backend.get_value(cfg.backend.key_name, None)
    if backend is None:
        raise ValueError(f"Backend configuration for '{cfg.backend.key_name}' not found.")
    path = backend.get_value("clss", "ucagent.core.backends.langchain.UCAgentLangChainBackend")
    module_name, class_name = path.rsplit(".", 1)
    backend_class = getattr(import_module(module_name), class_name)
    if not isinstance(backend_class, type) or not issubclass(backend_class, AgentBackendBase):
        raise TypeError(f"Backend class {path!r} must inherit AgentBackendBase.")
    return backend_class


def _backend_options(cfg):
    options = cfg.backend.get_value(cfg.backend.key_name).get_value("args", {})
    return options.as_dict() if isinstance(options, Config) else options


def run_backend_startup(workspace, cfg: Config):
    """Prepare shared CLI configuration before any session uses the backend."""
    backend_class = get_backend_class(cfg)
    if issubclass(backend_class, UCAgentCmdLineBackend):
        backend_class.run_startup(workspace, cfg, **_backend_options(cfg))


def get_backend(vagent, cfg: Config) -> AgentBackendBase:
    """Construct the exact backend declared by the resolved configuration."""
    return get_backend_class(cfg)(vagent, cfg, **_backend_options(cfg))

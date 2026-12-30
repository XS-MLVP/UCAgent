"""Select one simulator for both Sync and Run."""

import os

from .base import Backend
from .vcs.backend import BACKEND as VCS
from .verilator.backend import BACKEND as VERILATOR


_BACKENDS = {backend.name: backend for backend in (VCS, VERILATOR)}


def get_backend(name: str) -> Backend:
    if not isinstance(name, str) or name not in _BACKENDS:
        raise ValueError("simulator 应为 vcs 或 verilator")
    return _BACKENDS[name]


def default_simulator() -> str:
    return get_backend(os.environ.get("UCAGENT_UVM_SIMULATOR", "vcs")).name

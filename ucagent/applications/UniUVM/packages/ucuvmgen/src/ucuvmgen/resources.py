"""Locate the UVM library and SystemVerilog base packages shipped with UC UVMGen."""

from pathlib import Path


UVM_VERSION = "1.2"


def base_source_root() -> Path:
    """Return the directory containing the agent and environment sources."""
    return Path(__file__).resolve().parent / "sv"


def uvm_home() -> Path:
    """Return the directory containing the pinned Accellera UVM sources."""
    home = Path(__file__).resolve().parent / "_vendor" / "accellera_uvm_1_2"
    source = home / "src"
    if not (source / "uvm_pkg.sv").is_file() or not (source / "uvm_macros.svh").is_file():
        raise RuntimeError(f"Bundled Accellera UVM {UVM_VERSION} sources are missing from {home}")
    return home

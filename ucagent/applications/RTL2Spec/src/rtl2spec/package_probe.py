"""Import the exact Picker package in a disposable process without creating a DUT."""

import ctypes
import importlib.util
import os
from pathlib import Path
import sys


if __name__ == "__main__":
    package = Path(sys.argv[1])
    expected = sys.argv[2]
    spec = importlib.util.spec_from_file_location("_rtl2spec_probe", package / "__init__.py")
    wrapper = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = wrapper
    spec.loader.exec_module(wrapper)
    dut = getattr(wrapper, f"DUT{package.name}")
    if not isinstance(dut, type):
        raise TypeError(f"DUT{package.name} must be a class")
    simulator = getattr(dut, "SIMULATOR", getattr(wrapper, "SIMULATOR", None))
    if simulator != expected:
        raise ValueError(f"Expected {expected}, found SIMULATOR={simulator!r}")
    # Vendor runtimes may resolve simulator callbacks only when a session starts.
    ctypes.CDLL(str(package / f"libUT{package.name}.so"), mode=os.RTLD_LAZY)
    os.write(int(sys.argv[3]), b"OK")

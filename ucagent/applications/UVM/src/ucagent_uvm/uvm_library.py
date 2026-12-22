"""Expose the bundled library path for the existing module command."""

from ucuvmgen.resources import UVM_VERSION as UVM_VERSION, uvm_home as uvm_home


if __name__ == "__main__":
    print(uvm_home())

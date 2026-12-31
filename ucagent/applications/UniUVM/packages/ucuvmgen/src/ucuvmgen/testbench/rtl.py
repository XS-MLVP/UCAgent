"""Read the instantiated DUT's ports from its RTL compilation list."""

from dataclasses import dataclass
from pathlib import Path
import re
import shlex

from ..component import SV_IDENTIFIER


@dataclass(frozen=True)
class RtlPort:
    width: int
    is_input: bool


def read_ports(filelist: Path, module: str) -> dict[str, RtlPort]:
    """Elaborate the same top module and default parameters used by the generated TB."""
    from pyslang import ArgumentDirection, DiagnosticEngine, Driver, PortSymbol

    if not filelist.is_file():
        raise ValueError(f"tb.dut.filelist references a missing file: {filelist}")

    driver = Driver()
    driver.addStandardArgs()
    args = ["slang", "--top", module, "-F", str(filelist.resolve())]
    if not driver.parseCommandLine(shlex.join(args)) or not driver.processOptions() or not driver.parseAllSources():
        raise ValueError(f"{filelist}: Could not read the RTL file list for DUT {module}. Review the preceding parser errors.")

    compilation = driver.createCompilation()
    errors = [diagnostic for diagnostic in compilation.getAllDiagnostics() if diagnostic.isError()]
    if errors:
        detail = DiagnosticEngine.reportAll(compilation.sourceManager, errors[:5]).strip()
        raise ValueError(f"{filelist}: Could not elaborate DUT {module}:\n{detail}")

    top = next((instance for instance in compilation.getRoot().topInstances if instance.name == module), None)
    if top is None:
        raise ValueError(f"{filelist}: Could not find DUT module {module}")

    ports = {}
    for port in top.body.portList:
        if (
            not isinstance(port, PortSymbol)
            or port.direction not in (ArgumentDirection.In, ArgumentDirection.Out)
            or not port.type.isIntegral
            or not re.fullmatch(SV_IDENTIFIER, port.name)
        ):
            raise ValueError(f"{filelist}: DUT {module} port {port.name} must be an integral input or output")
        ports[port.name] = RtlPort(port.type.bitWidth, port.direction == ArgumentDirection.In)
    return ports

"""Render simulator-independent inputs for a complete testbench."""

from collections.abc import Iterable
from pathlib import Path

from ..resources import base_source_root, uvm_home


def _argument(path: Path) -> str:
    value = path.as_posix()
    if any(char in value for char in '"\n\r'):
        raise ValueError(f"Unsupported character in file list path: {value!r}")
    return f'"{value}"' if any(char.isspace() for char in value) else value


def render_filelist(project: Path, output: Path, sources: Iterable[Path]) -> str:
    """Preserve package order and compile the selected test package before TB Top."""
    output = output.resolve()
    library = uvm_home() / "src"
    bases = base_source_root()
    agent_base, env_base = bases / "agent", bases / "env"
    units = [path for path in sources if path.suffix == ".sv" and path != Path("tb_top.sv")]
    agent_dirs = sorted({output / p.parent for p in units if p.name.endswith("_agent_pkg.sv")})
    includes = [library, agent_base, env_base, output, *agent_dirs, project.resolve()]
    lines = [
        *(f"+incdir+{_argument(path)}" for path in includes),
        "",
        _argument(library / "uvm_pkg.sv"),
        _argument(agent_base / "uc_agent_base_pkg.sv"),
        _argument(env_base / "uc_env_base_pkg.sv"),
        *(_argument(output / p) for p in units if p.parts[0] != "tests"),
        f"-f {_argument(output / 'rtl.f')}",
        *(_argument(output / p) for p in units if p.parts[0] == "tests"),
        _argument(output / "tb_top.sv"),
    ]
    return "\n".join(lines) + "\n"

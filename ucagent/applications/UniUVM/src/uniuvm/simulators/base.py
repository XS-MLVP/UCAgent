"""Simulator-specific command defaults for a common compiled testbench."""

from dataclasses import dataclass
from pathlib import Path
import re


@dataclass(frozen=True)
class Backend:
    name: str
    compile_command: tuple[str, ...]
    run_command: tuple[str, ...]
    compile_flags: tuple[str, ...]
    coverage_executable: str
    coverage_file: str
    version_pattern: str
    guidance: str

    def version(self, log: Path) -> str | None:
        with log.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = re.search(self.version_pattern, line)
                if match:
                    return match[1]
        return None

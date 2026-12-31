"""Project-relative defaults for testbench inputs and previews."""

from pathlib import Path

from ..component import relative_input_path


TB_DIR = Path("tb")


def work_dir(description: Path, document: dict) -> Path:
    """Resolve the configured prefix without changing explicit paths in the YAML."""
    path = relative_input_path(description, "work_dir", document.get("work_dir", "."))
    if ".." in path.parts or path.is_relative_to(TB_DIR):
        raise ValueError(f"{description}: work_dir must stay inside the project and outside {TB_DIR}/")
    return path


def default_scoreboards(directory: Path) -> dict:
    return {"scoreboard": {"checks": (directory / "fills/scoreboard_checks.svh").as_posix()}}

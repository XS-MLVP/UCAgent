"""Prepare a complete GenCov input once and verify its contents on every reuse."""
from pathlib import Path
import argparse
import re
import shutil
import tempfile

from check_tp_consistency import extract_tp_labels


def inputs(dut: str) -> dict[Path, Path]:
    """Resolve the required artifacts and reject ambiguous plans and unsafe sources."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]*", dut):
        raise ValueError("Expected a DUT module name")
    source = Path(dut)
    support = Path(__file__).parent
    if source.is_symlink() or not source.is_dir():
        raise ValueError(f"Missing DUT directory: {source}")
    files = {}
    for path in source.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Expected a regular input: {path}")
        if path.is_file():
            files[path.relative_to(source)] = path
    for pattern in ("rtl/**/*.sv", "chisel/**/*.scala", "doc/**/*.md"):
        if not any(p.is_file() and p.stat().st_size for p in source.glob(pattern)):
            raise ValueError(f"Missing nonempty input: {source}/{pattern}")
    plans = sorted(p for folder in ("spec", "hvp") for p in (source / folder).glob("*.hvp") if p.is_file())
    if not plans or not extract_tp_labels(plans[0].read_text(encoding="utf-8")):
        raise ValueError(f"Provide a nonempty HVP with CK- labels under {dut}/spec or {dut}/hvp")
    if any(plan.read_bytes() != plans[0].read_bytes() for plan in plans[1:]):
        raise ValueError(f"Conflicting verification plans under {dut}/spec and {dut}/hvp")
    files[Path("spec") / f"{dut}_verification_plan.hvp"] = plans[0]
    for name in ("check_tp_consistency.py", "skeletons/fcov.sv", "skeletons/fcov_bind.sv",
                 "skeletons/io_modport.sv"):
        path = support / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing required GenCov asset: {path}")
        files[Path("gencov") / name] = path
    return files


def verify(target: Path, files: dict[Path, Path]) -> None:
    """Preserve user data. Never silently repair, merge or replace a stale copy."""
    if target.is_symlink() or not target.is_dir():
        raise ValueError(f"Expected a real directory: {target}")
    for path in target.rglob("*"):
        relative = path.relative_to(target)
        if path.is_symlink() or (path.is_file() and len(relative.parts) > 1 and relative not in files):
            raise ValueError(f"Unexpected prepared input: {path}. Inspect and move {target} aside before retrying.")
    for relative, source in files.items():
        path = target / relative
        if not path.is_file() or path.read_bytes() != source.read_bytes():
            raise ValueError(f"Missing or changed input: {path}. Inspect and move {target} aside before retrying.")


def prepare(dut: str) -> Path:
    files = inputs(dut)
    output = Path("output")
    if output.is_symlink():
        raise ValueError("The output directory must not be a symlink")
    output.mkdir(exist_ok=True)
    target = output / dut
    if target.exists() or target.is_symlink():
        verify(target, files)
    else:
        with tempfile.TemporaryDirectory(dir=output, prefix=".prepare-") as tmp:
            staged = Path(tmp) / dut
            for relative, source in files.items():
                path = staged / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, path)
            verify(staged, files)
            staged.rename(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dut")
    try:
        print("Prepared input:", prepare(parser.parse_args().dut))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

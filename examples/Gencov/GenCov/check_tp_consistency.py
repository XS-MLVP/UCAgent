#!/usr/bin/env python3
import argparse
import re
import sys
from pathlib import Path
from typing import Iterable, Set, Tuple

DEFAULT_PATTERN = r"CK-[A-Z0-9]+(?:-[A-Z0-9]+)*"


def extract_tp_labels(text: str, pattern: str = DEFAULT_PATTERN) -> Set[str]:
    matches = {match.group() for match in re.finditer(pattern, text)}
    if "" in matches:
        raise ValueError("Feature label patterns must not match empty text")
    return matches


def _label_sets(hvp_text: str, cov_text: str, pattern: str) -> Tuple[Set[str], Set[str]]:
    hvp_set = extract_tp_labels(hvp_text, pattern)
    cov_set = extract_tp_labels(cov_text, pattern)
    if not hvp_set:
        raise ValueError("No feature labels found in HVP")
    return hvp_set, cov_set


def compare_tp_sets(
    hvp_text: str, cov_text: str, pattern: str = DEFAULT_PATTERN
) -> Tuple[Set[str], Set[str]]:
    hvp_set, cov_set = _label_sets(hvp_text, cov_text, pattern)
    return hvp_set - cov_set, cov_set - hvp_set


def _format_list(items: Iterable[str]) -> str:
    items = sorted(items)
    if not items:
        return "(none)"
    return "\n".join(f"- {item}" for item in items)


def render_report(
    hvp_path: Path,
    cov_path: Path,
    hvp_set: Set[str],
    cov_set: Set[str],
    missing: Set[str],
    extra: Set[str],
) -> str:
    return "\n".join(
        [
            "# Feature Label Consistency Report",
            f"- HVP file: `{hvp_path}`",
            f"- Coverage file: `{cov_path}`",
            f"- HVP label count: {len(hvp_set)}",
            f"- Coverage label count: {len(cov_set)}",
            "",
            "## Missing (in HVP, not in coverage)",
            _format_list(missing),
            "",
            "## Extra (in coverage, not in HVP)",
            _format_list(extra),
            "",
        ]
    )


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser(description="Feature label consistency check")
    parser.add_argument("--hvp", required=True, help="HVP file path")
    parser.add_argument("--cov", required=True, help="Coverage Verilog file path")
    parser.add_argument("--out", help="Report output path (markdown)")
    parser.add_argument("--pattern", default=DEFAULT_PATTERN, help="Feature label regex")
    args = parser.parse_args()

    hvp_path = Path(args.hvp)
    cov_path = Path(args.cov)
    if not hvp_path.is_file():
        print(f"HVP file not found: {hvp_path}", file=sys.stderr)
        return 2
    if not cov_path.is_file():
        print(f"Coverage file not found: {cov_path}", file=sys.stderr)
        return 2

    hvp_text = _read_text(hvp_path)
    cov_text = _read_text(cov_path)
    try:
        hvp_set, cov_set = _label_sets(hvp_text, cov_text, args.pattern)
        missing, extra = hvp_set - cov_set, cov_set - hvp_set
    except (ValueError, re.error) as exc:
        parser.error(f"{hvp_path}: {exc}")
    report = render_report(hvp_path, cov_path, hvp_set, cov_set, missing, extra)

    if args.out:
        out_path = Path(args.out)
        out_path.write_text(report, encoding="utf-8")
    else:
        print(report)

    return 1 if missing or extra else 0


if __name__ == "__main__":
    raise SystemExit(main())

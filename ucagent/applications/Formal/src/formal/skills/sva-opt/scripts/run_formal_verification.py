# -*- coding: utf-8 -*-
"""Run formal verification and print parsed summary."""

import os
import sys

# Bootstrap: Add UCAgent project root to sys.path so we can import 'ucagent'.
_root = os.path.dirname(os.path.abspath(__file__))
while _root != os.path.dirname(_root) and not os.path.exists(os.path.join(_root, "ucagent", "__init__.py")):
    _root = os.path.dirname(_root)
if _root not in sys.path:
    sys.path.insert(0, _root)

_skill_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _skill_root not in sys.path:
    sys.path.insert(0, _skill_root)

import argparse
from lib.formal_paths import FormalPaths
from ucagent.util.log import str_info
from lib.formal_tools import load_records, render_formal_environment, run_formal_verification


def main() -> None:
    parser = argparse.ArgumentParser(description="Run formal verification")
    parser.add_argument("-timeout", type=int, default=3600, help="Timeout in seconds")
    args = parser.parse_args()

    try:
        paths = FormalPaths()
        render_formal_environment(paths, load_records(paths.records_yaml))
        res = run_formal_verification(paths.tcl, args.timeout, paths=paths)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not res["success"]:
        if "not found" in res["error"]:
            parser.error("Verification could not start. Ask the operator to check the verification environment and retry.")
        if "Timeout" in res["error"]:
            parser.error(f"Verification timed out after {args.timeout}s. Increase -timeout and retry.")
        parser.error(f"Verification failed: {res['error']}. Review {paths.log} and rerun Check.")

    parsed = res["parsed_log"]
    lines = [
        f"✅ Execution completed, log: {res['log_path']}",
        "",
        "📊 Verification Results Summary:",
        f"  Assert Pass        : {len(parsed['pass'])}",
        f"  Assert TRIVIALLY_TRUE : {len(parsed['trivially_true'])}",
        f"  Assert Fail        : {len(parsed['false'])}",
        f"  Cover  Pass        : {len(parsed['cover_pass'])}",
        f"  Cover  Fail        : {len(parsed['cover_fail'])}",
    ]
    if parsed["false"]:
        lines.extend([f"\n❌ Failed Assert Properties ({len(parsed['false'])}):"] + [f"  - {p}" for p in parsed["false"]])
    if parsed["trivially_true"]:
        lines.extend([
            f"\n⚠️  TRIVIALLY_TRUE Properties ({len(parsed['trivially_true'])} - environment over-constrained):"
        ] + [f"  - {p}" for p in parsed["trivially_true"]])
    if parsed["cover_fail"]:
        lines.extend([f"\n⚠️  Failed Cover Properties ({len(parsed['cover_fail'])}):"] + [f"  - {p}" for p in parsed["cover_fail"]])

    result = str_info("\n".join(lines))
    print(result)


if __name__ == "__main__":
    main()

"""Add missing analysis entries from the current completed proof."""

import argparse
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

from lib.formal_paths import FormalPaths
from lib.formal_tools import get_file_hash, prepare_analysis, save_records
from ucagent.util.log import str_info


def main() -> None:
    parser = argparse.ArgumentParser(description="Update formal environment analysis")
    parser.add_argument("-mode", choices=["update"], default="update", help="Update mode (incremental)")
    parser.parse_args()
    try:
        paths = FormalPaths()
        before = get_file_hash(paths.records_yaml)
        records, changed = prepare_analysis(paths)
        if changed:
            save_records(paths.records_yaml, records, expected_hash=before)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(str_info(f"Analysis entries updated in {paths.records_yaml}" if changed else "Analysis is up to date."))


if __name__ == "__main__":
    main()

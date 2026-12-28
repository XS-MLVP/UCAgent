# -*- coding: utf-8 -*-
"""Render the selected Formal project's checker, wrapper and TCL via the application renderer."""

import argparse

from formal.skills.lib.formal_paths import FormalPaths
from formal.skills.lib.formal_tools import load_records, render_formal_environment


def main() -> None:
    """Regenerate sources or append missing properties, reporting failed renders to the caller."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['full', 'append'], default='full')
    args = parser.parse_args()
    paths = FormalPaths()
    try:
        render_formal_environment(paths, load_records(paths.records_yaml), args.mode)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(f'Formal environment updated ({args.mode}): {paths.checker}, {paths.wrapper}, {paths.tcl}')


if __name__ == '__main__':
    main()

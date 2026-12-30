"""Resolve the DUT declaration from the selected workspace, including archived input layouts."""

import re


def rtl_top(work, unit):
    if not isinstance(unit, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", unit):
        raise ValueError("Expected a simple RTL identifier")
    candidates = [unit] if unit.startswith("bosc_") else [unit, "bosc_" + unit]
    found = [n for n in candidates if (work / (n + "_RTL")).is_dir()]
    if len(found) > 1:
        raise ValueError("Ambiguous RTL source roots")
    name = found[0] if found else unit
    path = work / (name + "_RTL")
    if path.is_symlink():
        raise ValueError("Linked RTL source")
    return name

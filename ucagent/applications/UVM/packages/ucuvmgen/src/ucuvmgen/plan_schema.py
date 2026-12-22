"""Validate the testplan structure consumed by the generator."""

import re
from unicodedata import name as unicode_name


TESTPLAN_SECTIONS = {"dut_behaviors", "testpoints", "covergroups"}
IDEOGRAPH_PREFIXES = ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")


def validate_covergroups(plan, *, outline_only=False):
    """Validate the planning-stage format without judging coverage intent."""
    if not isinstance(plan, dict) or "covergroups" not in plan or plan.keys() - TESTPLAN_SECTIONS:
        raise ValueError("The root mapping must contain covergroups and may contain dut_behaviors and testpoints.")
    validate_entries(plan["covergroups"], "covergroups", ("desc",), "coverpoints",
                      child_required=not outline_only)


def validate_entries(entries, path, text_fields, child=None, *, child_required=True, reference_fields=()):
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{path} must be a nonempty list.")
    identifiers = set()
    required = {"id", "name", *text_fields, *reference_fields}
    allowed = required | {child} if child else required
    if child and child_required:
        required = allowed
    for index, entry in enumerate(entries):
        location = f"{path}[{index}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{location} must be a mapping.")
        entry_id = entry.get("id")
        if not isinstance(entry_id, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", entry_id):
            raise ValueError(f"{location}.id must use lower_snake_case.")
        location = f"{path}[{entry_id}]"
        if entry_id in identifiers:
            raise ValueError(f"Duplicate id at {location}.")
        identifiers.add(entry_id)
        missing = required - entry.keys()
        extra = entry.keys() - allowed
        if missing or extra:
            raise ValueError(f"{location} is missing fields {sorted(missing)} and has unexpected fields {sorted(extra)}.")
        name = entry["name"]
        if not isinstance(name, str) or not any(
            unicode_name(char, "").startswith(IDEOGRAPH_PREFIXES) for char in name
        ):
            raise ValueError(f"{location}.name must contain a Chinese character.")
        for field in text_fields:
            if not isinstance(entry[field], str) or not entry[field].strip():
                raise ValueError(f"{location}.{field} must be a nonempty string.")
        if child == "coverpoints" and child in entry:
            validate_entries(entry[child], f"{location}.{child}", ("sample",), "bins")
        elif child == "bins":
            validate_entries(entry[child], f"{location}.{child}", ("condition",))

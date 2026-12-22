"""Validate planning inputs and links between behaviors, bins and cases."""

from pathlib import Path
import re
from unicodedata import name as unicode_name

from .description import load_description


_PLAN_ID = re.compile(r"[a-z][a-z0-9_]*")
_TESTPLAN_SECTIONS = {"dut_behaviors", "testpoints", "covergroups"}
_IDEOGRAPH_PREFIXES = ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")


def validate_covergroups(plan, *, outline_only=False):
    """Validate the planning-stage format without judging coverage intent."""
    if not isinstance(plan, dict) or "covergroups" not in plan or plan.keys() - _TESTPLAN_SECTIONS:
        raise ValueError("The root mapping must contain covergroups and may contain dut_behaviors and testpoints.")
    _validate_entries(
        plan["covergroups"], "covergroups", ("desc",), "coverpoints", child_required=not outline_only,
    )


def _validate_entries(entries, path, text_fields, child=None, *, child_required=True, reference_fields=()):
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
        if not isinstance(entry_id, str) or not _PLAN_ID.fullmatch(entry_id):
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
            unicode_name(char, "").startswith(_IDEOGRAPH_PREFIXES) for char in name
        ):
            raise ValueError(f"{location}.name must contain a Chinese character.")
        for field in text_fields:
            if not isinstance(entry[field], str) or not entry[field].strip():
                raise ValueError(f"{location}.{field} must be a nonempty string.")
        if child == "coverpoints" and child in entry:
            _validate_entries(entry[child], f"{location}.{child}", ("sample",), "bins")
        elif child == "bins":
            _validate_entries(entry[child], f"{location}.{child}", ("condition",))


def validate_dut_behaviors(plan):
    """Validate the DUT behavior list in the shared testplan."""
    if not isinstance(plan, dict) or "dut_behaviors" not in plan or plan.keys() - _TESTPLAN_SECTIONS:
        raise ValueError("根对象必须包含 dut_behaviors，可包含 testpoints 和 covergroups。")
    _validate_entries(plan["dut_behaviors"], "dut_behaviors", ("desc",))


def load_testpoint_inputs(path):
    """Read and validate the prerequisites for testpoint planning."""
    try:
        plan = load_description(path)
    except FileNotFoundError as error:
        raise ValueError(
            f"缺少 {path}。请先完成 uvm:plan-dut-behaviors 和 uvm:plan-covergroups。"
        ) from error
    except (OSError, ValueError) as error:
        raise ValueError(f"无法读取 {path}：{error}") from error
    for validate, workflow in (
        (validate_dut_behaviors, "uvm:plan-dut-behaviors"),
        (validate_covergroups, "uvm:plan-covergroups 的细化阶段"),
    ):
        try:
            validate(plan)
        except ValueError as error:
            raise ValueError(f"{path}：{error} 请先完成 {workflow}。") from error
    return plan


def validate_testpoints(plan, *, outline_only=False):
    """Check testpoint structure and case assignments against validated inputs."""
    testpoints = plan.get("testpoints")
    _validate_entries(testpoints, "testpoints", ("desc",), "cases", child_required=not outline_only)
    if outline_only:
        return

    behavior_ids = {behavior["id"] for behavior in plan["dut_behaviors"]}
    bin_paths = {
        f"{group['id']}.{point['id']}.{bin_entry['id']}"
        for group in plan["covergroups"]
        for point in group["coverpoints"]
        for bin_entry in point["bins"]
    }
    unassigned_behaviors = behavior_ids.copy()
    unassigned_bins = bin_paths.copy()
    case_ids = set()
    for testpoint in testpoints:
        location = f"testpoints[{testpoint['id']}].cases"
        cases = testpoint["cases"]
        _validate_entries(cases, location, ("stimulus", "check"),
                          reference_fields=("behavior_refs", "coverage_refs"))
        for case in cases:
            case_id = case["id"]
            case_path = f"{location}[{case_id}]"
            if case_id in case_ids:
                raise ValueError(f"{case_path} 的 id 在整个 testplan 中重复。")
            case_ids.add(case_id)
            _validate_refs(case["behavior_refs"], f"{case_path}.behavior_refs", behavior_ids, required=True)
            _validate_refs(case["coverage_refs"], f"{case_path}.coverage_refs", bin_paths)
            unassigned_behaviors.difference_update(case["behavior_refs"])
            unassigned_bins.difference_update(case["coverage_refs"])

    missing = []
    if unassigned_behaviors:
        missing.append(f"没有用例检查的 DUT 行为：{', '.join(sorted(unassigned_behaviors))}")
    if unassigned_bins:
        missing.append(f"没有用例瞄准的 bin：{', '.join(sorted(unassigned_bins))}")
    if missing:
        raise ValueError("；".join(missing))


def load_sync_testplan(path: Path) -> dict:
    try:
        plan = load_description(path)
        validate_dut_behaviors(plan)
        validate_covergroups(plan)
        validate_testpoints(plan)
    except (OSError, ValueError) as error:
        raise ValueError(f"{path}：Sync 需要完整的 testplan.yaml。请先完成 uvm:plan。{error}") from error
    return plan


def _validate_refs(refs, path, known_refs, *, required=False):
    if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
        raise ValueError(f"{path} 必须是字符串列表。")
    if required and not refs:
        raise ValueError(f"{path} 至少需要一个引用。")
    unique_refs = set(refs)
    if len(unique_refs) != len(refs):
        raise ValueError(f"{path} 存在重复引用。")
    unknown = unique_refs - known_refs
    if unknown:
        raise ValueError(f"{path} 包含不存在的目标：{', '.join(sorted(unknown))}。")


def load_case_ids(path: Path) -> list[str]:
    """Read executable case IDs in plan order without requiring planning metadata."""
    plan = load_description(path)
    testpoints = plan.get("testpoints") if isinstance(plan, dict) else None
    if not isinstance(testpoints, list) or not testpoints:
        raise ValueError(f"{path}: testpoints must be a nonempty list")

    identifiers = []
    seen = set()
    for point_index, testpoint in enumerate(testpoints):
        location = f"testpoints[{point_index}].cases"
        cases = testpoint.get("cases") if isinstance(testpoint, dict) else None
        if not isinstance(cases, list) or not cases:
            raise ValueError(f"{path}: {location} must be a nonempty list")
        for case_index, case in enumerate(cases):
            case_id = case.get("id") if isinstance(case, dict) else None
            if not isinstance(case_id, str) or not _PLAN_ID.fullmatch(case_id):
                raise ValueError(f"{path}: {location}[{case_index}].id must use lower_snake_case")
            if case_id in seen:
                raise ValueError(f"{path}: Duplicate case ID in the test plan: {case_id}")
            seen.add(case_id)
            identifiers.append(case_id)
    return identifiers

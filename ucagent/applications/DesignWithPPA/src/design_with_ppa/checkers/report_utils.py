"""DesignWithPPA report utils used by its verification gates."""

from __future__ import annotations

import copy
import json
import os
from collections import OrderedDict
from design_with_ppa.doc_marks import rm_blank_in_str
from typing import List


def del_report_keys(report: dict, keys: List[str]) -> dict:
    """
    Delete specified keys from a report dictionary.
    :param report: The report dictionary.
    :param keys: List of keys to be deleted.
    :return: The modified report dictionary.
    """
    if not keys:
        return report
    for key in keys:
        if "." in key:
            sub_report = report
            parts = key.split(".")
            for p in parts[:-1]:
                if p in sub_report and isinstance(sub_report[p], dict):
                    sub_report = sub_report[p]
                else:
                    sub_report = None
                    break
            if sub_report is not None and parts[-1] in sub_report:
                del sub_report[parts[-1]]
        else:
            if key in report:
                del report[key]
    return report


def parse_line_ignore_file(file_path: str) -> dict:
    """Parse ignore lines from a file.

    Args:
        file_path (str): The path to the file to parse.
    Returns:
        dict: A dictionary with the ignore lines and their count.
    """
    ret = {
        "detail": [],
    }
    assert os.path.exists(file_path), f"File {file_path} does not exist."
    with open(file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
        for i, line in enumerate(lines):
            line = rm_blank_in_str(line).strip()
            if not line or line.startswith("#"):
                continue
            value = line.split("#", 1)[0].strip()
            ret["detail"].append({
                "line": i + 1,
                "value": value,
            })
    ret["count"] = len(ret["detail"])
    ret["marks"] = [d["value"] for d in ret["detail"]]
    return ret


def parse_un_coverage_json(file_path: str, workspace: str) -> dict:
    """Parse Unit test coverage data from a file.

    Args:
        file_path (str): The path to the file to parse (related to workspace).

    Returns:
        dict: A dictionary with the coverage data and statistics.
    """
    from .test_outcomes import workspace_relative_path

    ret = OrderedDict({
        "lines_total": 0,
        "lines_covered": 0,
        "lines_uncovered": 0,
        "coverage_rate": 0.0,
        "uncoverage_detail": [],
    })
    if file_path.startswith(os.sep):
        file_path = file_path[1:]
    file_path = os.path.abspath(os.path.join(workspace, file_path))
    assert os.path.exists(file_path), f"File {file_path} does not exist."
    data = json.load(open(file_path, "r", encoding="utf-8"))
    ret["lines_total"] = data["overview"]["total"]["line"]
    ret["lines_uncovered"] = data["overview"]["miss"]["line"]
    ret["lines_covered"] = ret["lines_total"] - ret["lines_uncovered"]
    # Parse uncovered lines details
    un_covered = data.get("uncovered", {}).get("data", {})
    if ret["lines_total"] > 0:
        ret["coverage_rate"] = float(ret["lines_covered"]) / float(ret["lines_total"])
    if ret["lines_uncovered"] > 0 and un_covered:
        for cpath, data in un_covered.items():
            if data["total"]["line"] == 0:
                continue
            for module_name, cover_lines in data["modules"].items():
                if cover_lines["miss"]["line"] == 0:
                    continue
                cpath = workspace_relative_path(workspace, cpath)
                lines = cover_lines["line"]
                ret["uncoverage_detail"].append(OrderedDict({
                        "module_name": module_name,
                        "lines_uncovered": cpath  + ":" + ','.join(lines),
                    }))
    return ret


def clean_report_with_keys(
    report: dict,
    keys: list = None,
    default_keys=["all_check_point_list", "test_case_with_check_point_list"],
) -> dict:
    data = copy.deepcopy(report)
    target_keys = []
    if keys is not None:
        target_keys = keys
    return del_report_keys(data, list(set(target_keys + default_keys)))


def range_list_merge(range1: list, range2: list) -> list:
    """Merge two lists of ranges.

    Args:
        range1 (list): The first list of ranges.
        range2 (list): The second list of ranges.

    Returns:
        list: The merged list of ranges.
    """
    all_ranges = range1 + range2
    if not all_ranges:
        return []
    # Sort ranges by start line
    all_ranges.sort(key=lambda x: x[0])
    merged_ranges = []
    current_start, current_end = all_ranges[0]
    for start, end in all_ranges[1:]:
        if start <= current_end + 1:
            current_end = max(current_end, end)
        else:
            merged_ranges.append((current_start, current_end))
            current_start, current_end = start, end
    merged_ranges.append((current_start, current_end))
    return merged_ranges


def parse_line_CK_map_file(workspace, file_path: str) -> dict:
    """Parse mapped lines of CK from a file.

    Args:
        file_path (str): The path to the file to parse.
    Returns:
        dict: A dictionary with the CK and its mapped lines.
    """
    # mapped lines format:
    # FGROUP/FC-FUNCTION/CK-CHECK: line_start1-line_end1,line_start2-line_end2,...
    # eg:
    #  FGROUP1/FC-FUNCTION1/CK-CHECK1: 10-20,30-40,45-45
    ret = {}
    real_file_path = os.path.abspath(workspace + os.sep + file_path)
    assert os.path.exists(real_file_path), f"File {real_file_path} does not exist."
    with open(real_file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
        for i, line in enumerate(lines):
            line = rm_blank_in_str(line).strip()
            if not line or line.startswith("#"):
                continue
            value = line.split("#", 1)[0].strip()
            assert ":" in value, f"{file_path} at line {i+1}: Missing ':' separator. Expected format 'FG-GROUP/FC-FUNCTION/CK-CHECK: line_start1-line_end1,...'"
            key, line_ranges_str = value.split(":", 1)
            key = key.strip()
            assert "/" in key, f"{file_path} at line {i+1}: Invalid key format. Expected 'FG-GROUP/FC-FUNCTION/CK-CHECK'. key: {key}"
            line_ranges = line_ranges_str.split(",")
            line_list = []
            for lr in line_ranges:
                lr = lr.strip()
                assert "-" in lr, f"{file_path} at line {i+1}: Invalid line range format '{lr}'. Expected 'line_start-line_end', eg: 10-20, 14-14"
                start_str, end_str = lr.split("-", 1)
                assert start_str.isdigit() and end_str.isdigit(), f"{file_path} at line {i+1}: Line range '{lr}' must contain integers"
                start_line = int(start_str)
                end_line = int(end_str)
                assert start_line <= end_line, f"{file_path} at line {i+1}: Line range '{lr}' start line must be less than or equal to end line"
                line_list.append((start_line, end_line))
            # Merge line ranges
            pre_list = []
            if key in ret:
                pre_list = ret[key]
            ret[key] = range_list_merge(pre_list, line_list)
    return ret


def get_un_mapped_lines(
    workspace, source_file: str, ck_line_map: dict, max_example_lines: int = 20
) -> list:
    """Get unmapped lines from a source file based on CK line mapping.

    Args:
        source_file (str): The path to the source file.
        ck_line_map (dict): The CK line mapping.

    Returns:
        list: A list of unmapped line numbers.
        example_str: eg: "1000: line_content\n1005: line_content\n..."
    """
    real_file_path = os.path.abspath(workspace + os.sep + source_file)
    assert os.path.exists(real_file_path), f"File {real_file_path} does not exist."
    with open(real_file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
        total_lines = len(lines)
    range_list = []
    for _, v in ck_line_map.items():
        range_list.extend(v)
    range_list = range_list_merge([], range_list)
    mapped_lines = set()
    for start_line, end_line in range_list:
        for line_num in range(start_line, end_line + 1):
            mapped_lines.add(line_num)
    unmapped_lines = [line_num for line_num in range(1, total_lines + 1) if line_num not in mapped_lines]
    unmapped_lines = [line_num for line_num in unmapped_lines if lines[line_num -1].strip()]
    tline = "line"
    line_size = max([len(f"{line_num}") for line_num in unmapped_lines[:max_example_lines]] + [len(tline)])
    if len(unmapped_lines) > 0:
        example_str = f"{tline}: line_content\n"
        example_str += "\n".join(f"{line_num:>{line_size}}: {lines[line_num-1].rstrip()}" for line_num in unmapped_lines[:max_example_lines])
        if len(unmapped_lines) > max_example_lines:
            example_str += f"\n... (and {len(unmapped_lines) - max_example_lines} more lines)"
    else:
        example_str = "All lines are mapped."
    return unmapped_lines, example_str

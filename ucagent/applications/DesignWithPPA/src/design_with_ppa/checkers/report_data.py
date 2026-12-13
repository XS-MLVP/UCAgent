"""DesignWithPPA report data used by its verification gates."""

from __future__ import annotations

import os
from design_with_ppa.checkers.formatting import list_str_abbr
from design_with_ppa.checkers.report_utils import parse_line_ignore_file, parse_un_coverage_json
from design_with_ppa.checkers.test_outcomes import parse_test_case_location, workspace_relative_path
from design_with_ppa.doc_marks import parse_marks_from_file, rm_blank_in_str
from ucagent.util.functions import load_json_file


def check_line_coverage(workspace, file_cover_json, file_ignore, file_analyze_md, min_line_coverage, post_checker=None):
    """Check the line coverage report against analysis documentation.

    Args:
        workspace: The workspace directory.
        file_cover_json: The line coverage JSON file.
        file_ignore: The line coverage ignore file.
        file_analyze_md: The line coverage analysis documentation file.
        min_line_coverage: The minimum acceptable line coverage percentage.
        post_checker: An optional post-checker function.

    Returns:
        A tuple indicating the success or failure of the check, along with an optional message and coverage rate.
    """
    if not os.path.exists(os.path.join(workspace, file_cover_json)):
        return False, f"[Line Coverage File Missing] Line coverage result file `{file_cover_json}` does not exist in workspace `{workspace}`. Please ensure coverage data has been generated correctly." , 0.0

    file_ignore_path = os.path.join(workspace, file_ignore)
    if file_ignore and os.path.exists(file_ignore_path):
        line_cov = parse_line_ignore_file(file_ignore_path)
        igs = line_cov.get("marks", [])
        if len(igs) > 0:
            # check format
            clines = [(x["line"], x["value"]) for x in line_cov["detail"]]
            error_igs = []
            for line, ig in clines:
                if not ig.startswith("*/"):
                    error_igs.append((line, ig))
            if len(error_igs) > 0:
                emessage = list_str_abbr([f"line {x[0]}: '{x[1]}'" for x in error_igs])
                return False, f"[Ignore Pattern Format Error] Line coverage ignore file ({file_ignore}) contains {len(error_igs)} invalid pattern(s) (must start with '*/'): `{emessage}`. " + \
                              "[Correct Format] '*/{DUT}/{DUT}.v:18-20,50-50' means ignoring lines 18-20 and line 50 of {DUT}.v. Please fix and retry.", \
                                0.0
            error_igs = []
            for line, ig in clines:
                if ":" in ig:
                    line_part = ig.split(":")[-1]
                    line_ranges = line_part.split(",")
                    for lr in line_ranges:
                        if "-" not in lr:
                            error_igs.append((line, ig))
                            break
            if len(error_igs) > 0:
                emessage = list_str_abbr([f"line {x[0]}: '{x[1]}'" for x in error_igs])
                return False, f"[Ignore Line Number Format Error] Line coverage ignore file ({file_ignore}) contains {len(error_igs)} invalid pattern(s) (line number format error): `{emessage}`. " + \
                              "[Correct Format] Line numbers must be in 'start-end' format, e.g., '*/{DUT}/{DUT}.v:18-20,50-50'. Please fix and retry.", \
                                0.0
            file_analyze_md_path = os.path.join(workspace, file_analyze_md)
            if not os.path.exists(file_analyze_md_path):
                return False, f"[Analysis Document Missing] Line coverage analysis document ({file_analyze_md}) does not exist in workspace `{workspace}`. " + \
                              f"[Cause] Ignore file ({file_ignore}) contains patterns like `{list_str_abbr(igs)}` that require an analysis document explaining the ignore reasons. " + \
                              f"[Solution] Create {file_analyze_md} and document each ignore pattern with <LINE_IGNORE>pattern</LINE_IGNORE> tags (see guide_doc/rtl_line_coverage.md).", \
                                0.0
            doc_igs = parse_marks_from_file(file_analyze_md_path, "LINE_IGNORE").get("marks", [])
            un_doced_igs = []
            for ig in igs:
                if ig not in doc_igs:
                    un_doced_igs.append(ig)
            if len(un_doced_igs) > 0:
                return False, f"[Undocumented Ignore Patterns] Line coverage analysis document ({file_analyze_md}) is missing the following LINE_IGNORE mark(s): `{list_str_abbr(un_doced_igs)}`. " + \
                              f"[Solution] Add <LINE_IGNORE>pattern</LINE_IGNORE> tags in the analysis document to explain each ignore reason.", \
                                0.0

    cover_data = parse_un_coverage_json(file_cover_json, workspace)  # just to check if the json is valid
    cover_rate = cover_data.get("coverage_rate", 0.0)
    if cover_rate < min_line_coverage:
        return False, {"error": [f"[Insufficient Line Coverage] Current line coverage {cover_rate*100.0:.2f}% is below the minimum threshold {min_line_coverage*100.0:.2f}%.",
                                  "[Steps to Improve Coverage]",
                                  "1. Review uncovered lines in the coverage report",
                                  "2. Identify missing test cases that would cover those lines, or enhance existing ones",
                                  "3. Implement additional test cases to cover uncovered lines",
                                  "4. If some lines do not need coverage (e.g., deprecated code, third-party libraries), " + \
                                      f"add ignore patterns in the ignore file ({file_ignore}) and document the reasons with <LINE_IGNORE> tags in the analysis document ({file_analyze_md})",
                                  "5. Re-run tests and coverage analysis to confirm the threshold is met",
                                  f"Note: Ignore pattern format is '*/{'{DUT}'}/{'{DUT}'}.v:18-20,50-60', meaning ignore lines 18-20 and 50-60 of that file (see guide_doc/rtl_line_coverage.md)"
                                 ],
                       "uncoverage_info": cover_data
                       }, cover_rate

    if callable(post_checker):
        ret, msg = post_checker(cover_data)
        if not ret:
            return ret, msg, cover_rate

    return True, f"Line coverage check passed (line coverage: {cover_rate*100.0:.2f}% >= {min_line_coverage*100.0:.2f}%).", cover_rate


def load_toffee_report(
    result_json_path: str,
    workspace: str,
    run_test_success: bool,
    return_all_checks: bool,
    return_test_details: bool = False,
) -> dict:
    """
    Load a Toffee JSON report from the specified path.
    :param result_json_path: Path to the Toffee JSON report file.
    :param return_test_details: Include per-test failure phase and exception details.
    :return: Parsed Toffee report data.
    """
    assert os.path.exists(result_json_path), f"Toffee report file {result_json_path} does not exist."
    ret_data = {
        "run_test_success": run_test_success,
    }
    try:
        data = load_json_file(result_json_path)
    except Exception as e:
        raise RuntimeError(f"Failed to load JSON file {result_json_path}: {e}")
    # Extract relevant information from the JSON data
    # tests
    test_abstract_info = data.get("test_abstract_info", {})
    if not isinstance(test_abstract_info, dict):
        raise ValueError(f"Expected test_abstract_info to be a dict, got {type(test_abstract_info)}")
    try:
        tests = get_toffee_json_test_case(workspace, test_abstract_info)
    except Exception as e:
        raise RuntimeError(f"Failed to parse test case information: {e}")
    if not isinstance(tests, list):
        raise ValueError(f"Expected tests to be a list, got {type(tests)}")
    if not tests:
        # Handle empty test cases
        tests_map = {}
        fails = []
    else:
        try:
            # Check if all items in tests are proper tuples with at least 2 elements
            for i, test_item in enumerate(tests):
                if not isinstance(test_item, (list, tuple)) or len(test_item) < 2:
                    raise ValueError(f"Test item {i} is not a proper tuple/list with at least 2 elements: {test_item}")

            tests_map = {k[0]: k[1] for k in tests}
            fails = [k[0] for k in tests if k[1] == "FAILED"]
        except Exception as e:
            raise RuntimeError(f"Failed to process test results: {e}. Tests data: {tests}")
    ret_data["tests"] = {
        "total": len(tests),
        "fails": len(fails),
    }
    ret_data["tests"]["test_cases"] = tests_map
    instance_map = _get_toffee_test_case_instances(data, workspace, tests)
    if instance_map:
        ret_data["tests"]["test_case_instances"] = instance_map
    if return_test_details:
        ret_data["tests"]["test_case_details"] = _get_toffee_test_case_details(
            data, tests
        )
    # coverages
    # functional coverage
    fc_data = data.get("coverages", {}).get("functional", {})
    ret_data["total_funct_point"] = fc_data.get("point_num_total", 0)
    ret_data["total_check_point"] = fc_data.get("bin_num_total",   0)
    # ``hints`` counts coverage-bin hits, so these fields mean "not hit in this
    # run"; naming them ``unhit_*`` keeps them distinct from failed test cases.
    ret_data["unhit_funct_point"] = ret_data["total_funct_point"] - fc_data.get("point_num_hints", 0)
    ret_data["unhit_check_point"] = ret_data["total_check_point"] - fc_data.get("bin_num_hints",   0)
    # unhit bins:
    # groups->points->bins
    bins_unhit = []
    bins_unmarked = []
    bins_funcs = {}
    failed_funcs_bins = {}
    bins_funcs_reverse = {}
    bins_all = []
    for g in fc_data.get("groups", []):
        for p in g.get("points", []):
            cv_funcs = p.get("functions", {})
            for b in p.get("bins", []):
                bin_full_name = rm_blank_in_str("%s/%s/%s" % (g["name"], p["name"], b["name"]))
                bin_is_unhit = b["hints"] == 0
                if bin_is_unhit:
                    bins_unhit.append(bin_full_name)
                test_funcs = cv_funcs.get(b["name"], [])
                if len(test_funcs) < 1:
                    bins_unmarked.append(bin_full_name)
                else:
                    for tf in test_funcs:
                        func_key = workspace_relative_path(workspace, tf)
                        if func_key not in bins_funcs:
                            bins_funcs[func_key] = []
                        if func_key in fails:
                            if func_key not in failed_funcs_bins:
                                failed_funcs_bins[func_key] = []
                            failed_funcs_bins[func_key].append(bin_full_name)
                        bins_funcs[func_key].append(bin_full_name)
                        if bin_full_name not in bins_funcs_reverse:
                            bins_funcs_reverse[bin_full_name] = []
                        bins_funcs_reverse[bin_full_name].append(
                            [func_key, tests_map.get(func_key, "Unknown")]
                        )
                # all bins
                bins_all.append(bin_full_name)
    ret_data["failed_test_case_with_check_point_list"] = failed_funcs_bins
    if return_all_checks:
        ret_data["node_checkpoints"] = [
            {key: item[key] for key in ("nodeid", "checkpoint_hits", "foreign_marks")}
            for item in data.get("tests", [])
        ]
        ret_data["all_check_point_list"] = bins_all
        ret_data["test_case_with_check_point_list"] = bins_funcs
    if len(bins_unhit) > 0:
        ret_data["unhit_check_point_list"] = bins_unhit
    ret_data["unmarked_check_points"] = len(bins_unmarked)
    if len(bins_unmarked) > 0:
        ret_data["unmarked_check_point_list"] = bins_unmarked
    # functions with no check points
    test_fc_no_check_points = []
    for f, _ in tests:
        if f not in bins_funcs:
            test_fc_no_check_points.append(f)
    ret_data["test_function_with_no_check_point_mark"] = len(test_fc_no_check_points)
    if len(test_fc_no_check_points) > 0:
        ret_data["test_function_with_no_check_point_mark_list"] = test_fc_no_check_points
    return ret_data


def _get_toffee_test_case_instances(
    data: dict, workspace: str, tests: list[tuple[str, str]]
) -> dict:
    """Expose failed parameterized pytest nodes under function-level keys."""
    instances = {}
    abstract_keys = dict(tests)
    for item in data.get("tests", []):
        if item["status"]["word"] != "FAILED":
            continue
        source = get_toffee_json_test_case(workspace, {item["source"]: "FAILED"})[0][0]
        if source not in abstract_keys:
            continue
        file, separator, node = item["nodeid"].partition("::")
        canonical_node = workspace_relative_path(workspace, file) + separator + node
        parent = test_case_parent(canonical_node)
        if canonical_node != parent:
            instances.setdefault(parent, []).append({"node_id": canonical_node, "status": "FAILED"})
    return instances


def _get_toffee_test_case_details(data: dict, tests: list[tuple[str, str]]) -> dict:
    """Extract structured failure phases grouped by the test's source identity."""
    by_source = {}
    for item in data.get("tests", []):
        phases = by_source.setdefault(item["source"], [])
        for phase in item["phases"]:
            if phase["status"]["word"] != "FAILED":
                continue
            detail = {"status": "FAILED", "phase": phase["phase"]}
            if failure := phase.get("exception"):
                detail["exception_type"] = failure["type"]
                detail["exception"] = f"{failure['type']}: {failure['message']}"[:1000]
            phases.append(detail)

    details = {}
    for source, (key, status) in zip(data.get("test_abstract_info", {}), tests):
        detail = {"status": status}
        if failures := by_source.get(source):
            detail["failure_phases"] = failures
            detail.update((field, value) for field, value in failures[0].items() if field != "status")
        details[key] = detail
    return details


def get_toffee_json_test_case(workspace: str, item: dict) -> str:
    """
    Get the test case file and word from a toffee JSON item.
    :param workspace: The workspace directory where the test case files are located.
    :param item: A dictionary representing a test case item from the toffee JSON report.
    :return: A tuple containing the relative path to the test case file and the status word.
    """
    ret = []
    for k, v in item.items():
        try:
            file_path, line_from, line_to, tc_name = parse_test_case_location(k, workspace)
            key = f"{file_path}:{line_from}-{line_to}::{tc_name}"
        except Exception:
            key = workspace_relative_path(workspace, k)
        ret.append((key, v))
    return ret


def get_missing_functional_coverage_message(report):
    """Return an actionable diagnostic when Toffee reports no usable coverage."""
    if not isinstance(report, dict):
        return (
            "[Functional Coverage Report Missing] The Toffee report is unavailable or has an "
            "invalid structure, so checkpoint associations cannot be validated."
        )

    total_points = report.get("total_funct_point", 0)
    total_check_points = report.get("total_check_point", 0)
    if (
        isinstance(total_points, (int, float))
        and not isinstance(total_points, bool)
        and isinstance(total_check_points, (int, float))
        and not isinstance(total_check_points, bool)
        and total_points > 0
        and total_check_points > 0
    ):
        return None

    return (
        "[Functional Coverage Missing] Functional coverage data is missing or empty in the "
        f"Toffee report (function points: {total_points}, checkpoints: {total_check_points}). "
        "The test functions may already call mark_function correctly; do not duplicate those "
        "calls based only on this report. Verify that coverage groups define function points and "
        "checkpoints, that the test uses the same group objects exposed by the DUT, and that the "
        "fixture calls `set_func_coverage(request, func_coverage_group)` on a reachable teardown "
        "path after `yield`."
    )


def test_case_parent(node):
    """Strip the pytest parameter suffix while preserving the file and class."""
    path, separator, tail = node.partition("::")
    return path + separator + tail.split("[", 1)[0]

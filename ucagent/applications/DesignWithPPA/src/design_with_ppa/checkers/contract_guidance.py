"""DesignWithPPA contract guidance used by its verification gates."""

from __future__ import annotations

import ast
import textwrap
from design_with_ppa.checkers.formatting import list_str_abbr
from design_with_ppa.checkers.test_outcomes import check_file_block, parse_test_case_name
from ucagent.util.log import warning


def description_func_doc():
    return [
        "[Functions and Checkpoints Document Format] (see guide_doc/dut_functions_and_checks.md for details)",
        "  Tag hierarchy: <FG-GROUP> / <FC-FUNCTION> / <CK-CHECKPOINT>, tags must be on separate lines",
        "  Format example:",
        "    <FG-LOGIC>",
        "          Group description...",
        "            <FC-ADD>",
        "               Function description: Performs addition of two numbers.",
        "                <CK-BASIC>",
        "                  Checkpoint description: Verifies basic addition functionality.",
        "                <CK-OVERFLOW>",
        "                  Checkpoint description: Verifies addition overflow handling.",
        "             <FC-MUL>",
        "                ...",
        "    <FG-MEMORY>",
        "          ...",
    ]


def description_checkpoint_association_missing(check_points):
    """Explain checkpoint-to-test runtime association gaps without inferring a source cause."""
    check_points = list(check_points or [])
    return (
        "[Checkpoint Association Missing] Toffee defined the following checkpoint(s), but "
        "recorded no associated test execution: "
        f"{list_str_abbr(check_points)}. This runtime report state does not identify why the "
        "association was not recorded. Inspect the original `STDERR` and `STDOUT` attached to "
        "the Check/Complete result for Toffee warnings, then verify that the expected tests "
        "executed and that the fixture reported the active coverage-group objects after `yield`."
    )


def has_executable_mark_function_call(source_code):
    """Return whether source contains an actual ``.mark_function(...)`` call."""
    try:
        tree = ast.parse(textwrap.dedent(source_code))
    except (SyntaxError, IndentationError, TypeError):
        return False
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "mark_function"
        for node in ast.walk(tree)
    )


def description_mark_function_doc(func_list=(), workspace=None):
    """Describe the checkpoint associations required in shared tests."""
    simple_msg = (
        "Add an executable `mark_function` call near the beginning of each test and associate "
        "it with at least one checkpoint. Example: "
        "env.dut.fc_cover['FG-GROUP'].mark_function('FC-FUNCTION', "
        "test_function_name, ['CK-CHECK1', 'CK-CHECK2']). "
        "If a test covers checkpoints from multiple function points, call `mark_function` once "
        "for each function point. If the test is redundant, delete it. "
        "(See guide_doc/design_ut_contract.md)"
    )

    if len(func_list) > 0:
        assert workspace is not None, "workspace must be provided if func_list is not empty."
        func_file_blocks = {}
        func_test_cases = {}
        unreadable_tc_list = []
        for tc in func_list:
            try:
                tc_name, (file_path, line_from, line_to) = parse_test_case_name(tc, workspace)
            except Exception as e:
                warning(f"Cannot resolve test case location '{tc}': {e}")
                unreadable_tc_list.append(tc)
                continue
            func_test_cases[tc] = tc_name
            if file_path not in func_file_blocks:
                func_file_blocks[file_path] = {}
            func_file_blocks[file_path][tc] = [line_from, line_to]

        blocks = {}
        try:
            checked_blocks = check_file_block(
                func_file_blocks,
                workspace,
                has_executable_mark_function_call,
                strip_comments=False,
            )
            for _, value in checked_blocks.items():
                blocks.update(value)
        except (AssertionError, OSError, UnicodeError) as e:
            warning(f"Cannot inspect test source for mark_function calls: {e}")
            unreadable_tc_list.extend(
                tc for tc in func_test_cases if tc not in unreadable_tc_list
            )

        no_mark_tc_list = []
        recorded_no_association_tc_list = []
        for tc in func_list:
            if tc in unreadable_tc_list:
                continue
            if tc not in blocks:
                unreadable_tc_list.append(tc)
            elif blocks[tc] is True:
                recorded_no_association_tc_list.append(tc)
            else:
                no_mark_tc_list.append(tc)

        messages = []
        if recorded_no_association_tc_list:
            tc_msg = (
                "[Call present, association absent] Source inspection found an executable "
                f"`mark_function` call in: {', '.join(recorded_no_association_tc_list)}. "
                "Do not add a duplicate call: the call exists, but Toffee did not record a "
                "checkpoint association for these test executions. Check, in order: "
                "(1) the call executes on every path before `return` or `pytest.skip`; "
                "(2) its test-function argument refers to the current test; "
                "(3) FG/FC/CK names exactly match the coverage definition, including case, and "
                "the checkpoint list is non-empty; "
                "(4) the fixture reports the same coverage-group objects via "
                "`set_func_coverage(request, func_coverage_group)` after `yield`. "
                "Inspect the original `STDERR` and `STDOUT` fields attached to this "
                "Check/Complete result for Toffee warnings and the corresponding runtime "
                "error."
            )
            messages.append(tc_msg)

        if no_mark_tc_list:
            messages.append(
                "[Call missing] No executable `mark_function` call was found in: "
                f"{', '.join(no_mark_tc_list)}. {simple_msg}"
            )

        if unreadable_tc_list:
            warning(f"Test cases not found in workspace {workspace}: {unreadable_tc_list}")
            messages.append(
                "[Source location unavailable] The report locations could not be matched to "
                f"readable source blocks for: {', '.join(unreadable_tc_list)}. Re-run the tests "
                "from the current workspace and verify that the report does not contain stale or "
                "external file paths."
            )

        return " ".join(messages)
    return simple_msg

"""Fail CI if a critical contract was not collected or was skipped."""

import os
from pathlib import Path
import sys
from xml.etree import ElementTree


def check_report(path):
    """Require real results for core gates and the enabled browser matrices."""
    required = {
        "test_automatic_workflow": {
            "test_real_completion_and_stale_progress": 1,
            "test_private_result_is_bound_to_one_clean_invocation": 8,
            "test_generated_make_requires_current_success": 6,
            "test_builder_make_requires_current_success": 4,
            "test_isolated_evaluation_failure_preserves_main_task": 1,
        },
        "test_stage_work": {
            "test_resume_after_last_acceptance_does_not_schedule_more_work": 1,
            "test_resume_requires_the_saved_stage_evidence": 5,
        },
        "test_stage_manager": {
            "test_navigation_never_authorizes_completion": 3,
            "test_interrupted_required_review_cannot_approve": 3,
            "test_invalid_progress_flags_are_rejected_before_restore": 2,
            "test_checkpoint_duplicate_keys_rejected_by_read_and_switch": 1,
            "test_end_of_navigation_selects_unfinished_work": 1,
            "test_missing_reviewer_obeys_selection_and_requires_a_current_decision": 1,
        },
        "test_agent_settings": {
            "test_task_declaration_precedes_runtime_side_effects": 15,
            "test_invalid_layer_cannot_be_hidden_by_an_override": 3,
            "test_stage_requirements_apply_to_the_resolved_declaration": 1,
        },
        "test_multi_launch": {"test_explicit_global_has_no_business_resources": 3},
        "test_api_terminal_web_console": {"test_private_startup_failure_reaches_parent_without_replay": 2},
        "test_manual_launch": {"test_toffee_launch_checks_staged_config_before_allocation": 2},
        "test_workflow_entrypoints": {"test_browser_terminal_input_controls_the_admitted_execution": 2},
    }
    if os.getenv("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") == "1":
        required["test_file_preview_browser"] = {
            "test_workspace_directory_view": 4,
            "test_master_directory_view_excludes_private_server_state": 1,
            "test_directory_navigation_in_browser": 5,
            "test_workspace_views_share_theme_controls_in_browser": 4,
            "test_master_file_preview_redirects_stay_on_the_child": 5,
            "test_file_preview_in_browser": 6,
            "test_agent_workspace_round_trip_discards_pending_panels": 1,
            "test_saved_workspace_opens_launch_before_registration": 1,
        }
    if os.getenv("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") == "1":
        required["test_master_dashboard_browser"] = {
            "test_superseded_dashboard_stops_network_activity": 1,
            "test_task_actions_remain_reachable_across_layouts": 1,
            "test_existing_launch_choices_and_lost_receipt": 1,
            "test_launch_draft_and_exact_receipt": 1,
            "test_launch_source_files_and_manifest_preview": 1,
        }
        required["test_workflow_entrypoints"]["test_browser_launch_named_and_resume_once"] = 2
    observed = {}
    for case in ElementTree.parse(path).iter("testcase"):
        module = case.get("classname", "").split(".")[-1]
        node = case.get("name", "")
        name = node.split("[")[0]
        if name not in required.get(module, {}):
            continue
        if any(case.find(tag) is not None for tag in ("error", "failure", "skipped")):
            raise SystemExit(f"{module}.{node} did not pass")
        observed.setdefault((module, name), set()).add(node)
    missing = [f"{module}.{name} (expected {count})" for module, cases in required.items()
               for name, count in cases.items() if len(observed.get((module, name), ())) < count]
    if missing:
        raise SystemExit(f"Required test results missing: {missing}")


if __name__ == "__main__":
    check_report(Path(sys.argv[1]))

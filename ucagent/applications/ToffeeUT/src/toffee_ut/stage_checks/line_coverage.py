"""Check native coverage without confusing stale records with uncovered behavior."""

from ..runner import RunNotApplicable, RunSourceStale, current_run


def _failure(kind, error, action, **observed):
    """Return the bounded repair contract shared by coverage and handoff checks."""
    return {"ok": False, "phase": "line_coverage", "error_code": "UT_STAGE_EVIDENCE_MISSING",
            "error": str(error)[:2000], "next_action": action, "issue_kind": kind,
            "observed": observed}


def check(workspace, dut, project, *, thresholds=None, seed=None):
    """Read only current evidence and return one bounded, actionable diagnosis."""
    from ..coverage import coverage_data

    try:
        checked = current_run(workspace, project, dut, full=True, seed=seed)
        data = coverage_data(workspace, project, dut, checked, thresholds=thresholds)
    except RunSourceStale as error:
        return _failure("run_required", error,
                        "First check the listed input changes. Keep run IDs and observations in docs/reviews, "
                        "and keep specs in docs/spec. Finish the edits, acquire current full evidence with RunToffee(), "
                        "then update the review only. Targeted comparison is optional and an accepted baseline review is not required.",
                        changed_inputs=list(error.changed[:12]), changed_total=len(error.changed))
    except RunNotApplicable as error:
        return _failure("run_required", error,
                        "Acquire current full evidence with RunToffee() after confirming the task seed and build. "
                        "No accepted baseline review or coverage_batch is required. Then review the new run.")
    except FileNotFoundError as error:
        return _failure("run_required", error,
                        "Call RunToffee() to acquire current full evidence or reuse an applicable complete run, then review it. "
                        "No accepted baseline review or coverage_batch is required.")
    except (ValueError, KeyError, TypeError, OSError) as error:
        return _failure("run_invalid", error,
                        "Inspect the named receipt or artifact before scheduling a new run. Preserve the failed evidence.")
    return check_review(checked["record"]["run"], data["review"], targets=data.get("targets"))


def check_review(run, review, *, targets=None):
    """Give the stage and handoff the same diagnosis for a validated coverage review."""
    if review["state"] == "complete":
        return {"ok": True, "phase": "line_coverage",
                "targets": targets or {},
                "note": "Structural evidence checked; a passing gate alone does not prove behavioral correctness."}
    kind = review.get("issue_kind", "review_invalid")
    actions = {
        "review_missing": "Create the review for this run in the permitted review document. Reuse the signed counters.",
        "review_stale": "Compare this run's zero points with the review. Update the review, not the receipt. No rerun is needed for the document change.",
        "selector_mismatch": "Use CoverageInfo to resolve the named selector against the current build. Change a path only when it maps uniquely to the same points.",
        "review_incomplete": "Review the remaining zero-point groups in batches. Keep any unproven group as a gap.",
        "coverage_gaps": "Check mandatory gaps and any unmet coverage targets. Use exact cases and CoverageInfo(view='delta', run=...) to investigate actionable zeros; "
                         "RunToffee() remains available when current full evidence is needed.",
        "coverage_metric_not_collected": "Check metric collection for the registered native build, then call RunToffee() to collect missing evidence. A full can run before coverage targets are met; escalate if the required collection remains unavailable.",
    }
    result = _failure(kind, review.get("error", "Native coverage still has required gaps"),
                      actions.get(kind, "Inspect the first invalid field or source in the review; keep current signed counters."),
                        run=run, unreviewed=review.get("unreviewed_by_metric", {}),
                        gap_points=review.get("gap_points"), gap_groups=len(review.get("gaps", ())),
                        targets=targets or {})
    where = review.get("location")
    if where:
        result["location"] = where
    return result

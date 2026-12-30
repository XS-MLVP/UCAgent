"""Use validate-fix comparisons without publishing or granting repair admission."""

from ..validation import compare_runs, fingerprint, validation_status
from .archive import require


def observation(claim, choice, before, after, *, survey=None):
    target, controls = claim["target"], claim["controls"]
    require(
        claim["probe_only"] is True and before["environment"] == after["environment"],
        "Environment or scope drift",
    )
    failures = claim["failures"]
    expected = {n: fingerprint(info) for n, info in failures.items()}
    stages = {}
    for key in ("targeted", "full"):
        a, b = before[key], after[key]
        delta = compare_runs(
            a["cases"], b["cases"], [target], controls, list(a["cases"]), expected_failures=expected
        )
        require(delta["status"] != "inconclusive_environment", delta.get("reason", "Invalid run"))
        stages[key] = delta
    full, targeted = stages["full"], stages["targeted"]
    status = validation_status(targeted, full, probe_only=True)
    clean_recovery = all(s["confirmation_eligible"] for s in stages.values())
    for stage in stages.values():
        if stage["status"] == "regression_confirmed":
            stage["status"] = "regression_requires_adjudication"
        stage["confirmation_eligible"] = False
    matrix = {}
    for n in failures:
        matrix[n] = (
            "recovered"
            if n in full["fixed_failures"]
            else full["first_failure_changes"].get(n, {}).get("kind", "unknown")
        )
    old, new = before["targeted"]["waves"], after["targeted"]["waves"]
    require(old.keys() == new.keys() and set([target, *controls]) <= old.keys(), "Incomplete target traces")
    if "before" in claim:
        require(
            old[target]["sample"]
            == {claim["signal"]: claim["before"], claim["witness"]: claim["witness_before"]},
            "Target window drift",
        )
    control_changes = [n for n in controls if old[n]["outputs"] != new[n]["outputs"]]
    input_changes = [n for n in old if old[n]["inputs"] != new[n]["inputs"]]
    handshake = (survey or {}).get("handshake") or {}
    collateral = sorted(set((survey or {}).get("outside_target", ())) - set(full["fixed_failures"]))
    if (survey or {}).get("extension_cycles", 0) > 0:
        input_changes = [n for n in input_changes if n != target]
    input_changes = sorted(set(input_changes).union((survey or {}).get("input_changes", ())))
    sample = new[target]["sample"]
    transition = sample.get(claim["signal"]) == choice["expected"]
    witness = sample.get(claim["witness"])
    policy = claim.get("protocol", {}).get("witness_policy", "restore")
    expected_witness = claim["witness_before"] if policy == "preserve" else 1 - claim["witness_before"]
    restored = witness == choice["witness_expected"] == expected_witness
    forecast = choice["other_failures"]

    def expected_other(n):
        if isinstance(forecast, dict):
            return "recovered" if n in forecast["recovered"] else "unchanged"
        return forecast

    other = all(v == expected_other(n) for n, v in matrix.items() if n != target)
    fixed = matrix[target] == "recovered"
    if input_changes or any(
        type(v) is not int or v not in (0, 1) for v in (witness, sample.get(claim["signal"]))
    ):
        outcome = "invalid_experiment"
    elif any(s["new_failures"] or s["control_regressions"] for s in stages.values()):
        outcome = "regression_detected"
    elif fixed and (survey or {}).get("protected_losses"):
        outcome = "symptom_masked"
    elif fixed and policy == "contrast":
        outcome = "inconclusive"
    elif fixed and (
        not transition or witness != expected_witness or handshake.get("lost_responses")
    ):
        outcome = "symptom_masked"
    elif collateral or control_changes or handshake.get("ready_changes"):
        outcome = "inconclusive"
    elif fixed and restored and other and clean_recovery:
        outcome = "mechanism_supported"
    elif restored and not transition and matrix[target] == "unchanged" and not control_changes:
        outcome = "mechanism_refuted"
    else:
        outcome = "inconclusive"
    return dict(
        id=choice["id"],
        probe_only=True,
        confirmation_eligible=False,
        validation=status,
        stages=stages,
        matrix=matrix,
        input_changes=input_changes,
        control_output_changes=control_changes,
        sample=sample,
        transition=transition,
        witness_prediction=witness == choice["witness_expected"],
        original_failure_removed=fixed,
        other_predictions_match=other,
        outcome=outcome,
        repair_status="probe_only",
        wave_comparison=survey,
        unexplained_output_changes=collateral,
    )


def adjudicate(results, review, participants, reviewer):
    require(
        reviewer and reviewer not in participants and len(set(participants)) == len(participants),
        "Review must use an independent session",
    )
    require(
        set(review) == {"reviews"}
        and [v["id"] for v in review["reviews"]] == [v["id"] for v in results]
        and len(results) == 2,
        "Incomplete challenge",
    )
    rows = []
    for row, counter in zip(results, review["reviews"], strict=True):
        require(
            set(counter) == {"id", "patch_sha256", "verdict", "evidence", "counterexample", "limitations"}
            and counter["verdict"] in ("consistent", "masking", "alternative", "unknown")
            and all(
                isinstance(counter[k], str) and counter[k].strip()
                for k in ("evidence", "counterexample", "limitations")
            )
            and counter["patch_sha256"] == row["patch_sha256"],
            "Unbound challenge",
        )
        result = row["outcome"]
        if result in ("mechanism_supported", "mechanism_refuted") and counter["verdict"] != "consistent":
            result = "inconclusive"
        rows.append(dict(row, challenge=counter, reviewed_outcome=result))
    return rows


def failure_matrix(archive, links, rows):
    """A case appears exactly once, even when several reports cite it."""
    failures = archive["runs"]["rows"]
    require(all(r["matrix"].keys() == failures.keys() for r in rows), "Incomplete impact matrix")
    result = {}
    for node, previous in failures.items():
        members = sorted(k for k, v in links["members"].items() if node in v["nodes"])
        result[node] = dict(
            first=previous["full"]["first"],
            members=members,
            reports=sorted({m.rsplit("-", 1)[0] for m in members}),
            effects={r["id"]: r["matrix"][node] for r in rows},
        )
    return result


def group_impact(archive, links, rows, *, target=None, history=None):
    """Propose rechecks only. Never rewrite a blind vote or infer a specification from a probe."""
    parts = links["members"]
    require(
        parts.keys() == {m for g in archive["roots"] for m in g["members"]}, "Missing or unknown atomic claim"
    )
    failures = archive["runs"]["rows"].keys()
    panel = {r["item"]: r for r in archive["panel"]["items"]}
    groups = []
    for index, root in enumerate(archive["roots"]):
        members = root["members"]
        reports = sorted({m.rsplit("-", 1)[0] for m in members})
        votes, reassessment = {}, {}
        for m in members:
            item, pos = m.rsplit("-", 1)
            votes[m] = panel[item]["parts"][int(pos) - 1]
            prior = archive["investigation"].get(item.replace(".", "_"))
            if prior:
                reassessment[m] = prior["parts"][int(pos) - 1]
        nodes = sorted({n for m in members for n in parts[m]["nodes"] if n in failures})
        impact = {r["id"]: {n: r["matrix"][n] for n in nodes} for r in rows}
        supported = [r["id"] for r in rows if r["reviewed_outcome"] == "mechanism_supported"]
        shared = [k for k in supported if len(nodes) > 1 and set(impact[k].values()) == {"recovered"}]
        reason = (
            "no_failure_link"
            if not nodes
            else "single_failure"
            if len(nodes) == 1
            else "review_shared_mechanism"
            if shared
            else "review_split_or_missing_evidence"
        )
        unanimous = [m for m, v in votes.items() if v.get("votes") == {"rtl": 3} and v.get("valid") == 3]
        related = [
            name for name, v in (history or {}).get("probes", {}).items() if v["action"]["node"] in nodes
        ]
        grouping = archive["alignment"].get(f"group_{index}", {})
        probe = {r["id"]: r["reviewed_outcome"] for r in rows} if target in nodes else {}
        axes = [
            r["value"]["axes"]
            for r in grouping.get("reviews", [])
            if "axes" in r["value"] and not r["value"].get("gap")
        ]
        disagreement = sorted(
            k
            for k in ("driver", "obligation", "condition", "consumer")
            if axes and len({a[k]["match"] for a in axes}) > 1
        )
        groups.append(
            dict(
                index=index,
                original=root,
                reports=reports,
                impact=impact,
                claims={m: parts[m] for m in members},
                alignment=grouping.get("status"),
                prior_axes=axes,
                unresolved_axes=disagreement,
                shared_failure_evidence=shared,
                original_group_unchanged=True,
                votes=votes,
                investigation=reassessment,
                input_experiments=related,
                unanimous_rtl=unanimous,
                mechanism_review=probe,
                causal_evidence=(
                    "local_support_only"
                    if probe and supported
                    else "probe_review_required"
                    if probe
                    else "input_experiment_only"
                    if related
                    else "not_executed"
                ),
                grouping_review=reason,
                root_status=root["status"],
                repair_status="not_validated",
                independent_obligation="unknown",
                reachability="unknown",
                confirmation_eligible=False,
            )
        )
    return groups

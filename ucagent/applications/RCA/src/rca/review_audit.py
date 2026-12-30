"""Verify native handoffs, independent ballots and physical evidence without starting a model."""

from .runtime import receipt_context
from collections import Counter
from itertools import combinations
import json
from pathlib import Path
import sqlite3

from .delta import digest, inventory
from .indexed import read
from .intervention.archive import require
from .intervention.native_group import events, parse_reply, validate_dynamics
from .intervention.reuse import check_transport
from .review import STAGES, VOTERS, reconcile, validate

COMMON = {
    "CurrentTips",
    "Status",
    "Detail",
    "ReadTextFile",
    "SearchText",
    "FindFiles",
    "PathList",
    "GetFileInfo",
    "ReadDVSpec",
    "EditTextFile",
    "Check",
    "SetCurrentStageJournal",
    "SubmitTaskResult",
    "RoleInfo",
    "StageJournal",
}
DYNAMIC = {"UTProject", "RunToffee", "WaveInfo", "CoverageInfo", "ReviewUTCase", "RTL2SpecCommand"}


def dependencies(role):
    if role == "split":
        return set()
    names = {"split"}
    if role == "investigate":
        names.update(VOTERS)
    if role in ("counter", "merge"):
        names.add("investigate")
    return {f"rca_output/{n}.json" for n in names}


def check_reads(role, calls):
    """Verify the physical handoff. A successful search must not spill another reviewer’s opinion."""
    target = f"rca_output/{role}.json"
    needed = {"claim.json", "evidence/map.tsv", *dependencies(role)}
    forbidden = {f"rca_output/{s}.json" for s in STAGES} - needed - {target}
    opened = set()
    for tool, args, reply in calls:
        require(tool in COMMON or (role == "investigate" and tool in DYNAMIC), "Unexpected role tool")
        path = Path(args.get("path") or ".")
        require(
            not path.is_absolute() and ".." not in path.parts and ".ucagent" not in path.parts,
            "Outside the registered review inputs",
        )
        if tool == "ReadTextFile" and "[ERROR]" not in reply:
            opened.add(path.as_posix())
        if tool == "SearchText":
            require(not any(f + ":" in reply for f in forbidden), "Search exposed another vote")
        if tool == "ReviewUTCase":
            require(args.get("action") == "list", "CASE publication or changes are forbidden during inquiry")
        if tool == "RunToffee":
            require(
                not args.get("refresh")
                and not any(args.get(k) for k in ("keyword", "markers", "coverage_batch"))
                and len(args.get("targets") or []) == 1,
                "Expected a single registered node without refresh",
            )
    require(not opened.intersection(forbidden), "Another opinion was read")
    require(needed <= opened, f"Missing stage inputs: {sorted(needed - opened)}")
    return sorted(opened)


def audit_role(task, role, calls):
    target = f"rca_output/{role}.json"
    opened = check_reads(role, calls)
    edits = [(i, args, reply) for i, (tool, args, reply) in enumerate(calls) if tool == "EditTextFile"]
    require(edits and all(a.get("path") == target for _, a, _ in edits), "Unexpected role write")
    sha = digest(task / target)
    require(sha in edits[-1][2], "Detached stage artifact")
    require(
        any(
            i > edits[-1][0] and tool == "Check" and parse_reply(reply).get("check_pass") is True
            for i, (tool, _, reply) in enumerate(calls)
        ),
        "Missing final Check",
    )
    require(
        calls[-1][0] == "SubmitTaskResult" and parse_reply(calls[-1][2]).get("submitted") is True,
        "Missing accepted submission",
    )
    checks = validate(task, role)
    citations = checks.pop("citations")
    return dict(
        artifact=target,
        sha256=sha,
        opened=opened,
        checks=checks,
        citations=[dict(member=m, line=f) for m, f in citations],
    )


def _history(task):
    (db,) = (task / ".ucagent/sessions/history").glob("*.sqlite3")
    require(db.resolve(strict=True) == db, "Linked stage history")
    conn = sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        rows = [
            json.loads(row[0]) for row in conn.execute("SELECT data FROM records WHERE collection='subs'")
        ]
    finally:
        conn.close()
    require(
        len(rows) == len(STAGES) and {row["profile"] for row in rows} == set(STAGES),
        "Incomplete, repeated or unknown delegated stage",
    )
    return {v["profile"]: v for v in rows}


def _plans(calls, history):
    plans = {}
    for command, args, body in calls:
        if command != "SubAgentTool" or not args.get("tasks"):
            continue
        for task in args["tasks"]:
            role = task.get("profile")
            if role not in history or args.get("plan_id") != history[role]["plan_id"]:
                continue
            require(
                args.get("scope") == "stage" and args.get("planning_token") and len(args["tasks"]) == 1,
                "Expected one native assignment for the active stage",
            )
            name = f"rca_output/{role}.json"
            require(
                task["outputs"] == [name] and task["instruction"] == history[role]["instruction"],
                "Delegation contract drift",
            )
            allowed = dependencies(role)
            require(
                not any(p.startswith("rca_output/") and p not in allowed for p in task["inputs"]),
                "Unauthorized opinion in handoff",
            )
            plans[role] = dict(id=args["plan_id"], inputs=task["inputs"], outputs=task["outputs"])
    require(set(plans) == set(STAGES), "Missing native delegation")
    return plans


def verify_job(job):
    (task,) = (job / "work").glob("task-*@*")
    check_transport(job, task)
    info = read(task, ".ucagent/ucagent_info.json")
    cfg = receipt_context(task)
    (result,) = (job / "work/.ucagent/master_db/task_history").glob("*/*/run_result.json")
    done = read(result.parent, result.name)
    require(
        read(job, "run.exit") == 0
        and info["all_completed"] is True
        and cfg["runtime_options"]["agent_mode"] == "multi"
        and cfg["launch_context"]["workflow_ref"] == done["workflow"] == "rca:review"
        and done == read(result.parent, "reported_result.json")
        and done["status"] == "succeeded"
        and not done["error"]
        and done["client_id"] == info["client_id"] == result.parent.name
        and done["task_id"] == info["task_id"] == result.parent.parent.name
        and done["stages"]
        == [dict(index=i, name=role, completed=True, skipped=False) for i, role in enumerate(STAGES)],
        "Incomplete Master receipt",
    )
    original = read(job, "input.json")
    require(
        original == inventory(job / "prepared")
        and all(
            (task / key).resolve(strict=True) == task / key and digest(task / key) == h
            for key, h in original.items()
        ),
        "Changed material",
    )
    current = inventory(task)
    require(
        all(
            k in original
            or k in {f"rca_output/{s}.json" for s in STAGES}
            or k.startswith(("ut_project/results/", "ut_project/evidence/"))
            for k in current
        ),
        "Unauthorized increment outside review and evidence outputs",
    )
    logs = {}
    for f in (job / "codex/sessions").rglob("*.jsonl"):
        summary, calls = events(f, task)
        require(summary["id"] not in logs, "Duplicate model session")
        logs[summary["id"]] = (summary, calls)
    (supervisor,) = (task / ".ucagent/sessions").glob("*/super/session.json")
    manager, commands = logs.pop(read(supervisor.parent, "session.json")["session_id"])
    history = _history(task)
    plans = _plans(commands, history)
    roles = {}
    for role in STAGES:
        sub = history[role]
        require(sub["state"] == "verified" and sub["sub_attempt"] == 1, "Unverified or repeated assignment")
        (record,) = (supervisor.parent.parent / sub["sub_id"]).glob("*/session.json")
        summary, calls = logs.pop(read(record.parent, "session.json")["session_id"])
        audit = audit_role(task, role, calls)
        require(sub["artifacts"] == {audit["artifact"]: audit["sha256"]}, "Master artifact differs")
        roles[role] = dict(**summary, **audit)
        if role == "investigate":
            dynamics = validate_dynamics(task, calls)
            nodes = read(task, "evidence/nodes.json")
            require(all(v["node"] in nodes for v in dynamics["runs"].values()), "Unregistered observation")
    require(not logs, "Unattributed model session")
    attribution = reconcile(task, dynamics)
    facts = read(task, "claim.json")
    gaps = []
    for field, reason in (
        ("registered_case_files", "no_registered_case"),
        ("current_full_coverage", "no_full_coverage"),
        ("spec_supplied", "independent_spec_missing"),
        ("consumer_supplied", "consumer_missing"),
    ):
        if not facts["capabilities"][field]:
            gaps.append(reason)
    issues = Counter(v["tool"] for v in dynamics["calls"] if not v["ok"])
    return dict(
        **attribution,
        supervisor=manager,
        stages=roles,
        plans=plans,
        observation=dynamics,
        unavailable=gaps,
        failed_tools=dict(issues),
        origin=read(job, "origin.json"),
        baseline=facts["baseline"],
        master_receipt=digest(result),
        workflow="rca:review",
    )


def stability(reports, plan):
    """Use stable report identities, not provisional model grouping or vote order."""
    data = []
    for unit in plan.units:
        same = [reports[f"{r}/{unit}"] for r in plan.labels]
        for left, right in combinations(range(len(same)), 2):
            a, b = [same[i] for i in (left, right)]
            require(set(a["votes"]) == set(b["votes"]), "Different allegation boundaries")
            x, y = [{k for k, v in doc["votes"].items() if v.get("rtl", 0) >= 2} for doc in (a, b)]
            data.append(
                dict(
                    unit=unit,
                    rounds=[left + 1, right + 1],
                    intersection=len(x & y),
                    union=len(x | y),
                    jaccard=len(x & y) / len(x | y) if x | y else None,
                )
            )
    return data


def summarize(root, plan):
    reports = {key: verify_job(root / key) for key in plan.keys}
    plan.check(reports)
    sessions = set()
    for result in reports.values():
        for role in (result["supervisor"], *result["stages"].values()):
            require(role["id"] not in sessions, "Cross-role or cross-round session reuse")
            sessions.add(role["id"])
    return dict(
        rounds=plan.rounds,
        plan=plan.digest,
        runs=reports,
        stability=stability(reports, plan),
        scope="review_only",
        confirmation_eligible=False,
    )

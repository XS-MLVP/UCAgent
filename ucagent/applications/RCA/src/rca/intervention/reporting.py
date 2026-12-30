"""Separate case evidence, causal review, formal validation and model accounting."""

from collections import Counter
import json
import re

from .archive import digest, require


def verify_model_usage(events, meta):
    """Check the recorded model and response-level provenance, without trusting startup warnings."""
    contexts = [e["payload"] for e in events if e["type"] == "turn_context"]
    usage = [e["payload"] for e in events if e["type"] == "token_usage_record"]
    counts = [
        e["payload"]["info"]["total_token_usage"]
        for e in events
        if e["type"] == "event_msg" and e["payload"].get("type") == "token_count" and e["payload"].get("info")
    ]
    require(
        meta.get("model_provider") == "ucagent"
        and contexts
        and usage
        and counts
        and all(
            (x["model"], x["effort"], x["cwd"]) == ("deepseek-flash", "max", meta["cwd"]) for x in contexts
        ),
        "Missing native model identity or usage",
    )
    turns = {x["turn_id"] for x in contexts}
    require(
        all(
            x.get("response_id")
            and x["model"] == "deepseek-flash"
            and x["session_id"] == x["thread_id"] == meta["id"]
            and x["turn_id"] in turns
            for x in usage
        )
        and len({r["response_id"] for r in usage}) == len(usage)
        and counts[-1] == usage[-1]["thread_token_usage"],
        "Unbound model usage or response",
    )


def session_cost(job):
    """Use the final cumulative count per session, never sum repeated context totals."""
    from .termination import termination
    status = termination(job)
    sessions = []
    for log in sorted((job / "codex/sessions").rglob("*.jsonl")):
        calls, work, tokens, session = {}, [], None, None
        for line in log.read_text().splitlines():
            event = json.loads(line)
            value = event["payload"]
            kind = value.get("type")
            if event["type"] == "session_meta":
                session = value["id"]
            elif kind == "function_call":
                calls[value["call_id"]] = value["name"]
            elif kind == "function_call_output" and calls.get(value["call_id"]) in (
                "BuildToffeeDUT",
                "RunToffee",
            ):
                raw = value["output"]
                header = raw if isinstance(raw, str) else raw[0]["text"]
                seconds = re.search(r"Wall time: ([\d.]+) seconds", header)
                work.append(
                    dict(tool=calls[value["call_id"]], seconds=float(seconds[1]) if seconds else None)
                )
            elif kind == "token_count" and value.get("info"):
                tokens = value["info"]["total_token_usage"]
        sessions.append(
            dict(
                id=session,
                log=digest(log),
                calls=dict(Counter(calls.values())),
                physical_calls=work,
                tokens=tokens,
            )
        )
    return dict(
        job=job.name,
        exit_code=status["exit_code"],
        sessions=sessions,
        elapsed_seconds=status["end"] - status["start"],
        **({"worker_completion": status["worker_completion"]} if "worker_completion" in status else {}),
    )


def accounting(jobs):
    runs = [dict(session_cost(job), role=role) for role, job in jobs.items()]
    sessions = [s for run in runs for s in run["sessions"]]
    ids = [s["id"] for s in sessions]
    require(len(ids) == len(set(ids)), "Duplicate session in accounting")
    totals = Counter()
    for s in sessions:
        if s["tokens"]:
            totals.update(s["tokens"])
    return dict(
        jobs=runs,
        usage=dict(totals),
        missing_usage=[s["id"] for s in sessions if not s["tokens"]],
        elapsed_seconds=sum(r["elapsed_seconds"] for r in runs),
    )


def summary(contract, baseline, results):
    def counts(stage):
        return dict(Counter(row["status"] for row in stage["cases"].values()))

    claim = contract["claim"]
    target = claim["target"]
    trials = {"original": baseline, **{r["id"]: r["trial"] for r in results}}
    samples = {k: v["targeted"]["waves"][target]["sample"] for k, v in trials.items()}
    outcomes = {r["id"]: r["reviewed_outcome"] for r in results}
    return dict(
        dut=claim["dut"],
        target=target,
        seed=claim["seed"],
        cycle=claim["cycle"],
        phase=claim["phase"],
        signal=claim["signal"],
        witness=claim["witness"],
        samples=samples,
        independent_failures=len(claim["failures"]),
        **(
            {"historical_scope": baseline["historical_scope"], "policy": claim["protocol"]["witness_policy"]}
            if claim.get("protocol")
            else {}
        ),
        outcomes=outcomes,
        full={k: counts(v["full"]) for k, v in trials.items()},
        targeted={k: counts(v["targeted"]) for k, v in trials.items()},
        contrasts=dict(
            output=len({s.get(claim["signal"]) for k, s in samples.items() if k != "original"}) > 1,
            internal=len({s.get(claim["witness"]) for k, s in samples.items() if k != "original"}) > 1,
        ),
        validation_scope="probe_only",
        root_decision="unchanged",
        repair_status="not_validated",
        promotion_blockers=[
            "probe_only",
            "independent_design_obligation_unverified",
            "system_reachability_unverified",
            "no_signed_formal_candidate",
        ],
    )


def markdown(report):
    """Present only recomputed counts, observations and the separate review."""
    s = report["summary"]
    labels = {
        "mechanism_supported": "局部机制获支持",
        "mechanism_refuted": "登记机制被反驳",
        "symptom_masked": "症状被掩盖",
        "regression_detected": "出现退化",
        "inconclusive": "证据不足",
        "invalid_experiment": "实验无效",
        "not_executed": "未执行",
    }
    candidates = {c["id"]: c for c in report["predictions"]}
    lines = [
        f"# {s['dut']} 反事实试修复核",
        "",
        "**仅供调查，禁止签发。** 原票和根因状态保持不变。独立设计义务与系统可达性待核，正式修复尚未验证。",
        "",
        f"目标为 `{s['target']}`。登记种子 {s['seed']}，采样点为从零计数的周期 {s['cycle']} 的 `{s['phase']}`。",
        f"输出为 `{s['signal']}`，内部见证为 `{s['witness']}`。",
        "",
        "|版本|全量通过 / 失败|定向通过 / 失败|输出|见证|反证后结论|",
        "|---|---|---|---|---|---|",
    ]
    for k in ("original", *candidates):
        a, b = s["full"][k], s["targeted"][k]
        name = "原版" if k == "original" else f"{k} 第 {candidates[k]['line']} 行"
        decision = labels[s["outcomes"][k]] if k in candidates else "修前基线"
        lines.append(
            f"|{name}|{a.get('passed', 0)} / {a.get('failure', 0)}|"
            f"{b.get('passed', 0)} / {b.get('failure', 0)}|{s['samples'][k].get(s['signal'])}|"
            f"{s['samples'][k].get(s['witness'])}|{decision}|"
        )
    if "historical_scope" in s:
        mismatches = s["historical_scope"]["non_equivalent"]
        lines += [
            "",
            f"内部判据为 `{s['policy']}`。历史版本有 {len(mismatches)} 个非目标失败节点存在未能说明的轨迹差异，"
            "具体差异见修前基线。试修前后均使用同一新版环境。",
        ]
        if "qualification" in s["historical_scope"]:
            q = s["historical_scope"]["qualification"]
            lines.extend(
                [
                    "",
                    f"历史复现只覆盖登记信号。目标载荷 {', '.join(q['target_payloads'])} 有差异，"
                    f"另有 {len(q['other_diagnostics'])} 个非目标节点的断言诊断值不同。没有认定跨版本完整等价。",
                ]
            )
    lines.extend(["", "## 按物理失败去重", "", "|原始首错|关联子项|A|B|", "|---|---|---|---|"])
    for node, case in report["matrix"].items():
        position = case["first"][1]
        name = ":".join(map(str, position)) if position else node
        lines.append(f"|`{name}`|{', '.join(case['members'])}|{case['effects']['A']}|{case['effects']['B']}|")
    lines.extend(["", "## 独立反证与风险"])
    for r in report["results"]:
        full, wave = r["stages"]["full"], r["wave_comparison"]
        review = r["challenge"]
        lines.extend(
            [
                "",
                f"### 候选 {r['id']} · {labels[r['reviewed_outcome']]}",
                "",
                f"新增失败 {len(full['new_failures'])}，对照退化 {len(full['control_regressions'])}。"
                f"采样 {wave['sampled']} 个节点、{wave['edges']} 个上升沿，"
                f"{len(wave['static'])} 个节点没有上升沿。"
                f"输入变化 {len(wave['input_changes'])} 个节点，目标之外输出变化 {len(wave['outside_target'])} 个节点。",
            ]
        )
        if wave["handshake"]:
            h = wave["handshake"]
            lines.extend(
                [
                    "",
                    f"目标轨迹中修前 {h['accepted_responses']} 次已握手响应，丢失 {len(h['lost_responses'])} 次。",
                    "",
                    "|周期|沿前 valid / ready|沿后 ready|原输出 / 见证|候选输出 / 见证|",
                    "|---|---|---|---|---|",
                ]
            )
            for v in h["window"]:
                old, new = v["original"], v["candidate"]
                lines.append(
                    f"|{v['cycle']}|{new['valid']} / {new['ready']}|{new['ready_after']}|"
                    f"{old['output']} / {old['witness']}|{new['output']} / {new['witness']}|"
                )
        if wave.get("protected"):
            lines += ["", "保护条件逐项核对", "", "|周期 / 信号|修前|候选|", "|---|---|---|"]
            for item, values in wave["protected"].items():
                lines.append(f"|`{item}`|{values['before']}|{values['after']}|")
            lines += [
                "",
                f"共同前缀后的新增采样周期 {wave.get('extension_cycles', 0)}，"
                f"其他失败首错变化或迁移 {sum(v['kind'] != 'unchanged' for v in full['first_failure_changes'].values())}。",
            ]
        extra = r.get("posthoc_output_details", {})
        if extra:
            inactive = sum(v["inactive_payload_only"] for v in extra.values())
            lines.extend(
                [
                    "",
                    f"补充复核发现 {len(extra)} 个非目标节点存在额外差异。"
                    f"其中 {inactive} 个仅改变了对应 valid=0 时的载荷，"
                    "不能由此排除未观察到的消费风险。保留原始保守判定。",
                ]
            )
        for title, key in [
            ("实测证据", "evidence"),
            ("反例或竞争解释", "counterexample"),
            ("局限", "limitations"),
        ]:
            lines.extend(["", f"**{title}**", "", *("> " + line for line in review[key].splitlines())])
    lines.extend(
        [
            "",
            "## 原根因组与复核范围",
            "",
            "实验只提供局部证据。共用一个失败节点的多份报告只计一次，不自动合并或拆分。",
            "",
            "|组|成员|原组状态|原对齐|分歧轴|机制证据|修复状态|",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for g in report["groups"]:
        lines.append(
            f"|{g['index']}|{', '.join(g['original']['members'])}|{g['root_status']}|"
            f"{g['alignment'] or '—'}|{', '.join(g['unresolved_axes']) or '—'}|"
            f"{g['causal_evidence']}|{g['repair_status']}|"
        )
    cost = report["cost"]
    tokens = cost["usage"]
    lines.extend(
        [
            "",
            "## 用量与追溯",
            "",
            f"计入 {len(cost['jobs'])} 个任务，累计 {tokens.get('total_tokens', 0):,} 个已报告 token，"
            f"其中缓存输入 {tokens.get('cached_input_tokens', 0):,}。"
            f"{len(cost['missing_usage'])} 个会话没有用量回执。时间和用量按任务逐项列于 `report.json`，包括已指定的失败尝试。",
            "",
            "详见 [机器报告](report.json)、[预登记合同](contract.json)、[修前基线](baseline.json)、"
            "[输入反事实](history.json)、[子项映射](links.json) 和 [观测](observations.json)。",
        ]
    )
    return "\n".join(lines) + "\n"

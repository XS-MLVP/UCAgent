"""Project the accepted UT delivery summary without recomputing its DUT verdict."""
from collections import Counter
import json

from .rendering import SUMMARY_JSON


def result_view(paths, read):
    """Use the single accepted machine summary, never the live report or chat."""
    matches = [p for p in paths if p == SUMMARY_JSON or p.endswith("/" + SUMMARY_JSON)]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Multiple UT summaries. Inspect the accepted artifacts separately.")
    summary = matches[0]
    data = json.loads(read(summary))
    base = summary[:-len(SUMMARY_JSON)]
    try:
        return _project(data, paths, base)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Incomplete UT delivery summary") from error


def _check(valid):
    """Reject inconsistent evidence rather than displaying a partial verdict."""
    if not valid:
        raise ValueError("Inconsistent UT delivery summary")


def _project(data, paths, base):
    status, run = data["status"], data["run"]
    _check(status in ("PASS", "FAIL", "INCOMPLETE") and isinstance(run, str) and run)
    cases, counts, failures, issues = (data[key] for key in ("case_details", "case_counts", "failing_nodes", "issues"))
    _check(isinstance(cases, dict) and isinstance(issues, list) and isinstance(failures, list))
    _check(all(isinstance(row["status"], str) and type(row["selftest"]) is bool for row in cases.values()))
    sections = []
    for group, label in (("all", "全部用例"), ("functional", "功能用例"), ("selftest", "设施自检")):
        group_counts = counts[group]
        observed = Counter(row["status"] for row in cases.values()
                           if group == "all" or row["selftest"] == (group == "selftest"))
        _check(type(group_counts["total"]) is int and group_counts["total"] == sum(observed.values())
               and isinstance(group_counts["outcomes"], dict)
               and all(type(n) is int and n >= 0 for n in group_counts["outcomes"].values())
               and group_counts["outcomes"] == dict(observed))
        sections.append({"title": f"{label} · {group_counts['total']}",
                         "detail": " · ".join(f"{k} {n}" for k, n in observed.items())})
    expected = {key for key, row in cases.items() if row["status"] in {"FAIL", "ERROR", "XPASS", "INCOMPLETE"}}
    _check(len(failures) == len(expected) and set(failures) == expected)
    _check(not failures or status == "FAIL")
    _check(all(isinstance(i["path"], str) and isinstance(i["nodeids"], list) for i in issues))
    for node in failures:
        row = cases[node]
        _check(isinstance(row["phases"], dict))
        names = [i["path"] for i in issues if node in i["nodeids"]]
        links = [p for name in names for p in (name, base + name) if p in paths]
        sections.append({"title": f"{node} · {row['status']}" + (" · 设施自检" if row["selftest"] else ""),
                         "detail": json.dumps(row["phases"], ensure_ascii=False, indent=2)
                         + "".join("\n" + name for name in names), "links": list(dict.fromkeys(links))})
    functional = data["functional_coverage"]
    _check(isinstance(functional["state"], str))
    percentages = {"功能覆盖率": functional.get("coverage")}
    for key, label in (("line", "行覆盖率"), ("branch", "分支覆盖率"), ("toggle", "翻转覆盖率")):
        percentages[label] = data["native_coverage"][key]["coverage"]
    _check(all(v is None or (type(v) in (int, float) and 0 <= v <= 100) for v in percentages.values()))
    report = base + "docs/Report.md"
    return {"title": {"PASS": "DUT 检查通过", "FAIL": "DUT 检查未通过", "INCOMPLETE": "验证证据不完整"}[status],
            "run": run, "status": status, "report": report if report in paths else None,
            "metrics": {"仿真用例": len(cases), "通过": counts["all"]["outcomes"].get("PASS", 0),
                        "失败及异常": len(failures)}, "percentages": percentages, "sections": sections}

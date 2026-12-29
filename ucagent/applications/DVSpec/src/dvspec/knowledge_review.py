"""Review applicability and plan references, not DUT behavior or test results."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .verification_model import PlanReference, parse_model


class ReviewInput(BaseModel):
    """Reject misspelled review fields and ambiguous yes/no values."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        str_min_length=1,
        hide_input_in_errors=True,
    )


class Decision(ReviewInput):
    """Record the evidence for accepting or excluding one binding."""

    applicable: bool
    basis: str
    plan: PlanReference | None = None

    @model_validator(mode="after")
    def check_exclusion(self):
        """An excluded pair cannot simultaneously claim a plan link."""
        if not self.applicable and self.plan:
            raise ValueError("不适用的配对不能同时填写 plan。")
        return self


class Feature(ReviewInput):
    """Keep the scope of each interface or feature independent."""

    topics: list[str]
    required_scenarios: list[str] = Field(default_factory=list)
    decisions: dict[str, Decision] = Field(default_factory=dict)


class Inventory(ReviewInput):
    """An independent inventory can include features absent from the catalog."""

    module: str
    config: str
    features: dict[str, Feature] = Field(min_length=1)


def plan_index(path: Path, inventory: Inventory) -> set[tuple]:
    """Index obligations, never a Cartesian product of the referenced IDs."""
    model = parse_model(path.read_text(encoding="utf-8"))
    if (inventory.module, inventory.config) != (model.module, model.config):
        raise ValueError("评审与模型的模块或配置不一致")
    return model.plan_index()


def review_features(catalog: dict, data: dict, plan: Path | None = None) -> dict:
    """Report unmatched scope, pending applicability and missing plan references."""
    inventory = Inventory.model_validate(data)
    index = plan_index(plan, inventory) if plan else None
    rows = []
    for name, feature in inventory.features.items():
        topics = set(feature.topics)
        if not topics:
            rows.append((name, "—", "unmapped", "尚未映射主题，需单独分析。"))
        for topic in sorted(topics - catalog["topics"].keys()):
            rows.append(
                (name, topic, "unmapped", "库中没有此主题，核实拼写或补充专项要求。")
            )
        candidates = {
            f"{pair['behavior']}.{pair['scenario']}": pair
            for pair in catalog["bindings"]
            if not topics.isdisjoint(catalog["behaviors"][pair["behavior"]]["topics"])
        }
        stale = feature.decisions.keys() - candidates.keys()
        if stale:
            raise ValueError(f"{name} 的配对不在所选主题中：{', '.join(sorted(stale))}")
        available = set()
        for key, pair in candidates.items():
            decision = feature.decisions.get(key)
            if decision is None:
                rule = catalog["behaviors"][pair["behavior"]]
                detail = rule["applies_when"] + pair.get("requires", "") + pair["fault"]
                rows.append((name, key, "pending", detail))
                available.add(pair["scenario"])
                continue
            if not decision.applicable:
                rows.append((name, key, "excluded", decision.basis))
                continue
            available.add(pair["scenario"])
            if index is None:
                rows.append((name, key, "applicable", decision.basis))
            elif decision.plan is None:
                rows.append((name, key, "unplanned", "补充目标及对应的验证关联。"))
            else:
                link = decision.plan
                found = link.matches(index)
                status = "linked" if found else "broken_link"
                detail = (
                    link.target
                    if found
                    else f"{link.target} 中找不到与 {link.check}、场景和覆盖要求一致的验证关联。"
                )
                rows.append((name, key, status, detail))
        if candidates and not available:
            rows.append((name, "—", "unmapped", "候选已全部排除，需单独分析本功能。"))
        for scenario in sorted(set(feature.required_scenarios) - available):
            rows.append(
                (
                    name,
                    scenario,
                    "no_binding",
                    "必查场景没有可用配对，需补充或复核排除依据。",
                )
            )
    return {
        "module": inventory.module,
        "config": inventory.config,
        "notice": "仅审阅所列功能。适用性由评审者判断，引用匹配不证明计划语义、执行或验证通过。",
        "plan_checked": index is not None,
        "items": [
            {"feature": name, "target": target, "status": status, "detail": detail}
            for name, target, status, detail in rows
        ],
    }


def print_review(report: dict) -> None:
    """Render every disposition, including unresolved features and exclusions."""
    print(f"{report['module']}：{report['notice']}")
    if not report["plan_checked"]:
        print("未提供 --plan，未核对计划引用。")
    for item in report["items"]:
        print("[{status}] {feature} / {target}：{detail}".format(**item))

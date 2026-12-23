"""Browse reusable verification knowledge without starting a workflow."""

import argparse
import json
from importlib.resources import files
from pathlib import Path


def unique_keys(pairs: list[tuple]) -> dict:
    """Reject duplicate catalog IDs or review decisions instead of losing one."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复的 JSON 键：{key}")
        result[key] = value
    return result


def load_catalog() -> dict:
    """Load the independent pattern, behavior and pairing resources."""
    assets = files("rtl2spec").joinpath("assets")

    def read(name):
        text = assets.joinpath(f"verification_{name}.json").read_text(encoding="utf-8")
        return json.loads(text, object_pairs_hook=unique_keys)

    return {
        **read("knowledge"),
        "behaviors": read("behaviors"),
        "bindings": read("bindings"),
    }


def select_catalog(catalog, selectors=(), *, layer=None, scenario=None, risk=None):
    """Filter only curated pairs, retaining the definitions they reference."""
    selected = set(selectors)
    topics = catalog["topics"]
    behaviors = catalog["behaviors"]
    unknown = selected - topics.keys() - behaviors.keys()
    if unknown:
        raise ValueError(
            f"未知主题或行为：{', '.join(sorted(unknown))}。不带参数运行可查看目录。"
        )
    if layer == "general" and selected:
        raise ValueError("通用层只含问题与场景，不接受功能主题或行为 ID。")
    patterns = {
        key: item
        for key, item in catalog["scenarios"].items()
        if (not scenario or key == scenario) and (not risk or risk in item["risks"])
    }
    matching = {
        key
        for key, item in behaviors.items()
        if (not selected or not selected.isdisjoint([key, *item["topics"]]))
        and (
            not layer
            or any(topics[topic]["layer"] == layer for topic in item["topics"])
        )
    }
    bindings = [
        pair
        for pair in catalog["bindings"]
        if pair["behavior"] in matching and pair["scenario"] in patterns
    ]
    used = {pair["behavior"] for pair in bindings}
    retained = {key: item for key, item in behaviors.items() if key in used}
    if layer != "general":
        linked = {pair["scenario"] for pair in bindings}
        patterns = {key: item for key, item in patterns.items() if key in linked}
    included = {topic for item in retained.values() for topic in item["topics"]}
    return {
        **catalog,
        "topics": {key: item for key, item in topics.items() if key in included},
        "scenarios": patterns,
        "behaviors": retained,
        "bindings": bindings,
    }


def lookup(identifier: str | None) -> dict:
    """Offer the same curated pairs to the drafting tool without a shell or Skill."""
    catalog = load_catalog()
    if identifier is None:
        return {
            "notice": catalog["notice"],
            "review_questions": catalog["review_questions"],
            **{
                group: {key: item["name"] for key, item in catalog[group].items()}
                for group in ("topics", "behaviors", "scenarios")
            },
        }
    if identifier in catalog["scenarios"]:
        selected = select_catalog(catalog, scenario=identifier)
    else:
        selected = select_catalog(catalog, [identifier])
    return {
        key: selected[key] for key in ("notice", "behaviors", "scenarios", "bindings")
    }


def print_index(catalog: dict) -> None:
    """Show the general library and the available topic and behavior IDs."""
    print("\n通用评审问题")
    for question in catalog["review_questions"]:
        print(f"- {question}")
    print("\n通用场景（--scenario）及风险分类（--risk）")
    for key, pattern in catalog["scenarios"].items():
        print(f"{key}  {pattern['name']}（{'、'.join(pattern['risks'])}）")
        if not catalog["behaviors"]:
            print(f"  {pattern['trigger']}")
    for layer, name in catalog["layers"].items():
        if layer == "general" or not catalog["behaviors"]:
            continue
        print(f"\n{layer}  {name}")
        for topic, info in catalog["topics"].items():
            if info["layer"] == layer:
                print(f"{topic}  {info['name']}")
                for key, item in catalog["behaviors"].items():
                    if topic in item["topics"]:
                        print(f"  {key}  {item['name']}")
    print("\n示例：python3 -m rtl2spec.knowledge register --scenario back_to_back")


def print_candidates(catalog: dict) -> None:
    """Display each rule once with its compatible scenarios and concrete checks."""
    if not catalog["bindings"]:
        print("没有匹配的候选，仍需根据模块规格单独分析。")
    for key, rule in catalog["behaviors"].items():
        print(f"\n{key}  {rule['name']}（{', '.join(rule['topics'])}）")
        if "source" in rule:
            print(f"参考依据：{rule['source']}")
        print(f"适用条件：{rule['applies_when']}")
        print(f"需要确认：{rule['confirm']}")
        print(f"预期行为：{rule['behavior']}")
        for pair in catalog["bindings"]:
            if pair["behavior"] != key:
                continue
            scenario = pair["scenario"]
            pattern = catalog["scenarios"][scenario]
            print(
                f"  {key}.{scenario}  {pair['name']}（{'、'.join(pattern['risks'])}）"
            )
            print(f"  场景：{pattern['trigger']}")
            if "requires" in pair:
                print(f"  额外前提：{pair['requires']}")
            if "template" in pair:
                print(f"  文档实例化：{rule['mapping']['kind']}")
            print(f"  可能漏掉的错误：{pair['fault']}")
            print(f"  激励：{pair['stimulus']}")
            print(f"  采样：{pair['sample']}")
            print(f"  覆盖建议：{pair['coverage']}")
            print(f"  正确性检查：{pair['check']}")


def main(argv: list[str] | None = None) -> None:
    """Query knowledge or review an independently specified feature inventory."""
    catalog = load_catalog()
    risks = sorted(
        {risk for item in catalog["scenarios"].values() for risk in item["risks"]}
    )
    parser = argparse.ArgumentParser(
        description="查询验证知识库，或按模块功能评审适用性和计划缺口。"
    )
    parser.add_argument(
        "selectors", nargs="*", metavar="ID", help="主题或行为 ID，可多选"
    )
    parser.add_argument("--layer", choices=catalog["layers"], help="限定知识层次")
    parser.add_argument(
        "--scenario", choices=catalog["scenarios"], help="按场景反查行为"
    )
    parser.add_argument("--risk", choices=risks, help="按风险筛选场景")
    parser.add_argument("--review", type=Path, help="评审模块功能与适用性记录（JSON）")
    parser.add_argument(
        "--plan", type=Path, help="配合 --review 核对模块模型中的验证关联（JSON）"
    )
    parser.add_argument(
        "--json", action="store_true", help="输出 JSON；不指定条件时输出全库"
    )
    args = parser.parse_args(argv)
    filtered = any((args.selectors, args.layer, args.scenario, args.risk))
    if args.plan and not args.review:
        parser.error("--plan 必须与 --review 一起使用。")
    if args.review and filtered:
        parser.error("评审使用完整知识库，不允许用查询条件隐藏候选。")
    try:
        if args.review:
            from .knowledge_review import print_review, review_features

            inventory = json.loads(
                args.review.read_text(encoding="utf-8"), object_pairs_hook=unique_keys
            )
            result = review_features(catalog, inventory, args.plan)
        else:
            result = select_catalog(
                catalog,
                args.selectors,
                layer=args.layer,
                scenario=args.scenario,
                risk=args.risk,
            )
    except (TypeError, ValueError, OSError) as error:
        parser.error(str(error))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.review:
        print_review(result)
    else:
        print(result["notice"])
        if not filtered or args.layer == "general":
            print_index(result)
        else:
            print_candidates(result)


if __name__ == "__main__":
    main()

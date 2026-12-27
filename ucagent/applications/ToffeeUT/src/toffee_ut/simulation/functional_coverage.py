"""Validate Toffee coverage evidence for delivery and bounded, provenance-free pagination."""

import reprlib

from ..workspace.paths import file_revision, local_path
from .native_coverage import coverage_artifact_revision

_PREVIEW = reprlib.Repr()
_PREVIEW.maxlevel = 2
_PREVIEW.maxstring = 120
_INLINE_UNHIT_LIMIT = 10
_ILLEGAL_PREVIEW_LIMIT = 20
_DESCRIPTION_LIMIT = 240


def functional_state(report, manifest_groups, *, missing_links=False):
    """Use Toffee goal decisions for both paging and delivery, after checking collection integrity."""
    groups = report['groups']
    if not groups:
        return 'empty_report'
    if type(manifest_groups) is not int or manifest_groups != len(groups):
        return 'group_count_mismatch'
    if any(not group['collection_complete'] or group['has_illegal'] for group in groups):
        return 'invalid_collection'
    if missing_links:
        return 'missing_checkpoints'
    if not report['covered'] or any(not group['covered'] for group in groups):
        return 'unmet_goals'
    return 'complete'


def _bound_value(value):
    """Keep diagnostic values compact when serializing illegal-hit previews."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= 160 else value[:160] + f"... ({len(value)} chars)"
    return _PREVIEW.repr(value)[:200]


def functional_artifact(workspace, project, dut, checked):
    """Validate and locate the run's single functional-coverage.json artifact."""
    record = checked["record"]
    if record["dut"] != dut:
        raise ValueError(
            f"当前运行属于另一个 DUT（回执为 {record['dut']}，本阶段检查 {dut}），"
            "不能用它验收本 DUT 的功能覆盖"
        )
    artifacts = [row for row in checked["manifest"].get("artifacts", []) if row["kind"] == "functional"]
    if not artifacts:
        return None
    if len(artifacts) != 1:
        raise ValueError(
            f"{record['run']}/manifest.json 必须且只能标识一个功能覆盖率数据库，当前登记了 "
            f"{len(artifacts)} 个；请修正本次运行的 manifest 产物。"
        )
    root = local_path(workspace, project, allow_root=True).resolve()
    run_dir = local_path(root, record["run"])
    path, relative, revision = coverage_artifact_revision(run_dir, artifacts[0], record)
    return path, relative, revision


def read_functional_report(path, revision):
    """Reconstruct Toffee's verified report rather than trusting editable aggregate fields."""
    from toffee import CoverageDatabase

    try:
        report = CoverageDatabase.read_json(path).report()
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"无法读取功能覆盖率数据：{path}；原始读取错误：{error}") from error
    if file_revision(path) != revision:
        raise ValueError(f"读取功能覆盖率期间文件发生了变化，登记摘要与当前内容不一致：{path}；"
                         "请确认没有并发改写后重新查询。")
    return report


def _normalize_bins(kind, raw_item, schema_def):
    """Extract compact bin records without retaining bulky provenance or matcher metadata."""
    definitions = (raw_item.get("bins") if kind == "cross" else None) or schema_def.get("bins") or ()
    counts = raw_item.get("counts") or {}
    excluded = raw_item.get("excluded_bins") or {}
    rows = []
    for entry in definitions:
        if not isinstance(entry, dict):
            continue
        key = entry.get("id") if kind == "cross" else entry.get("name")
        if key is None:
            key = entry.get("name")
        if key is None:
            continue
        bin_kind = entry.get("kind", "normal")
        at_least = entry.get("at_least", 1)
        count = counts.get(key, 0)
        if key in excluded:
            status = "excluded"
        elif bin_kind == "illegal" and count > 0:
            status = "illegal_hit"
        elif bin_kind == "normal":
            status = "hit" if count >= at_least else "unhit"
        else:
            status = bin_kind
        rows.append({
            "bin": key,
            "label": entry.get("label", key),
            "kind": bin_kind,
            "at_least": at_least,
            "count": count,
            "status": status,
        })
    return rows


def load_functional_snapshot(path, revision):
    """Parse functional-coverage.json once and strip provenance/origins for cached paging."""
    data = read_functional_report(path, revision)
    groups = []
    items = []
    for raw_group in data["groups"]:
        instance = raw_group['instance']
        schema = raw_group['schema']
        points_total = points_unmet = crosses_total = crosses_unmet = unhit_total = 0

        for kind, section in (("point", "points"), ("cross", "crosses")):
            schema_map = {entry['name']: entry for entry in schema[section]}
            for raw_item in raw_group[section]:
                name = raw_item['name']
                schema_def = schema_map[name]
                weight = schema_def['weight']
                description = schema_def.get("description") or ""
                if len(description) > _DESCRIPTION_LIMIT:
                    description = description[:_DESCRIPTION_LIMIT] + "..."
                bins = _normalize_bins(kind, raw_item, schema_def)
                unhit_bins = [row for row in bins if row["status"] == "unhit"]
                excluded_count = sum(1 for row in bins if row["status"] == "excluded")
                illegal_hit_count = sum(1 for row in bins if row["status"] == "illegal_hit")
                goal_met = raw_item['goal_met']
                # Residual bins are inspectable even when a custom goal has been met.
                unmet = (bool(weight) and not goal_met) or bool(illegal_hit_count)
                if kind == "point":
                    points_total += 1
                    points_unmet += int(unmet)
                else:
                    crosses_total += 1
                    crosses_unmet += int(unmet)
                if bool(weight):
                    unhit_total += len(unhit_bins)
                items.append({
                    "group": instance,
                    "kind": kind,
                    "name": name,
                    "weight": weight,
                    "samples": raw_item.get("samples", 0),
                    "gated": raw_item.get("gated", 0),
                    "ignored": raw_item.get("ignored", 0),
                    "unmatched": raw_item.get("unmatched", 0),
                    "unknown": raw_item.get("unknown", 0),
                    "coverage": raw_item.get("coverage"),
                    "goal": raw_item.get("goal"),
                    "goal_met": goal_met,
                    "unmet": unmet,
                    "description": description,
                    "bins_total": len(bins),
                    "unhit_bins_total": len(unhit_bins),
                    "excluded_bins_count": excluded_count,
                    "illegal_bins_hit": illegal_hit_count,
                    "bins": bins,
                    "unhit_bins": unhit_bins,
                })

        illegal_raw = raw_group.get("illegal_hits") or []
        illegal_preview = [
            {k: _bound_value(v) for k, v in entry.items()} if isinstance(entry, dict) else _bound_value(entry)
            for entry in illegal_raw[:_ILLEGAL_PREVIEW_LIMIT]
        ]
        covered = raw_group['covered']
        goal_met = raw_group['goal_met']
        has_illegal = raw_group['has_illegal']
        collection_complete = raw_group['collection_complete']
        groups.append({
            "instance": instance,
            "samples": raw_group.get("samples", 0),
            "gated": raw_group.get("gated", 0),
            "coverage": raw_group.get("coverage"),
            "goal": raw_group.get("goal"),
            "covered": covered,
            "goal_met": goal_met,
            "has_illegal": has_illegal,
            "collection_complete": collection_complete,
            "unmet": not covered or has_illegal or not collection_complete,
            "points_total": points_total,
            "points_unmet": points_unmet,
            "crosses_total": crosses_total,
            "crosses_unmet": crosses_unmet,
            "unhit_bins_total": unhit_total,
            "illegal_hits_total": len(illegal_raw),
            "illegal_hits": illegal_preview,
        })

    return {
        "coverage": data['coverage'],
        "covered": data['covered'],
        "groups": groups,
        "items": items,
    }


def functional_page(snapshot, *, view, manifest_groups=None, group=None, item=None,
                    only_unmet=True, offset=0, limit=50):
    """Return one bounded page of functional groups, items, or individual bins."""
    all_groups = snapshot["groups"]
    all_items = snapshot["items"]
    has_illegal = any(entry["has_illegal"] for entry in all_groups)
    incomplete_groups = sum(1 for entry in all_groups if not entry["collection_complete"])
    unmet_groups = sum(1 for entry in all_groups if entry["unmet"])
    state = functional_state(snapshot, manifest_groups)

    result = {
        "state": state,
        "coverage": snapshot["coverage"],
        "covered": state == 'complete',
        "manifest_groups": manifest_groups,
        "groups_total": len(all_groups),
        "unmet_groups_total": unmet_groups,
        "has_illegal": has_illegal,
        "incomplete_groups_total": incomplete_groups,
        "filters": {key: val for key, val in (("group", group), ("item", item)) if val is not None},
        "only_unmet": only_unmet,
        "offset": offset,
    }

    if view == "groups":
        selected = [
            entry for entry in all_groups
            if (group is None or entry["instance"] == group)
            and (not only_unmet or entry["unmet"])
        ]
        result["matched_total"] = len(selected)
        result["next_offset"] = offset + limit if offset + limit < len(selected) else None
        result["groups"] = [entry.copy() for entry in selected[offset:offset + limit]]
        return result

    selected_items = [
        entry for entry in all_items
        if (group is None or entry["group"] == group)
        and (item is None or entry["name"] == item)
    ]
    if view == "points":
        rows = [entry for entry in selected_items if not only_unmet or entry["unmet"]]
        result["matched_total"] = len(rows)
        result["next_offset"] = offset + limit if offset + limit < len(rows) else None
        page_items = []
        for entry in rows[offset:offset + limit]:
            unhit = entry["unhit_bins"]
            page_items.append({
                key: entry[key]
                for key in (
                    "group", "kind", "name", "weight", "samples", "gated", "ignored",
                    "unmatched", "unknown", "coverage", "goal", "goal_met", "unmet",
                    "description", "bins_total", "unhit_bins_total", "excluded_bins_count",
                    "illegal_bins_hit",
                )
            } | {
                "unhit_bins": [row.copy() for row in unhit[:_INLINE_UNHIT_LIMIT]],
                "unhit_bins_truncated": len(unhit) > _INLINE_UNHIT_LIMIT,
            })
        result["items"] = page_items
        return result

    # view == "bins"
    bins = []
    for entry in selected_items:
        for row in entry["bins"]:
            if only_unmet and row["status"] not in {"unhit", "illegal_hit"}:
                continue
            bins.append({
                "group": entry["group"],
                "kind": entry["kind"],
                "item": entry["name"],
                "weight": entry["weight"],
                **row,
            })
    result["matched_total"] = len(bins)
    result["next_offset"] = offset + limit if offset + limit < len(bins) else None
    result["bins"] = bins[offset:offset + limit]
    return result

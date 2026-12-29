"""Validate Toffee coverage evidence for delivery and bounded, provenance-free pagination."""

from collections import Counter
import json
import reprlib

from ..workspace.paths import file_revision, local_path
from ..workspace.specifications import active_hazard_ids, coverage_targets, hazard_coverage_targets, unmapped_hazards
from ..workspace.testbench_analysis import checkpoint_links
from .native_coverage import coverage_artifact_revision

_PREVIEW = reprlib.Repr()
_PREVIEW.maxlevel = 2
_PREVIEW.maxstring = 120
_INLINE_UNHIT_LIMIT = 10
_ILLEGAL_PREVIEW_LIMIT = 20
_DESCRIPTION_LIMIT = 240


def functional_verdict(snapshot, manifest_groups, scope):
    """Reconcile all measured links against the full plan before any view filters or paging."""
    hazards = active_hazard_ids(scope.design)
    targets = coverage_targets(scope.matrix, scope.requirements)
    interactions = hazard_coverage_targets(scope.matrix, scope.requirements, scope.scenarios, scope.checkpoints, hazards)
    links = snapshot['links'] if snapshot else {}
    hits = {key for key, rows in links.items() if any(row['hit'] for row in rows)}
    missing = sorted(targets - hits)
    unmapped = unmapped_hazards(scope.matrix, scope.scenarios, scope.checkpoints, hazards)
    missing_hazards = sorted(unmapped | (interactions - hits))
    unknown = sorted(links.keys() - scope.checkpoints.keys() - hazards)
    if snapshot is None:
        state = 'missing_report'
    elif not snapshot['groups']:
        state = 'empty_report'
    elif type(manifest_groups) is not int or manifest_groups != len(snapshot['groups']):
        state = 'group_count_mismatch'
    elif any(not group['collection_complete'] or group['has_illegal'] for group in snapshot['groups']):
        state = 'invalid_collection'
    elif missing or missing_hazards or unknown:
        state = 'missing_checkpoints'
    elif not snapshot['covered'] or any(not group['covered'] for group in snapshot['groups']):
        state = 'unmet_goals'
    elif any(not group['case_goals_met'] for group in snapshot['groups']):
        state = 'unattributed_hits'
    else:
        state = 'complete'
    return {'state': state, 'covered': state == 'complete', 'missing_checkpoints': missing,
            'missing_hazards': missing_hazards, 'unknown_checkpoints': unknown}


def functional_gaps(verdict):
    """Bound the same plan-wide gap previews on coverage pages and in the summary tool."""
    gaps = {}
    for field in ('missing_checkpoints', 'missing_hazards', 'unknown_checkpoints'):
        if field in verdict:
            gaps[field] = verdict[field][:12]
            gaps[field + '_total'] = len(verdict[field])
    return gaps


def _bound_value(value):
    """Keep diagnostic values compact when serializing illegal-hit previews."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value if len(value) <= 160 else value[:160] + f"... ({len(value)} chars)"
    return _PREVIEW.repr(value)[:200]


def functional_artifact(workspace, project, dut, checked):
    """Bind the single validated coverage artifact to this run's executed functional nodes."""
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
    # FAIL and UNCERTAIN still measure reachability. Neither earns comparison PASS credit.
    nodes = frozenset(node for node, case in checked['cases']['cases'].items()
                      if not case['selftest'] and case['status'] in {'PASS', 'FAIL', 'UNCERTAIN'}
                      and case['phases'].get('call', {}).get('outcome') in {'passed', 'failed'})
    return path, relative, revision, nodes


def _normalize_bins(section, raw_item, schema_def, hits):
    """Extract compact bin records without retaining bulky provenance or matcher metadata."""
    definitions = (raw_item.get("bins") if section == "crosses" else None) or schema_def.get("bins") or ()
    counts = raw_item.get("counts") or {}
    excluded = raw_item.get("excluded_bins") or {}
    rows = []
    for entry in definitions:
        if not isinstance(entry, dict):
            continue
        key = entry.get("id") if section == "crosses" else entry.get("name")
        if key is None:
            key = entry.get("name")
        if key is None:
            continue
        bin_kind = entry.get("kind", "normal")
        at_least = entry.get("at_least", 1)
        count = counts.get(key, 0)
        case_count = 0
        for origin, evidence in raw_item['provenance'].get(key, {}).items():
            amount = hits[origin, section, raw_item['name'], key]
            if amount > evidence['count']:
                raise ValueError(f"功能用例命中超过本轮原始计数：{raw_item['name']}.{key}")
            case_count += amount
        if key in excluded:
            status = "excluded"
        elif bin_kind == "illegal" and count > 0:
            status = "illegal_hit"
        elif bin_kind == "normal":
            status = 'hit' if case_count >= at_least else 'unhit'
            if case_count < at_least <= count:
                status = 'unattributed'
        else:
            status = bin_kind
        rows.append({
            "bin": key,
            "label": entry.get("label", key),
            "kind": bin_kind,
            "at_least": at_least,
            "count": count,
            "case_count": case_count,
            "status": status,
        })
    return rows


def load_functional_snapshot(path, revision, nodes):
    """Reconstruct Toffee's verified measurements and strip provenance/origins for paging."""
    from toffee import CoverageDatabase

    try:
        # Toffee validates the sealed groups, but report() omits the per-test hit deltas.
        # Module imports run once per worker and are present only in the raw counters.
        raw = json.loads(path.read_bytes())
        data = CoverageDatabase.from_dict(raw).report()
        hits, seen = Counter(), set()
        for case in raw.get('test_cases', ()):
            node = case['nodeid']
            if node not in nodes:
                continue
            if node in seen:
                raise ValueError(f'重复的功能覆盖节点：{node}')
            seen.add(node)
            for origin, section, item, bucket, delta in case['hits']:
                if type(delta) is not int or delta <= 0:
                    raise ValueError(f'功能用例命中次数无效：{node}')
                hits[origin, section, item, bucket] += delta
        del raw
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"无法读取功能覆盖率数据：{path}；原始读取错误：{error}") from error
    if file_revision(path) != revision:
        raise ValueError(f"读取功能覆盖率期间文件发生了变化，登记摘要与当前内容不一致：{path}；"
                         "请确认没有并发改写后重新查询。")
    groups, links = [], {}
    items = []
    for raw_group in data["groups"]:
        instance = raw_group['instance']
        schema = raw_group['schema']
        points_total = points_unmet = crosses_total = crosses_unmet = unhit_total = 0
        weighted = total_weight = 0

        for kind, section in (("point", "points"), ("cross", "crosses")):
            # Use schema order for deterministic links even when instances sampled in a different order.
            measured = {entry['name']: entry for entry in raw_group[section]}
            for schema_def in schema[section]:
                name = schema_def['name']
                raw_item = measured[name]
                weight = schema_def['weight']
                description = schema_def.get("description") or ""
                bins = _normalize_bins(section, raw_item, schema_def, hits)
                reached = {row['bin'] for row in bins if row['status'] == 'hit'}
                # Keep exact IDs and bin thresholds in the cache, independent of the display excerpt.
                if weight and (bindings := checkpoint_links(description)):
                    for key, bucket in bindings:
                        hit = raw_item['samples'] > 0 and (bool(reached) if bucket is None else bucket in reached)
                        links.setdefault(key, []).append({'instance': instance, 'item': name, 'kind': section,
                                                          'bin': bucket, 'hit': hit})
                if len(description) > _DESCRIPTION_LIMIT:
                    description = description[:_DESCRIPTION_LIMIT] + "..."
                unhit_bins = [row for row in bins if row['status'] in {'unhit', 'unattributed'}]
                excluded_count = sum(1 for row in bins if row["status"] == "excluded")
                illegal_hit_count = sum(1 for row in bins if row["status"] == "illegal_hit")
                goal_met = raw_item['goal_met']
                # Preserve Toffee's raw measurements. Check the same goals using only
                # attributed hits, so optional bins may remain below their thresholds.
                case_coverage = raw_item['coverage']
                if weight and any(row['status'] == 'unattributed' for row in unhit_bins):
                    case_coverage = 100.0 * len(reached) / (len(reached) + len(unhit_bins))
                weighted += case_coverage * weight
                total_weight += weight
                case_goal_met = case_coverage + 1e-12 >= raw_item['goal']
                unmet = (bool(weight) and not (goal_met and case_goal_met)) or bool(illegal_hit_count)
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
        case_goals_met = not (points_unmet or crosses_unmet) and weighted / total_weight + 1e-12 >= raw_group['goal']
        groups.append({
            "instance": instance,
            "samples": raw_group.get("samples", 0),
            "gated": raw_group.get("gated", 0),
            "coverage": raw_group.get("coverage"),
            "goal": raw_group.get("goal"),
            "covered": covered,
            "case_goals_met": case_goals_met,
            "goal_met": goal_met,
            "has_illegal": has_illegal,
            "collection_complete": collection_complete,
            "unmet": not covered or not case_goals_met,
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
        "links": links,
    }


def functional_page(snapshot, *, view, verdict, manifest_groups=None, group=None, item=None,
                    only_unmet=True, offset=0, limit=50):
    """Return one bounded page of functional groups, items, or individual bins."""
    all_groups = snapshot["groups"]
    all_items = snapshot["items"]
    has_illegal = any(entry["has_illegal"] for entry in all_groups)
    incomplete_groups = sum(1 for entry in all_groups if not entry["collection_complete"])
    unmet_groups = sum(1 for entry in all_groups if entry["unmet"])
    result = {
        **verdict,
        **functional_gaps(verdict),
        "coverage": snapshot["coverage"],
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
            if only_unmet and row["status"] not in {"unhit", "unattributed", "illegal_hit"}:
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

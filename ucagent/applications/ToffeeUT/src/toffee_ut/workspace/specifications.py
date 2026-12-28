"""Read and validate maintained ToffeeUT specification contracts."""

from pathlib import Path
import re
from typing import NamedTuple
from urllib.parse import urlsplit

import yaml

from .layout import project_layout
from .paths import cached_digest, local_path
from .spec_sources import InputChanged, confirmed_source_documents


REVIEW_TEXT_FIELDS = ('observation', 'source', 'next_action')
REVIEW_KEYS_WITH_RUN = frozenset((*REVIEW_TEXT_FIELDS, 'run'))
EPISTEMIC_LABELS = frozenset({'requirement', 'impl-fact-pending', 'allowed-freedom', 'conflict', 'unknown'})
FEATURE_FLAGS = frozenset({
    'stateful', 'multi_cycle', 'backpressure', 'flush_redirect', 'same_cycle_concurrency', 'nondeterminism',
})
DESIGN_ANCHOR_SECTIONS = ('channels', 'objects_state', 'operations', 'hazards', 'events')
OPERATION_CARD_FIELDS = ('initiator', 'accept', 'effective', 'read_at', 'effect', 'visible_at', 'default')
CHANNEL_CONTRACT_FIELDS = ('signals', 'payload', 'assume', 'guarantee', 'handshake', 'invalid_payload')
EVENT_GROUNDING_FIELDS = ('predicate', 'rtl', 'sample_at')
HAZARD_EXCLUDED_STATUSES = frozenset({'na', 'out-of-domain'})
SPEC_LEDGER_STATUSES = frozenset({
    'confirmed-by-owner', 'still-pending', 'conflict-open', 'allowed-freedom', 'exploration-observed', 'ruled-out',
})
SCENARIO_TIERS = frozenset({'L0', 'L1', 'L2', 'L3'})
SCENARIO_PURPOSES = frozenset({'contract', 'exploration', 'assume_check', 'invariant'})


class ContractLoader(yaml.SafeLoader):
    """Reject duplicate mapping keys rather than silently changing a maintained contract."""

    def construct_mapping(self, node, deep=False):
        """Read one safe mapping only when all keys have an unambiguous definition."""
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ValueError("契约的映射必须使用不重复的字符串键，当前出现重复键或非字符串键；"
                                 "重复键会静默覆盖前一个取值，使维护中的契约含义改变。")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def read_spec(path, kind, dut=None, *, required=True):
    """Read the single typed YAML block embedded in a maintained Markdown document."""
    blocks = []
    for body in re.findall(r"^```yaml\s*\n(.*?)^```\s*$", Path(path).read_text(), re.M | re.S):
        value = yaml.load(body, Loader=ContractLoader)
        if isinstance(value, dict) and value.get("kind") == kind and (dut is None or value.get("dut") == dut):
            blocks.append(value)
    if not blocks and not required:
        return None
    if len(blocks) != 1:
        raise ValueError(f"{path} 必须恰好有一个 kind 为 {kind} 的 YAML 代码块，当前找到 {len(blocks)} 个；"
                         "缺少或重复会让契约来源不唯一，无法确定应以哪一段为准。")
    return blocks[0]


def _nonempty_value(value):
    """Accept nonempty strings, lists or mappings for freedom descriptions."""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return False


def _validate_requirement_epistemic(row):
    """Validate optional 4-category epistemic metadata without breaking legacy basis values."""
    identifier, basis = row["id"], row["basis"]
    epistemic = row.get("epistemic")
    if epistemic is not None:
        if not isinstance(epistemic, str) or epistemic not in EPISTEMIC_LABELS:
            raise ValueError(f"要求 {identifier} 的 epistemic 必须是 {sorted(EPISTEMIC_LABELS)} 之一，当前为 {epistemic!r}。")
        if epistemic == "requirement" and basis != "confirmed":
            raise ValueError(f"要求 {identifier} 标为 epistemic=requirement（[设计要求]），basis 必须是 confirmed（并附独立来源）。")
        if epistemic == "impl-fact-pending" and basis == "confirmed":
            raise ValueError(f"要求 {identifier} 标为 epistemic=impl-fact-pending（[实现事实-待确认]），basis 不能为 confirmed。")
        if epistemic in {"conflict", "unknown"} and basis != "open":
            raise ValueError(f"要求 {identifier} 标为 epistemic={epistemic}（[冲突/未知]），basis 必须是 open。")
        if epistemic == "conflict":
            sides = row.get("sides")
            if (not isinstance(sides, dict) or not _nonempty_value(sides.get("spec"))
                    or not _nonempty_value(sides.get("rtl"))):
                raise ValueError(f"要求 {identifier} 标为 epistemic=conflict（[冲突]），必须提供包含非空 spec 与 rtl 的 sides。")
        if epistemic == "allowed-freedom" and basis == "confirmed" and not (
                _nonempty_value(row.get("allowed_set")) or _nonempty_value(row.get("latency_window"))):
            raise ValueError(f"要求 {identifier} 标为 basis=confirmed 且 epistemic=allowed-freedom，"
                             "必须至少提供非空 allowed_set 或 latency_window。")
        # allowed-freedom may be basis=confirmed (non-blocking) only with an independent startup source,
        # or basis=inferred/open (still blocking) when not yet independently confirmed.
    if "sides" in row:
        sides = row["sides"]
        if (not isinstance(sides, dict) or not sides
                or any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) or not v.strip()
                       for k, v in sides.items())):
            raise ValueError(f"要求 {identifier} 的 sides 必须是非空字符串键到非空说明字符串的映射（例如 spec、rtl）。")
    for field in ("allowed_set", "latency_window"):
        if field in row and not _nonempty_value(row[field]):
            raise ValueError(f"要求 {identifier} 的 {field} 必须是非空字符串、列表或映射。")


def profile_recommendations(design):
    """Suggest optional runtime flags from declared behavioral features without overriding user choice."""
    profile = design.get("profile") if isinstance(design, dict) else None
    if not isinstance(profile, dict):
        return []
    recs = []
    if any(profile.get(flag) for flag in ("stateful", "multi_cycle", "same_cycle_concurrency")):
        recs.append("profile 含跨拍状态或同拍并发，建议启用 runtime_options.ut_reference_model=true 实现独立参考模型。")
    if profile.get("backpressure") or (isinstance(design.get("channels"), list) and design["channels"]):
        recs.append("如上下游协议需要可控反压或请求替身，建议启用 runtime_options.ut_mock_components=true。")
    return recs


def epistemic_ledger(requirements):
    """Summarize epistemic status counts and requirement IDs without modifying formal basis verdicts."""
    buckets = {key: [] for key in (
        "requirement", "impl-fact-pending", "allowed-freedom-confirmed",
        "allowed-freedom-pending", "conflict", "unknown",
        "legacy-confirmed", "legacy-inferred", "legacy-open",
    )}
    for identifier, row in sorted(requirements.items()):
        basis = row["basis"]
        epistemic = row.get("epistemic")
        if epistemic == "allowed-freedom":
            buckets["allowed-freedom-confirmed" if basis == "confirmed" else "allowed-freedom-pending"].append(identifier)
        elif epistemic in {"requirement", "impl-fact-pending", "conflict", "unknown"}:
            buckets[epistemic].append(identifier)
        else:
            buckets[f"legacy-{basis}"].append(identifier)
    return {
        "counts": {key: len(items) for key, items in buckets.items()},
        "items": buckets,
        "has_epistemic": any(row.get("epistemic") for row in requirements.values()),
    }


def read_spec_ledger(root, dut):
    """Read optional dynamic ledger maintained under docs/reviews/ so updates never stale source_after."""
    path = Path(root) / "docs/reviews" / f"{dut}-spec-ledger.md"
    if not path.is_file():
        return None
    doc = read_spec(path, "spec_ledger", dut, required=False)
    if doc is None:
        return None
    entries = doc.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"{path} 的 entries 必须是数组。")
    seen = set()
    for index, entry in enumerate(entries, 1):
        if (not isinstance(entry, dict)
                or not isinstance(entry.get("id"), str) or not entry["id"].strip()
                or entry["id"] in seen):
            raise ValueError(f"{path} entries 第 {index} 项缺少唯一非空 id。")
        if entry.get("status") not in SPEC_LEDGER_STATUSES:
            raise ValueError(f"{path} entries.{entry['id']} 的 status 无效，允许 {sorted(SPEC_LEDGER_STATUSES)}。")
        for field in ("note", "evidence"):
            if field in entry and entry[field] is not None and (not isinstance(entry[field], str) or not entry[field].strip()):
                raise ValueError(f"{path} entries.{entry['id']} 的 {field} 必须是非空字符串。")
        seen.add(entry["id"])
    return {"path": f"docs/reviews/{dut}-spec-ledger.md", "entries": entries}


def validate_lemma_dispositions(design, *, valid_lemma_ids=None):
    """Validate the scope of each selected property independently of functional requirements."""
    dispositions = design.get("lemma_dispositions") if isinstance(design, dict) else None
    if dispositions is None:
        return None
    if not isinstance(dispositions, list):
        raise ValueError("设计规格的 lemma_dispositions 必须是对象列表。")
    counts = {"APPLIES": 0, "WAIVED": 0, "NOT_APPLICABLE": 0}
    if not dispositions:
        return counts
    from ..lemmas import validate_lemma_disposition

    targets = set(design_anchor_map(design))
    if design.get('dut'):
        targets.add(design['dut'])
    seen = set()
    for index, entry in enumerate(dispositions, 1):
        errors = validate_lemma_disposition(entry)
        if errors:
            raise ValueError(f"设计规格 lemma_dispositions 第 {index} 项无效：{'；'.join(errors)}")
        lemma_id = entry["id"]
        if lemma_id in seen:
            raise ValueError(f"设计规格 lemma_dispositions 存在重复引理编号：{lemma_id!r}。")
        seen.add(lemma_id)
        if valid_lemma_ids is not None and lemma_id not in valid_lemma_ids:
            raise ValueError(
                f"设计规格 lemma_dispositions 引用了未加载或未知引理 {lemma_id!r}；"
                '用 UTProject(action="lemmas", lemma_view="all") 核对 ID，领域包需配置 runtime_options.ut_lemma_packs。'
            )
        if entry['status'] == 'APPLIES':
            if not isinstance(entry.get('evidence'), str) or not entry['evidence'].strip():
                raise ValueError(f'{lemma_id}: APPLIES 请在 evidence 说明适用条件及例外为何不成立。')
            if not entry.get('targets'):
                raise ValueError(f'{lemma_id}: APPLIES 需要 targets 列出适用对象（设计锚点或 DUT 名）。')
            _validate_id_list(entry, lemma_id, 'targets', targets)
        counts[entry["status"]] += 1
    return counts


def checkpoint_sources(design, plan, points):
    """Check each atomic verification requirement and account for every applicable (lemma, target)."""
    if any(str(key).startswith('lemma_') for key in plan or {}):
        raise ValueError('请在设计规格中登记适用性，在 TestPlan 的 checkpoints 直接填写 lemma 和 target。')
    expected = {(row['id'], target) for row in design.get('lemma_dispositions') or ()
                if row['status'] == 'APPLIES' for target in row['targets']}
    covered, deferred = set(), set()
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get('id'), str) or not point['id'].strip():
            raise ValueError('checkpoints 每条验证需求必须有非空 id。')
        key = point['id']
        if 'requirement' in point and (not isinstance(point['requirement'], str) or not point['requirement'].strip()):
            raise ValueError(f'{key}: requirement 必须是已声明的 FC；纯引理 CK 省略该字段。')
        if 'lemma' in point:
            pair = point['lemma'], point.get('target')
            if (not all(isinstance(v, str) for v in pair) or pair not in expected
                    or not (plan or {}).get('checkpoints')):
                raise ValueError(f'{key}: 请在 TestPlan 直接引用 APPLIES 的 lemma 和已登记的 target：{pair!r}。')
            if point.get('status') == 'deferred':
                if (set(point) != {'id', 'lemma', 'target', 'status', 'layer', 'reason'}
                        or point['layer'] not in ('formal', 'it', 'system', 'static')
                        or not isinstance(point['reason'], str) or not point['reason'].strip() or pair in deferred):
                    raise ValueError(f'{key}: 移交需唯一的引理对象、非 UT layer 及 reason，不能同时承接 FC。')
                deferred.add(pair)
                continue
            covered.add(pair)
        elif 'target' in point or 'requirement' not in point:
            raise ValueError(f'{key}: CK 需要 requirement 或 lemma + target，可同时提供。')
        if any(k in point for k in ('status', 'layer', 'reason')):
            raise ValueError(f'{key}: 实测 CK 不填写处置或结果；跨层移交请使用独立的 deferred 引理 CK。')
        if any(not isinstance(point.get(k), str) or not point[k].strip()
               for k in ('stimulus', 'observation', 'comparison')):
            raise ValueError(f'{key}: 请补齐 stimulus、observation 和独立 comparison。')
    if conflict := covered & deferred:
        raise ValueError(f'同一引理对象不能既实测又移交：{sorted(conflict)[:12]}。')
    if missing := expected - covered - deferred:
        raise ValueError(f'APPLIES 仍缺少 CK 或明确移交：{sorted(missing)[:12]}。')


def validate_design_extensions(design, requirements, *, strict_operations=False, strict_events=False,
                               strict_profile=False, valid_lemma_ids=None):
    """Validate optional 7-section Design Spec metadata while keeping legacy specs untouched."""
    profile = design.get("profile")
    if profile is not None:
        if not isinstance(profile, dict):
            raise ValueError("设计规格的 profile 必须是布尔特征映射。")
        unknown = sorted(set(profile) - FEATURE_FLAGS)
        if unknown:
            raise ValueError(f"设计规格 profile 含未知特征：{unknown}；允许 {sorted(FEATURE_FLAGS)}。")
        for key, value in profile.items():
            if type(value) is not bool:
                raise ValueError(f"设计规格 profile.{key} 必须是布尔值 true 或 false。")
        if strict_profile:
            if any(profile.get(k) for k in ("stateful", "multi_cycle")):
                objs = design.get("objects_state")
                if objs == "N/A" or not isinstance(objs, list) or not objs:
                    raise ValueError("profile 声明 stateful/multi_cycle=true 时，objects_state 必须是非空列表（不能省略、为空或标为 'N/A'）。")
            if any(profile.get(k) for k in ("backpressure", "flush_redirect", "same_cycle_concurrency")):
                hzs = design.get("hazards")
                if hzs == "N/A" or not isinstance(hzs, list) or not hzs:
                    raise ValueError("profile 声明 backpressure/flush_redirect/same_cycle_concurrency=true 时，hazards 必须是非空列表（不能省略、为空或标为 'N/A'）。")
    req_ids = set(requirements)
    seen_anchors = {}
    op_ids = set()
    for section in DESIGN_ANCHOR_SECTIONS:
        if section not in design or design[section] is None:
            continue
        value = design[section]
        if value == "N/A":
            continue
        if not isinstance(value, list):
            raise ValueError(f"设计规格的 {section} 必须是对象列表或 'N/A'。")
        local_ids = set()
        for index, row in enumerate(value, 1):
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
                raise ValueError(f"设计规格 {section} 第 {index} 项缺少非空字符串 id。")
            anchor = row["id"]
            if anchor in local_ids or anchor in req_ids or anchor in seen_anchors:
                owner = seen_anchors.get(anchor, "requirements" if anchor in req_ids else section)
                raise ValueError(f"设计规格 {section} 的 id {anchor!r} 与 {owner} 重复。")
            local_ids.add(anchor)
            seen_anchors[anchor] = section
            if "requirement" in row and row["requirement"] is not None:
                ref = row["requirement"]
                if not isinstance(ref, str) or ref not in req_ids:
                    raise ValueError(f"设计规格 {section}.{anchor} 的 requirement 引用了未声明要求 {ref!r}。")
            if "requirements" in row and row["requirements"] is not None:
                refs = row["requirements"]
                if (not isinstance(refs, list)
                        or any(not isinstance(ref, str) or ref not in req_ids for ref in refs)):
                    raise ValueError(f"设计规格 {section}.{anchor} 的 requirements 必须引用已声明要求列表。")
            if section == "operations":
                op_ids.add(anchor)
                for field in OPERATION_CARD_FIELDS:
                    if field in row and row[field] is not None and not _nonempty_value(row[field]):
                        raise ValueError(f"设计规格 operations.{anchor} 的 {field} 不能为空。")
                if strict_operations:
                    missing = [field for field in OPERATION_CARD_FIELDS if not _nonempty_value(row.get(field))]
                    if missing:
                        raise ValueError(f"设计规格 operations.{anchor} 缺少操作卡片必填字段：{missing}；"
                                         f"每个业务操作须写齐 {list(OPERATION_CARD_FIELDS)}。")
                if "api" in row and row["api"] is not None and (not isinstance(row["api"], str) or not row["api"].strip()):
                    raise ValueError(f"设计规格 operations.{anchor} 的 api 必须是非空字符串方法名。")
            elif section == "channels":
                for field in CHANNEL_CONTRACT_FIELDS:
                    if field in row and row[field] is not None and not _nonempty_value(row[field]):
                        raise ValueError(f"设计规格 channels.{anchor} 的 {field} 不能为空。")
            elif section == "objects_state":
                kind = row.get("kind")
                if kind is not None and kind not in {"object", "state"}:
                    raise ValueError(f"设计规格 objects_state.{anchor} 的 kind 必须是 'object' 或 'state'。")
                for field in ("identity", "mapping", "reset", "invariant"):
                    if field in row and row[field] is not None and not _nonempty_value(row[field]):
                        raise ValueError(f"设计规格 objects_state.{anchor} 的 {field} 不能为空。")
                if "states" in row and row["states"] is not None:
                    states = row["states"]
                    if (not isinstance(states, list) or not states
                            or any(not isinstance(s, str) or not s.strip() for s in states)
                            or len(set(states)) != len(states)):
                        raise ValueError(f"设计规格 objects_state.{anchor} 的 states 必须是不重复的非空字符串列表。")
            elif section == "events":
                for field in EVENT_GROUNDING_FIELDS:
                    if field in row and row[field] is not None and not _nonempty_value(row[field]):
                        raise ValueError(f"设计规格 events.{anchor} 的 {field} 不能为空。")
                if strict_events:
                    missing = [field for field in EVENT_GROUNDING_FIELDS if not _nonempty_value(row.get(field))]
                    if missing:
                        raise ValueError(f"设计规格 events.{anchor} 缺少 RTL 观测映射必填字段：{missing}；"
                                         f"每个事件须写齐 {list(EVENT_GROUNDING_FIELDS)}。")
            elif section == "hazards":
                status = row.get("status")
                if status is not None and status not in {"active", *HAZARD_EXCLUDED_STATUSES}:
                    raise ValueError(f"设计规格 hazards.{anchor} 的 status 必须是 active、na 或 out-of-domain。")
                if status in HAZARD_EXCLUDED_STATUSES and not _nonempty_value(row.get("reason")):
                    raise ValueError(f"设计规格 hazards.{anchor} 标为 {status}，必须提供非空 reason。")
                if "interactions" in row and row["interactions"] is not None:
                    interactions = row["interactions"]
                    if (not isinstance(interactions, list)
                            or any(not isinstance(k, str) or not k.strip() for k in interactions)
                            or len(set(interactions)) != len(interactions)):
                        raise ValueError(f"设计规格 hazards.{anchor} 的 interactions 必须是不重复的非空字符串列表。")
    ops_section = design.get("operations")
    objs_section = design.get("objects_state")
    state_ids = ({row["id"] for row in objs_section if isinstance(row, dict) and isinstance(row.get("id"), str)}
                 if isinstance(objs_section, list) else set())
    if isinstance(ops_section, list):
        for row in ops_section:
            if "touches" in row and row["touches"] is not None:
                if objs_section == "N/A":
                    if row["touches"]:
                        raise ValueError(f"设计规格 operations.{row['id']} 引用了 touches，但 objects_state 已标为 'N/A'。")
                    continue
                if not isinstance(objs_section, list):
                    raise ValueError(f"设计规格 operations.{row['id']} 引用了 touches，但设计规格尚未声明 objects_state 列表。")
                _validate_id_list(row, f"operations.{row['id']}", "touches", state_ids)
    hazards = design.get("hazards")
    if isinstance(hazards, list):
        for row in hazards:
            if "operations" in row and row["operations"] is not None:
                if ops_section == "N/A":
                    if row["operations"]:
                        raise ValueError(f"设计规格 hazards.{row['id']} 引用了 operations，但设计规格已将该板块标为 'N/A'。")
                    continue
                if not isinstance(ops_section, list):
                    raise ValueError(f"设计规格 hazards.{row['id']} 引用了 operations，但设计规格尚未声明 operations 列表。")
                _validate_id_list(row, f"hazards.{row['id']}", "operations", op_ids)
    validate_lemma_dispositions(design, valid_lemma_ids=valid_lemma_ids)


def expected_interactions(design):
    """Derive coupled op_i x op_j and op @ state.phase candidates from touches and states."""
    ops = design.get("operations") if isinstance(design, dict) else None
    objs = design.get("objects_state") if isinstance(design, dict) else None
    if not isinstance(ops, list) or not isinstance(objs, list):
        return {"op_pairs": [], "op_states": [], "all": []}
    states_by_id = {
        row["id"]: list(row["states"])
        for row in objs
        if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("states"), list)
    }
    touches_by_op = {
        row["id"]: sorted(set(row["touches"]))
        for row in ops
        if isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("touches"), list) and row["touches"]
    }
    op_ids = sorted(touches_by_op)
    op_pairs = [
        f"{op_a} x {op_b}"
        for i, op_a in enumerate(op_ids)
        for op_b in op_ids[i + 1:]
        if set(touches_by_op[op_a]) & set(touches_by_op[op_b])
    ]
    op_states = [
        f"{op_id} @ {st_id}.{phase}"
        for op_id in op_ids
        for st_id in touches_by_op[op_id]
        for phase in states_by_id.get(st_id, ())
    ]
    return {"op_pairs": op_pairs, "op_states": op_states, "all": [*op_pairs, *op_states]}


def active_hazard_ids(design):
    """Return active (non-excluded) hazard IDs declared in Design Spec."""
    hazards = design.get("hazards") if isinstance(design, dict) else None
    if not isinstance(hazards, list):
        return set()
    return {
        row["id"] for row in hazards
        if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()
        and row.get("status") not in HAZARD_EXCLUDED_STATUSES
    }


def cell_hazards(cell, scenario_row=None, checkpoint_row=None, allowed=None):
    """Return the unified set of hazard IDs linked via matrix cell, scenario and checkpoint."""
    found = set(cell.get("hazards") or ()) if isinstance(cell, dict) else set()
    if isinstance(scenario_row, dict):
        found.update(scenario_row.get("hazards") or ())
    if isinstance(checkpoint_row, dict):
        found.update(checkpoint_row.get("hazards") or ())
    return found if allowed is None else (found & allowed)


def design_anchor_map(design):
    """Map each optional Design Spec anchor ID to the requirements it constrains."""
    anchors = {}
    if not isinstance(design, dict):
        return anchors
    for section in DESIGN_ANCHOR_SECTIONS:
        rows = design.get(section)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
                continue
            linked = set()
            if isinstance(row.get("requirement"), str) and row["requirement"].strip():
                linked.add(row["requirement"])
            if isinstance(row.get("requirements"), list):
                linked.update(ref for ref in row["requirements"] if isinstance(ref, str) and ref.strip())
            anchors[row["id"]] = linked
    return anchors


def resolve_checkpoints(design, plan=None):
    """Resolve checkpoints from verification spec (preferred) or legacy design spec.

    Rejects simultaneous non-empty definitions to avoid dual sources of truth.
    """
    design_points = design.get("checkpoints") if isinstance(design, dict) else None
    plan_points = plan.get("checkpoints") if isinstance(plan, dict) else None
    for owner, value in (("design", design_points), ("verification", plan_points)):
        if value is not None and not isinstance(value, list):
            raise ValueError(f"{owner} 规格中的 checkpoints 必须是数组，当前为 {type(value).__name__}。")
    if design_points and plan_points:
        raise ValueError("checkpoints 不能同时在 design 与 verification 规格中非空定义；"
                         "新工程请只在 verification 规格维护 checkpoints，旧工程保持在 design 规格。")
    if plan_points:
        return plan_points, "verification"
    if design_points:
        return design_points, "design"
    if isinstance(plan, dict) and "checkpoints" in plan:
        return [], "verification"
    if isinstance(design, dict) and "checkpoints" in design:
        return [], "design"
    return [], "verification"


def line_map_targets(design, checkpoints):
    """Return all declared IDs a source line map may link: CK, FC and optional design anchors."""
    targets = {row["id"] for row in checkpoints if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()}
    if isinstance(design, dict):
        targets.update(row["id"] for row in design.get("requirements", ())
                       if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip())
    targets.update(design_anchor_map(design))
    return targets


def _validate_id_list(row, label, field, allowed):
    """Validate an optional deduplicated string-ID list against a known target set."""
    if field not in row or row[field] is None:
        return
    values = row[field]
    if (not isinstance(values, list) or any(not isinstance(item, str) or not item.strip() for item in values)
            or len(set(values)) != len(values)):
        raise ValueError(f"{label} 的 {field} 必须是不重复的非空字符串列表。")
    missing = sorted(set(values) - allowed)
    if missing:
        raise ValueError(f"{label} 的 {field} 引用了未声明的标识：{missing[:12]}。")


def _validate_optional_links(row, label, requirements, design):
    """Validate optional cross-references to requirements, operations, hazards and events."""
    _validate_id_list(row, label, "related_requirements", set(requirements))
    for field in ("operations", "hazards", "events"):
        if field not in row or row[field] is None:
            continue
        section = design.get(field) if isinstance(design, dict) else None
        if section == "N/A":
            if row[field]:
                raise ValueError(f"{label} 引用了 {field}，但设计规格已将该板块标为 'N/A'。")
            continue
        if not isinstance(section, list):
            raise ValueError(f"{label} 引用了 {field}，但设计规格尚未声明 {field} 列表。")
        allowed = {item["id"] for item in section if isinstance(item, dict) and isinstance(item.get("id"), str)}
        _validate_id_list(row, label, field, allowed)


def _design_contract(workspace, dut, project, *, valid_lemma_ids=None):
    """Read the design and validate requirement identities, sources and extensions together."""
    layout = project_layout(workspace, dut, project)
    path = local_path(workspace, (Path(project) / layout["design_spec"]).as_posix())
    if "<!-- toffee-ut:unfilled -->" in path.read_text():
        raise ValueError("设计契约仍是未填充的骨架（<!-- toffee-ut:unfilled -->），要求与依据尚未确定；"
                         "带着骨架继续会让后续阶段按空内容验收，请完成设计契约正文并删除骨架标记。")
    design = read_spec(path, "design", dut)
    if not isinstance(design.get("requirements"), list) or not design["requirements"]:
        raise ValueError(f"设计规格必须写明 DUT 为 {dut}，并包含至少一条 requirements，当前不符合；"
                         "没有可核对的 DUT 和要求，后续分组、检查点和用例都无法建立。")
    requirements = {}
    confirmed_sources = None
    for row in design["requirements"]:
        if not isinstance(row, dict):
            raise ValueError("requirements 中有条目不是对象，无法按字段核对要求；请把每条要求写成带字段的对象。")
        for field in ("id", "statement", "precondition", "observation", "timing", "source", "basis"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"要求缺少非空字段 {field}（编号 {row.get('id')!r}）；"
                                 "字段缺失时无法确定行为前提、观察结果、时序或依据。")
        if row["id"] in requirements or row["basis"] not in {"confirmed", "inferred", "open"}:
            raise ValueError(f"要求 {row['id']} 的编号重复，或 basis 不是 confirmed/inferred/open；"
                             "编号重复会让引用指向不明，非法依据无法说明可信程度。")
        if row["basis"] != "open":
            url = urlsplit(row["source"])
            if url.scheme:
                if url.scheme not in {"http", "https"} or not url.netloc:
                    raise ValueError(f"要求 {row['id']} 的 source 既不是 HTTP(S) 地址，也不是工作区内的相对文件路径；"
                                     "这样无法定位它的独立依据。")
                if row["basis"] == "confirmed":
                    raise ValueError(f"已确认要求 {row['id']} 用了 HTTP(S) 地址作为来源；网址会在后续变化，"
                                     "不能作为启动时已抓取且未改动的独立依据，请改为启动时提供的输入文件，"
                                     "或把该要求改为 inferred/open 并写明 next_action。")
            else:
                source = local_path(workspace, row["source"].split("#", 1)[0])
                if not source.is_file():
                    raise ValueError(f"要求 {row['id']} 的来源文件不存在：{row['source']}；"
                                     "找不到依据就无法核对要求是否成立。")
                resolved_source = source.resolve()
                if row["basis"] == "confirmed" and (resolved_source == path.resolve() or any(
                        candidate.suffix.lower() in {".v", ".sv", ".vh", ".svh", ".scala", ".fir"}
                        for candidate in (source, resolved_source))):
                    raise ValueError(f"已确认要求 {row['id']} 的来源是它自己的契约或 RTL 文件；"
                                     "用被验证对象自身或本轮文档作依据属于循环论证，不能独立确认要求。")
                if row["basis"] == "confirmed":
                    if confirmed_sources is None:
                        confirmed_sources = confirmed_source_documents(workspace, dut, project)
                    relative = resolved_source.relative_to(Path(workspace).resolve()).as_posix()
                    if relative not in confirmed_sources:
                        raise ValueError(f"已确认要求 {row['id']} 的来源 {row['source']} 不是启动时抓取且此后"
                                         "未改动的独立文件；来源变化后，原有确认无法继续证明这条要求，"
                                         "请负责人提供启动时的原始来源，或把该要求改为 inferred/open 并写明 next_action。")
                    current = cached_digest(resolved_source)
                    if confirmed_sources[relative] != current:
                        raise InputChanged(relative, confirmed_sources[relative], current, document=True)
        if row["basis"] != "confirmed" and (not isinstance(row.get("next_action"), str) or not row["next_action"].strip()):
            raise ValueError(f"未确认要求 {row['id']} 缺少 next_action；"
                             "没有下一步说明，无法知道该要求还缺什么依据、由谁确认。")
        _validate_requirement_epistemic(row)
        requirements[row["id"]] = row
    validate_design_extensions(design, requirements, valid_lemma_ids=valid_lemma_ids)
    return layout, design, requirements


def contracts(workspace, dut, project):
    """Return the project root and requirements without requiring a verification plan."""
    layout, _, requirements = _design_contract(workspace, dut, project)
    return layout['root'], requirements


def verification_plan(root, dut, requirements, *, plan=None):
    """Validate scenario obligations without mistaking planned tags for executed coverage."""
    if plan is None:
        layout = project_layout(root, dut, ".")
        plan = read_spec(root / layout["verification_spec"], "verification", dut)
    if not isinstance(plan.get("scenarios"), list) or not plan["scenarios"]:
        raise ValueError(f"验证规格必须写明 DUT 为 {dut}，并包含至少一条 scenarios，当前不符合；"
                         "没有可核对的场景，后续无法判断哪些必测情况已被安排。")
    standalone = {ck['id'] for ck in plan.get('checkpoints') or () if isinstance(ck, dict)
                  and isinstance(ck.get('id'), str) and ck.get('lemma') and 'requirement' not in ck
                  and ck.get('status') != 'deferred'}
    scenarios = {}
    for row in plan["scenarios"]:
        if not isinstance(row, dict):
            raise ValueError("scenarios 中有条目不是对象，无法按字段核对场景；请把每个场景写成带字段的对象。")
        for field in ("id", "stimulus", "expected", "oracle", "completion", "status"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"场景缺少非空字段 {field}（编号 {row.get('id')!r}）；"
                                 "字段缺失时无法确定激励、预期、判据或完成条件。")
        if ('checkpoint' in row) == ('requirement' in row):
            raise ValueError(f"场景 {row['id']} 必须引用 requirement 或纯引理 checkpoint，二选一。")
        ref = 'checkpoint' if 'checkpoint' in row else 'requirement'
        allowed = standalone if ref == 'checkpoint' else requirements
        if row['id'] in scenarios or not isinstance(row[ref], str) or row[ref] not in allowed:
            raise ValueError(f"场景 {row['id']} 的编号重复，或 {ref}={row[ref]!r} 未声明或不可执行。")
        if row["status"] not in {"active", "deferred", "out-of-domain"}:
            raise ValueError(f"场景 {row['id']} 的状态 {row['status']!r} 无效，只能是 active、deferred 或 "
                             "out-of-domain。")
        if row["status"] != "active" and (not isinstance(row.get("reason"), str) or not row["reason"].strip()):
            raise ValueError(f"场景 {row['id']} 的状态为 {row['status']}，但没有 reason；"
                             "没有理由就无法判断它是暂缓还是超出范围。")
        if "tier" in row and row["tier"] is not None and row["tier"] not in SCENARIO_TIERS:
            raise ValueError(f"场景 {row['id']} 的 tier 必须是 {sorted(SCENARIO_TIERS)} 之一，当前为 {row['tier']!r}。")
        if "purpose" in row and row["purpose"] is not None and row["purpose"] not in SCENARIO_PURPOSES:
            raise ValueError(f"场景 {row['id']} 的 purpose 必须是 {sorted(SCENARIO_PURPOSES)} 之一，当前为 {row['purpose']!r}。")
        scenarios[row["id"]] = row
    missing = set(requirements) - {row.get('requirement') for row in scenarios.values()}
    if missing:
        raise ValueError(f"以下要求没有场景，也没有明确的范围处置：{sorted(missing)[:12]}；"
                         "未承接的要求不会被任何场景验证。")
    if not any(row["status"] == "active" for row in scenarios.values()):
        raise ValueError("没有任何 active 场景，本轮没有可执行的必测内容；"
                         "请至少把一条适用场景设为 active，并写明其激励、预期和判据。")
    return scenarios


def matrix_cells(root, dut, scenarios, design, *, plan=None):
    """Resolve every matrix cell to a CK and its declared FC and/or instantiated lemma."""
    if plan is None:
        layout = project_layout(root, dut, '.')
        plan = read_spec(root / layout['verification_spec'], 'verification', dut)
    groups, points, group_ids = {}, {}, set()
    req_ids = {row["id"] for row in design.get("requirements", ())}
    for group in design.get('behavior_groups', []):
        if (not isinstance(group['id'], str) or not group['id'].strip() or group['id'] in group_ids
                or not isinstance(group['requirements'], list) or not group['requirements']):
            raise ValueError('behavior_groups 需使用唯一的非空 FG 标识，并列出所属 FC。')
        group_ids.add(group['id'])
        for key in group['requirements']:
            if key in groups:
                raise ValueError(f'behavior_groups: 功能点 {key} 只能归属一个 FG。')
            groups[key] = group['id']
    checkpoint_rows, _ = resolve_checkpoints(design, plan)
    checkpoint_sources(design, plan, checkpoint_rows)
    anchors = design_anchor_map(design)
    active_hazards = active_hazard_ids(design)
    ck_by_id = {}
    for point in checkpoint_rows:
        if (point['id'] in ck_by_id or point['id'] in anchors or point['id'] in req_ids
                or ('requirement' in point and (point['requirement'] not in groups or point['requirement'] not in req_ids))):
            raise ValueError(f'checkpoints: {point["id"]} 重复、与设计锚点 ID 冲突，或缺少 FG / FC 归属。')
        _validate_optional_links(point, f"checkpoint {point['id']}", req_ids, design)
        ck_by_id[point['id']] = point
        if point.get('status') != 'deferred':
            points[point['id']] = point.get('requirement')
    for name, scenario in scenarios.items():
        _validate_optional_links(scenario, f"scenario {name}", req_ids, design)

    rows = plan.get('behavior_matrix')
    if not isinstance(rows, list) or not rows:
        raise ValueError('behavior_matrix 必须是非空列表。')
    cells, seen = {}, set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip()
                                            for k in ('id', 'scenario', 'checkpoint', 'outcome', 'status')):
            raise ValueError(f'behavior_matrix 第 {index} 行需填写 id、scenario、checkpoint、outcome、status。')
        key, scenario, point, status = (row[k] for k in ('id', 'scenario', 'checkpoint', 'status'))
        _validate_optional_links(row, f"matrix {key}", req_ids, design)
        if scenario not in scenarios or point not in points:
            raise ValueError(f'{key}: {scenario} 必须已声明，{point} 必须是本层检查点。')
        s_row, c_row = scenarios[scenario], ck_by_id[point]
        s_req, c_req = s_row.get('requirement'), points[point]
        shared_hazards = (set(s_row.get('hazards') or ()) & set(c_row.get('hazards') or ())) & active_hazards
        if s_req is None:
            cross_linked = s_row['checkpoint'] == point
        elif c_req is None:
            # An FC scenario can exercise an additional property without conferring FC credit on it.
            cross_linked = True
        else:
            cross_linked = (
                s_req == c_req
                or s_req in (c_row.get('related_requirements') or ())
                or c_req in (s_row.get('related_requirements') or ())
                or bool(shared_hazards and shared_hazards.intersection(row.get('hazards') or ()))
            )
        if not cross_linked:
            raise ValueError(f'{key}: 纯引理场景只可检查所引 CK；{scenario} 与 {point} 若跨 FC，须通过 related_requirements / 共享 hazards 显式关联。')
        identity = (scenario, point, row['outcome'])
        if key in cells or identity in seen:
            raise ValueError(f'{key}: 矩阵 id 或同一场景、检查点下的 outcome 重复。')
        if status not in {'planned', 'gap', 'na', 'out-of-domain'} or (
                status == 'planned' and s_row['status'] != 'active'):
            raise ValueError(f'{key}: planned 仅用于 active 场景，其余处置为 gap / na / out-of-domain。')
        if status != 'planned' and not (isinstance(row.get('reason'), str) and row['reason'].strip()):
            raise ValueError(f'{key}: {status} 需要非空 reason。')
        cells[key] = {**row, 'group': groups.get(c_req), 'requirement': c_req, 'scenario_requirement': s_req,
                      'lemma': c_row.get('lemma'), 'target': c_row.get('target')}
        seen.add(identity)
    missing = (set(scenarios) - {r['scenario'] for r in rows}) | (set(points) - {r['checkpoint'] for r in rows})
    if missing:
        raise ValueError(f'behavior_matrix 缺少场景或 CK 的处置：{sorted(missing)[:12]}。')
    active = {name for name, row in scenarios.items() if row['status'] == 'active'}
    unplanned = active - {row['scenario'] for row in rows if row['status'] in ('planned', 'gap')}
    if unplanned:
        raise ValueError(f'active 场景需要 planned 单元或明确的 gap：{sorted(unplanned)[:12]}。')
    planned = {row['checkpoint'] for row in cells.values() if row['status'] == 'planned'}
    missing = [ck for ck in points if ck_by_id[ck].get('lemma') and ck not in planned]
    if missing:
        raise ValueError(f'每条实测引理 CK 至少需要一个 planned 单元：{missing[:12]}。')
    return cells


class VerificationScope(NamedTuple):
    """The validated obligations shared by live coverage queries and the delivery report."""

    layout: dict
    design: dict
    requirements: dict
    scenarios: dict
    checkpoints: dict
    matrix: dict


def verification_scope(workspace, dut, project, *, valid_lemma_ids=None):
    """Resolve a complete plan only when comparing measured evidence to planned obligations."""
    layout, design, requirements = _design_contract(workspace, dut, project, valid_lemma_ids=valid_lemma_ids)
    root = layout['root']
    plan = read_spec(root / layout['verification_spec'], 'verification', dut)
    scenarios = verification_plan(root, dut, requirements, plan=plan)
    points, _ = resolve_checkpoints(design, plan)
    matrix = matrix_cells(root, dut, scenarios, design, plan=plan)
    checkpoints = {row['id']: row for row in points}
    if missing := requirements.keys() - {row.get('requirement') for row in points}:
        raise ValueError(f'以下功能需求缺少检查点：{sorted(missing)[:12]}。')
    return VerificationScope(layout, design, requirements, scenarios, checkpoints, matrix)


def _required_cells(cells, requirements):
    """A planned lemma or a confirmed FC on either side requires coverage evidence."""
    for row in cells.values():
        if row['status'] == 'planned' and (row.get('lemma') or any(
                requirements[key]['basis'] == 'confirmed' for key in (row['requirement'], row['scenario_requirement']))):
            yield row


def coverage_targets(cells, requirements):
    """Return the CK links required at definition and runtime."""
    return {row['checkpoint'] for row in _required_cells(cells, requirements)}


def unmapped_hazards(cells, scenarios, checkpoints, hazard_ids):
    """An active hazard needs a plan disposition even before it needs a measured bin."""
    missing = set(hazard_ids)
    for row in cells.values():
        if row['status'] in {'planned', 'gap'}:
            scenario = scenarios[row['scenario']]
            missing.difference_update(cell_hazards(row, scenario if scenario['status'] == 'active' else None,
                                                    checkpoints[row['checkpoint']]))
    return missing


def hazard_coverage_targets(cells, requirements, scenarios, checkpoints, hazard_ids):
    """Resolve the same independent hazard obligations for declarations and actual hits."""
    return {key for row in _required_cells(cells, requirements)
            for key in cell_hazards(row, scenarios[row['scenario']], checkpoints[row['checkpoint']], hazard_ids)}


def _contract_required(row, requirements, planned_reqs):
    """Require standing invariants/guarantees when untied or linked to confirmed planned requirements."""
    if requirements is None or planned_reqs is None:
        return True
    refs = set()
    if isinstance(row.get("requirement"), str) and row["requirement"].strip():
        refs.add(row["requirement"])
    if isinstance(row.get("requirements"), list):
        refs.update(ref for ref in row["requirements"] if isinstance(ref, str) and ref.strip())
    if not refs:
        return True
    return any(requirements.get(ref, {}).get("basis") == "confirmed" and ref in planned_reqs for ref in refs)


def _register_contract_target(targets, key, entry):
    """Insert a derived contract-check target while rejecting cross-section ID collisions."""
    if key in targets:
        raise ValueError(f"派生契约检查 ID 冲突：{key!r} 已被其他对象或通道占用；请修改 objects_state 或 channels 的 id。")
    targets[key] = entry


def contract_check_targets(design, *, requirements=None, matrix=None):
    """Derive standing invariant and channel Assume/Guarantee check IDs from Design Spec."""
    targets = {}
    if not isinstance(design, dict):
        return targets
    planned_reqs = None
    if isinstance(matrix, dict):
        planned_reqs = set()
        for row in matrix.values():
            if row.get("status") != "planned":
                continue
            if row.get('requirement') is None:
                continue
            planned_reqs.add(row["requirement"])
            if row.get("scenario_requirement"):
                planned_reqs.add(row["scenario_requirement"])
    states = design.get("objects_state")
    if isinstance(states, list):
        for row in states:
            if isinstance(row, dict) and isinstance(row.get("id"), str) and _nonempty_value(row.get("invariant")):
                _register_contract_target(targets, row["id"], {
                    "kind": "invariant",
                    "required": _contract_required(row, requirements, planned_reqs),
                    "text": str(row["invariant"]),
                })
    channels = design.get("channels")
    if isinstance(channels, list):
        for row in channels:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            cid = row["id"]
            if _nonempty_value(row.get("assume")):
                _register_contract_target(targets, f"{cid}:assume", {
                    "kind": "assume", "required": False, "text": str(row["assume"]),
                })
            if _nonempty_value(row.get("guarantee")):
                _register_contract_target(targets, f"{cid}:guarantee", {
                    "kind": "guarantee",
                    "required": _contract_required(row, requirements, planned_reqs),
                    "text": str(row["guarantee"]),
                })
    return targets


def checked_contracts(targets, case):
    """Accept only call-phase standing invariant/channel checks matching declared Design Spec targets."""
    call = case['phases'].get('call', {})
    if (case['selftest'] or case['status'] not in {'PASS', 'FAIL', 'UNCERTAIN'}
            or call.get('outcome') not in ('passed', 'failed')):
        return {}
    results = call.get('contract_checks', {})
    if not results:
        return {}
    if not isinstance(results, dict):
        raise ValueError('call.contract_checks 必须是按不变量/契约 id 记录的检查结果。')
    for key, result in results.items():
        if key not in targets:
            raise ValueError(f'ut_contract_check({key!r}) 引用了设计规格中未声明的不变量或通道契约标识。')
        if result != 'PASS' and not (result == 'FAIL' and call['outcome'] == 'failed' and case['status'] == 'FAIL'):
            raise ValueError(f'ut_contract_check({key!r}) 检查结果与 call 不符；契约/不变量失败必须保留 FAIL。')
    return results


def compared_cells(cells, case):
    """Accept only call-phase comparisons for the node's own planned obligations."""
    call = case['phases'].get('call', {})
    if (case['selftest'] or case['status'] not in {'PASS', 'FAIL', 'UNCERTAIN'}
            or call.get('outcome') not in ('passed', 'failed')):
        return {}
    results = call.get('comparisons', {})
    if not isinstance(results, dict):
        raise ValueError('call.comparisons 必须是按矩阵 id 记录的比较结果。')
    for key, result in results.items():
        row = cells.get(key)
        if not row or row['status'] != 'planned' or row['scenario'] not in case['scenarios']:
            raise ValueError(f'ut_check({key!r}) 必须对应本节点 scenario 下的 planned 单元。')
        if result != 'PASS' and not (result == 'FAIL' and call['outcome'] == 'failed' and case['status'] == 'FAIL'):
            raise ValueError(f'ut_check({key!r}) 比较结果与 call 不符；功能比较失败必须保留 FAIL。')
    return results

"""Check design requirements, checkpoints, physical source mappings and the scenario matrix.

Checks of maintained contracts can establish traceability. They do not establish that
the requirements cover every behavior or that a scenario ran on the DUT.
"""

from io import StringIO
import json
from pathlib import Path

from ...workspace.paths import local_path
from ...workspace.pdf_documents import validate_pdfs
from ...workspace.project_setup import line_map_documents, original_documents
from ...workspace.specifications import (
    CHANNEL_CONTRACT_FIELDS,
    HAZARD_EXCLUDED_STATUSES,
    _validate_optional_links,
    design_anchor_map,
    epistemic_ledger,
    expected_interactions,
    line_map_targets,
    matrix_cells,
    profile_recommendations,
    read_spec_ledger,
    resolve_checkpoints,
    validate_design_extensions,
)
from ...workspace.source_review import source_review


_PENDING_TEXT_MARKERS = ("[实现事实-待确认]", "[冲突/未知]", "[冲突]", "[未知]")
_AUTHORITATIVE_TEXT_MARKERS = ("[设计要求]", "[明确允许的自由]")


def _pending_label_on_line(line):
    """Flag lines that explicitly mark unconfirmed/conflicting facts unless they are taxonomy legend lines."""
    if all(marker in line for marker in _AUTHORITATIVE_TEXT_MARKERS):
        return None
    for marker in _PENDING_TEXT_MARKERS:
        if marker in line:
            return marker
    return None


def _group_failure(ctx, requirements):
    """Return why behavior groups do not classify all requirements, or None."""
    groups = ctx.design.get("behavior_groups")
    if not isinstance(groups, list) or not groups:
        return ctx.failure(
            "UT_BEHAVIOR_GROUPS_INVALID",
            f"设计规格 {ctx.layout['design_spec']} 还没有 behavior_groups，行为族尚未建立；缺少分组就无法按行为族"
            "组织要求和检查点，也难以判断是否漏掉整类行为。",
            "在 design 契约中为每个行为族补一行，写清 id、behavior、source、responsibility 以及它归类的 "
            "requirements；格式见 guide_doc/ut_contracts.md。")
    identifiers, assigned = set(), set()
    for row in groups:
        if not isinstance(row, dict) or any(
                not isinstance(row.get(key), str) or not row[key].strip()
                for key in ("id", "behavior", "source", "responsibility")):
            return ctx.failure(
                "UT_BEHAVIOR_GROUPS_INVALID",
                "behavior_groups 中有条目缺少 id、behavior、source 或 responsibility，无法确定该行为族的身份、"
                "来源和本层责任；这样的分组不能作为要求归属和用例设计的依据。",
                f"在 {ctx.layout['design_spec']} 中补齐该行的 id、behavior、source、responsibility 四个非空字段；"
                "格式见 guide_doc/ut_contracts.md。")
        if row["id"] in identifiers:
            return ctx.failure(
                "UT_BEHAVIOR_GROUPS_INVALID",
                f"behavior_groups 中出现了重复的 id {row['id']}；同一行为族重复出现会让引用指向不明，"
                "覆盖统计也会重复。",
                "为每个行为族使用唯一的 id，再重新检查。")
        identifiers.add(row["id"])
        members = row.get("requirements")
        if (not isinstance(members, list) or not members
                or any(not isinstance(key, str) or key not in requirements for key in members)):
            return ctx.failure(
                "UT_BEHAVIOR_GROUPS_INVALID",
                f"行为族 {row['id']} 的 requirements 引用了设计契约中不存在的要求编号，或没有列出任何要求；"
                "这样该组无法说明它负责哪些要求。",
                "只引用 design 契约 requirements 中已声明的编号，并至少列出一条要求。")
        if assigned.intersection(members) or len(set(members)) != len(members):
            return ctx.failure('UT_BEHAVIOR_GROUPS_INVALID', f"{row['id']} 重复归类了功能点。",
                               '每个 FC 只在一个 FG 的 requirements 中登记一次。')
        assigned.update(members)
    missing = sorted(set(requirements) - assigned)
    if missing:
        return ctx.failure(
            "UT_BEHAVIOR_GROUPS_INVALID",
            f"behavior_groups 尚未归类以下要求：{missing}；未归类的要求不会被任何行为族负责，"
            "后续按组设计的用例可能整类漏掉。",
            "把每个剩余要求补进它所属行为族的 requirements，再重新检查。",
            observed={"unclassified_requirements": missing[:12]})
    return None


def _checkpoint_failure(ctx):
    """Return resolved checkpoints, their owning spec and any validation failure."""
    points, owner = resolve_checkpoints(ctx.design, ctx.verification_optional)
    spec_path = ctx.layout["verification_spec"] if owner == "verification" else ctx.layout["design_spec"]
    if not points:
        return [], owner, ctx.failure(
            "UT_CHECKPOINTS_INVALID",
            "尚未定义 checkpoints；没有检查点，用例作者无法确定激励、观察点与独立比较规则。",
            f"在 {spec_path}（推荐写入 verification 规格，旧工程可保留在 design 规格）中为每条要求补齐检查点，"
            "写清 id、requirement、stimulus、observation 和 comparison；格式见 guide_doc/ut_contracts.md。")
    identifiers, covered = set(), set()
    anchors = design_anchor_map(ctx.design)
    for row in points:
        if not isinstance(row, dict) or any(
                not isinstance(row.get(key), str) or not row[key].strip()
                for key in ("id", "requirement", "stimulus", "observation", "comparison")):
            return [], owner, ctx.failure(
                "UT_CHECKPOINTS_INVALID",
                "checkpoints 中有条目缺少 id、requirement、stimulus、observation 或 comparison，无法据此设计"
                "可执行的检查。",
                f"在 {spec_path} 中补齐该检查点的 id、requirement、stimulus、observation、comparison 五个非空字段；"
                "格式见 guide_doc/ut_contracts.md。")
        if row["id"] in identifiers or row["id"] in anchors or row["requirement"] not in ctx.requirements:
            return [], owner, ctx.failure(
                "UT_CHECKPOINTS_INVALID",
                f"检查点 {row.get('id')} 的 id 与已有检查点或设计锚点重复，或它引用的要求 {row.get('requirement')} "
                "不在设计契约中；这样该检查点无法对应到一条唯一已声明的要求。",
                "使用唯一的检查点 id（不与设计规格锚点重名），并引用 design 规格 requirements 中已声明的要求编号。")
        _validate_optional_links(row, f"checkpoint {row['id']}", ctx.requirements, ctx.design)
        identifiers.add(row["id"])
        covered.add(row["requirement"])
    missing = sorted(set(ctx.requirements) - covered)
    if missing:
        return [], owner, ctx.failure(
            "UT_CHECKPOINTS_INVALID",
            f"以下要求还没有检查点：{missing}；这些要求目前没有可执行的观察和比较办法，无法进入用例设计。",
            f"在 {spec_path} 中为每条剩余要求设计一个检查点，再重新检查。",
            observed={"uncovered_requirements": missing[:12]})
    return points, owner, None


def _inventory(ctx):
    """Return the current input inventory or the failure that prevents source review."""
    rel = "results/input_inventory.json"
    path = ctx.root / rel
    if not path.is_file():
        return None, ctx.failure(
            "UT_INPUT_INVENTORY_MISSING",
            f"缺少输入清单 {rel}；没有清单就无法确认哪些文件属于本任务，来源审阅可能引用本任务之外的文件。",
            "先调用 UTProject(action='inspect') 盘点输入，再检查来源关联。",
            artifact=rel)
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or (value.get("dut"), value.get("project")) != (ctx.dut, ctx.project):
        return None, ctx.failure(
            "UT_INPUT_INVENTORY_MISMATCH",
            f"输入清单 {rel} 记录的 DUT 或工程与当前检查不一致（当前为 {ctx.dut}/{ctx.project}）；继续使用会把"
            "他人的文件当成本任务的来源，审阅结论无法归到本设计。",
            f"对 DUT {ctx.dut} 调用 UTProject(action='inspect') 重新生成清单。",
            artifact=rel)
    if not isinstance(value.get("documents"), dict) or not isinstance(value.get("rtl"), dict):
        return None, ctx.failure(
            "UT_INPUT_INVENTORY_INVALID",
            f"输入清单 {rel} 没有以对象形式记录 documents 和 rtl 路径，无法确定来源审阅的范围。",
            "重新调用 UTProject(action='inspect')，生成同时包含 documents 和 rtl 的清单。",
            artifact=rel)
    validate_pdfs(ctx.workspace, value)
    return value, None


def _mapping(ctx, checkpoints):
    """Return the current line-map review and a failure when it is incomplete."""
    review = source_review(ctx.workspace, ctx.layout, ctx.dut, "line_map", checkpoints=checkpoints)
    missing = sorted(set(review["paths"]) - set(review["completed"]))
    if missing:
        issue = next(iter(review["issues"].values()), "")
        return review, ctx.failure(
            "UT_LINE_MAP_INCOMPLETE",
            f"行映射阶段还没有这些来源的当前 Check 记录：{missing[:12]}。{issue}".rstrip(),
            "用 Status 确认 functional_line_mapping_gap_analysis 的索引；若已进入后续阶段，用 GoToStage 返回行映射阶段。"
            f"按 guide_doc/ut_stages.md 在 docs/spec/verification/{ctx.dut}-line-map.md 为非空行标注检查点或附理由的 IGNORE。"
            "在行映射阶段调用 Check，来源变更时重审后按提示提交 reviewed_sources。",
            artifact=f"docs/spec/verification/{ctx.dut}-line-map.md",
            observed={"unmapped_sources": missing[:12]},
            expected="A current, nonoverlapping mapping for every inventoried text source")
    return review, None


def _associations(ctx, documents, inventory, review, points):
    """Return verifiable source/anchor associations, anti-escalation checks and residual scope."""
    mapped, ignored = {}, []
    if review is not None:
        for row in review["document"].get("sources", []):
            path = row.get("path")
            # Match the same physical input as the confirmed-source check, even through an alias.
            links = mapped.setdefault(local_path(ctx.workspace, path).resolve(), [])
            for segment in row.get("lines", []):
                if segment.get("checkpoint") == "IGNORE":
                    ignored.append({"source": path, "start": segment.get("start"),
                                    "end": segment.get("end"), "reason": segment.get("reason")})
                else:
                    links.append((segment.get("checkpoint"), path, segment.get("start"), segment.get("end")))
    if review is not None:
        for pdf, entry in inventory.get("pdf_text", {}).items():
            text_key = local_path(ctx.workspace, entry["text"]).resolve()
            if text_key in mapped:
                mapped[local_path(ctx.workspace, pdf).resolve()] = mapped[text_key]
    anchor_map = design_anchor_map(ctx.design)
    line_cache = {}
    pending_requirements, allowed_freedom_requirements, unmapped_confirmed = [], [], []
    for identifier, requirement in ctx.requirements.items():
        basis = requirement.get("basis")
        source = str(requirement.get("source", "")).split("#", 1)[0]
        if basis != "confirmed":
            pending_requirements.append({"requirement": identifier, "basis": basis,
                                         **({"epistemic": requirement["epistemic"]} if requirement.get("epistemic") else {}),
                                         "next_action": requirement.get("next_action")})
            continue
        if requirement.get("epistemic") == "allowed-freedom":
            allowed_freedom_requirements.append({
                "requirement": identifier, "source": requirement.get("source"),
                **({k: requirement[k] for k in ("allowed_set", "latency_window") if k in requirement}),
            })
        segments = mapped.get(local_path(ctx.workspace, source).resolve())
        if segments is None:
            unmapped_confirmed.append({"requirement": identifier, "source": requirement.get("source")})
            continue
        accepted = ({identifier}
                    | {row["id"] for row in points if row["requirement"] == identifier}
                    | {anchor for anchor, reqs in anchor_map.items() if identifier in reqs})
        matched = [seg for seg in segments if seg[0] in accepted]
        if not matched:
            return None, ctx.failure(
                "UT_SPECIFICATION_REVIEW_CHECKPOINT_UNLINKED",
                f"已确认要求 {identifier} 在 {source} 中没有任何一行映射到它自身、其检查点或关联设计锚点。",
                f"在 docs/spec/verification/{ctx.dut}-line-map.md 中把 {source} 的对应行映射到 {identifier}、"
                "其检查点或关联设计锚点；格式见 guide_doc/ut_stages.md。",
                artifact=f"docs/spec/verification/{ctx.dut}-line-map.md",
                observed={"requirement": identifier, "source": source},
                expected="A line-map segment linking the confirmed requirement, its checkpoint or anchor")
        for target_id, mapped_path, start, end in matched:
            if mapped_path not in line_cache:
                raw = local_path(ctx.workspace, mapped_path).read_bytes()
                line_cache[mapped_path] = StringIO(raw.decode("utf-8"), newline=None).readlines()
            lines = line_cache[mapped_path]
            for lineno in range(start, end + 1):
                if marker := _pending_label_on_line(lines[lineno - 1]):
                    return None, ctx.failure(
                        "UT_SPECIFICATION_BASIS_ESCALATION",
                        f"已确认要求 {identifier} 映射的原文行 {mapped_path}:{lineno}（目标 {target_id}）"
                        f"含有未确认标签 {marker}，不得升格为 basis=confirmed。",
                        f"对照 {mapped_path}:{lineno} 将 {identifier} 改为 basis=inferred/open 及对应 epistemic 标签并补充 next_action，"
                        "或确认独立规范定稿后再更新来源。",
                        artifact=ctx.layout["design_spec"],
                        observed={"requirement": identifier, "source": mapped_path,
                                  "line": lineno, "target": target_id, "marker": marker},
                        expected="Confirmed requirements must not cite lines tagged pending/conflict/unknown")
    pending_groups = []
    for group in ctx.design["behavior_groups"]:
        source = Path(group['source'].split('#', 1)[0]).as_posix()
        if source in documents:
            continue
        pending_groups.append({"group": group["id"], "source": group.get("source"),
                               "reason": "RTL source" if source in inventory["rtl"]
                               else "Not an inventoried document"})
    evidence = {
        "pending_requirements": pending_requirements[:12],
        "pending_requirement_count": len(pending_requirements),
        "allowed_freedom_requirements": allowed_freedom_requirements[:12],
        "allowed_freedom_requirement_count": len(allowed_freedom_requirements),
        "pending_group_sources": pending_groups[:12],
        "pending_group_source_count": len(pending_groups),
        "ignored_line_map_segments": ignored[:12],
        "ignored_line_map_segment_count": len(ignored),
        "unmapped_confirmed_sources": unmapped_confirmed[:12],
        "unmapped_confirmed_source_count": len(unmapped_confirmed),
    }
    return evidence, None


def requirements(ctx):
    """Check current inputs and a nonempty planning artifact before the contract exists."""
    inputs = ctx.audit("inputs")
    if not inputs["ok"]:
        return {**inputs, "phase": ctx.phase}
    design_rel = ctx.layout["design_spec"]
    design_path = ctx.root / design_rel
    if not design_path.is_file():
        return ctx.failure(
            "UT_REQUIREMENTS_PLAN_MISSING",
            f"没有找到设计规格 {design_rel}；本阶段无法约定 DUT 范围、责任边界和验收条件。",
            "调用 UTProject(action='scaffold') 生成骨架，或接入已有的设计规格。",
            artifact=design_rel)
    text = design_path.read_text()
    if "<!-- toffee-ut:unfilled -->" in text:
        return ctx.failure(
            "UT_REQUIREMENTS_PLAN_INCOMPLETE",
            f"设计规格仍是未填充的骨架（<!-- toffee-ut:unfilled -->），范围、责任边界、风险和退出条件尚未"
            "确定；带着骨架继续会让后续阶段按空内容验收。",
            f"在 {design_rel} 中写明本 DUT 的范围、责任边界、主要风险、覆盖目标和退出条件，并删除骨架标记；"
            "格式见 guide_doc/ut_contracts.md。",
            artifact=design_rel)
    if not text.strip():
        return ctx.failure(
            "UT_REQUIREMENTS_PLAN_INCOMPLETE",
            f"设计规格 {design_rel} 是空文件，没有任何规划内容可供后续阶段引用。",
            "先写入规划内容，再检查本阶段。",
            artifact=design_rel)
    scope = {key: inputs[key] for key in ("outside_review_count", "outside_review_files") if key in inputs}
    recommendations = []
    try:
        from ...workspace.specifications import read_spec

        design = read_spec(design_path, "design", ctx.dut, required=False)
        recommendations = profile_recommendations(design)
    except ValueError:
        pass
    extra = {"recommendations": recommendations} if recommendations else {}
    return ctx.success(design_spec=design_rel, **scope, **extra)


def dut(ctx):
    """Check validated requirements, optional profile/anchors and the registered DUT testbench."""
    requirements = ctx.requirements
    from ...workspace.project_setup import check_layout

    check_layout(ctx.root)
    bench = ctx.layout["bench"]
    if not (ctx.root / bench).is_dir():
        return ctx.failure(
            "UT_DUT_SOURCE_MISSING",
            f"声明的 DUT 源码目录 {bench} 不存在，无法确认本阶段的测试台对应真实 RTL。",
            "在 workspace.json 中登记真实的 DUT 测试台，并把源码放到声明的目录下。",
            artifact=bench)
    recs = profile_recommendations(ctx.design)
    return ctx.success(testbench=bench, requirements=len(requirements),
                       **({"recommendations": recs} if recs else {}))


def groups(ctx):
    """Check families and membership, without requiring completed functional-point definitions."""
    rows = ctx.design.get('requirements')
    ids = [row.get('id') for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if (not ids or len(ids) != len(rows) or any(not isinstance(key, str) or not key.strip() for key in ids)
            or len(set(ids)) != len(ids)):
        return ctx.failure('UT_GROUP_REQUIREMENT_IDS',
                           '设计规格中的 requirements 有重复、空白或非字符串的 id；编号不唯一时，分组和后续'
                           '检查点无法准确引用同一条要求。',
                           f"在 {ctx.layout['design_spec']} 中为每条要求写一个唯一且非空的 id，并把它们分到行为组。",
                           artifact=ctx.layout['design_spec'])
    if failure := _group_failure(ctx, set(ids)):
        return failure
    return ctx.success(design_spec=ctx.layout["design_spec"],
                       groups=len(ctx.design["behavior_groups"]), requirements=len(ids))


def points(ctx):
    """Check classified functional points plus full operation cards and profile consistency when declared."""
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    validate_design_extensions(ctx.design, ctx.requirements, strict_operations=True, strict_profile=True)
    counts = {}
    if isinstance(ctx.design.get("operations"), list):
        counts["operations"] = len(ctx.design["operations"])
    if isinstance(ctx.design.get("hazards"), list):
        counts["hazards"] = len(ctx.design["hazards"])
    interactions = expected_interactions(ctx.design)["all"]
    if interactions:
        counts["interactions"] = len(interactions)
        counts["interaction_candidates"] = interactions
    return ctx.success(design_spec=ctx.layout["design_spec"],
                       points=len(ctx.requirements), groups=len(ctx.design["behavior_groups"]), **counts)


def checkpoints(ctx):
    """Check that every requirement has a checkpoint in verification (preferred) or legacy design spec."""
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    points, owner, failure = _checkpoint_failure(ctx)
    if failure:
        return failure
    return ctx.success(design_spec=ctx.layout["design_spec"],
                       checkpoint_owner=owner,
                       checkpoints=len(points), requirements=len(ctx.requirements))


def line_map(ctx):
    """Check inventoried text sources, then design/checkpoint anchors and their physical mapping."""
    inventory, failure = _inventory(ctx)
    if failure:
        return failure
    documents = original_documents(ctx.workspace, ctx.layout, inventory["documents"])
    if not line_map_documents(documents, inventory):
        return ctx.failure(
            "UT_LINE_MAP_NO_DOCUMENTS",
            "输入清单已盘点，但没有可逐行映射的文本资料；没有原文就无法做行映射，也不能声称映射已经完成。",
            "在 runtime_options.ut_documents 中提供文本规格，再调用 UTProject(action='inspect')。",
            artifact=f"docs/spec/verification/{ctx.dut}-line-map.md")
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    points, _, failure = _checkpoint_failure(ctx)
    if failure:
        return failure
    review, failure = _mapping(ctx, line_map_targets(ctx.design, points))
    if failure:
        return failure
    return ctx.success(line_map=f"docs/spec/verification/{ctx.dut}-line-map.md",
                       sources=len(review["paths"]), mapped=len(review["completed"]))


def specification_review(ctx):
    """Verify design structure, source associations and the applicable physical mapping."""
    inventory, failure = _inventory(ctx)
    if failure:
        return failure
    documents = original_documents(ctx.workspace, ctx.layout, inventory["documents"])
    needs_mapping = bool(line_map_documents(documents, inventory))
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    validate_design_extensions(ctx.design, ctx.requirements, strict_operations=True, strict_profile=True)
    points, owner, failure = _checkpoint_failure(ctx)
    if failure:
        return failure
    evidence = {"design_spec": ctx.layout["design_spec"],
                "checkpoint_owner": owner,
                "groups": len(ctx.design["behavior_groups"]),
                "checkpoints": len(points),
                "requirements": len(ctx.requirements),
                "documents": bool(documents),
                "mapping_reviewed": needs_mapping}
    if isinstance(ctx.design.get("operations"), list):
        ops = ctx.design["operations"]
        linked_ops = {op for row in points for op in (row.get("operations") or ())}
        unmapped_ops = sorted(row["id"] for row in ops if not (row.get("requirement") or row.get("requirements"))
                              and row["id"] not in linked_ops)
        evidence["operations"] = len(ops)
        if unmapped_ops:
            evidence["unmapped_operations"] = unmapped_ops[:12]
    if isinstance(ctx.design.get("hazards"), list):
        evidence["hazards"] = len(ctx.design["hazards"])
    ix_all = expected_interactions(ctx.design)["all"]
    if ix_all:
        evidence["interactions"] = len(ix_all)
        evidence["interaction_candidates"] = ix_all
    if isinstance(ctx.design.get("events"), list):
        evidence["events"] = len(ctx.design["events"])
    if isinstance(ctx.design.get("channels"), list):
        channel_gaps = {}
        for row in ctx.design["channels"]:
            missing = [f for f in CHANNEL_CONTRACT_FIELDS if f not in row or row[f] is None]
            if missing:
                channel_gaps[row["id"]] = missing
        if channel_gaps:
            evidence["channel_contract_gaps"] = channel_gaps
    ledger = epistemic_ledger(ctx.requirements)
    if ledger["has_epistemic"]:
        evidence["ledger"] = ledger["counts"]
    external_ledger = read_spec_ledger(ctx.root, ctx.dut)
    if external_ledger is not None:
        evidence["spec_ledger"] = external_ledger["path"]
    recs = profile_recommendations(ctx.design)
    if recs:
        evidence["recommendations"] = recs
    review = None
    if needs_mapping:
        review, failure = _mapping(ctx, line_map_targets(ctx.design, points))
        if failure:
            return failure
    associations, failure = _associations(ctx, documents, inventory, review, points)
    if failure:
        return failure
    if review is not None:
        evidence.update(line_map=f"docs/spec/verification/{ctx.dut}-line-map.md",
                        sources=len(review["paths"]), mapped_sources=len(review["completed"]))
    return ctx.success(**evidence, **associations)


def refine(ctx):
    """Check that the outcome matrix covers every scenario, checkpoint and active hazard."""
    verification_rel = ctx.layout["verification_spec"]
    scenarios = ctx.scenarios
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    ck_rows, _, failure = _checkpoint_failure(ctx)
    if failure:
        return failure
    try:
        cells = matrix_cells(ctx.root, ctx.dut, scenarios, ctx.design, plan=ctx.verification_optional)
    except ValueError as error:
        return ctx.failure('UT_REFINE_MATRIX_INVALID', str(error),
                           f'按 guide_doc/ut_contracts.md 修正 {verification_rel} 的矩阵及检查点引用。',
                           artifact=verification_rel)
    extras = {}
    if isinstance(ctx.design.get("hazards"), list) and ctx.design["hazards"]:
        active_hazards = {row["id"] for row in ctx.design["hazards"]
                          if row.get("status") not in HAZARD_EXCLUDED_STATUSES}
        ck_by_id = {row["id"]: row for row in ck_rows}
        covered_hazards = set()
        for cell in cells.values():
            if cell.get("status") not in {"planned", "gap"}:
                continue
            covered_hazards.update(cell.get("hazards") or ())
            scenario_row = scenarios.get(cell["scenario"])
            if scenario_row and scenario_row.get("status") == "active":
                covered_hazards.update(scenario_row.get("hazards") or ())
            checkpoint_row = ck_by_id.get(cell["checkpoint"])
            if checkpoint_row:
                covered_hazards.update(checkpoint_row.get("hazards") or ())
        missing_hazards = sorted(active_hazards - covered_hazards)
        if missing_hazards:
            return ctx.failure(
                "UT_REFINE_HAZARDS_UNCOVERED",
                f"设计规格板块 5 中以下并发/例外项尚未在 TestPlan 的检查点、场景或矩阵中承接：{missing_hazards[:12]}。",
                f"在 {verification_rel} 为每个 active hazard 补充场景/矩阵行，或在 design.hazards 中标为 na/out-of-domain 并写明 reason。",
                artifact=verification_rel,
                observed={"uncovered_hazards": missing_hazards[:12]})
        extras["hazards"] = len(ctx.design["hazards"])
    expected_ix = expected_interactions(ctx.design)["all"]
    if expected_ix:
        expected_set = set(expected_ix)
        hazards_list = ctx.design.get("hazards") if isinstance(ctx.design.get("hazards"), list) else []
        declared_ix = {key for row in hazards_list for key in (row.get("interactions") or ())}
        unknown_ix = sorted(declared_ix - expected_set)
        if unknown_ix:
            return ctx.failure(
                "UT_REFINE_INTERACTIONS_INVALID",
                f"hazards[].interactions 含未生成的交互键：{unknown_ix[:12]}。",
                "仅引用 points/specification_review 返回的 interaction_candidates 精确字符串（op_a x op_b，字典序；或 op @ st.phase）。",
                artifact=ctx.layout["design_spec"],
                observed={"unknown_interactions": unknown_ix[:12], "expected_total": len(expected_ix)})
        missing_ix = sorted(expected_set - declared_ix)
        if missing_ix:
            return ctx.failure(
                "UT_REFINE_INTERACTIONS_UNCOVERED",
                f"以下耦合操作与状态相位交互尚未在 design.hazards[].interactions 中处置：{missing_ix[:12]}。",
                "在设计规格板块 5 的 hazards 条目中添加 interactions 引用上述键（仅同一冲突机制与处置结论可合并，避免把数十个键塞进 1–2 个兜底 hazard；active 须落到 planned/gap 矩阵行，不适用标 na/out-of-domain 并写 reason）。",
                artifact=ctx.layout["design_spec"],
                observed={"uncovered_interactions": missing_ix[:12], "missing_total": len(missing_ix),
                          "expected_total": len(expected_ix)})
        extras["interactions"] = len(expected_ix)
        coarse = [
            {"id": row["id"], "interactions": len(row["interactions"])}
            for row in hazards_list
            if isinstance(row, dict)
            and row.get("status") not in HAZARD_EXCLUDED_STATUSES
            and isinstance(row.get("interactions"), list)
            and len(row["interactions"]) > 12
        ]
        if coarse:
            extras["coarse_hazards"] = coarse[:12]
            extras.setdefault("recommendations", []).append(
                f"以下 active hazard 归并了过多交互键（>12）：{coarse[:12]}；"
                "建议按独立冲突机制或状态相位拆分 hazard，避免兜底大桶导致边缘相位失去专项场景（非阻塞提示）。"
            )
    if isinstance(ctx.design.get("operations"), list) and ctx.design["operations"]:
        op_ids = {row["id"] for row in ctx.design["operations"]
                  if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()}
        linked_ops = {op for row in cells.values() for op in (row.get("operations") or ())}
        unlinked_ops = sorted(op_ids - linked_ops)
        extras["operations"] = len(op_ids)
        if unlinked_ops:
            extras["unlinked_operations"] = unlinked_ops[:12]
            extras.setdefault("recommendations", []).append(
                f"设计规格声明了操作 {unlinked_ops[:12]}，但尚未在 behavior_matrix 行通过 operations 字段关联；"
                "建议补充回引以便交付摘要的 operation_summary 准确统计各操作覆盖（非阻塞提示）。"
            )
    tiers = {}
    purposes = {}
    for row in scenarios.values():
        if row.get("tier"):
            tiers[row["tier"]] = tiers.get(row["tier"], 0) + 1
        if row.get("purpose"):
            purposes[row["purpose"]] = purposes.get(row["purpose"], 0) + 1
    if tiers:
        extras["tier_counts"] = tiers
    if purposes:
        extras["purpose_counts"] = purposes
    return ctx.success(verification_spec=verification_rel,
                       scenarios=len(scenarios), cells=len(cells), **extras)

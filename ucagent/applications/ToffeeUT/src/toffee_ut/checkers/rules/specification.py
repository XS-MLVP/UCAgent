"""Check design requirements, checkpoints, physical source mappings and the scenario matrix.

Checks of maintained contracts can establish traceability. They do not establish that
the requirements cover every behavior or that a scenario ran on the DUT.
"""

import json
from pathlib import Path

from ...workspace.paths import local_path
from ...workspace.project_setup import line_map_documents, original_documents
from ...workspace.specifications import read_spec
from ...workspace.source_review import source_review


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
    """Return why checkpoints do not cover every requirement, or None."""
    points = ctx.design.get("checkpoints")
    if not isinstance(points, list) or not points:
        return ctx.failure(
            "UT_CHECKPOINTS_INVALID",
            "设计规格还没有 checkpoints；没有检查点，用例作者无法确定给什么激励、在哪个相位观察、按什么规则比较。",
            "为每条要求补一个检查点，写清 stimulus、observation 和 comparison；格式见 guide_doc/ut_contracts.md。")
    identifiers, covered = set(), set()
    for row in points:
        if not isinstance(row, dict) or any(
                not isinstance(row.get(key), str) or not row[key].strip()
                for key in ("id", "requirement", "stimulus", "observation", "comparison")):
            return ctx.failure(
                "UT_CHECKPOINTS_INVALID",
                "checkpoints 中有条目缺少 id、requirement、stimulus、observation 或 comparison，无法据此设计"
                "可执行的检查。",
                "补齐该检查点的 id、requirement、stimulus、observation、comparison 五个非空字段；"
                "格式见 guide_doc/ut_contracts.md。")
        if row["id"] in identifiers or row["requirement"] not in ctx.requirements:
            return ctx.failure(
                "UT_CHECKPOINTS_INVALID",
                f"检查点 {row.get('id')} 的 id 与已有检查点重复，或它引用的要求 {row.get('requirement')} "
                "不在设计契约中；这样该检查点无法对应到一条已声明的要求。",
                "使用唯一的检查点 id，并引用 requirements 中已声明的要求编号。")
        identifiers.add(row["id"])
        covered.add(row["requirement"])
    missing = sorted(set(ctx.requirements) - covered)
    if missing:
        return ctx.failure(
            "UT_CHECKPOINTS_INVALID",
            f"以下要求还没有检查点：{missing}；这些要求目前没有可执行的观察和比较办法，无法进入用例设计。",
            "为每条剩余要求设计一个检查点，再重新检查。",
            observed={"uncovered_requirements": missing[:12]})
    return None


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


def _associations(ctx, documents, inventory, review):
    """Return verifiable source/checkpoint associations and the explicit residual scope."""
    mapped, ignored = {}, []
    if review is not None:
        for row in review["document"].get("sources", []):
            path = row.get("path")
            # Match the same physical input as the confirmed-source check, even through an alias.
            links = mapped.setdefault(local_path(ctx.workspace, path).resolve(), set())
            for segment in row.get("lines", []):
                if segment.get("checkpoint") == "IGNORE":
                    ignored.append({"source": path, "start": segment.get("start"),
                                    "end": segment.get("end"), "reason": segment.get("reason")})
                else:
                    links.add(segment.get("checkpoint"))
    pending_requirements, unmapped_confirmed = [], []
    for identifier, requirement in ctx.requirements.items():
        basis = requirement.get("basis")
        source = str(requirement.get("source", "")).split("#", 1)[0]
        if basis != "confirmed":
            pending_requirements.append({"requirement": identifier, "basis": basis,
                                         "next_action": requirement.get("next_action")})
            continue
        links = mapped.get(local_path(ctx.workspace, source).resolve())
        if links is None:
            # Non-text sources (e.g. a PDF) have no physical line-map obligation.
            unmapped_confirmed.append({"requirement": identifier, "source": requirement.get("source")})
            continue
        if not any(row['requirement'] == identifier and row['id'] in links for row in ctx.design['checkpoints']):
            return None, ctx.failure(
                "UT_SPECIFICATION_REVIEW_CHECKPOINT_UNLINKED",
                f"已确认要求 {identifier} 在 {source} 中没有任何一行映射到它的检查点。",
                f"在 docs/spec/verification/{ctx.dut}-line-map.md 中把 {source} 的至少一行映射到该要求的"
                "检查点；格式见 guide_doc/ut_stages.md。",
                artifact=f"docs/spec/verification/{ctx.dut}-line-map.md",
                observed={"requirement": identifier, "source": source},
                expected="A line-map segment linking the requirement's checkpoint to its confirmed source")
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
    return ctx.success(design_spec=design_rel)


def dut(ctx):
    """Check validated requirements against the registered DUT testbench."""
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
    return ctx.success(testbench=bench, requirements=len(requirements))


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
    """Check classified functional points; checkpoint design belongs to the next stage."""
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    return ctx.success(design_spec=ctx.layout["design_spec"],
                       points=len(ctx.requirements), groups=len(ctx.design["behavior_groups"]))


def checkpoints(ctx):
    """Check that every requirement has a checkpoint with stimulus, observation and comparison."""
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    if failure := _checkpoint_failure(ctx):
        return failure
    return ctx.success(design_spec=ctx.layout["design_spec"],
                       checkpoints=len(ctx.design["checkpoints"]), requirements=len(ctx.requirements))


def line_map(ctx):
    """Check inventoried text sources, then design checkpoints and their physical mapping."""
    inventory, failure = _inventory(ctx)
    if failure:
        return failure
    documents = original_documents(ctx.workspace, ctx.layout, inventory["documents"])
    if not line_map_documents(documents):
        return ctx.failure(
            "UT_LINE_MAP_NO_DOCUMENTS",
            "输入清单已盘点，但没有可逐行映射的文本资料；没有原文就无法做行映射，也不能声称映射已经完成。",
            "在 runtime_options.ut_documents 中提供文本规格，再调用 UTProject(action='inspect')。",
            artifact=f"docs/spec/verification/{ctx.dut}-line-map.md")
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    if failure := _checkpoint_failure(ctx):
        return failure
    review, failure = _mapping(ctx, {row["id"] for row in ctx.design["checkpoints"]})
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
    needs_mapping = bool(line_map_documents(documents))
    if failure := _group_failure(ctx, ctx.requirements):
        return failure
    if failure := _checkpoint_failure(ctx):
        return failure
    evidence = {"design_spec": ctx.layout["design_spec"],
                "groups": len(ctx.design["behavior_groups"]),
                "checkpoints": len(ctx.design["checkpoints"]),
                "requirements": len(ctx.requirements),
                "documents": bool(documents),
                "mapping_reviewed": needs_mapping}
    review = None
    if needs_mapping:
        review, failure = _mapping(ctx, {row["id"] for row in ctx.design["checkpoints"]})
        if failure:
            return failure
    associations, failure = _associations(ctx, documents, inventory, review)
    if failure:
        return failure
    if review is not None:
        evidence.update(line_map=f"docs/spec/verification/{ctx.dut}-line-map.md",
                        sources=len(review["paths"]), mapped_sources=len(review["completed"]))
    return ctx.success(**evidence, **associations)


def refine(ctx):
    """Check that the outcome matrix covers every scenario with a supported disposition."""
    verification_rel = ctx.layout["verification_spec"]
    scenarios = ctx.scenarios
    matrix = read_spec(ctx.root / verification_rel, "verification", ctx.dut).get("behavior_matrix")
    if not isinstance(matrix, list) or not matrix:
        return ctx.failure(
            "UT_REFINE_MATRIX_INVALID",
            "验证规格没有 behavior_matrix，或它不是数组；缺少按场景和响应结果列出的矩阵，就无法逐项安排"
            "必测情况。",
            f"在 {verification_rel} 中按场景和响应结果写一行，状态用 planned/gap/na/out-of-domain；"
            "planned 只是计划，不是 PASS；格式见 guide_doc/ut_contracts.md。",
            artifact=verification_rel)
    covered, cells = set(), set()
    for row in matrix:
        if (not isinstance(row, dict) or row.get("status") not in {"planned", "gap", "na", "out-of-domain"}
                or row.get("scenario") not in scenarios):
            return ctx.failure(
                "UT_REFINE_MATRIX_INVALID",
                "behavior_matrix 有单元格引用了未声明的场景，或状态不在 planned/gap/na/out-of-domain 中；"
                "这样的单元格无法对应到场景义务。",
                f"在 {verification_rel} 中使用已声明的场景 id，并从 planned/gap/na/out-of-domain 中选择状态。",
                artifact=verification_rel)
        if not isinstance(row.get("outcome"), str) or not row["outcome"].strip():
            return ctx.failure(
                "UT_REFINE_MATRIX_INVALID",
                "behavior_matrix 有单元格没有写响应结果；没有结果名称时，这一格无法说明对应哪一类响应。",
                f"在 {verification_rel} 中写明每个单元格覆盖的响应结果，不要留空或用未命名的兜底。",
                artifact=verification_rel)
        if row["status"] != "planned" and not (isinstance(row.get("reason"), str) and row["reason"].strip()):
            return ctx.failure(
                "UT_REFINE_MATRIX_INVALID",
                "状态为 gap/na/out-of-domain 的矩阵单元格缺少 reason；没有理由就无法区分暂缺、不适用和"
                "超出范围，缺口可能被当成已处置。",
                f"在 {verification_rel} 中写明缺少什么、打算如何补齐，或说明排除它的范围依据。",
                artifact=verification_rel, observed={"scenario": row["scenario"], "status": row["status"]})
        cell = (row["scenario"], row["outcome"])
        if cell in cells or (row["status"] == "planned" and scenarios[row["scenario"]]["status"] != "active"):
            return ctx.failure(
                "UT_REFINE_MATRIX_INVALID",
                f"矩阵单元格 {list(cell)} 重复，或场景 {row['scenario']} 不是 active 却被标为 planned；"
                "重复会重复计数，未激活场景的 planned 会冒充已有计划。",
                "删除重复单元格，并且只在场景状态为 active 时把该格标为 planned。",
                artifact=verification_rel, observed={"cell": list(cell)})
        cells.add(cell)
        covered.add(row["scenario"])
    uncovered = sorted(set(scenarios) - covered)
    if uncovered:
        return ctx.failure(
            "UT_REFINE_MATRIX_INVALID",
            f"以下场景没有出现在 behavior_matrix 中：{uncovered}；未列入矩阵的场景不会被安排，可能整轮漏跑。",
            f"在 {verification_rel} 中为每个场景补一个结果单元格，或写明有依据的范围处置。",
            artifact=verification_rel, observed={"missing_scenarios": uncovered[:12]})
    return ctx.success(verification_spec=verification_rel,
                       scenarios=len(scenarios), cells=len(cells))

"""Bind accepted line maps and static reviews to the versions they describe."""

from contextlib import ExitStack
from io import StringIO
import fcntl
import hashlib
import json
from pathlib import Path

import yaml

from .paths import cached_digest, file_revision, local_path, write_json
from .project_setup import line_map_documents, original_documents
from .spec_sources import InputChanged, check_input_selection, source_record_path
from .pdf_documents import validate_pdfs


_PENDING_TEXT_MARKERS = ("[实现事实-待确认]", "[冲突/未知]", "[冲突]", "[未知]")
_AUTHORITATIVE_TEXT_MARKERS = ("[设计要求]", "[明确允许的自由]")


def specification_inventory(workspace, project, dut, *, documents=None, rtl_dirs=None, document_mode=None):
    """Validate the discovery record before deciding whether physical mapping applies."""
    rel = 'results/input_inventory.json'
    path = local_path(workspace, (Path(project) / rel).as_posix())
    if not path.is_file():
        return None, dict(error_code='UT_INPUT_INVENTORY_MISSING', artifact=rel,
                          error=f'缺少输入清单 {rel}，无法核实需求的独立来源。',
                          next_action="先调用 UTProject(action='inspect') 盘点输入，再检查来源关联。")
    try:
        value = json.loads(path.read_bytes())
    except (ValueError, OSError) as error:
        return None, dict(error_code='UT_INPUT_INVENTORY_INVALID', artifact=rel,
                          error=f'无法读取输入清单 {rel}：{str(error)[:300]}',
                          next_action="重新调用 UTProject(action='inspect') 生成有效清单。")
    if not isinstance(value, dict) or (value.get('dut'), value.get('project')) != (dut, project):
        return None, dict(error_code='UT_INPUT_INVENTORY_MISMATCH', artifact=rel,
                          error=f'输入清单记录的 DUT 或工程与当前检查不一致（当前为 {dut}/{project}）。',
                          next_action=f"对 DUT {dut} 调用 UTProject(action='inspect') 重新生成清单。")
    if not isinstance(value.get('documents'), dict) or not isinstance(value.get('rtl'), dict):
        return None, dict(error_code='UT_INPUT_INVENTORY_INVALID', artifact=rel,
                          error='输入清单中的 documents 和 rtl 必须是路径到哈希的映射。',
                          next_action="重新调用 UTProject(action='inspect') 生成有效清单。")
    try:
        check_input_selection(workspace, dut, project, documents, rtl_dirs, document_mode, inventory=value)
        validate_pdfs(workspace, value)
    except InputChanged as error:
        return None, dict(error_code='UT_INPUT_CHANGED', artifact=error.filename,
                          error=str(error), next_action=error.next_action)
    except (ValueError, OSError, KeyError, TypeError) as error:
        return None, dict(error_code='UT_INPUT_SELECTION_CHANGED', artifact=rel, error=str(error)[:600],
                          next_action="核对当前资料和 RTL 路径，调用 UTProject(action='inspect') 重新盘点并复审受影响的内容。")
    return value, None


def reviewed_line_map(workspace, layout, dut, inventory, targets):
    """Require current, accepted physical mappings without recording new review credit."""
    artifact = f'docs/spec/verification/{dut}-line-map.md'
    try:
        review = source_review(workspace, layout, dut, 'line_map', checkpoints=targets, expected_inventory=inventory)
    except (ValueError, OSError, yaml.YAMLError) as error:
        return None, dict(error_code='UT_LINE_MAP_INCOMPLETE', artifact=artifact,
                          error=f'无法核对行映射 {artifact}：{str(error)[:600]}',
                          next_action='按 guide_doc/ut_stages.md 核对原始来源和行映射，修正后在行映射阶段重新 Check。')
    missing = sorted(set(review['paths']) - set(review['completed']))
    if not missing:
        return review, None
    issue = next(iter(review['issues'].values()), '')
    return review, dict(
        error_code='UT_LINE_MAP_INCOMPLETE',
        error=f'以下来源缺少有效的行映射审阅记录：{missing[:12]}。{issue}'.rstrip(),
        next_action='用 Status 确认 functional_line_mapping_gap_analysis 的索引；若已进入后续阶段，用 GoToStage 返回行映射阶段。'
                    f'按 guide_doc/ut_stages.md 在 docs/spec/verification/{dut}-line-map.md 为非空行标注检查点或附理由的 IGNORE。'
                    '在行映射阶段调用 Check，来源变更时重审后按提示提交 reviewed_sources。',
        artifact=artifact, observed={'unmapped_sources': missing[:12]},
        expected='A current, nonoverlapping mapping for every inventoried text source')


def specification_sources(workspace, layout, dut, inventory, design, requirements, points):
    """Check the original lines behind confirmed FCs for both stage and report consumers."""
    from .specifications import design_anchor_map, line_map_targets

    documents = original_documents(workspace, layout, inventory['documents'])
    needs_mapping = bool(line_map_documents(documents, inventory))
    evidence = {'documents': bool(documents), 'mapping_reviewed': needs_mapping}
    mapped, pending_lines, ignored, issues = {}, {}, [], []
    if needs_mapping:
        review, failure = reviewed_line_map(workspace, layout, dut, inventory, line_map_targets(design, points))
        if failure:
            return evidence, [failure]
        evidence.update(line_map=f'docs/spec/verification/{dut}-line-map.md',
                        sources=len(review['paths']), mapped_sources=len(review['completed']))
        owners = design_anchor_map(design)
        for key in requirements:
            owners.setdefault(key, set()).add(key)
        for point in points:
            linked = owners.setdefault(point['id'], set())
            if 'requirement' in point:
                linked.add(point['requirement'])
        # Resolve every link, including conflicts outside the single document named by source.
        for row in review['document']['sources']:
            path = row['path']
            links = mapped.setdefault(local_path(workspace, path).resolve(), set())
            for segment in row['lines']:
                target = segment['checkpoint']
                if target == 'IGNORE':
                    ignored.append({'source': path, 'start': segment['start'], 'end': segment['end'],
                                    'reason': segment['reason']})
                    continue
                links.update(owners[target])
            for target, (lineno, marker) in review['pending_labels'][path].items():
                for key in owners[target]:
                    pending_lines.setdefault(key, (path, lineno, target, marker))
        for pdf, entry in inventory.get('pdf_text', {}).items():
            mapped[local_path(workspace, pdf).resolve()] = mapped[local_path(workspace, entry['text']).resolve()]

    pending, allowed, unmapped = [], [], []
    for key, req in requirements.items():
        if req['basis'] != 'confirmed':
            pending.append({'requirement': key, 'basis': req['basis'], 'next_action': req['next_action'],
                            **({'epistemic': req['epistemic']} if req.get('epistemic') else {})})
            continue
        if req.get('epistemic') == 'allowed-freedom':
            allowed.append({'requirement': key, 'source': req['source'],
                            **{k: req[k] for k in ('allowed_set', 'latency_window') if k in req}})
        source = req['source'].split('#', 1)[0]
        if not needs_mapping:
            unmapped.append({'requirement': key, 'source': req['source']})
            continue
        if key in pending_lines:
            path, lineno, target, marker = pending_lines[key]
            issues.append(dict(
                error_code='UT_SPECIFICATION_BASIS_ESCALATION',
                error=f'已确认要求 {key} 映射的原文行 {path}:{lineno}（目标 {target}）含有未确认标签 {marker}，不得升格为 basis=confirmed。',
                next_action=f'对照 {path}:{lineno} 将 {key} 改为 basis=inferred/open 及对应 epistemic 标签并补充 next_action，'
                            '或确认独立规范定稿后再更新来源。',
                artifact=layout['design_spec'], observed={'requirement': key, 'source': path, 'line': lineno,
                                                         'target': target, 'marker': marker},
                expected='Confirmed requirements must not cite lines tagged pending/conflict/unknown'))
        elif key not in mapped.get(local_path(workspace, source).resolve(), ()):
            issues.append(dict(
                error_code='UT_SPECIFICATION_REVIEW_CHECKPOINT_UNLINKED',
                error=f'已确认要求 {key} 在 {source} 中没有任何一行映射到它自身、其检查点或关联设计锚点。',
                next_action=f'在 docs/spec/verification/{dut}-line-map.md 中把 {source} 的对应行映射到 {key}、'
                            '其检查点或关联设计锚点；格式见 guide_doc/ut_stages.md。',
                artifact=f'docs/spec/verification/{dut}-line-map.md', observed={'requirement': key, 'source': source},
                expected='A line-map segment linking the confirmed requirement, its checkpoint or anchor'))
    pending_groups = []
    for group in design['behavior_groups']:
        source = Path(group['source'].split('#', 1)[0]).as_posix()
        if source not in documents:
            pending_groups.append({'group': group['id'], 'source': group['source'],
                                   'reason': 'RTL source' if source in inventory['rtl'] else 'Not an inventoried document'})
    evidence.update(pending_requirements=pending[:12], pending_requirement_count=len(pending),
                    allowed_freedom_requirements=allowed[:12], allowed_freedom_requirement_count=len(allowed),
                    pending_group_sources=pending_groups[:12], pending_group_source_count=len(pending_groups),
                    ignored_line_map_segments=ignored[:12], ignored_line_map_segment_count=len(ignored),
                    unmapped_confirmed_sources=unmapped[:12], unmapped_confirmed_source_count=len(unmapped))
    return evidence, issues


def source_review(workspace, layout, dut, phase, *, checkpoints=None, record=False, reviewed_sources=None,
                  expected_inventory=None):
    """Validate per-source work and record its version only during the originating stage check."""
    from .specifications import line_map_targets, read_spec, resolve_checkpoints

    root = layout["root"]
    project = root.relative_to(Path(workspace).resolve()).as_posix()
    mapping = phase == "line_map"
    inventory_path = local_path(root, "results/input_inventory.json")
    inventory_version = file_revision(inventory_path)
    inventory = json.loads(inventory_path.read_bytes())
    if expected_inventory is not None and inventory != expected_inventory:
        raise ValueError('核对原文期间输入清单发生变化，请确认当前资料后重新检查。')
    if (not isinstance(inventory, dict) or inventory.get("dut") != dut
            or local_path(workspace, inventory.get("project"), allow_root=True) != root):
        raise ValueError(f"输入清单记录的不是 DUT {dut} 或工程 {project} 的输入，无法用作本次来源审阅的依据；"
                         "请先调用 UTProject(action='inspect') 重新盘点。")
    if mapping:
        validate_pdfs(workspace, inventory)
        inputs = line_map_documents(original_documents(workspace, layout, inventory["documents"]), inventory)
        # Re-review even byte-identical supplied text if its PDF edition changes.
        editions = {entry["text"]: inventory["documents"][name] for name, entry in inventory.get("pdf_text", {}).items()}
    else:
        inputs = inventory["rtl"]
    document = (f"docs/spec/verification/{dut}-line-map.md" if mapping else f"docs/reviews/{dut}-static-review.md")
    path = local_path(root, document)
    result = {"paths": sorted(inputs), "completed": [], "stale": [], "issues": {}, "document": None}
    if mapping:
        result['pending_labels'] = {}
    confirmed = [] if reviewed_sources is None else reviewed_sources
    if (not isinstance(confirmed, list) or any(not isinstance(name, str) or name not in inputs for name in confirmed)
            or len(set(confirmed)) != len(confirmed)):
        raise ValueError("reviewed_sources 必须列出当前来源清单中去重后的路径；本次提交含非字符串、重复或清单外的路径，"
                         "无法确认重新核对的是哪些来源，请只提交清单内的路径。")
    confirmed = set(confirmed)
    if not inputs or not path.exists():
        return result
    if mapping and checkpoints is None:
        design = read_spec(root / layout['design_spec'], 'design', dut)
        plan_path = root / layout['verification_spec']
        plan = read_spec(plan_path, 'verification', dut, required=False) if plan_path.is_file() else None
        ck_rows, _ = resolve_checkpoints(design, plan)
        checkpoints = line_map_targets(design, ck_rows)
    document_version = file_revision(path)
    review = read_spec(path, "line_map" if mapping else "static_review", dut)
    result["document"] = review
    rows = review.get("sources")
    if not isinstance(rows, list):
        raise ValueError(f"{document} 的 sources 不是数组，无法逐文件核对审阅范围；"
                         f"请把每个来源写成一条包含 path 和 {'lines' if mapping else 'review'} 的记录。")

    identity, _ = source_record_path(workspace, dut, project)
    record_path = f".ucagent/toffee_ut_source_reviews/{identity.stem}-{phase}"
    index = local_path(workspace, record_path + ".json")
    with ExitStack() as stack:
        if record:
            index.parent.mkdir(parents=True, exist_ok=True)
            lock = stack.enter_context(local_path(workspace, record_path + ".lock").open("a"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError("另一次来源审阅检查正在更新本阶段记录，本次无法取得锁；"
                                 "并发写入会让保存的审阅版本互相覆盖，请稍后重试 Check。") from error
        saved = {}
        if index.is_file():
            payload = json.loads(index.read_bytes())
            if not isinstance(payload, dict):
                raise ValueError(f"来源审阅记录 {record_path}.json 不是有效对象，无法确认已保存的审阅版本；"
                                 "请负责人恢复该记录，或删除后重新审阅。")
            if ((payload.get("project"), payload.get("dut"), payload.get("phase")) != (project, dut, phase)
                    or not isinstance(payload.get("sources"), dict)):
                raise ValueError(f"来源审阅记录 {record_path}.json 的身份与当前工程、DUT、阶段不符，"
                                 "不能作为已核对依据；请负责人恢复正确记录或删除后重新审阅。")
            saved = payload["sources"]
        accepted = saved.copy()
        names, versions = set(), {}
        field = "lines" if mapping else "review"
        for row in rows:
            name = row.get("path") if isinstance(row, dict) else None
            if not isinstance(name, str) or name not in inputs or name in names:
                raise ValueError(f"{document} 必须把每份盘点来源各列一次，当前路径 {name!r} 无效、重复或不在清单内；"
                                 "来源对不上时，审阅结论可能落到错误的文件。")
            names.add(name)
            if set(row) != {"path", field}:
                result["issues"][name] = (f"{name}：来源条目只能包含 path 和 {field}，当前多出或缺少字段；"
                                          "未被核对的字段可能掩盖真正的审阅内容。")
                continue
            source = local_path(workspace, name)
            version = file_revision(source)
            versions[source] = version
            if mapping:
                raw = source.read_bytes()
                current = hashlib.sha256(raw).hexdigest()
            else:
                current = cached_digest(source, version)
            if current != inputs[name]:
                raise InputChanged(name, inputs[name], current, document=mapping)
            if mapping and name in editions:
                current = hashlib.sha256((current + editions[name]).encode()).hexdigest()
            previously_checked = saved.get(name)
            # A read-only audit needs a matching saved revision. Check can accept a new one;
            # replacing an existing revision needs confirmation and still requires the content checks below.
            needs_confirmation = previously_checked is not None and name not in confirmed
            if previously_checked != current and (not record or needs_confirmation):
                result["stale"].append(name)
                continue
            if mapping:
                # Match ReadTextFile: a PDF page break in supplied text is not a newline.
                text = StringIO(raw.decode("utf-8"), newline=None).readlines()
                labels = result['pending_labels'][name] = {}
                segments = row[field]
                if not isinstance(segments, list):
                    result["issues"][name] = (f"{name}：lines 必须是闭合的物理行区间数组，当前不是；"
                                              "行列不清时无法核对覆盖是否完整。")
                    continue
                covered = set()
                for segment in segments:
                    if (not isinstance(segment, dict) or type(segment.get("start")) is not int
                            or type(segment.get("end")) is not int):
                        result["issues"][name] = (f"{name}：行区间需要整数 start 和 end，当前类型不符；"
                                                  "行列不清时无法核对覆盖是否完整。")
                        break
                    first, last = segment["start"], segment["end"]
                    if not 1 <= first <= last <= len(text) or last - first >= 100:
                        result["issues"][name] = (f"{name}：行区间 {first}-{last} 超出原文范围、起点晚于终点，"
                                                  "或长度超过 100 行；无法用这样的行号建立有效映射。")
                        break
                    checkpoint = segment.get("checkpoint")
                    reason = segment.get("reason")
                    if (not isinstance(checkpoint, str) or checkpoint not in checkpoints
                            and (checkpoint != "IGNORE" or not isinstance(reason, str) or not reason.strip())):
                        result["issues"][name] = (f"{name}:{first}-{last}：必须引用已有检查点、要求或设计锚点，"
                                                  "或写成带具体理由的 IGNORE；引用不存在的标识无法把原文落到规格，"
                                                  "无理由的 IGNORE 会掩盖未审阅内容。")
                        break
                    block = range(first, last + 1)
                    if not covered.isdisjoint(block):
                        result["issues"][name] = (f"{name}:{first}-{last}：行区间与前面已覆盖的行重叠；"
                                                  "同一行会被重复处置，覆盖统计失真。")
                        break
                    covered.update(block)
                    # Bind the first pending label per target to the verified bytes, not a later reread.
                    if checkpoint != 'IGNORE' and checkpoint not in labels:
                        for lineno in block:
                            line = text[lineno - 1]
                            if all(marker in line for marker in _AUTHORITATIVE_TEXT_MARKERS):
                                continue  # Taxonomy legend, not a requirement.
                            marker = next((m for m in _PENDING_TEXT_MARKERS if m in line), None)
                            if marker:
                                labels[checkpoint] = (lineno, marker)
                                break
                if name not in result["issues"]:
                    missing = [i for i, line in enumerate(text, 1) if line.strip() and i not in covered]
                    if missing:
                        result["issues"][name] = (f"{name}：还有非空行未映射：{missing[:12]}；"
                                                  "未映射的原文行没有被核对，规格可能漏掉其中的要求。")
            elif not isinstance(row[field], str) or not row[field].strip():
                result["issues"][name] = f"{name}：请描述实际审阅到的 RTL 内容；空泛或空白条目不能证明该文件已被审阅。"
            if name not in result["issues"]:
                result["completed"].append(name)
                accepted[name] = current

        if (file_revision(path) != document_version or file_revision(inventory_path) != inventory_version
                or any(file_revision(source) != version for source, version in versions.items())):
            raise ValueError("来源审阅期间相关文件又发生了变化，本次核对结果对应的是旧内容；"
                             "请确认当前文件后重新检查。")
        if record and accepted != saved:
            payload = {"project": project, "dut": dut, "phase": phase, "sources": accepted}
            write_json(index, payload)
    return result

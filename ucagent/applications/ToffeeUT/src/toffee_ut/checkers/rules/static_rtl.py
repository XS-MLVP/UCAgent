"""Check RTL reading notes (static) or the evidence for their conclusions (static_validation)."""

from dataclasses import dataclass

from ...workspace.paths import local_path
from ...workspace.source_review import source_review


@dataclass
class _StaticReview:
    """The current source set and the candidates recorded against it, shared by both stages."""

    path: str
    sources: set[str]
    candidates: list

    @classmethod
    def read(cls, ctx):
        """Require a valid design and current notes for every RTL source before inspecting candidates."""
        ctx.requirements  # Both stages require the design contract, even for an empty candidate list.
        path = f"docs/reviews/{ctx.dut}-static-review.md"
        sources = source_review(ctx.workspace, ctx.layout, ctx.dut, "static")
        if not sources["paths"]:
            return None, ctx.failure(
                "UT_STATIC_SOURCES_MISSING",
                "输入清单没有登记任何 RTL 来源，静态审阅没有可核对的实现文件；没有真实来源，审阅记录无法证明"
                "检查过本设计的 RTL。",
                "用 UTProject(action='inspect') 登记真实 RTL 输入后再做静态审阅；格式见 guide_doc/ut_static_review.md。",
                artifact=path)
        reviewed = set(sources["completed"])
        missing = sorted(set(sources["paths"]) - reviewed)
        if missing:
            issue = next(iter(sources["issues"].values()), "")
            return None, ctx.failure(
                "UT_STATIC_REVIEW_INCOMPLETE",
                f"静态分析阶段还没有这些来源的当前 Check 记录：{missing[:12]}。{issue}".rstrip(),
                "若在后续阶段，用 Status 核对索引并用 GoToStage 返回 static_bug_analysis。"
                f"逐个阅读列出的来源，在 {path} 记录路径和审阅内容，再按 guide_doc/ut_static_review.md 调用 Check。",
                artifact=path, observed={"unreviewed_sources": missing[:12]},
                expected="One current review entry for every inventoried RTL source")
        candidates = sources["document"].get("candidates")
        if not isinstance(candidates, list):
            return None, ctx.failure(
                "UT_STATIC_CANDIDATES_INVALID",
                f"静态审阅 {path} 的 candidates 不是数组，无法判断是否存在可证伪的疑点。",
                f"在 {path} 中补充 candidates 数组；没有可证伪的假设时写 []。", artifact=path)
        return cls(path, reviewed, candidates), None

    def candidate_problem(self, ctx, row, identifiers):
        """Check identity, a real source line and nonempty hypothesis text; its merits need review."""
        review_rel = self.path
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                or row["id"] in identifiers or row.get("source") not in self.sources):
            return ctx.failure(
                "UT_STATIC_CANDIDATES_INVALID",
                f"静态审阅 {review_rel} 中的候选缺少唯一 id，或引用了尚未审阅的 RTL 来源；这样的候选无法"
                "追溯到具体文件和审阅结论。",
                f"给 {review_rel} 中的每个候选一个唯一 id，并把 source 指向已审阅的 RTL 来源。",
                artifact=review_rel)
        lines = local_path(ctx.workspace, row["source"]).read_text().splitlines()
        if type(row.get("line")) is not int or row["line"] < 1 or row["line"] > len(lines):
            return ctx.failure(
                "UT_STATIC_CANDIDATES_INVALID",
                f"候选 {row.get('id')} 引用的行号在 {row['source']} 中不存在（当前文件共 {len(lines)} 行）；"
                "行号对不上时，疑点无法定位到真实代码。",
                f"在 {row['source']} 中引用一个实际存在的物理行，并重新阅读当前来源。",
                artifact=review_rel, observed={"candidate": row.get("id")})
        if not isinstance(row.get("hypothesis"), str) or not row["hypothesis"].strip():
            return ctx.failure(
                "UT_STATIC_CANDIDATES_INVALID",
                f"候选 {row['id']} 没有可证伪的假设；没有具体怀疑的行为，就无法设计能推翻它的合法实验。",
                f"在 {review_rel} 中写明怀疑的行为，以及哪个合法实验能证伪该假设。",
                artifact=review_rel, observed={"candidate": row["id"]})
        return None

    def success(self, ctx):
        """Report the scope checked without promoting a hypothesis to a confirmed defect."""
        return ctx.success(review=self.path, sources=len(self.sources),
                           candidates=len(self.candidates), requirements=len(ctx.requirements))


def static(ctx):
    """Accept source-linked hypotheses and enforce RTL grounding when Design Spec declares events."""
    from ...workspace.specifications import validate_design_extensions

    review, failure = _StaticReview.read(ctx)
    if failure:
        return failure
    identifiers = set()
    for row in review.candidates:
        if failure := review.candidate_problem(ctx, row, identifiers):
            return failure
        identifiers.add(row['id'])
    if isinstance(ctx.design.get("events"), list) and ctx.design["events"]:
        try:
            validate_design_extensions(ctx.design, ctx.requirements, strict_events=True)
        except ValueError as error:
            return ctx.failure(
                "UT_STATIC_EVENTS_UNGROUNDED",
                str(error),
                f"在 {ctx.layout['design_spec']} 的板块 6 events 中为每个事件补齐 predicate、rtl 与 sample_at。",
                artifact=ctx.layout["design_spec"])
        return ctx.success(review=review.path, sources=len(review.sources),
                           candidates=len(review.candidates), requirements=len(ctx.requirements),
                           events=len(ctx.design["events"]))
    return review.success(ctx)


def static_validation(ctx):
    """Require a disposition and, for RTL claims, a verified rule and per-node DUT waveforms."""
    review, failure = _StaticReview.read(ctx)
    if failure:
        return failure
    review_rel = review.path
    identifiers = set()
    rtl_claims = []
    refutations = []
    for row in review.candidates:
        if failure := review.candidate_problem(ctx, row, identifiers):
            return failure
        if row.get("status") not in {"unconfirmed", "rtl", "ruled-out", "out-of-domain"}:
            return ctx.failure(
                "UT_STATIC_VALIDATION_INCOMPLETE",
                f"候选 {row['id']} 没有按当前证据给出处置状态（当前为 {row.get('status')!r}）；无法区分已排除、"
                "属 RTL 还是仍待确认，静态结论会含糊不清。",
                f"在 {review_rel} 中把该候选标为 unconfirmed、rtl、ruled-out 或 out-of-domain，并记录下一步实验。",
                artifact=review_rel, observed={"candidate": row["id"]})
        if not isinstance(row.get("evidence"), str) or not row["evidence"].strip():
            return ctx.failure(
                "UT_STATIC_VALIDATION_INCOMPLETE",
                f"候选 {row['id']} 既没有证据，也没有写明缺失证据的原因；缺少依据时无法判断该疑点是否值得"
                "继续跟进。",
                f"在 {review_rel} 中记录当前证据，或写明具体缺少什么证据以及下一步实验。",
                artifact=review_rel, observed={"candidate": row["id"]})
        if row['status'] == 'rtl':
            rtl_claims.append(row)
        elif row['status'] == 'ruled-out':
            refutations.append(row)
        identifiers.add(row['id'])

    if refutations:
        from ...verification_report.summary import unverified_refutations

        missing = unverified_refutations(ctx.workspace, ctx.dut, ctx.project, refutations, ctx.requirements, ctx.scenarios,
                                        lemma_catalog=ctx.lemma_catalog)
        if missing:
            return ctx.failure(
                'UT_STATIC_REFUTATION_MISSING', f'候选 {missing[:12]} 缺少可核对的运行反证。',
                '按 guide_doc/ut_static_review.md 填写已确认的 requirement 或实测通过的引理 checkpoint、可区分假设的 active scenario、当前有效的 '
                'run 和执行此场景的原生 PASS 用例 nodeids；在 evidence 中说明实际观察和独立比较。反证不足时保留 '
                'unconfirmed，说明原因与下一实验。然后重新 Check。',
                artifact=review_rel, observed={'candidates': missing[:12], 'total': len(missing)})

    if not rtl_claims:
        return review.success(ctx)
    from ...simulation.pytest_runner import archived_run
    from ...failure_review.report_index import validate_rtl_issue
    from ...lemmas import verified_cards

    if any(not row.get('nodeids') for row in rtl_claims):
        return ctx.failure(
            "UT_STATIC_RTL_EVIDENCE_MISSING",
            "标记为 rtl 的静态候选没有真实失败 nodeid 和 WaveInfo 证据；仅凭静态阅读就归因为 RTL 错误，"
            "会把未经验证的怀疑当成设计缺陷。",
            "先运行能证伪该假设的合法实验，引用精确的失败 nodeid 和 guide_doc/ut_waveform.md 要求的波形"
            "证据；在此之前保持 unconfirmed。", artifact=review_rel)

    runs = {}
    for row in rtl_claims:
        nodes = row['nodeids']
        run = row.get('run')
        if run not in runs:
            runs[run] = archived_run(ctx.workspace, ctx.project, run)
            verified_cards(ctx.design, runs[run]['record'], ctx.lemma_catalog)
        checked = runs[run]
        requirement = row.get('requirement')
        if (checked['record']['dut'] != ctx.dut or ('checkpoint' not in row and
                ctx.requirements.get(requirement, {}).get('basis') != 'confirmed')
                or any(checked['cases']['cases'].get(node, {}).get('status') != 'FAIL' for node in nodes)):
            return ctx.failure(
                "UT_STATIC_RTL_EVIDENCE_MISSING",
                f"标记为 rtl 的候选 {row.get('id')} 缺少已确认要求或引理 CK，或它引用的运行、nodeid 不在当前回执中"
                "真实 FAIL；这样的归因无法对应到本次运行的证据。",
                "引用已确认的要求或实测失败的引理 CK，并在当前运行中列出确实 FAIL 的节点，再为每个节点提供 "
                "guide_doc/ut_waveform.md 要求的证据。", artifact=review_rel, observed={'candidate': row.get('id')})
        validate_rtl_issue(ctx.workspace, ctx.dut, ctx.project, checked, ctx.requirements, row, review_rel)
    return review.success(ctx)

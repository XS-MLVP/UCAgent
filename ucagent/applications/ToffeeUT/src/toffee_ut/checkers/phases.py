"""Stage acceptance using the same deterministic audit as the command-line tools."""

from abc import ABC, abstractmethod
import hashlib
import json

from ucagent import BatchTask, Checker

from ..workspace.source_review import source_review
from .results import CONTRACT_ERRORS, exception_failure, internal_failure
from .rules import PHASE_FAMILIES, PHASE_MODULE
from .project_audit import StageCheckContext


# Only project counts returned by the corresponding audit. Never use these for acceptance.
_RESULT_COUNTS = tuple((key, key) for key in ("PASS", "FAIL", "UNCERTAIN", "ERROR", "SKIP", "XFAIL", "XPASS"))
_PHASE_COUNTS = {
    "dut": (("requirements", "需求"),),
    **{phase: (*_RESULT_COUNTS, ("issues", "CASE")) for phase in ("comprehensive", "review", "final")},
    "groups": (("groups", "FG"),),
    "points": (("points", "FC"), ("operations", "操作"), ("hazards", "并发")),
    "checkpoints": (("checkpoints", "CK"),),
    "specification_review": (("groups", "FG"), ("requirements", "FC"), ("checkpoints", "CK"),
                             ("operations", "操作"), ("hazards", "并发")),
    "refine": (("scenarios", "场景"), ("cells", "矩阵"), ("operations", "操作"), ("hazards", "并发"), ("interactions", "交互")),
    "static": (("candidates", "疑点"), ("events", "事件")),
    "static_validation": (("candidates", "疑点"),),
    "coverage_groups": (("groups", "FG"),),
    "coverage_points": (("checkpoints", "CK"),),
    "templates": (("scenarios", "场景"), ("templates", "模板文件")),
    "random": (("strategies", "策略"), ("tested", "用例")),
    **{phase: (("cases", "用例"),) for phase in ("mock_tests", "env_selftest", "model_fixture", "api_tests")},
}
_BATCH_LABELS = {"line_map": "文件", "static": "文件", "coverage_checks": "CK",
                 "mock_batch": "组件", "case_batch": "场景"}


class ToffeeUTChecker(Checker):
    """Run the one validator assigned to this stage through the Checker lifecycle."""

    accepted_phases = PHASE_MODULE.keys()

    def __init__(self, phase, project="ut_project", dut=None, cfg=None):
        """Store phase inputs without touching files before workspace injection."""
        super().__init__()
        if phase not in self.accepted_phases:
            raise ValueError(f"此检查器没有名为 {phase!r} 的阶段。请核对工作流中 checker.args.phase。")
        self.phase, self.project, self.dut, self.cfg = phase, project, dut, cfg

    def on_init(self):
        """Discard a previous attempt's totals when the stage is reopened."""
        if self.stage is not None and not self.stage.is_completed():
            self._record_counts({})
        return super().on_init()

    def _record_counts(self, result):
        """Keep only verified numbers in the stage snapshot, never paths or raw output."""
        if self.stage is None or self.phase not in _PHASE_COUNTS:
            return
        key = f"toffee_ut_counts:{self.phase}"
        if not result.get("ok"):
            self.stage.meta_data.pop(key, None)
            return
        tests = result.get("tests", {})
        self.stage.meta_data[key] = {
            field: result.get(field, tests.get(field)) for field, _ in _PHASE_COUNTS[self.phase]
            if field in result or field in tests
        }

    def _progress_parts(self):
        """Read cached counts without reopening files or changing validation state."""
        counts = self.stage.meta_data.get(f"toffee_ut_counts:{self.phase}")
        if not isinstance(counts, dict):
            return []
        return [f"{label}: {counts[key]}" for key, label in _PHASE_COUNTS.get(self.phase, ())
                if type(counts.get(key)) is int and counts[key] >= 0]

    def filter_vstage_description(self, stage_description):
        """Append a compact, read-only summary to the shared stage title."""
        description = super().filter_vstage_description(stage_description)
        if self.stage_manager is None or not (self.stage.is_completed() or self.stage.is_curent_active()):
            return description
        parts = self._progress_parts()
        return f"{description} [{' | '.join(parts)}]" if parts else description

    def context(self):
        """Resolve the task policy once for this live check."""
        return StageCheckContext.from_config(self.workspace, self.project, self.dut, self.phase, self.cfg)

    def do_check(self, is_complete=False, **kwargs):
        """Check actual artifacts and recorded execution evidence for the current phase."""
        result = self.context().check()
        self._record_counts(result)
        return result["ok"], result


class ToffeeUTSpecificationChecker(ToffeeUTChecker):
    """Check the requirements, design groups, mapping, and static analysis stage."""

    accepted_phases = PHASE_FAMILIES['specification'] + PHASE_FAMILIES['static_rtl']


class ToffeeUTEnvironmentChecker(ToffeeUTChecker):
    """Check native build, fixture, environment, transaction API and model artifacts."""

    accepted_phases = PHASE_FAMILIES['environment']


class ToffeeUTCoverageChecker(ToffeeUTChecker):
    """Check coverage definitions, functional coverage goals, and native coverage reviews."""

    accepted_phases = PHASE_FAMILIES['coverage_model'] + PHASE_FAMILIES['line_coverage']


class ToffeeUTExecutionChecker(ToffeeUTChecker):
    """Check completed environment/model selftests, API cases, templates, and random cases."""

    accepted_phases = PHASE_FAMILIES['execution'] + PHASE_FAMILIES['random_tests']


class ToffeeUTDeliveryChecker(ToffeeUTChecker):
    """Check combined triage, current-run review, and delivery evidence."""

    accepted_phases = PHASE_FAMILIES['delivery']

    def do_check(self, is_complete=False, **kwargs):
        """After normal final acceptance, optionally export protocol-agnostic cross-module evidence."""
        ok, result = super().do_check(is_complete=is_complete, **kwargs)
        if not ok or self.phase != "final":
            return ok, result
        from ..workspace.paths import direct_path, local_path
        from ..workspace.source_staging import UTPreparation
        from ..workspace.write_permissions import require_writable
        from ..cross.evidence import export_cross_evidence, publish_input_snapshot

        try:
            inv_path = local_path(self.workspace, f"{self.project}/results/input_inventory.json")
            if inv_path.is_file():
                snap_manifest = local_path(self.workspace, f"{self.project}/results/input_snapshot/snapshot-manifest.json")
                require_writable(self.workspace, self.cfg, [snap_manifest])
                publish_input_snapshot(self.workspace, self.project, self.dut)
            selection = direct_path(local_path(self.workspace, ".ucagent/toffee-cross-evidence.json"))
            if selection.exists() and UTPreparation.model_validate_json(selection.read_bytes()).export_cross_evidence:
                target = local_path(self.workspace, f"{self.project}/docs/cross-evidence.json")
                require_writable(self.workspace, self.cfg, [target])
                evidence = export_cross_evidence(self.workspace, self.project, self.dut, seed=self.context().seed)
                result["cross_evidence"] = {
                    "artifact": f"{self.project}/docs/cross-evidence.json",
                    "run": evidence.run,
                    "passing_nodes": len(evidence.passing_nodes),
                    "failing_nodes": len(evidence.failing_nodes),
                }
        except (OSError, ValueError, TypeError, KeyError) as error:
            return False, {"error_code": "UT_CROSS_EVIDENCE", "error": str(error)[:1200],
                           "next_action": "Check guide_doc/ut_cross.md and rerun a complete recorded native selection."}
        return ok, result


class ToffeeUTBatchChecker(ToffeeUTChecker, ABC):
    """Reconcile verified items and recheck the complete phase using the shared batch lifecycle."""

    def __init__(self, phase, project="ut_project", dut=None, batch_size=10, cfg=None):
        """Register a bounded batch without reading mutable workspace files in construction."""
        super().__init__(phase, project, dut, cfg)
        if type(batch_size) is not int or not 1 <= batch_size <= 100:
            raise ValueError(f"每批数量 batch_size 必须是 1 到 100 的整数，本次收到 {batch_size!r}。请修改工作流的批次设置。")
        self.pending_action, self.guide = self.phase_actions[phase]
        self.batch_size = batch_size
        self.batch_task = BatchTask(phase, self)
        self._batch_invalid = False

    def _progress_parts(self):
        """Count reconciled items, including verified failures, separately from PASS."""
        batch = self.batch_task
        if self._batch_invalid or batch.checkpoint_error or not batch.source_task_list:
            return []
        parts = [f"{_BATCH_LABELS[self.phase]}: {batch.get_process_str()}"]
        if batch.tbd_task_list:
            parts.append(f"本批: {len(batch.cmp_task_list)}/{len(batch.tbd_task_list)}")
        return parts + super()._progress_parts()

    def on_init(self):
        """Derive initial work from current source and discard checkpoint-only progress."""
        try:
            source, generated = self._current_items()
        except CONTRACT_ERRORS:
            source, generated = [], []
        self._batch_invalid = not source
        self.batch_task.source_task_list = source
        self.batch_task.gen_task_list = generated
        # Keep an unfinished batch together across restarts. Recompute credit from live evidence.
        current = [item for item in self.batch_task.tbd_task_list if item in source]
        completed = [item for item in current if item in generated]
        if len(completed) == len(current):
            current, completed = [], []
        self.batch_task.tbd_task_list = current
        self.batch_task.cmp_task_list = completed
        self.batch_task.update_current_tbd()
        return super().on_init()

    @abstractmethod
    def _current_items(self, ctx=None, **options):
        """Read the phase's exact obligations and independently verified completions."""

    def pending(self, ctx, current):
        """Describe the current unresolved batch without dumping the full task list."""
        return ctx.failure('UT_BATCH_PENDING', f'本批还有 {len(current)} 项缺少可核对的证据。',
                           f'{self.pending_action} 具体格式见 {self.guide}，完成后调用 Check。',
                           observed={'items': current[:12], 'remaining': len(current)})

    def do_check(self, is_complete=False, **kwargs):
        """Reconcile each batch with live files; enforce the full phase gate after all items."""
        passed, result = self._check_batch(is_complete, **kwargs)
        self._record_counts(result)
        return passed, result

    def _check_batch(self, is_complete, **kwargs):
        """Only publish progress after a successful reconciliation with live evidence."""
        self._batch_invalid = True
        ctx = self.context()
        if self.batch_task.checkpoint_error is not None:
            saved = self.batch_task.checkpoint_error
            diagnostic = ctx.failure(saved['error_code'], '已保存的批次进度与当前任务不符，不能用它确认已完成的条目。',
                                     '请负责人对照当前阶段、条目和已核实的文件修正保存的进度，再重新启动任务。',
                                     observed=saved.get('observed'), detail=saved['error'],
                                     expected='阶段、检查器和四份任务清单相符，各条目唯一且属于当前批次。')
            return False, {"ok": False, "phase": self.phase, "diagnostic": diagnostic}
        try:
            source, generated = self._current_items(ctx, record=True, **kwargs)
            if not source:
                result = ctx.check()
                if result['ok']:
                    result = ctx.failure('UT_BATCH_EMPTY', '当前批次没有可核对的条目，无法确认哪些工作已经完成。',
                                         '检查任务选中的阶段和已登记的来源，补齐本阶段所需条目后重新检查。')
                return False, result
            notes = []
            self.batch_task.sync_source_task(source, notes, "本批的来源清单已更新")
            self.batch_task.sync_gen_task(generated, notes, "本批已核实的条目有变化")
            self.batch_task.cmp_task_list = [name for name in self.batch_task.cmp_task_list if name in generated]
            passed, result = self.batch_task.do_complete(
                notes, is_complete, "本阶段登记的来源或场景编号",
                "已核对的行号、覆盖点或用例运行记录",
                f" 按 {self.guide} 处理下一批列出的条目。")
            self._batch_invalid = False
            if not passed:
                current = [item for item in self.batch_task.tbd_task_list if item not in generated]
                diagnostic = self.pending(ctx, current)
                if 'error' in result:
                    result['error'] = diagnostic['error']
                return False, {**result, 'ok': False, 'phase': self.phase, 'diagnostic': diagnostic}
            result = ctx.check()
            return result['ok'], result
        except CONTRACT_ERRORS as error:
            return False, exception_failure(self.phase, 'UT_BATCH_EVIDENCE_INVALID', error, artifact=self.project)
        except Exception as error:
            return False, internal_failure(self.phase, error)


class ToffeeUTCoverageBatchChecker(ToffeeUTBatchChecker):
    """Compare planned checkpoints with coverage definitions independently of runtime sampling."""

    phase_actions = {
        'coverage_checks': ('在对应覆盖点或交叉的 description 开头用 [CK-A, CK-B] 声明本批实际检查点 ID。',
                            'guide_doc/ut_coverage.md'),
    }
    accepted_phases = tuple(phase_actions)

    def _current_items(self, ctx=None, **options):
        """Return checkpoint IDs and those with a definition or an explicit scope disposition."""
        from .rules.coverage_model import coverage_batch_items

        items = coverage_batch_items(ctx or self.context())
        return items['source'], items['generated']


class ToffeeUTExecutionBatchChecker(ToffeeUTBatchChecker):
    """Track component selftests or functional cases against current recorded executions."""

    phase_actions = {
        'case_batch': ('按 missing_cells 补齐 ut_check 比较，用本任务的种子在真实 DUT 上定向运行所列场景。',
                       'guide_doc/ut_results.md'),
        'mock_batch': ('为列出的外围替身运行相应的 mockcheck 自检，处理失败后重新运行。',
                       'guide_doc/ut_stages.md'),
    }
    accepted_phases = tuple(phase_actions)

    def _current_items(self, ctx=None, **options):
        """Return the selected components or scenarios and their verified executions."""
        from .rules.execution import case_batch_items, mock_batch_items

        if self.phase == 'mock_batch':
            return mock_batch_items(ctx or self.context())
        self.missing_cells = {}
        return case_batch_items(ctx or self.context(), missing_cells=self.missing_cells)

    def pending(self, ctx, current):
        """Show unexecuted comparisons only for scenarios in the current batch."""
        diagnostic = super().pending(ctx, current)
        if self.phase == 'case_batch':
            selected = set(current)
            missing = sorted(key for key, name in self.missing_cells.items() if name in selected)
            diagnostic['observed'].update(missing_cells=missing[:12], missing_cells_total=len(missing))
        return diagnostic


class ToffeeUTSourceBatchChecker(ToffeeUTBatchChecker):
    """Confirm changed source revisions only in the originating line-map or RTL review stage."""

    phase_actions = {
        'static': ('阅读列出的 RTL，记录位置、观察和可能的触发条件。', 'guide_doc/ut_static_review.md'),
        'line_map': ('对照列出的原文补齐行号、检查点编号或略过的理由。', 'guide_doc/ut_stages.md'),
    }
    accepted_phases = tuple(phase_actions)
    accepted_stage_args = ('reviewed_sources',)

    def _current_items(self, ctx=None, *, record=False, reviewed_sources=None, **kwargs):
        """Read the recorded source versions, recording validated submissions only during Check."""
        ctx = ctx or self.context()
        self.review = source_review(ctx.workspace, ctx.layout, ctx.dut, ctx.phase,
                                    record=record, reviewed_sources=reviewed_sources)
        return self.review['paths'], sorted(self.review['completed'])

    def pending(self, ctx, current):
        """Identify changed versions and incomplete entries within the active source batch."""
        stale = sorted(set(current) & set(self.review['stale']))
        issues = {name: self.review['issues'][name] for name in current if name in self.review['issues']}
        if not stale and not issues:
            return super().pending(ctx, current)
        action = f'按 {self.guide} 补齐对应文件的审阅条目，再调用 Check。'
        if stale:
            submission = json.dumps({'reviewed_sources': stale[:12]}, ensure_ascii=False)
            action = f'重读已变化的来源，修改受影响的条目，再调用 Check(stage_args={submission})。'
        return ctx.failure('UT_SOURCE_REVIEW_PENDING', '本批有来源文件换了版本，或审阅条目尚未填写完整，旧进度无法证明这些内容已经核对。',
                           action, observed={'changed_sources': stale[:12], 'invalid_entries': dict(list(issues.items())[:12])},
                           progress={'scope': self.phase + ':' + hashlib.sha256(json.dumps(sorted(current)).encode()).hexdigest(),
                                     'remaining': len(set(stale) | set(issues))})

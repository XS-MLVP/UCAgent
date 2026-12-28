"""Decide whether recorded UT work can be handed off, independently of acceptance."""

import json
from pathlib import Path
import re

import yaml

from .workspace.specifications import read_spec
from .checkers import ToffeeUTChecker
from .simulation.native_coverage import configured_thresholds, coverage_data
from .workspace.paths import file_revision, local_path, review_source
from .simulation.pytest_runner import RunNotApplicable, configured_seed, current_run
from .checkers.rules.line_coverage import check_review


_TASK_FIELDS = {
    'ready': ('next_action',),
    'stalled': ('next_action',),
    'external': ('owner', 'missing_input', 'impact'),
    'done': ('result',),
}
_STAGE_WORK_STATE = {'external': 'human', 'done': 'done'}


def _text(row, field):
    """Read one required nonempty text field from the handoff inventory."""
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing nonempty {field}")
    return value.strip()


def _read_tasks(workspace, path, dut, run, gaps, *, native_review):
    """Match each handoff claim to an exact current gap, independent of document order."""
    table = read_spec(path, "handoff_inventory", dut)
    if type(table.get("schema_version")) is not int or table["schema_version"] != 2:
        raise ValueError("Inventory needs schema_version: 2 and exact native_gaps selectors")
    if set(table) - {"kind", "dut", "schema_version", "run", "scope_review", "items"}:
        raise ValueError("Inventory uses kind, dut, schema_version, run, scope_review and items")
    if table.get("run") != run:
        raise ValueError(f"Inventory run must exactly match the recorded project-relative value: {run}")
    _text(table, "scope_review")
    if not isinstance(table.get("items"), list):
        raise ValueError("Inventory needs an explicit items list")
    selector_fields = {"metric", "build", "source", "line", "point", "group"}
    current_gaps = {
        json.dumps({key: value for key, value in gap.items() if key in selector_fields and value is not None}, sort_keys=True)
        for gap in gaps
    }
    tasks, claimed = {}, set()
    for row in table["items"]:
        if not isinstance(row, dict):
            raise ValueError("Each inventory item must be a mapping")
        item_id, state = _text(row, "id"), _text(row, "state")
        if item_id in tasks or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,79}", item_id):
            raise ValueError(f"Duplicate or invalid StageWork id: {item_id}")
        if state not in _TASK_FIELDS:
            raise ValueError(f"{item_id}: invalid state")
        required = _TASK_FIELDS[state]
        if set(row) - {"id", "state", "source", "observation", "native_gaps", *required}:
            raise ValueError(f"{item_id}: use only the fields for {state} in guide_doc/ut_coverage.md")
        evidence = review_source(workspace, path, _text(row, "source"))
        _text(row, "observation")
        for field in required:
            _text(row, field)
        selectors = row.get("native_gaps", [])
        if not isinstance(selectors, list) or (state == "done" and selectors):
            raise ValueError(f"{item_id}: native_gaps must contain current gap selectors; done items cannot claim gaps")
        if state == "external" and selectors and native_review is not None and evidence.samefile(native_review):
            raise ValueError(f"{item_id}: 不能用同一份原生覆盖审阅证明外部依赖；"
                             "请提供独立证据，或把可继续处理的缺口留在验证侧")
        for selector in selectors:
            if not isinstance(selector, dict):
                raise ValueError(f"{item_id}: native_gaps needs exact selector objects")
            identity = json.dumps(selector, sort_keys=True)
            if identity not in current_gaps:
                raise ValueError(f"{item_id}: selector is not an exact current gap: {str(selector)[:200]}")
            if identity in claimed:
                raise ValueError(f"{item_id}: the same native gap is assigned more than once")
            claimed.add(identity)
        tasks[item_id] = {**row, "state": state}
    return tasks, len(current_gaps - claimed)


class ToffeeUTHandoff:
    """Read current evidence at the handoff boundary; never launch or record a run."""

    def stage_work_handoff_blocker(self, manager):
        """Return an actionable reason to continue, or no objection to handoff."""
        index, work = manager.stage_index, manager.stage_work
        phases = {checker.phase: checker for i, stage in enumerate(manager.stages)
                  if not stage.is_skipped() and (i == index or stage.is_reached())
                  for checker in stage.checker if isinstance(checker, ToffeeUTChecker)}
        native = phases.get("line_coverage")
        final = phases.get("final")
        checker = native or final
        if checker is None:
            return None
        if native and native.cfg is not None and not native.cfg.get_value("runtime_options.ut_line_coverage", True):
            native = None
            if final is None:
                return None
        workspace = Path(checker.workspace).resolve()
        dut, project = checker.dut, checker.project
        try:
            checked = current_run(workspace, project, dut, full=True,
                                  seed=configured_seed(checker.cfg))
        except (FileNotFoundError, RunNotApplicable):
            checked = None
        except (ValueError, KeyError, TypeError, OSError) as error:
            return (f"无法读取当前运行记录（{str(error)[:200]}）。先定位工件或路径问题，"
                    "保留旧原件；不盲目重跑，也不当作缺设计输入。")
        if checked is None:
            return ("当前完整运行证据缺失或不适用。确认输入、seed 和构建后调用 RunToffee() 获取全量；"
                    "无需先完成覆盖审阅，也无需 coverage_batch。环境不可执行时保留日志并报告具体问题。")
        run = checked["record"]["run"]
        review = None
        gaps = []
        if native:
            review = local_path(workspace, (Path(project) / f"docs/reviews/{dut}-stage-evidence.md").as_posix())
            try:
                revision = file_revision(review) if review.is_file() else None
                coverage = coverage_data(workspace, project, dut, checked,
                                         thresholds=configured_thresholds(native.cfg), line_coverage_required=True)
            except (ValueError, KeyError, TypeError, OSError) as error:
                return f"{run} 的原生覆盖工件无法读取（{str(error)[:200]}）；先用 CoverageInfo 核对原件。"
            result = check_review(run, coverage["review"], targets=coverage["targets"])
            kind = result.get("issue_kind")
            if not result["ok"] and kind != "coverage_gaps":
                return (f"{run} 原生覆盖复核：{kind}。{result.get('location', '')} "
                        f"{result['next_action']} 按上述动作处理证据；纯审阅修订无需重跑。")
            gaps = list(coverage['review']['gaps'])
            gaps.extend({'metric': metric, 'group': {'scope': 'aggregate'}}
                        for metric in coverage['review'].get('aggregate_gaps', ()))

        relative = (Path(project) / f"docs/reviews/{dut}-handoff-inventory.md").as_posix()
        path = local_path(workspace, relative)
        try:
            tasks, unassigned = _read_tasks(workspace, path, dut, run, gaps, native_review=review)
            if review is not None and file_revision(review) != revision:
                return f"{run} 的覆盖审阅在核对期间变化；先对当前审阅重新核对，不交接。"
        except (ValueError, TypeError, OSError, yaml.YAMLError) as error:
            reason = "未登记" if isinstance(error, FileNotFoundError) and error.filename == str(path) else str(error)[:300]
            return (f"{run} 的交接证据待核对（{reason}）：查当前报告、缺口清单和设施首错，"
                    f"在 {relative} 按 guide_doc/ut_coverage.md 分开登记。使用 Markdown 的单个 ```yaml 代码块，"
                    f"其中 kind: handoff_inventory；不要写成裸 YAML。不把 {len(gaps)} 组缺口一概交人或重跑。")

        view = work.view(manager.stages, index)
        states = {}
        for _, item_id, state in view["states"]:
            states.setdefault(item_id, []).append(state)
        for item_id, row in tasks.items():
            if row["state"] == "ready":
                return (f"{run} 尚有验证侧事项 {item_id}（依据 {row['source']}）：{row['next_action']}。"
                        "若未登记或误列 human，用新证据登记 ready 并在本操作处理；不影响真实外部依赖。")
        for item_id, row in tasks.items():
            if row["state"] == "stalled":
                return (f"{run} 验证侧事项 {item_id} 尚停滞（{row['source']}）。"
                        f"未试过时可换办法：{row['next_action']}。没有新证据不要重试或改列 human。")
            expected = _STAGE_WORK_STATE[row["state"]]
            if states.get(item_id) != [expected]:
                return f"{run} 的 {item_id} 与 StageWork 对不上；按当前证据核对，不凭报告销项。"
        for item in view["human"]:
            if tasks.get(item["id"], {}).get("state") != "external":
                return f"{run} 的 human 项 {item['id']} 缺少当前外部依赖证据；先核对是否实际上是验证侧待办。"
        if unassigned:
            return (f"{run} 仍有 {unassigned} 组已审阅的原生 gap 未归到具体事项；"
                    "按独立判据找可做的组，依赖与停滞分开，不能凭库存判定全都等人。")
        return None

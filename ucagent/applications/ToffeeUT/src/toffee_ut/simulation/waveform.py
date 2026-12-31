"""Inspect run-bound waveforms and replay observations against their original bytes."""

from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ..waveforms.diff import WaveDiffQuery, diff_waveforms
from ..waveforms.query import SignalGroups, WaveQuery, read_waveform_capture
from ..workspace.layout import project_layout
from ..workspace.paths import file_revision, local_path
from .build_receipts import selected_wrapper
from .pytest_runner import archived_run, current_run


class WaveTarget(BaseModel):
    """Select one recorded DUT instance of an executed case."""

    model_config = ConfigDict(extra='forbid')

    test_case_name: str = Field(description="Exact executed pytest node ID, without a TC- prefix.")
    waveform: str | None = Field(default=None, description="Select a project-relative waveform from this case's recorded waveforms; required when more than one exists.")
    run: str | None = Field(default=None, min_length=1, description="Read an exact results/<run-id> for current inputs. Omit to use this case's delta or full run matching the task's fixed seed, if set.")


class WaveDiffArgs(WaveDiffQuery):
    """Compare two recordings selected independently by exact executed case."""

    baseline: WaveTarget = Field(description='Reference case and optional run and recording.')
    target: WaveTarget = Field(description='Case to compare and optional run and recording.')


class WaveArgs(WaveTarget, WaveQuery):
    """Select a recorded ToffeeUT case and inspect its capture."""

    at_time: int | None = Field(default=None, ge=0, strict=True, description="Choose one timestamp inside an explicit observation window to obtain an observation_id for this task.")


@dataclass(frozen=True)
class Observation:
    """One sampled state with its exact run revision and original viewing window."""

    run: str
    revision: list[int]
    sample: dict


class Observations:
    """Keep bounded per-task shortcuts. Only expanded, independently replayed samples are published."""

    def __init__(self):
        """Create an empty book shared by the tools of one mission only."""
        self._items: OrderedDict[str, Observation] = OrderedDict()

    def remember(self, response, revision, time):
        """Capture a snapshot, not a mutable reference to a tool response."""
        row = next(row for row in reversed(response['timeline']) if row['time'] <= time)
        sample = {key: response[key] for key in ('nodeid', 'waveform', 'signal_groups', 'begin_time', 'end_time')}
        sample.update(at_time=time, values=row['values'])
        key = 'obs-' + uuid4().hex
        self._items[key] = Observation(response['run'], list(revision), deepcopy(sample))
        if len(self._items) > 128:
            self._items.popitem(last=False)
        return key

    def get(self, key):
        """Reject stale or foreign references instead of pairing with a newer observation."""
        if not isinstance(key, str) or key not in self._items:
            raise ValueError('本次任务没有该 observation_id，请重新查询原运行的信号窗口并指定 at_time。')
        return deepcopy(self._items[key])

    def expand(self, submission, record, node):
        """Resolve a draft reference under its exact run, node and recording revision."""
        entries = submission.get('waveform_evidence')
        if not isinstance(entries, list) or not any(isinstance(e, dict) and 'observation_id' in e for e in entries):
            return
        if len(entries) != 1 or entries[0].keys() != {'observation_id', 'analysis'}:
            raise ValueError('引用观察时只填写一条 observation_id 和 analysis。')
        if 'classification' in submission and submission['classification'] != 'rtl':
            raise ValueError('只在 rtl 缺陷提交中使用 observation_id。')
        observation = self.get(entries[0]['observation_id'])
        sample = observation.sample
        if (observation.run != record['run'] or node != sample['nodeid']
                or record['waveforms'].get(sample['waveform']) != observation.revision):
            raise ValueError('observation_id 与本例的运行、节点或录制不符，请重新查询本例。')
        submission['waveform_evidence'] = [{**sample, 'analysis': entries[0]['analysis']}]


def viewer_focus(sample):
    """Project a checked half-open window into the viewer's inclusive native ticks, in signal role order."""
    at = sample['at_time']
    signals = [name for role in SignalGroups.model_fields for name in sample['signal_groups'].get(role, ())]
    return dict(signals=signals, start=str(sample.get('begin_time', at)),
                end=str(sample.get('end_time', at + 1) - 1), cursor=str(at))


def waveform_revision(root, record, relative):
    """Check the recorded local file version without scanning waveform bytes."""
    name = local_path(root, relative)
    path = name.resolve(strict=True)
    run = local_path(root, record["run"]).resolve()
    expected = record["waveforms"].get(relative)
    if not path.is_relative_to(run) or not name.is_relative_to(run) or expected is None:
        raise ValueError(f"Waveform is outside its recorded run: {relative}")
    revision = file_revision(path)
    if list(revision) != expected:
        raise ValueError(f"波形文件 {relative} 在录制后被改动，请重试或重新运行。")
    return path, revision


def _selected_waveform(workspace, project, dut, checked, args):
    """Bind a physical file to its recorded run, executed case and registered native DUT."""
    record = checked["record"]
    if record["dut"] != dut:
        raise ValueError("这次运行属于另一个 DUT，不能给当前 DUT 作波形证据。")
    case = checked["cases"]["cases"].get(args.test_case_name)
    if not case or case["selftest"]:
        raise ValueError("请选择实际执行过的 DUT 用例，不要使用自检或未知节点。")
    wrapper = selected_wrapper(project_layout(workspace, dut, project))
    instances = [identity for identity in case['native_duts'] if wrapper.items() <= identity.items()]
    waves = [row for row in case.get('waveforms', []) if row['native_dut'] in instances]
    if len(instances) > 1 and not waves:
        raise ValueError(f"Multiple DUT instances for {args.test_case_name}; no attributable waveform. "
                         "Preserve the original result and rerun this node with one independent DUT instance "
                         f"per package per case. Capture errors: {case.get('waveform_errors', [])[:3]}")
    if args.waveform is None and len(instances) > 1:
        raise ValueError(f"Multiple DUT instances. Specify waveform for the intended instance: "
                         f"{[row['path'] for row in waves][:12]}. Capture errors: {case.get('waveform_errors', [])[:3]}")
    if args.waveform is not None:
        waves = [row for row in waves if row["path"] == args.waveform]
    if len(waves) != 1:
        raise ValueError(f"Select one recorded waveform for this case: {[row['path'] for row in waves]}; "
                         f"capture errors: {case.get('waveform_errors', [])[:3]}. "
                         "If none exists, register the native DUT before advancing it and call RunToffee(waveforms=true)")
    relative = waves[0]["path"]
    return relative


def _inspect_checked(workspace, project, dut, checked, args, *, inspection=False):
    """Bind a decoded observation to its recorded run and exact executed node."""
    relative = _selected_waveform(workspace, project, dut, checked, args)
    record = checked["record"]
    root = local_path(workspace, project, allow_root=True).resolve()
    resolved, revision = waveform_revision(root, record, relative)
    result = read_waveform_capture(resolved, args, revision=revision, cache_metadata=inspection)
    if Path(root, relative).resolve(strict=True) != resolved:
        raise ValueError("分析期间波形文件发生了变化，请等运行结束后重试。")
    if 'timeline' in result:
        result["nodeid"] = args.test_case_name
    return {"ok": True, "dut": dut, "project": project, "run": record["run"],
            "waveform": relative, "test_case_name": args.test_case_name, **result}


def _waveform_run(workspace, project, dut, args, seed):
    """Resolve an explicit archive or the current run for this node and fixed seed."""
    if args.run is not None:
        return archived_run(workspace, project, args.run)
    return current_run(workspace, project, dut, nodeid=args.test_case_name, seed=seed)


@contextmanager
def _bound_target(workspace, project, dut, selection, seed, side):
    """Require the same recorded path and revision before and after comparison."""
    root = local_path(workspace, project, allow_root=True).resolve()
    try:
        checked = _waveform_run(workspace, project, dut, selection, seed)
        relative = _selected_waveform(workspace, project, dut, checked, selection)
        record = checked['record']
        path, revision = waveform_revision(root, record, relative)
    except (ValueError, OSError) as error:
        raise ValueError(f'{side}: {error}') from error
    source = {'test_case_name': selection.test_case_name, 'run': record['run'], 'waveform': relative}
    yield source, path, revision
    if waveform_revision(root, record, relative) != (path, revision):
        raise ValueError(f'{side} 的波形路径在分析期间发生变化，请等运行结束后重试。')


def compare_waveforms(workspace, project, dut, args, *, seed=None):
    """Resolve both executed nodes independently under the task's fixed seed."""
    with (
        _bound_target(workspace, project, dut, args.baseline, seed, 'baseline') as (baseline, path, revision),
        _bound_target(workspace, project, dut, args.target, seed, 'target') as (target, target_path, target_revision),
    ):
        result = diff_waveforms(path, target_path, args, baseline_revision=revision, target_revision=target_revision)
    return {'ok': True, 'dut': dut, 'project': project, 'baseline': baseline, 'target': target, **result}


def inspect_waveform(workspace, project, dut, args, *, observations=None, seed=None):
    """Inspect the explicit archive or select a current recording under the optional fixed seed."""
    if args.at_time is not None and (observations is None or not args.signal_groups or args.events or args.cycle
                                     or args.cycle_search or args.begin_time is None or args.end_time is None
                                     or not args.begin_time <= args.at_time < args.end_time):
        raise ValueError('at_time 需要在 signal_groups 的明确时间窗口内；请先完成事件定位再取样。')
    checked = _waveform_run(workspace, project, dut, args, seed)
    result = _inspect_checked(workspace, project, dut, checked, args, inspection=True)
    if args.at_time is not None:
        revision = checked['record']['waveforms'][result['waveform']]
        result['observation_id'] = observations.remember(result, revision, args.at_time)
        result['at_time'] = args.at_time
    if attempt := checked.get("case_attempt"):
        result["latest_case_attempt"] = {key: attempt[key] for key in ("run", "status", "seed")}
    return result


def validate_waveform_evidence(workspace, project, dut, checked, nodeids, entries):
    """Replay each claimed failing-node observation against its supplied checked run."""
    if not isinstance(entries, list) or not nodeids or len(entries) != len(nodeids):
        expected = len(nodeids) if nodeids else 0
        supplied = len(entries) if isinstance(entries, list) else type(entries).__name__
        raise ValueError(f"RTL 定性需要为每个精确失败节点提供 waveform_evidence（失败节点 {expected} 个，"
                         f"证据 {supplied} 条）；请对每个 nodeid 调用 WaveInfo 取样后重试。")
    seen = set()
    fields = {"nodeid", "waveform", "at_time", "signal_groups", "values", "analysis"}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() not in (fields, fields | {'begin_time', 'end_time'}):
            actual = list(entry) if isinstance(entry, dict) else type(entry).__name__
            raise ValueError("每个 waveform_evidence 条目必须包含 nodeid、waveform、at_time、"
                             f"signal_groups、values 和 analysis；窗口需同时填写 begin_time 和 end_time。当前字段为 {actual}，"
                             "请按 WaveInfo 结果补齐或删除多余字段。")
        node, time = entry["nodeid"], entry["at_time"]
        if not isinstance(node, str) or node not in nodeids or node in seen:
            raise ValueError(f"waveform_evidence 必须让每个失败 nodeid 恰好出现一次；"
                             f"当前条目 nodeid={node!r} 未知或重复，已覆盖 {sorted(seen)}。")
        if checked["cases"]["cases"].get(node, {}).get("status") != "FAIL":
            status = checked["cases"]["cases"].get(node, {}).get("status")
            raise ValueError(f"waveform_evidence 只接受实际失败的节点：{node} 的当前状态是 {status!r}，"
                             "不是 FAIL；请改用真实 FAIL 的 nodeid。")
        seen.add(node)
        if not isinstance(entry["analysis"], str) or not entry["analysis"].strip():
            raise ValueError(f"请在 waveform_evidence 的 analysis 中说明 {node} 在观测时间点的根因分析，不能为空。")
        if (type(time) is not int or time < 0 or not isinstance(entry["waveform"], str)
                or not entry["waveform"].strip() or not isinstance(entry["signal_groups"], dict)):
            raise ValueError(f"请为 {node} 提供已记录的 waveform、精确的 signal_groups 和非负整数 at_time；"
                             f"当前 at_time={time!r}、waveform={entry['waveform']!r}、"
                             f"signal_groups 类型={type(entry['signal_groups']).__name__}。")
        groups = SignalGroups.model_validate(entry["signal_groups"], strict=True)
        begin, end = entry.get('begin_time', time), entry.get('end_time', time + 1)
        if type(begin) is not int or type(end) is not int or not 0 <= begin <= time < end:
            raise ValueError(f'{node}：请按实际观察窗口填写 0 <= begin_time <= at_time < end_time。')
        args = WaveArgs(test_case_name=node, waveform=entry["waveform"], signal_groups=groups,
                        begin_time=begin, end_time=end)
        result = _inspect_checked(workspace, project, dut, checked, args)
        observed = next(row['values'] for row in reversed(result['timeline']) if row['time'] <= time)
        if not isinstance(entry["values"], dict) or entry["values"].keys() != observed.keys():
            supplied = (list(entry["values"]) if isinstance(entry["values"], dict)
                        else type(entry["values"]).__name__)
            raise ValueError(f"waveform_evidence 的 values 必须恰好列出 {node} 在 {time} 选中的信号，"
                             f"不能多也不能少；当前提供 {supplied}，期望 {sorted(observed)}。")
        for name, bits in observed.items():
            if entry["values"][name] != bits:
                raise ValueError(f"waveform_evidence 的波形值不一致：{node} 在 {time} 的 {name} "
                                 f"实际为 {bits}，提交的 values 为 {entry['values'][name]!r}；"
                                 "请复制 WaveInfo 返回的精确值。")

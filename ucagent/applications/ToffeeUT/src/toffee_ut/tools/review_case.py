"""The ReviewCase tool for independent CASE review."""
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
import yaml

from ucagent import UCTool

from ..failure_review.diagnosis import replay_wave, review_decisions
from ..waveforms.readers import configured_readers, reader_scope
from ..failure_review.report_documents import parse_review_note, publish_files, review_note_title, validate_case_links
from ..failure_review.waveform_views import stage_waveform, view_urls, waveform_name
from ..simulation.pytest_runner import archived_run
from ..simulation.waveform import Observations, validate_waveform_evidence
from ..workspace.paths import direct_path, local_path, write_once
from ..workspace.write_permissions import require_writable
from ..failure_review.replay_and_rebuild import execute_review, verify_execution
from ..failure_review.review_workspace import case_directory, load_review
from ..checkers.results import exception_failure


class ReviewArgs(BaseModel):
    """Run one scoped review operation."""

    model_config = ConfigDict(extra='forbid')
    action: Literal['reproduce', 'replay_wave', 'record_reproduction', 'fix', 'check_format'] = Field(
        description='Reproduce, inspect the replay, record a checked waveform observation, test a candidate, or check a saved note.')
    timeout: int = Field(default=1200, ge=1, le=3600, description='Timeout budget in seconds for a build or test invocation.')
    nodeid: str | None = Field(default=None, description='Exact selected nodeid for replay_wave, record_reproduction or check_format.')
    wave: dict[str, Any] | None = Field(default=None, description='WaveInfo arguments for replay_wave; omit nodeid, test_case_name and run.')
    markdown: str | None = Field(default=None, min_length=1, max_length=80000,
                                 description='For record_reproduction: complete reproduce.md with the current replay observation and analysis.')
    document: Literal['reproduce', 'fix'] | None = Field(default=None, description='Document type for check_format.')


class ReviewCase(UCTool):
    """Operate on the immutable intake and its isolated baseline/candidate workspaces."""

    name: str = 'ReviewCase'
    budget_category: str = Field(default="execution", exclude=True)
    description: str = ('Reproduce selected failures, inspect a replay with replay_wave and save its focused view with '
                        'record_reproduction, check a saved note, or compile and test candidate RTL after attribution.')
    args_schema: type[BaseModel] = ReviewArgs
    workspace: str
    cfg: Any
    observations: Observations = Field(default_factory=Observations, exclude=True)

    managed_artifacts: dict[str, str] = Field(default_factory=lambda: {
        'review/waveforms': 'Use ReviewCase(action="record_reproduction") for replay observations.'}, exclude=True)

    def _run(self, action, timeout=1200, nodeid=None, document=None, wave=None, markdown=None, run_manager=None):
        """Authorize a fix only after independent per-case review and return real execution outcomes."""
        try:
            args = ReviewArgs(action=action, timeout=timeout, nodeid=nodeid, document=document, wave=wave, markdown=markdown)
            plan = load_review(self.workspace)
            if (wave is not None and action != 'replay_wave') or (markdown is not None) != (action == 'record_reproduction'):
                raise ValueError('wave 仅用于 replay_wave；仅 record_reproduction 需要提供 markdown。')
            if action in ('replay_wave', 'record_reproduction'):
                if nodeid not in plan['nodes']:
                    raise ValueError('请填写本次选定的精确 nodeid。')
                root = Path(self.workspace).resolve()
                execution = verify_execution(root, 'reproduce')
                with reader_scope(configured_readers(self.cfg)):
                    if action == 'replay_wave':
                        return replay_wave(root, plan, nodeid, execution, wave, self.observations)
                    folder = direct_path(local_path(root, case_directory(plan, nodeid)))
                    prose, data = parse_review_note(markdown, folder / 'report.md', plan['dut'], nodeid, 'reproduce')
                    if data.setdefault('replay_run', execution['run']) != execution['run']:
                        raise ValueError('请使用本次复跑的 replay_run。')
                    decision = data['cases'][nodeid]
                    checked = archived_run(root / 'baseline', plan['project'], 'results/' + Path(execution['run']).name)
                    self.observations.expand(decision, checked['record'], nodeid)
                    validate_waveform_evidence(root / 'baseline', plan['project'], plan['dut'], checked,
                                               [nodeid], decision.get('waveform_evidence'))
                sample, = decision['waveform_evidence']
                name = waveform_name(folder.name, Path(sample['waveform']).suffix.lower(), replay=True)
                note = direct_path(folder / 'reproduce.md')
                destination = direct_path(root / 'review/waveforms' / Path(execution['run']).name / folder.name)
                require_writable(root, self.cfg, [note, destination / name, destination / (name + '.json')])
                validate_case_links(prose, {Path(p).name for p in plan['handoff_files'] if (root / p).parent == folder}, 'original.log')
                destination.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=destination) as temp:
                    staged = Path(temp)
                    files, link = stage_waveform(root / 'baseline' / plan['project'], checked['record'], sample['waveform'],
                                                workspace=root, destination=destination, staged=staged, name=name,
                                                node=nodeid, sample=sample, local_link=False)
                    block = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
                    text = f'{prose.rstrip()}\n\n复跑波形：{link}\n\n```yaml\n{block}```\n'
                    with publish_files(staged, destination, files, reuse=True):
                        if not note.exists():
                            write_once(note, text.encode('utf-8'))
                        elif note.read_text(encoding='utf-8') != text:
                            raise ValueError(f'{note} 已有其他内容；请保留原件，不覆盖。')
                        return {'ok': True, 'path': note.relative_to(root).as_posix(),
                                'viewer_urls': view_urls(destination.relative_to(root), files)}
            if args.action == 'check_format':
                if args.nodeid not in plan['nodes'] or args.document is None:
                    raise ValueError('check_format 需要提供选定的精确 nodeid 和文档类型（reproduce 或 fix）。')
                if args.document == 'fix' and plan['mode'] != 'fix':
                    raise ValueError('fix.md 只能在试修模式（mode=fix）下检查。')
                name = case_directory(plan, args.nodeid) + f'/{args.document}.md'
                path = local_path(self.workspace, name)
                report = path.with_name('report.md')
                parse_review_note(path.read_text(encoding='utf-8'), report, plan['dut'], args.nodeid, args.document)
                return {'ok': True, 'nodeid': args.nodeid, 'path': name,
                        'title': review_note_title(report, plan['dut'], args.document)}
            if args.action == 'fix':
                if plan['mode'] != 'fix':
                    raise ValueError('当前工作区是复现模式，未获准编译或应用候选修改。')
                with reader_scope(configured_readers(self.cfg)):
                    rows = review_decisions(self.workspace, plan, verify_execution(self.workspace, 'reproduce'))
                if any(r['verdict'] != 'rtl' for r in rows.values()):
                    raise ValueError('试修前必须让每个选定用例都得到已复现的 RTL 归因；当前仍有用例不是 RTL 结论。')
            return execute_review(self.workspace, args.action, timeout=args.timeout, cancelled=self.is_force_exit,
                                  progress=lambda message: self.stream_queue.put(message))
        except (KeyError, ValueError, OSError, TypeError, yaml.YAMLError) as error:
            phase = 'publish' if action == 'check_format' else 'fix' if action == 'fix' else 'reproduce'
            if action == 'check_format':
                return exception_failure(
                    phase, 'UT_REVIEW_FORMAT', error,
                    '按选定 CASE 的路径和 guide_doc/ut_bug_review.md 的模板修正复核记录，再检查格式；'
                    '不要改动 report.md、原始日志或验收记录。')
            return exception_failure(
                phase, 'UT_REVIEW_EXECUTION', error,
                '核对选定用例、baseline/candidate 输入和尝试日志；保留原始诊断与实际结果，'
                '不要在复现模式改动候选 RTL，也不要在未获准时重编。')

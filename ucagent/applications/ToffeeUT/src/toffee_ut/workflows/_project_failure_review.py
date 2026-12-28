"""Bind in-project CASE selection, tool access and progress to the authorized mode."""

import hashlib
import json
from pathlib import Path

from ucagent import resolve_agent_config

from ..failure_review.project_followup import case_bindings, check_case_start, publication_outputs
from ..failure_review.publication_records import read_publication, select_history
from ..workspace.paths import local_path
from ..workspace.project_setup import check_layout
from ..waveforms.readers import configured_readers, reader_scope
from ..workspace.write_permissions import require_writable


CASE_TOOLS = ('ReadTextFile', 'PathList', 'SearchText', 'FindFiles', 'GetFileInfo', 'ReviewUTCase',
              'CurrentTips', 'RoleInfo', 'Status', 'Detail', 'Check', 'Complete',
              'SetCurrentStageJournal', 'StageJournal', 'Exit')


def supports_case_tools(cfg):
    """Return whether the configured backend can enforce the CASE tool restrictions."""
    return resolve_agent_config(cfg).get_value('agent.backend.key_name') in {'langchain', 'blank', 'opencode'}


def prepare_case_context(cfg, context, *, mode):
    """Apply the workflow's fixed authority and validate only the selected CASE prerequisites."""
    workspace, project, dut = Path(context['WORKSPACE']), context['OUT'], context['DUT']
    authorization = cfg.get_value('runtime_options.ut_authorize_fix', False)
    if type(authorization) is not bool or (mode == 'fix') != authorization:
        raise ValueError('试修需由操作者选 toffee-ut:fix 并设置 ut_authorize_fix=true；review 不接受试修授权。')
    if not supports_case_tools(cfg):
        raise ValueError('此工作流需要只暴露 UCA 工具的后端：LangChain 或 UCA 配置的 OpenCode。')
    timeout = cfg.get_value('runtime_options.ut_timeout', 1200)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError('ut_timeout 必须是 1 到 3600 秒的整数。')
    selectors = cfg.get_value('runtime_options.ut_review_cases', None)
    check_layout(local_path(workspace, project, allow_root=True))
    cases = select_history(workspace, project, dut, selectors)
    accepted = []
    readers = configured_readers(cfg)
    for node, (original, row) in cases.items():
        replay = read_publication(workspace, project, original, row, node, 'reproduce')
        try:
            with reader_scope(readers):
                state = check_case_start(workspace, project, dut, original, row, node, mode, replay)
            if state['availability'] == 'replayable':
                require_writable(workspace, cfg, publication_outputs(workspace, project, original, row, node, mode))
        except (ValueError, OSError) as error:
            raise ValueError(f'{row["path"]}：{error}') from error
        accepted.append(f'- {row["path"]} · `{node}` · `{original["run"]}` · {state["availability"]}')

    bindings = case_bindings(cases)
    cfg.un_freeze()
    cfg.set_value('runtime_options.ut_case_followup', mode)
    cfg.set_value('runtime_options.ut_review_standalone', True)
    cfg.set_value('runtime_options.ut_case_bindings', bindings)
    cfg.set_value('runtime_options.ut_review_session', False)
    cfg.set_value('runtime_options.required_mcp_tools', ['ReviewUTCase', 'Check'])
    cfg.set_value('tools.selected_tools', list(CASE_TOOLS))
    cfg.set_value('tools.mcp_only', True)
    cfg.set_value('manager_tools', [])
    cfg.set_value('skill.use_skill', False)
    scope = hashlib.sha256(json.dumps([project, dut, sorted(bindings)]).encode()).hexdigest()[:24]
    cfg.set_value('vmanager.progress_file', f'toffee-ut-{mode}-{scope}.json')
    cfg.freeze()
    return {'UT_REVIEW_SELECTION': '\n'.join(accepted)}

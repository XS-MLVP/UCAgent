"""Review the original failure and optional candidate in a prepared, isolated workspace."""

from glob import escape as glob_escape

from ucagent import PluginWorkflow

from ..failure_review.review_workspace import case_directory, load_review


def get_workflow(root):
    """Register isolated review against the prepared plan in this workspace."""
    return PluginWorkflow(
        name="bug_review", config_file=root / "workflows/bug_review.yaml",
        guide_doc_paths=(root / "guide_doc",), template_context_factory=prepare_context,
    )


def prepare_context(cfg, context):
    """Bind the workflow to an isolated, operator-prepared review, with mode-specific edit scope."""
    plan = load_review(context['WORKSPACE'])
    if plan['dut'] != context['DUT'] or context['OUT'] != 'review':
        raise ValueError('请选择已准备好的 DUT，并使用 --output review 进入隔离复核。')
    dirs = {node: case_directory(plan, node) for node in plan['nodes']}
    reproductions = [folder + '/reproduce.md' for folder in dirs.values()]
    fixes = [folder + '/fix.md' for folder in dirs.values()] if plan['mode'] == 'fix' else []
    allowed = [*reproductions, *fixes, 'review/waveforms']
    if plan['mode'] == 'fix':
        allowed.extend('candidate/' + name for name in plan['rtl_inputs'])
    cfg.un_freeze()
    cfg.set_value('write_dirs', [glob_escape(p) for p in allowed])
    # The simulator still needs to create run directories outside the file tools' allowlist.
    cfg.set_value('un_write_dirs', ['handoff', 'guide_doc', 'review-plan.json'])
    for stage in cfg.stage:
        if stage.name == 'reproduce_and_diagnose':
            stage.set_value('output_files', reproductions)
        if stage.name == 'rebuild_and_verify_fix':
            stage.skip = plan['mode'] != 'fix'
    cfg.freeze()
    return {'REVIEW_MODE': plan['mode'], 'REVIEW_PROJECT': plan['project'],
            'REVIEW_CASES': '\n'.join(f'{folder} : {node}' for node, folder in dirs.items()),
            'REVIEW_RTL': '\n'.join(plan['rtl_inputs'])}

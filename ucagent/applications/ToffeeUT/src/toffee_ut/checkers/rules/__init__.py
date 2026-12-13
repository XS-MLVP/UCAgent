"""Look up a phase's rule and diagnostics without importing unrelated evidence readers."""

from importlib import import_module

from .phase_catalog import PROJECT_PHASES, WORKFLOW_GUIDANCE


PHASE_FAMILIES = {family: tuple(phases) for family, phases in PROJECT_PHASES.items()}
PHASE_MODULE = {phase: family for family, phases in PHASE_FAMILIES.items() for phase in phases}


def stage_rule(phase):
    """Resolve the named function in its declared family without importing unrelated tools."""
    return getattr(import_module(f'.{PHASE_MODULE[phase]}', __name__), phase)


def phase_guidance(phase):
    """Return the phase's impact and default repair, including for workflow-only stages."""
    if phase in PHASE_MODULE:
        return PROJECT_PHASES[PHASE_MODULE[phase]][phase]
    return WORKFLOW_GUIDANCE.get(phase, (
        '未找到对应的阶段任务，无法按本次工作流验收。', '核对工作流和阶段名称，再选择要检查的阶段。'))

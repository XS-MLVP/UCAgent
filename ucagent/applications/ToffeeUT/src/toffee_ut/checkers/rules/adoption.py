"""Check the task scope, existing assets and proposed handoff of an adopted project."""

from ...workspace.paths import local_path
from ..results import stage
from ...workflows._task_scope import adoption_report_path, stage_catalog, validate_task_selection
from ...workspace.specifications import read_spec


_ADOPTION_ACTIONS = {
    "task": ("按 guide_doc/ut_adoption.md 在接入报告里补齐本次 task、acceptance 和 out_of_scope，"
             "再检查本阶段。"),
    "inventory": ("核对本次任务实际相关且存在的材料并写入 assets，把缺少的前提写入 dependencies，"
                  "再检查本阶段。"),
    "handoff": ("按 guide_doc/ut_adoption.md 修正 selected_stages 和 revalidation，"
                "取得负责人确认后再检查本阶段。"),
}


def _artifact(workspace, project="ut_project", dut=None, cfg=None):
    """Name the handoff to repair for a translated stage failure."""
    return adoption_report_path(project, dut)


def _read_handoff(workspace, project, dut):
    """Read the typed handoff and bind it to the selected project."""
    relative = adoption_report_path(project, dut)
    data = read_spec(local_path(workspace, relative), "task_adoption", dut)
    if data.get("project") != project:
        raise ValueError(f"接入报告的 project 必须写成 {project!r}；请核对 {relative} 绑定的项目，"
                         "以免把其他工程的资料当成这次任务的依据。")
    return data, relative


def _task_scope(data, cfg):
    """Require the current user request and its explicit acceptance/out-of-scope boundary."""
    task = data.get("task")
    if not isinstance(task, str) or not task.strip():
        raise ValueError("接入报告缺少有效的 task；请在 task 中写明本次用户请求，否则无法界定这轮要处理的范围。")
    configured_task = cfg.get_value("runtime_options.ut_task", "") if cfg is not None else ""
    if configured_task and task != configured_task:
        raise ValueError("接入报告中的 task 与 runtime_options.ut_task 不一致；请确认本次委托范围并统一两处内容，"
                         "否则会按旧任务验收。")
    for key in ("acceptance", "out_of_scope"):
        items = data.get(key)
        if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip() for item in items):
            raise ValueError(f"{key} 必须是只含非空字符串的列表；请按 guide_doc/ut_adoption.md "
                             "补齐本阶段的验收条件或范围外说明。")
        if key == "acceptance" and not items:
            raise ValueError("至少写一条针对本次任务的 acceptance；没有验收条件就无法判断这轮何时完成。")
    return task


def _assets(data, workspace, relative):
    """Require only real, relevant workspace files and explain every missing prerequisite."""
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise ValueError("assets 必须是列表；请只登记本次任务实际相关且存在于工作区的材料，"
                         "无法取得的材料写入 dependencies。")
    report = local_path(workspace, relative).resolve()
    seen = set()
    for asset in assets:
        if not isinstance(asset, dict) or asset.get("use") not in {"reuse", "inspect", "repair"}:
            raise ValueError("每个 asset 都需要 path、use（reuse、inspect 或 repair）和 note；"
                             "请按 guide_doc/ut_adoption.md 修正该条目。")
        name = asset.get("path")
        try:
            source = local_path(workspace, name)
        except ValueError as error:
            raise ValueError(f"asset 的 path 必须是工作区内实际存在的相对路径：{name!r}；"
                             f"请改用工作区内的文件，缺失的材料写入 dependencies。（{error}）") from error
        if not source.is_file() or source.resolve() == report or name in seen:
            raise ValueError(f"asset 必须是工作区内唯一存在且不是接入报告本身的文件：{name!r}；"
                             "请核对路径，缺失的材料写入 dependencies。")
        if not isinstance(asset.get("note"), str) or not asset["note"].strip():
            raise ValueError(f"asset 需要说明用途和证据限制：{name!r}；"
                             "请在 note 中写明这次能从中得到什么、不能证明什么。")
        seen.add(name)
    dependencies = data.get("dependencies")
    if not isinstance(dependencies, list) or any(not isinstance(item, str) or not item.strip() for item in dependencies):
        raise ValueError("dependencies 必须是只含非空字符串的列表；没有缺失前提时写 []，有缺失时逐条写明。")
    if not assets and not dependencies:
        raise ValueError("assets 和 dependencies 不能同时为空；请登记本次实际可用的材料，"
                         "或写明缺少哪些前提。")


def _selection(data, task, cfg):
    """Require an explicit, known stage proposal and a bounded revalidation plan."""
    selected = validate_task_selection(task, data.get("selected_stages"), stage_catalog())
    if selected is None:
        raise ValueError("接入报告缺少 selected_stages；请列出本次要执行的主流程阶段，"
                         "不要只写一句总体进度。")
    configured = cfg.get_value("runtime_options.ut_task_stages", None) if cfg is not None else None
    if configured is not None and selected != configured:
        raise ValueError("接入报告提出的 selected_stages 与显式配置的 ut_task_stages 不一致；"
                         "请确认本次阶段范围并统一两处内容，避免执行未获确认的阶段。")
    revalidation = data.get("revalidation")
    if (not isinstance(revalidation, list) or not revalidation
            or any(not isinstance(item, str) or not item.strip() for item in revalidation)):
        raise ValueError("revalidation 必须是非空字符串列表；请写明这次要复验什么，"
                         "或说明为什么不需要新的执行。")


def _accepted(artifact):
    """Return the bounded success note shared by every adoption stage."""
    return {"artifact": artifact,
            "note": "Handoff structure checked; this is not stage completion, execution evidence or hardware PASS."}


@stage("task", "UT_ADOPTION_INVALID", _ADOPTION_ACTIONS["task"], artifact=_artifact)
def adoption_task_scope(workspace, project, dut, cfg=None):
    """Check only the current task, its acceptance conditions and out-of-scope boundary."""
    data, relative = _read_handoff(workspace, project, dut)
    _task_scope(data, cfg)
    return _accepted(relative)


@stage("inventory", "UT_ADOPTION_INVALID", _ADOPTION_ACTIONS["inventory"], artifact=_artifact)
def adoption_related_assets(workspace, project, dut, cfg=None):
    """Check the task scope plus the real assets and missing prerequisites it references."""
    data, relative = _read_handoff(workspace, project, dut)
    _task_scope(data, cfg)
    _assets(data, workspace, relative)
    return _accepted(relative)


@stage("handoff", "UT_ADOPTION_INVALID", _ADOPTION_ACTIONS["handoff"], artifact=_artifact)
def adoption_stage_handoff(workspace, project, dut, cfg=None):
    """Check the complete handoff and its explicit operator-confirmable stage proposal."""
    data, relative = _read_handoff(workspace, project, dut)
    task = _task_scope(data, cfg)
    _assets(data, workspace, relative)
    _selection(data, task, cfg)
    return _accepted(relative)


STAGES = {"task": adoption_task_scope, "inventory": adoption_related_assets,
          "handoff": adoption_stage_handoff}

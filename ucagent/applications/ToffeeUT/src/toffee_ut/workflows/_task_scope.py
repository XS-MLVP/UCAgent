"""Resolve the shared UT stage catalog, selected task scope and adoption report path."""

from pathlib import Path

import yaml


def stage_catalog(stages=None):
    """Read stable stage names and parent relationships from the main workflow."""
    if stages is None:
        path = Path(__file__).with_name("ut.yaml")
        stages = yaml.safe_load(path.read_text())["stage"]
    catalog = {}

    def collect(rows, parent=None):
        """Traverse actual workflow nodes rather than maintaining a skip whitelist."""
        for row in rows:
            name = row["name"]
            if name in catalog:
                raise ValueError(f"主工作流阶段名重复：{name}；请先修正 workflows/ut.yaml，确保阶段名唯一。")
            catalog[name] = {"description": row["desc"], "parent": parent}
            collect(row.get("stage", []), name)

    collect(stages)
    return catalog


def validate_task_selection(task, selected, catalog):
    """Validate an explicit task scope; None retains the complete configured workflow."""
    if not isinstance(task, str):
        raise ValueError("runtime_options.ut_task 必须是字符串，用来说明本次任务。")
    if selected is None:
        return None
    if not task.strip():
        raise ValueError("选择阶段时必须提供非空的 runtime_options.ut_task，否则无法确认这些阶段属于哪次任务。")
    if (not isinstance(selected, list) or not selected
            or any(not isinstance(name, str) or not name.strip() for name in selected)):
        raise ValueError("runtime_options.ut_task_stages 必须是 null，或由阶段名组成的非空列表。")
    if len(selected) != len(set(selected)):
        raise ValueError("runtime_options.ut_task_stages 不能包含重复的阶段名；请去掉重复项。")
    unknown = [name for name in selected if name not in catalog]
    if unknown:
        raise ValueError(f"runtime_options.ut_task_stages 中有未知任务阶段：{unknown[:8]}；请使用 workflows/ut.yaml 中列出的阶段名。")
    return list(selected)


def adoption_report_path(project, dut):
    """Address the one task handoff document for this project and DUT."""
    return (Path(project) / f"docs/reviews/{dut}-adoption.md").as_posix()

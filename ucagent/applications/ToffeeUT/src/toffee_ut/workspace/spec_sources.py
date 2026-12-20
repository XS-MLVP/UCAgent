"""Bind independent specification sources to operator-selected, unchanged input bytes."""

import hashlib
import json
from pathlib import Path
import re

from .launch_inputs import launch_inputs
from .layout import project_layout
from .paths import cached_digest, local_path, write_json
from .project_setup import inspect_inputs, original_documents


class InputChanged(ValueError):
    """Carry the recovery action for a changed startup document or refreshable RTL input."""

    def __init__(self, name, expected, actual, *, document):
        """Identify the stale source and distinguish restarting from refreshing the inventory."""
        self.filename = name
        self.next_action = ("请负责人恢复启动时的原始资料；如要采用新版本，请重新启动任务，再盘点并复审受影响的规格与场景。"
                            if document else "确认 RTL 变更后调用 UTProject(action='inspect') 重新盘点，再复审受影响的来源。")
        super().__init__(f"输入 {name} 的内容已改变：登记 SHA-256 为 {expected}，当前文件为 {actual}。"
                         "旧版本的需求或审阅无法证明当前输入。" + self.next_action)


def check_input_selection(workspace, dut, project, documents=None, rtl_dirs=None, mode=None, *, layout=None,
                          inventory=None):
    """Check current selectors against the inspected file sets, including additions under directories."""
    if inventory is None:
        path = local_path(workspace, (Path(project) / "results/input_inventory.json").as_posix())
        if not path.is_file():
            if documents is None and rtl_dirs is None and not launch_inputs(workspace, dut):
                return
            raise ValueError("当前选择尚未盘点，缺少 results/input_inventory.json。")
        inventory = json.loads(path.read_bytes())
    if not isinstance(inventory, dict):
        raise ValueError("results/input_inventory.json 需要是对象。")
    if layout is None:
        layout = project_layout(workspace, dut, project)
    current = inspect_inputs(workspace, dut, project, documents, rtl_dirs,
                             mode or inventory.get("document_mode", "auto"), layout=layout)
    for key, option in (("documents", "ut_documents"), ("rtl", "ut_rtl_dirs")):
        saved = inventory.get(key)
        if not isinstance(saved, dict):
            raise ValueError(f"results/input_inventory.json 中的 {key} 需要为文件到哈希的映射。")
        if key == "documents":
            saved = original_documents(workspace, layout, saved)
        if saved.keys() != current[key].keys():
            changed = sorted(current[key].keys() ^ saved.keys())
            raise ValueError(f"当前 {option} 输入与已盘点内容不一致，涉及 {len(changed)} 个文件：{changed[:8]}。")
        for name, expected in saved.items():
            if current[key][name] != expected:
                raise InputChanged(name, expected, current[key][name], document=key == "documents")
    if inventory.get("document_mode") != current["document_mode"]:
        raise ValueError(f"当前 ut_document_mode={current['document_mode']} 与已盘点资料模式不一致。")


def capture_source_documents(workspace, dut, project, documents=None, *, inventory=None):
    """Bind independent inputs to their discovery hashes, excluding maintained contracts and RTL aliases."""
    layout = project_layout(workspace, dut, project)
    maintained = {(layout["root"] / name).resolve() for name in
                  (*layout["design_specs"], layout["verification_spec"])}
    if inventory is None:
        inventory = inspect_inputs(workspace, dut, project, documents,
                                   rtl_dirs=None if launch_inputs(workspace, dut) else [], layout=layout)
    sources = {}
    for relative, identity in inventory["documents"].items():
        source = local_path(workspace, relative).resolve()
        if source in maintained or source.suffix.lower() in {".v", ".sv", ".vh", ".svh", ".scala", ".fir"}:
            continue
        sources[source.relative_to(Path(workspace).resolve()).as_posix()] = identity
    return sources


def source_record_path(workspace, dut, project):
    """Give each DUT/project its own evidence identity, including project-root adoption."""
    root = local_path(workspace, project, allow_root=True)
    relative = root.relative_to(Path(workspace).resolve()).as_posix()
    identity = hashlib.sha256(json.dumps([dut, relative]).encode()).hexdigest()
    return local_path(workspace, f".ucagent/toffee_ut_sources/{identity}.json"), relative


def record_source_documents(workspace, dut, project, documents, *, pdf_text=None):
    """Persist only the captured inputs; inspect cannot promote newly written documents."""
    for relative, expected in documents.items():
        actual = cached_digest(local_path(workspace, relative))
        if actual != expected:
            raise InputChanged(relative, expected, actual, document=True)
    path, relative = source_record_path(workspace, dut, project)
    record = {"kind": "toffee-ut-input-sources", "dut": dut, "project": relative, "documents": documents}
    if pdf_text:
        record["pdf_text"] = pdf_text
    write_json(path, record)


def confirmed_source_documents(workspace, dut, project):
    """Validate the source record rather than trusting model-writable inventory or URLs."""
    path, relative = source_record_path(workspace, dut, project)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        valid = (record["kind"] == "toffee-ut-input-sources" and record["dut"] == dut
                 and record["project"] == relative and isinstance(record["documents"], dict)
                 and all(name and isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)
                         for name, value in record['documents'].items()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise ValueError(
            f"独立输入凭据缺失或无效：{path}（dut={dut!r}、project={relative!r}）不存在、身份不匹配或格式错误。"
            "没有这份凭据，就无法证明需求来自任务启动时采集的原始资料。"
            "请先调用 UTProject(action='inspect') 重新采集，再确认需求。")
    return record["documents"]

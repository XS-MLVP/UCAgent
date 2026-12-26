"""Data-only contracts shared by Builder and the generated standalone validators."""

from pathlib import Path
import re
from typing import Any

import yaml


# Master owns these top-level directories. A portable installer has no framework dependency.
TASK_DIRECTORY = re.compile(r"task-[1-9][0-9]*@")

MAIN_SPEC = ".workflow/config_specs/main.yaml"
RUNTIME_FIELDS = frozenset({"applications", "template_overwrite", "common", "tools", "template",
                            "write_dirs", "un_write_dirs", "mission", "stage"})
REQUIRED_FIELDS = ("applications", "template_overwrite", "common", "tools", "mission", "stage")


def fields(data, allowed, location):
    """Require an object containing only keys declared for this document role."""
    if not isinstance(data, dict):
        raise ValueError(f"{location} must be a mapping")
    if extra := set(data) - allowed:
        raise ValueError(f"{location} has unknown fields: {', '.join(sorted(map(str, extra)))}")


def registrations(tools):
    """Return validated tool records without converting or dropping entries."""
    fields(tools, {"GeneratedTools", "ignore_tools", "selected_tools", "mcp_only"}, "tools")
    for field in ("selected_tools", "ignore_tools"):
        names = tools.get(field, [])
        if not isinstance(names, list) or any(not isinstance(n, str) or not n.strip() for n in names):
            raise ValueError(f"tools.{field} must be a list of names")
    if type(tools.get("mcp_only", False)) is not bool:
        raise ValueError("tools.mcp_only must be a boolean")
    records = tools.get("GeneratedTools", [])
    if not isinstance(records, list):
        raise ValueError("tools.GeneratedTools must be a list")
    seen = set()
    for i, record in enumerate(records):
        location = f"tools.GeneratedTools[{i}]"
        fields(record, {"name", "file", "spec", "enabled"}, location)
        for field in ("name", "file", "spec"):
            value = record.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{location}.{field} must be a nonempty string")
            if field != "name" and (Path(value).is_absolute() or ".." in Path(value).parts
                                    or value != Path(value).as_posix() or "\\" in value):
                raise ValueError(f"{location}.{field} must stay inside the workflow")
        if record["name"] in seen or type(record.get("enabled", True)) is not bool:
            raise ValueError(f"{location} requires a unique name and boolean enabled flag")
        seen.add(record["name"])
    return records


def registered_specs(root, tools):
    """Resolve enabled sources and specs from the selected mode without scanning unrelated files."""
    root = Path(root).resolve()
    specs = []
    for record in registrations(tools):
        if not record.get("enabled", True):
            continue
        for field in ("spec", "file"):
            target = root / record[field]
            if target.resolve() != target or not target.is_file():
                raise ValueError(f"Expected a regular workflow file at {record[field]}")
        path = root / record["spec"]
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        entry = spec.get("entry") if isinstance(spec, dict) else None
        if (not isinstance(entry, dict) or spec.get("name") != record["name"]
                or entry.get("file") != record["file"] or not record["file"].endswith(".py")
                or not all(part.isidentifier() for part in Path(record["file"]).with_suffix("").parts)
                or not isinstance(entry.get("class_name"), str) or not entry["class_name"].isidentifier()):
            raise ValueError(f"Tool registration does not match its name and Python entry in {record['spec']}")
        specs.append({**spec, "_spec_path": record["spec"]})
    return specs


def same_contract(left, right):
    """Compare JSON-like data without conflating boolean, integer and floating-point values."""
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(same_contract(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same_contract(v, right[k]) for k, v in left.items())
    return left == right


def required_inputs(contract):
    """Resolve only explicit file and directory declarations relative to one input root."""
    items = contract.get("required_input") if isinstance(contract, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError("runtime_contract.required_input must be a nonempty list")
    result = []
    seen = set()
    for i, item in enumerate(items):
        location = f"runtime_contract.required_input[{i}]"
        fields(item, {"path", "type", "example_content", "description"}, location)
        name, kind, content = item.get("path"), item.get("type"), item.get("example_content", "")
        if (not isinstance(name, str) or not name.strip() or name != name.strip() or name == "."
                or Path(name).is_absolute() or ".." in Path(name).parts or name != Path(name).as_posix()
                or any(char in name for char in "\\\x00\n\r{}<>") or name in seen):
            raise ValueError(f"{location}.path must be a unique relative input path")
        if kind not in ("file", "directory") or not isinstance(content, str):
            raise ValueError(f"{location} requires type file or directory and textual example_content")
        seen.add(name)
        result.append((name, kind, content))
    return result


def example_manifest(data):
    """Parse explicit example declarations without inferring missing paths or input kinds."""
    fields(data, {"source_dir", "target_dir", "copy_mode", "required_input", "resource_paths"}, "example manifest")
    if data.get("copy_mode") != "copy_tree" or data.get("target_dir") != "input/example":
        raise ValueError("The example manifest requires copy_mode=copy_tree and target_dir=input/example")
    source = data.get("source_dir")
    if (not isinstance(source, str) or not source.strip() or Path(source).is_absolute()
            or ".." in Path(source).parts or Path(source).as_posix() == "."):
        raise ValueError("source_dir must identify a workspace-relative input directory")
    paths = data.get("resource_paths", [])
    if not isinstance(paths, list):
        raise ValueError("resource_paths must be a list")
    resources = {}
    for index, record in enumerate(paths):
        location = f"resource_paths[{index}]"
        fields(record, {"declared_path", "source_path"}, location)
        declared, rel = record.get("declared_path"), record.get("source_path")
        if (not isinstance(declared, str) or not declared.strip() or declared in resources
                or not isinstance(rel, str) or not rel.strip() or Path(rel).is_absolute()
                or ".." in Path(rel).parts or rel != Path(rel).as_posix() or rel == "."):
            raise ValueError(f"{location} requires a unique declared_path and a relative source_path")
        resources[declared] = rel
    return source, required_inputs(data), resources


def input_types(spec):
    """Return authoritative path types for the selected workflow's declared inputs."""
    contract = (spec or {}).get("runtime_contract", {})
    if not isinstance(contract, dict):
        raise ValueError("runtime_contract must be a mapping")
    if "required_input" not in contract:
        return {}
    return {"input/{DUT}/" + path: kind for path, kind, _ in required_inputs(contract)}


def concrete_file(value, types):
    """Honor declared file kinds before considering the conventional artifact suffix."""
    if not isinstance(value, str) or not value.strip() or value.endswith("/"):
        return False
    key = value.removeprefix("./")
    if key in types:
        return types[key] == "file"
    name = Path(key).name
    return bool(name and (Path(name).suffix or name in {"Makefile", "Dockerfile", "requirements"}))


def stage_order(stages, planned):
    """A mode selects a subsequence of the central workflow in its original order."""
    names = [stage["name"] for stage in stages]
    return names == [name for name in planned if name in names]


def runtime_shape(data):
    """Verify the generated YAML workflow before inspecting its artifacts."""
    fields(data, RUNTIME_FIELDS, "runtime configuration")
    missing = [key for key in REQUIRED_FIELDS if key not in data]
    if missing:
        raise ValueError(f"Missing required runtime fields: {', '.join(missing)}")
    if data["applications"] != []:
        raise ValueError("Generated YAML tasks declare their stages directly and require applications: []")
    for key in ("template_overwrite", "common", "mission"):
        if not isinstance(data[key], dict):
            raise ValueError(f"{key} must be a mapping")
    registrations(data["tools"])
    if not isinstance(data["stage"], list) or not data["stage"]:
        raise ValueError("stage must be a nonempty list")
    names = set()
    for index, stage in enumerate(data["stage"]):
        location = f"stage[{index}]"
        fields(stage, {"name", "desc", "task", "reference_files", "output_files", "checker",
                       "skill_list", "force_use_skill", "skip", "ignore", "need_human_check",
                       "need_pass_llm_suggestion", "need_fail_llm_suggestion", "pre_cmds", "post_cmds"}, location)
        if (any(not isinstance(stage.get(k), str) or not stage[k].strip() for k in ("name", "desc"))
                or not isinstance(stage.get("task"), list)):
            raise ValueError(f"{location} requires name, desc and a task list")
        if stage["name"] in names:
            raise ValueError(f"{location}.name must be unique")
        names.add(stage["name"])
        for key in ("reference_files", "output_files", "skill_list"):
            items = stage.get(key, [])
            if not isinstance(items, list) or any(not isinstance(x, str) or not x.strip() for x in items):
                raise ValueError(f"{location}.{key} must be a list of strings")
        for flag in ("skip", "ignore", "force_use_skill", "need_human_check",
                     "need_pass_llm_suggestion", "need_fail_llm_suggestion"):
            if flag in ("need_pass_llm_suggestion", "need_fail_llm_suggestion") and stage.get(flag) is None:
                continue
            if flag in stage and type(stage[flag]) is not bool:
                raise ValueError(f"{location}.{flag} must be a boolean")
        bindings = stage.get("checker", [])
        if not isinstance(bindings, list):
            raise ValueError(f"{location}.checker must be a list")
        for position, binding in enumerate(bindings):
            key = f"{location}.checker[{position}]"
            fields(binding, {"name", "clss", "args", "extra_args"}, key)
            if (any(not isinstance(binding.get(k), str) or not binding[k].strip() for k in ("name", "clss"))
                    or any(not isinstance(binding.get(k, {}), dict) for k in ("args", "extra_args"))):
                raise ValueError(f"{key} requires name, clss and argument mappings")


class ConfigGenerationError(RuntimeError):
    """The central plan cannot produce a valid executable workflow."""


def file_contract_errors(paths, field, types):
    """Use the input declarations for file references, including extensionless files."""
    if not isinstance(paths, list):
        return [f"{field} must be a list"]
    return [repr(value) for value in paths if not concrete_file(value, types)]


def planned_stages(workflow_spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Compile declarations to ordered, fully resolved runtime checker bindings."""
    if not isinstance(workflow_spec, dict):
        raise ConfigGenerationError("CONFIG-GEN-SPEC-018: workflow_spec must be a mapping")
    try:
        types = input_types(workflow_spec)
    except ValueError as exc:
        raise ConfigGenerationError(f"CONFIG-GEN-SPEC-018: {exc}") from exc
    checker_defs = workflow_spec.get("checkers")
    stage_defs = workflow_spec.get("stages")
    if not isinstance(checker_defs, list) or not checker_defs or not isinstance(stage_defs, list) or not stage_defs:
        raise ConfigGenerationError(
            "CONFIG-GEN-SPEC-018: workflow_spec must contain non-empty checkers and stages plans"
        )
    checkers: dict[str, dict[str, Any]] = {}
    for item in checker_defs:
        entry = item.get("entry") if isinstance(item, dict) else None
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(entry, dict)
            or not isinstance(entry.get("file"), str)
            or not isinstance(entry.get("class_name"), str)
            or not item["name"].strip() or not entry["class_name"].isidentifier()
            or not entry["file"].startswith("checkers/") or not entry["file"].endswith(".py")
            or not all(part.isidentifier() for part in Path(entry["file"]).with_suffix("").parts)
            or entry.get("method", "do_check") != "do_check"
        ):
            raise ConfigGenerationError("CONFIG-GEN-SPEC-018: invalid central checker definition")
        if item["name"] in checkers:
            raise ConfigGenerationError("CONFIG-GEN-SPEC-018: duplicate central checker")
        checkers[item["name"]] = item
    planned: dict[str, dict[str, Any]] = {}
    for item in stage_defs:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ConfigGenerationError("CONFIG-GEN-SPEC-018: invalid planned stage definition")
        if item["name"] in planned:
            raise ConfigGenerationError("CONFIG-GEN-SPEC-018: duplicate central stage")
        for key in ("reference_files", "output_files", "checker"):
            if not isinstance(item.get(key), list):
                raise ConfigGenerationError(f"CONFIG-GEN-SPEC-018: planned stage {item['name']} missing {key}")
        invalid_files = (
            file_contract_errors(item["reference_files"], "reference_files", types)
            + file_contract_errors(item["output_files"], "output_files", types)
        )
        if invalid_files:
            raise ConfigGenerationError(
                "CONFIG-GEN-SPEC-018: planned stage contracts must use concrete files, "
                f"never directories: {item['name']}={invalid_files[:5]}"
            )
        if not item["checker"]:
            raise ConfigGenerationError(f"CONFIG-GEN-SPEC-018: planned stage {item['name']} requires a checker")
        resolved_checkers = []
        for binding in item["checker"]:
            name = binding.get("name") if isinstance(binding, dict) else None
            if (not isinstance(name, str) or name not in checkers or set(binding) - {"name", "args", "extra_args"}
                    or not isinstance(binding.get("args", {}), dict)
                    or not isinstance(binding.get("extra_args", {}), dict)):
                raise ConfigGenerationError(
                    f"CONFIG-GEN-SPEC-018: planned stage {item['name']} has invalid checker binding"
                )
            entry = checkers[name]["entry"]
            module = Path(entry["file"]).with_suffix("").as_posix().replace("/", ".")
            resolved_checkers.append(
                {
                    "name": name,
                    "clss": f"{module}.{entry['class_name']}",
                    "args": binding.get("args", {}),
                    **({"extra_args": binding["extra_args"]} if "extra_args" in binding else {}),
                }
            )
        planned[item["name"]] = {
            "reference_files": item["reference_files"],
            "output_files": item["output_files"],
            "checker": resolved_checkers,
        }
    return planned


def validate_bindings(config, workflow_spec):
    """Compare the exact ordered bindings and file contracts against the declared plan."""
    planned = planned_stages(workflow_spec)
    if not stage_order(config["stage"], planned):
        raise ConfigGenerationError("Configuration stages must follow the central plan in order")
    for index, stage in enumerate(config["stage"]):
        for field, expected in planned[stage["name"]].items():
            if not same_contract(stage.get(field), expected):
                raise ConfigGenerationError(f"stage[{index}].{field} differs from the central plan")


def completed_progress(state):
    """Require a named, consistently ordered plan and at least one completed business stage."""
    stages = state.get("stages_info")
    if (state.get("all_completed") is not True or not isinstance(stages, dict) or not stages
            or not isinstance(state.get("generation"), str) or not state["generation"]
            or set(stages) != {str(i) for i in range(len(stages))}):
        return False
    completed = False
    for item in stages.values():
        if (not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]
                or type(item.get("is_completed")) is not bool or type(item.get("is_skipped")) is not bool):
            return False
        if not item["is_skipped"]:
            if not item["is_completed"]:
                return False
            completed = True
    return completed

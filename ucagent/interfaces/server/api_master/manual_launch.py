"""Adapt explicit Web launch forms to the shared task queue."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import os
import shlex
from pathlib import Path, PurePosixPath
import shutil
import uuid

import yaml

from ucagent.core.task.catalog import WorkflowCatalog
from ucagent.core.task.contracts import StrictContract
from ucagent.core.task.launch import (
    ExecutionOptions, SingleLaunchOptions, TaskLaunchOptions, normalize_launch_mode,
)
from ucagent.core.task.profiles import ManagementPolicy, WorkflowLaunchProfile, WorkflowLaunchSettings
from ucagent.interfaces.server.api_master.common import _plain_config_value, validate_task_arguments
from ucagent.runtime.task_contracts import WorkflowSelection
from ucagent.util.config import flatten_config_values
from ucagent.runtime.management.settings import child_choices, effective_settings, resolve_child_settings


LAUNCH_TEXT_FIELDS = {
    "source_digest", "source_root", "source_path", "upload_id", "dut_name", "task_name", "agent_mode", "workflow",
    "launch_profile", "launch_mode", "config", "backend", "master", "output", "workspace_base",
}
LAUNCH_JSON_FIELDS = {
    "source_files": list, "source_categories": dict, "launch_options": dict, "env": dict,
    "workflow_settings": dict, "preparation": dict, "inputs": dict, "input_bundles": dict,
}


FORM_OPTIONS = frozenset(TaskLaunchOptions.__annotations__)


def task_preferences(cfg, role):
    """Expose only task switches and short source names to the Launch preview."""
    from ucagent.core.agent.settings import scope_path
    execution = scope_path(role) + ".execution."
    paths = {"use_skill": "skill.enabled", "enable_context_manage_tools": "tools.context_management",
             "loop": execution + "loop",
             "exit_on_completion": execution + "exit_on_completion"}
    if role == "single":
        paths.update(force_todo="single.direct.force_todo", use_todo_tools="single.direct.use_todo_tools")
    origins = cfg.__dict__.get("_config_sources", {})
    return {key: {"value": cfg.get_value(path, False),
                  "source": Path(origins.get(path, "schema default")).name}
            for key, path in paths.items()}


def launch_defaults(cfg, target):
    """Project only non-secret values needed by the untouched child controls."""
    from ucagent.core.agent.settings import DirectSettings, launch_settings

    role = target["agent_role"]
    defaults = {
        **{key: item["value"] for key, item in task_preferences(cfg, role).items()},
        **child_choices(cfg),
        "config": target.get("config"),
        "embed_tools": launch_settings(cfg).embed_tools,
        "extra_skill_path": cfg.get_value("skill.extra_path"),
    }
    if role == "single":
        defaults["interaction_mode"] = cfg.get_value("single.direct.interaction_mode", DirectSettings().interaction_mode)
    return defaults


def launch_summary(request):
    """Rebuild a Web receipt from admitted metadata without rereading a mutable or consumed source."""
    submitted = request.get("submission_request", request)
    manifest = request.get("source_manifest", {})
    categories = submitted.get("source_categories", {})
    effective = request.get("effective_settings", {})
    return {
        "backend": effective.get("backend"),
        "output": effective.get("output"),
        "config": submitted.get("source_config") or submitted.get("config"),
        "files": [{"path": path, "name": PurePosixPath(path).name, "category": categories.get(path),
                   "size": manifest.get(path, {}).get("size")} for path in submitted.get("source_files", [])],
    }


class ManualOptions(StrictContract):
    """Use the same command types for advanced form fields and operator defaults."""
    launch_options: TaskLaunchOptions


def json_field(fields, name):
    """Decode a form value or validate a structured field from a JSON request."""
    kind = LAUNCH_JSON_FIELDS[name]
    if name not in fields:
        return kind()
    value = fields[name]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as error:
            raise ValueError(f"{name} contains invalid JSON: {error.msg}") from error
    if not isinstance(value, kind):
        expected = "an array" if kind is list else "an object"
        raise ValueError(f"{name} must be {expected} in JSON")
    return value


class ManualLaunchMixin:
    """Translate sources and operator settings without allocating task identities."""

    def _manual_launch_definitions(self):
        """Expose workflow declarations and configured Multi launch profiles."""
        catalog = WorkflowCatalog(self.cfg)
        management = ManagementPolicy.from_config(self.cfg)
        presets = WorkflowLaunchSettings.from_config(self.cfg, management)
        profiles = {name: profile.model_dump(exclude_unset=True) for name, profile in presets.profiles.items()}
        workflows = [{"workflow": entry.ref, "purpose": entry.workflow.purpose,
                      "inputs": dict(entry.workflow.inputs),
                      "optional_inputs": dict(entry.workflow.optional_inputs),
                      "input_bundles": dict(entry.workflow.input_bundles), "unavailable": entry.unavailable,
                      "source_categories": {**entry.workflow.source_categories, "config": "Config", "misc": "Other Source"},
                      "source_suffixes": entry.workflow.source_suffixes,
                      "required_source_categories": entry.workflow.required_source_categories,
                      "preparation_schema": (entry.workflow.preparation_schema.model_json_schema()
                                             if entry.workflow.preparation_schema else None),
                      "launch_source_help": entry.workflow.launch_source_help, "resume_blocker": entry.workflow.resume_blocker}
                     for entry in catalog.entries.values() if entry.workflow.manual_launch]
        return catalog, workflows, profiles

    def _manual_default_config(self, profile_config=None, workflow=None):
        from ucagent.core.configuration.sources import task_file
        return task_file(self.cfg, workflow, profile_config)

    def _manual_launch_source(self, fields):
        """Resolve a selected DUT directory from an allowed source root."""
        root = self._get_launch_root(fields.get("source_root", ""))
        if not fields.get("source_path") and root["path"] == str(Path(__file__).resolve().parents[4] / "examples"):
            raise ValueError("Choose a DUT directory under examples")
        source = Path(self._safe_under_root(root["path"], fields.get("source_path", ""))).resolve(strict=True)
        if not source.is_dir():
            raise ValueError("Select a DUT source directory")
        upload = fields.get("upload_id")
        uploads = Path(self.workspace) / ".ucagent/manual_launch_uploads"
        if source.is_relative_to(uploads) or upload:
            if (source.parent != uploads or source.name != upload or root["path"] != str(source)
                    or not root["id"].startswith("upload-")):
                raise ValueError("Upload and source do not match. Select the original upload again.")
        return source

    def _manual_source_files(self, fields, source, workflow):
        """Validate every selected file against the chosen DUT directory."""
        files = json_field(fields, "source_files")
        if not files or any(not isinstance(item, str) for item in files):
            raise ValueError("Select at least one DUT source file")
        selected = []
        for item in files:
            path = PurePosixPath(item)
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise ValueError(f"Invalid selected source file: {item}")
            candidate = source / Path(*path.parts)
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(source) or candidate.is_symlink() or not resolved.is_file():
                raise ValueError(f"Selected source file is not a regular file: {item}")
            selected.append(path.as_posix())
        if len(set(selected)) != len(selected):
            raise ValueError("Selected source files contain duplicates")
        categories = json_field(fields, "source_categories")
        if set(categories) != set(selected):
            raise ValueError("Every selected DUT file must have a category")
        if any(not isinstance(value, str) or value not in {*workflow.source_categories, "config", "misc"}
               for value in categories.values()):
            raise ValueError(f"Invalid file category for {workflow.name}. {workflow.launch_source_help}")
        return selected, categories

    def _manual_upload_files(self, files):
        """Store browser uploads in an isolated source directory for one launch."""
        token = uuid.uuid4().hex
        source = Path(self.workspace) / ".ucagent" / "manual_launch_uploads" / token
        if source.resolve() != source:
            raise ValueError("The upload directory must be inside Master storage without symlinks")
        source.mkdir(parents=True, exist_ok=False)
        names = set()
        try:
            for upload in files:
                name = Path(upload.filename or "").name
                if name in {"", ".", ".."} or name in names:
                    raise ValueError("Uploaded files must have unique file names")
                names.add(name)
                with (source / name).open("xb") as destination:
                    shutil.copyfileobj(upload.file, destination)
            if not names:
                raise ValueError("Select at least one file to upload")
        except Exception:
            self.management.release_upload(token, str(source), "incomplete upload")
            raise
        root = {"id": "upload-" + uuid.uuid4().hex, "name": token, "path": str(source)}
        with self.management.admission_lock:
            self._launch_uploads[root["id"]] = root
        return {"root": root, "files": [{"name": name, "path": name, "size": (source / name).stat().st_size}
                                         for name in sorted(names)], "upload_id": token}

    def _manual_apply_yaml(self, root_id, path):
        """Read launch settings and categorized file references from a server YAML file."""
        root = self._get_launch_root(root_id)
        yaml_file = Path(self._safe_under_root(root["path"], path)).resolve(strict=True)
        if yaml_file.suffix.lower() not in {".yaml", ".yml"} or not yaml_file.is_file():
            raise ValueError("Select a .yaml or .yml launch configuration")
        try:
            data = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            raise ValueError(f"Invalid launch YAML: {error}") from error
        if not isinstance(data, dict):
            raise ValueError("Launch YAML root must be a mapping")
        names = {"task_name", "dut", "config", "backend", "output", "launch_mode", "workspace_base",
                 "master", "workflow", "agent_mode", "launch_profile"}
        mappings = {"workflow_settings", "preparation", "inputs", "input_bundles"}
        fields = {}
        for name, value in data.items():
            if name == "files":
                continue
            if name in names:
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"Launch YAML {name} must be a non-empty string")
                fields["dut_name" if name == "dut" else name] = value.strip()
            elif name in mappings:
                if not isinstance(value, dict):
                    raise ValueError(f"Launch YAML {name} must be a mapping")
                try:
                    fields[name] = json.dumps(value, allow_nan=False)
                except (TypeError, ValueError) as error:
                    raise ValueError(f"Launch YAML {name} must contain JSON values") from error
            else:
                raise ValueError(f"Unknown Launch YAML field: {name}. Use dut for the module and files for inputs.")
        if fields.get("agent_mode", "single") not in {"single", "multi"}:
            raise ValueError("Launch YAML agent_mode must be single or multi")
        if fields.get("agent_mode") == "single" and "launch_profile" in fields:
            raise ValueError("A launch_profile requires Multi mode")
        if "launch_mode" in fields:
            fields["launch_mode"] = normalize_launch_mode(fields["launch_mode"])
            if fields["launch_mode"] not in self._enabled_launch_modes():
                raise ValueError(f"Launch mode {fields['launch_mode']!r} is not enabled")
        if fields.get("agent_mode") == "multi" and fields.get("launch_mode", "process") != "process":
            raise ValueError("Multi requires the process executor")
        _, workflows, profiles = self._manual_launch_definitions()
        if "launch_profile" in fields and fields["launch_profile"] not in profiles:
            raise ValueError(f"Unknown Multi launch profile: {fields['launch_profile']}")
        choices = [item for item in workflows if not fields.get("workflow") or item["workflow"] == fields["workflow"]]
        if "workflow" in fields and (not choices or choices[0]["unavailable"]):
            raise ValueError(f"Workflow unavailable in Launch: {fields['workflow']}")
        buckets = {key: [] for item in choices for key in item["source_categories"]}
        file_map = data.get("files", {})
        if not isinstance(file_map, dict):
            raise ValueError("Launch YAML files must map workflow categories to paths")
        for category, values in file_map.items():
            target = "main_verilog" if category == "main_rtl" else category
            if target not in buckets:
                raise ValueError(f"Unknown Launch file category: {category}")
            buckets[target].extend(values if isinstance(values, list) else [values])
        root_path = Path(root["path"]).resolve()
        yaml_dir = yaml_file.parent
        config_ref = fields.get("config")
        if config_ref:
            buckets["config"].append(config_ref)
        resolved = {}
        for category, paths in buckets.items():
            for raw in paths:
                if not isinstance(raw, str) or not raw.strip():
                    raise ValueError("YAML file references must be non-empty paths")
                candidate = (yaml_dir / raw).resolve()
                if not candidate.is_relative_to(root_path):
                    raise ValueError(f"YAML file reference must stay within the selected source root: {raw}")
                if not candidate.is_file():
                    raise ValueError(f"YAML referenced file does not exist: {raw}")
                if resolved.setdefault(candidate, category) != category:
                    raise ValueError(f"Conflicting categories for YAML input: {raw}")
        source_dir = Path(os.path.commonpath([yaml_dir, *(path.parent for path in resolved)]))
        categories = {path.relative_to(source_dir).as_posix(): category for path, category in resolved.items()}
        if config_ref:
            fields["config"] = (yaml_dir / config_ref).resolve().relative_to(source_dir).as_posix()
            if categories[fields["config"]] != "config":
                raise ValueError("The launch configuration must be categorized as config")
        relative = source_dir.relative_to(root_path).as_posix()
        return {"source_path": "" if relative == "." else relative, "fields": fields,
                "source_files": list(categories), "source_categories": categories}

    def _manual_launch_target(self, fields, *, require_source):
        """Bind the child workflow, execution scope and configuration for the current form."""
        for key, value in fields.items():
            if key in LAUNCH_JSON_FIELDS:
                continue
            if key not in LAUNCH_TEXT_FIELDS:
                raise ValueError(f"Unknown Launch field: {key}")
            if not isinstance(value, str):
                raise ValueError(f"{key} must be a string")
        mode = fields.get("agent_mode")
        selection = WorkflowSelection(mode)
        catalog, _, profiles = self._manual_launch_definitions()
        entry = catalog.resolve(fields.get("workflow", ""))
        if not entry.workflow.manual_launch:
            raise ValueError(f"{entry.ref} cannot create a task in Launch. Use the workflow's dedicated CLI entry point.")
        req = selection.task_fields()
        for name in ("output", "dut_name"):
            if fields.get(name, "").strip():
                req[name] = fields[name].strip()
        if mode == "multi":
            name = fields.get("launch_profile", "standard")
            if name not in profiles:
                raise ValueError(f"Unknown Multi launch profile: {name}")
            req.update(launch_profile=name, profile=copy.deepcopy(profiles[name]))
        config = fields.get("config", "").strip()
        if require_source or config:
            source = self._manual_launch_source(fields)
            req["source_workspace"] = str(source)
            if fields.get("upload_id"):
                req["upload_root"] = fields["source_root"]
            req["source_files"], req["source_categories"] = self._manual_source_files(fields, source, entry.workflow)
        if config:
            path = Path(config)
            candidate = (source / path).resolve(strict=True)
            if candidate.is_relative_to(source):
                relative = candidate.relative_to(source).as_posix()
                if req["source_categories"].get(relative) != "config":
                    raise ValueError("Select the launch configuration as a Config file")
                req["source_config"] = relative
            else:
                roots = [root["path"] for root in self._launch_roots if candidate.is_relative_to(root["path"])]
                if not path.is_absolute() or not candidate.is_file() or not roots:
                    raise ValueError("Select a configuration within an allowed browse root")
                req["config_root"] = max(roots, key=len)
            if candidate.suffix.lower() not in {".yaml", ".yml"}:
                raise ValueError("Select a .yaml or .yml launch configuration")
            req["config"] = str(candidate)
        else:
            req["config"] = self._manual_default_config(req.get("profile", {}).get("config"), entry.ref)
        if req["config"] and "profile" in req:
            req["profile"]["config"] = req["config"]
        return catalog, entry, req

    def _manual_child_settings(self, catalog, entry, req):
        """Use the same read-only workflow resolver as terminal and Global submissions."""
        environment = self._launch_environment(req)
        if req.get("submission_source") == "web":
            required = [key.strip() for key in self.cfg.get_value("deployment.default_env", []) if isinstance(key, str)]
            missing = [key for key in required if not environment.get(key, "").strip()]
            if missing:
                raise ValueError("Set the required environment variables: " + ", ".join(missing))
        child = dict(req, managed_defaults=_plain_config_value(self.cfg.get_value("management.task_defaults", {})))
        result = resolve_child_settings(self.workspace, catalog.plugins, entry, child, environment)
        if "source_config_files" in child:
            req["source_config_files"] = child["source_config_files"]
        return result

    def _manual_launch_request(self, fields, *, submission=None, preferences=None):
        """Adapt form choices for both command preview and task submission."""
        catalog, entry, target = self._manual_launch_target(fields, require_source=True)
        dut = fields.get("dut_name", "").strip()
        task_name = fields.get("task_name", "").strip() or None
        advanced = json_field(fields, "launch_options")
        if set(advanced) - FORM_OPTIONS:
            raise ValueError(f"Unknown launch options: {sorted(set(advanced) - FORM_OPTIONS)}")
        ManualOptions(launch_options=advanced)
        validate_task_arguments(advanced.get("extra_args", []))
        submission = submission or uuid.uuid4().hex
        req = {**advanced, **target, "submission_source": "web",
            "workflow": entry.ref, "applications": [entry.ref], "application_sources": [entry.owner.selector],
            "dut_name": dut, "task_name": task_name, "instruction": f"{entry.workflow.purpose} DUT {dut}.",
            "inputs": json_field(fields, "inputs"), "input_bundles": json_field(fields, "input_bundles"),
            "preparation": json_field(fields, "preparation"),
            "env": dict(json_field(fields, "env")), "submission_key": submission,
            "use_zip_workspace": False}
        if "launch_mode" in fields:
            req["launch_mode"] = fields["launch_mode"]
        elif req["agent_role"] == "super":
            req["launch_mode"] = "process"
        if fields.get("source_digest"):
            req["source_digest"] = fields["source_digest"]
        for name in ("backend", "master", "workspace_base"):
            if fields.get(name, "").strip():
                req[name] = fields[name].strip()
        settings = flatten_config_values(WorkflowLaunchProfile(task=json_field(fields, "workflow_settings")).task)
        if req.get("use_skill") is not None:
            if settings.get("skill.enabled", req["use_skill"]) != req["use_skill"]:
                raise ValueError("Conflicting Skill settings")
            settings["skill.enabled"] = req["use_skill"]
        if "enable_context_manage_tools" in req:
            enabled = req["enable_context_manage_tools"]
            if settings.get("tools.context_management", enabled) is not enabled:
                raise ValueError("Conflicting context tool settings")
            settings["tools.context_management"] = enabled
        if "extra_skill_path" in req or "skill.extra_path" in settings:
            directory = req.pop("extra_skill_path", settings.get("skill.extra_path"))
            if settings.get("skill.extra_path", directory) != directory:
                raise ValueError("Conflicting Skill directories")
            if not isinstance(directory, str) or not directory:
                raise ValueError("Select a Skill directory")
            path = Path(directory).expanduser()
            if (not path.is_absolute() or not path.is_dir() or not any(
                    path.resolve().is_relative_to(root["path"]) for root in self._launch_roots)):
                raise ValueError("Select an absolute Skill directory within an allowed browse root")
            settings["skill.extra_path"] = str(path.resolve()).replace("@", "@@")
        if req["agent_role"] == "super" and req.keys() & SingleLaunchOptions.__annotations__.keys():
            raise ValueError("TODO and interaction options require Single execution")
        if req["agent_role"] == "super":
            profile = req["profile"]
            profile["task"] = {**profile.get("task", {}), **settings}
            if "backend" in req:
                profile.setdefault("super", {}).setdefault("agent", {}).setdefault("backend", {})["key_name"] = req.pop("backend")
            launch_keys = ExecutionOptions.__annotations__
            launch = {key: req.pop(key) for key in launch_keys if key in req}
            if launch:
                profile.setdefault("super", {}).setdefault("execution", {}).update(launch)
            profile = WorkflowLaunchProfile.model_validate(profile)
            req.update(profile=profile.model_dump(exclude_unset=True), preparation_timeout=profile.preparation_timeout,
                resources=profile.resources,
                execution_policy=ManagementPolicy.from_config(self.cfg).execution_policy(),
                execution_config={"layers": [], "overrides": []})
        else:
            req.update(agent_mode="single", override=settings)
        from ucagent.util.config_references import CONFIG_APPLICATION_SOURCES_ENV
        req["env"][CONFIG_APPLICATION_SOURCES_ENV] = json.dumps({
            name: item.source if item.python_import_root is not None else item.selector
            for name, item in catalog.plugins.items() if item.plugin.kind == "application"})
        labels = entry.workflow.source_categories
        for category in entry.workflow.required_source_categories:
            if list(req["source_categories"].values()).count(category) != 1:
                raise ValueError(f"Tag exactly one selected DUT file as {labels[category]}")
        names, resolved = self._manual_child_settings(catalog, entry, req)
        from ucagent.core.configuration.resolver import validate_skill_request
        validate_skill_request(resolved, [settings])
        if entry.workflow.validate_launch_source and not entry.workflow.preview_context_factory:
            output = resolved.get_value("output")
            if output is not None and not isinstance(output, str):
                raise ValueError("The task output must be a directory path.")
            entry.workflow.validate_launch_source(
                source=Path(req["source_workspace"]), dut_name=dut, categories=req["source_categories"],
                output=output, cfg=resolved)
        if preferences is not None:
            preferences.update(task_preferences(resolved, req["agent_role"]))
        req["effective_settings"] = effective_settings(resolved, names)
        return req

    def _start_manual_launch(self, fields):
        """Submit explicit form settings through the existing managed task queue."""
        fields = dict(fields)
        key = fields.pop("submission_key", None)
        if key is None:
            return self._run_task_launch(self._manual_launch_request(fields))
        if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
            raise ValueError("submission_key must contain 32 lowercase hexadecimal characters")
        # A retry can arrive after the uploaded source was claimed or released.
        # Compare the original form before resolving any transient file handles.
        submission = "web-" + key
        digest = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        with self.management.admission_lock:
            previous = self.management.task_for_submission(submission, {"form_digest": digest}, exact_execution=True)
            if previous is not None:
                return previous
            request = self._manual_launch_request(fields, submission=submission)
            request["form_digest"] = digest
            return self._run_task_launch(request)

    def _preview_manual_launch(self, fields):
        """Reuse the executor's command builder without reserving or starting a task."""
        from ucagent.util.redaction import REDACTED, redact_config, redact_command
        preferences = {}
        request = self._manual_launch_request(fields, preferences=preferences)
        req = self._normalized_launch_request(request)
        effective = self.management.preview(req)
        req.update(task_id="<task-id>", workspace_id="<workspace-id>", client_id="<client-id>")
        req = self._managed_launch_request(req, preview=True)
        if "override" in req:
            req["override"] = redact_config(req["override"])
        master = fields.get("master", "").strip() if req["agent_role"] == "single" else ""
        req["master"] = master.split()[0] if master else "<master-address>"
        req["export_cmd_api"] = "<cmd-api-address> [redacted]"
        for key in ("web_console", "web_terminal"):
            value = req.get(key)
            if isinstance(value, str) and len(value.split()) > 1:
                req[key] = value.split()[0] + " " + REDACTED
        prepared = {"workspace_dir": str(Path(self.workspace) / "<task-directory>"), "dut_name": req["dut_name"]}
        argv, _ = self._build_ucagent_command(req, prepared,
            {"host": "<host>", "port": "<port>", "password": REDACTED})
        return {"command": shlex.join(redact_command(["ucagent", *argv[2:]])),
                "effective": effective, "preferences": preferences}

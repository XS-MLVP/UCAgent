"""Adapt explicit Web launch forms to the shared task queue."""
from __future__ import annotations

import copy
import json
import logging
import os
import shlex
from pathlib import Path, PurePosixPath
import shutil
import uuid

import yaml

from ucagent.core.multi_agent.global_agent.catalog import GlobalWorkflowCatalog
from ucagent.core.multi_agent.global_agent.session_contracts import SuperProfile, global_policy
from ucagent.interfaces.server.api_master.common import _plain_config_value
from ucagent.util.config import get_config, resolve_user_config_file
from ucagent.util.functions import render_config_value


def object_field(fields, name):
    """Validate a JSON form field at the HTTP input boundary."""
    value = json.loads(fields.get(name, "{}"))
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a JSON object")
    return value


class ManualLaunchMixin:
    """Translate sources and operator settings without allocating task identities."""

    def _manual_launch_definitions(self):
        """Expose workflow declarations and configured Multi launch profiles."""
        catalog = GlobalWorkflowCatalog(self.cfg)
        configured = self.cfg.get_value("multi.global.launch_profiles", {})
        profiles = configured.as_dict() if hasattr(configured, "as_dict") else dict(configured)
        workflows = [{"workflow": entry.ref, "purpose": entry.workflow.purpose,
                      "inputs": dict(entry.workflow.inputs), "unavailable": entry.unavailable,
                      "source_categories": {**entry.workflow.source_categories, "config": "Config", "misc": "Other Source"},
                      "source_suffixes": entry.workflow.source_suffixes,
                      "required_source_categories": entry.workflow.required_source_categories,
                      "preparation_schema": (entry.workflow.preparation_schema.model_json_schema()
                                             if entry.workflow.preparation_schema else None),
                      "launch_source_help": entry.workflow.launch_source_help, "resume_blocker": entry.workflow.resume_blocker}
                     for entry in catalog.entries.values() if entry.workflow.manual_launch]
        return catalog, workflows, profiles

    def _manual_default_config(self, profile_config=None):
        """Resolve a child configuration before the executor changes to the task directory."""
        configured = profile_config or self.cfg.get_value("launch.default_args.config") or None
        candidate = resolve_user_config_file(configured, str(Path.home()), self.cfg.get_value("lang", "zh"),
                                             cwd=self.workspace)
        if candidate:
            return str(Path(candidate).resolve())
        if configured:
            raise ValueError(f"Launch configuration not found: {configured}")
        return None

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
        files = json.loads(fields.get("source_files", "[]"))
        if not isinstance(files, list) or not files or any(not isinstance(item, str) for item in files):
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
        categories = json.loads(fields.get("source_categories", "{}"))
        if not isinstance(categories, dict) or set(categories) != set(selected):
            raise ValueError("Every selected DUT file must have a category")
        if any(not isinstance(value, str) or value not in {*workflow.source_categories, "config", "misc"}
               for value in categories.values()):
            raise ValueError(f"Invalid file category for {workflow.name}. {workflow.launch_source_help}")
        return selected, categories

    def _cleanup_manual_upload(self, workspace):
        """Release only the upload claimed by this workspace, after publishing task state."""
        token = workspace.get("manual_upload")
        if token and self._release_upload(token, workspace["workflow_preparation"]["source_workspace"], workspace["task_id"]):
            workspace.pop("manual_upload")
            self._save_db()

    def _release_upload(self, token, expected_source, owner):
        """Remove a matching private upload and tolerate an already removed directory."""
        source = Path(self.workspace) / ".ucagent/manual_launch_uploads" / token
        try:
            if not token.isalnum() or source.resolve() != source or str(source) != expected_source:
                logging.getLogger(__name__).error("Upload ownership changed for %s; refusing cleanup", owner)
                return False
            shutil.rmtree(source)
        except OSError as error:
            if not isinstance(error, FileNotFoundError) or source.exists():
                logging.getLogger(__name__).exception("Cannot release upload for %s", owner)
                return False
        return True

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
            self._release_upload(token, str(source), "incomplete upload")
            raise
        root = {"id": "upload-" + uuid.uuid4().hex, "name": token, "path": str(source)}
        with self._launch_lock:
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
            data = yaml.safe_load(yaml_file.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as error:
            raise ValueError(f"Invalid launch YAML: {error}") from error
        if not isinstance(data, dict):
            raise ValueError("Launch YAML root must be a mapping")
        fields = {}
        aliases = {"task_name": ("task_name", "task"), "dut_name": ("dut_name", "dut", "target_dut"),
                   "selected_module": ("selected_module", "module", "top_module", "main_module", "dut_module"),
                   "config": ("config", "config_path", "cfg"), "backend": ("backend",),
                   "output": ("output",), "launch_mode": ("launch_mode",), "workspace_base": ("workspace_base",),
                   "master": ("master",)}
        for target, keys in aliases.items():
            for key in keys:
                value = data.get(key)
                if target in {"backend", "launch_mode"} and value is not None and not isinstance(value, str):
                    raise ValueError(f"Launch YAML {target} must be a name")
                if isinstance(value, (str, int, float)) and str(value).strip():
                    fields[target] = str(value)
                    break
        for name in ("workflow", "agent_mode", "launch_profile"):
            if name in data:
                if not isinstance(data[name], str) or not data[name].strip():
                    raise ValueError(f"Launch YAML {name} must be a non-empty name")
                fields[name] = data[name].strip()
        for name in ("workflow_settings", "preparation", "inputs"):
            if name in data:
                if not isinstance(data[name], dict):
                    raise ValueError(f"Launch YAML {name} must be a mapping")
                fields[name] = json.dumps(data[name])
        if fields.get("agent_mode", "single") not in {"single", "multi"}:
            raise ValueError("Launch YAML agent_mode must be single or multi")
        if fields.get("agent_mode") == "single" and "launch_profile" in fields:
            raise ValueError("A launch_profile requires Multi mode")
        if "launch_mode" in fields:
            from ucagent.interfaces.server.api_master.common import _normalize_launch_mode
            fields["launch_mode"] = _normalize_launch_mode(fields["launch_mode"])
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
        if isinstance(file_map, dict):
            for category, values in file_map.items():
                normalized = str(category).lower().replace("-", "_")
                target = {"main": "main_verilog", "main_rtl": "main_verilog", "rtl": "rtl_extra",
                          "extra_rtl": "rtl_extra", "requirements": "requirement", "verification_needs": "requirement",
                          "docs": "spec"}.get(normalized, normalized)
                if target not in buckets:
                    raise ValueError(f"Unknown Launch file category: {category}")
                buckets[target].extend(values if isinstance(values, list) else [values])
        elif isinstance(file_map, list):
            for entry in file_map:
                if isinstance(entry, dict):
                    category = str(entry.get("type", entry.get("category", "misc"))).lower().replace("-", "_")
                    values = entry.get("path", entry.get("paths", []))
                    target = {"main": "main_verilog", "main_rtl": "main_verilog", "rtl": "rtl_extra",
                              "extra_rtl": "rtl_extra", "requirements": "requirement", "verification_needs": "requirement",
                              "docs": "spec"}.get(category, category)
                    if target not in buckets:
                        raise ValueError(f"Unknown Launch file category: {category}")
                    buckets[target].extend(values if isinstance(values, list) else [values])
                else:
                    buckets["misc"].append(entry)
        elif file_map:
            raise ValueError("'files' in launch YAML must be a mapping or list")
        for key, category in (("main_rtl", "main_verilog"), ("main", "main_verilog"), ("filelist", "rtl_extra"),
                              ("rtl", "rtl_extra"), ("source_extra", "rtl_extra"), ("requirement", "requirement"),
                              ("verification_needs", "requirement"), ("doc", "spec"), ("spec", "spec"),
                              ("config_files", "config"), ("misc", "misc")):
            value = data.get(key)
            if value:
                if category not in buckets:
                    raise ValueError(f"Unknown Launch file category: {category}")
                buckets[category].extend(value if isinstance(value, list) else [value])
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
        mode = fields.get("agent_mode")
        if mode not in {"single", "multi"}:
            raise ValueError("Select Single or Multi mode")
        catalog, _, profiles = self._manual_launch_definitions()
        entry = catalog.resolve(fields.get("workflow", ""))
        if not entry.workflow.manual_launch:
            raise ValueError(f"{entry.ref} cannot create a task in Launch. Use the workflow's dedicated CLI entry point.")
        req = {"agent_role": "super" if mode == "multi" else "single"}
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
            elif not path.is_absolute() or not candidate.is_file():
                raise ValueError("Select a valid configuration within the DUT directory")
            req["config"] = str(candidate)
        else:
            req["config"] = self._manual_default_config(req.get("profile", {}).get("config"))
        if req["config"] and "profile" in req:
            req["profile"]["config"] = req["config"]
        return catalog, entry, req

    def _manual_child_settings(self, catalog, entry, req):
        """Resolve backend choices and the child settings used by the workflow validators."""
        from ucagent.core.agent.settings import resolve_agent_config
        from ucagent.util.config_references import ConfigFileRender
        try:
            task = req["profile"].get("task", {}) if "profile" in req else req.get("override", {})
            output = req.get("output") or self.cfg.get_value("launch.default_args.output")
            if output:
                task = {**task, "output": output}
            options = dict(config_file=req["config"], workspace=self.workspace, config_cwd=self.workspace,
                           cfg_override=task or None, workflow_config_file=entry.workflow.config_file if entry else None)
            environment = self._launch_environment(req)
            local_configs = {Path(req["config"])} if req.get("source_config") else set()

            def check_local_path(parent, reference):
                """Resolve copied YAML only from selected Config files, before any lookup fallback."""
                if parent not in local_configs:
                    return
                source = Path(req["source_workspace"])
                candidate = parent.parent / reference
                path = candidate.resolve()
                if (not path.is_relative_to(source) or path != Path(os.path.abspath(candidate)) or not candidate.is_file()
                        or req["source_categories"].get(path.relative_to(source).as_posix()) != "config"):
                    raise RuntimeError(f"Select {reference} referenced by {parent.name} as Config in the DUT directory "
                                       "or add it to files.config.")
                local_configs.add(path)

            discovery = ConfigFileRender(discover=True, environment=environment, check_local_path=check_local_path)
            cfg = get_config(**options, renderer=discovery)
            context = {"DUT": req["dut_name"]} if req.get("dut_name") else {}
            context["OUT"] = cfg.get_value("output") or "output"
            if discovery.has_references:
                # Typed file lists and backend declarations can come from YAML fragments.
                templates = {**render_config_value(cfg.template_overwrite.as_dict(), context), **context}
                preview = ConfigFileRender(templates, preview=True, environment=environment,
                                           check_local_path=check_local_path,
                                           application_root=lambda name: catalog.plugins[name].plugin.root)
                cfg = get_config(**options, renderer=preview)
            if local_configs:
                req["source_config_files"] = sorted(
                    path.relative_to(req["source_workspace"]).as_posix() for path in local_configs
                    if path != Path(req["config"])
                )
            cfg.update_template(context)
            # Match the child's scope validation without running workspace-dependent template factories.
            if entry:
                object.__setattr__(cfg, "_plugin_config_sections", entry.owner.plugin.config_sections)
            agent = req.get("profile", {}).get("super", {}).get("agent")
            resolved = resolve_agent_config(cfg, req["agent_role"], profile_agent=agent)
        except (AssertionError, TypeError, ValueError, OSError, yaml.YAMLError) as error:
            raise ValueError("Cannot resolve child settings. Check the task configuration and profile.") from error
        if entry and entry.workflow.validate_launch_settings and "workflow" in req:
            entry.workflow.validate_launch_settings(resolved)
        declarations = _plain_config_value(resolved.get_value("agent.backend", {}))
        names = [name for name, spec in declarations.items()
                 if isinstance(spec, dict) and spec.get("clss")
                 and not (req["agent_role"] == "super" and name == "blank")]
        return names, resolved

    def _manual_launch_request(self, fields):
        """Adapt form choices for both command preview and task submission."""
        catalog, entry, target = self._manual_launch_target(fields, require_source=True)
        dut = fields.get("dut_name", "").strip() or fields.get("selected_module", "").strip()
        task_name = fields.get("task_name", "").strip() or None
        advanced = object_field(fields, "launch_options")
        allowed = set(_plain_config_value(self.cfg.get_value("launch.default_args", {}))) | {"extra_args"}
        allowed -= {"task_name", "agent_mode", "applications", "launch_mode", "use_zip_workspace",
                    "config", "backend", "output", "master", "workspace_base"}
        if set(advanced) - allowed:
            raise ValueError(f"Unknown launch options: {sorted(set(advanced) - allowed)}")
        submission = uuid.uuid4().hex
        req = {**advanced, **target,
            "workflow": entry.ref, "applications": [entry.ref], "application_sources": [entry.owner.selector],
            "dut_name": dut, "task_name": task_name, "instruction": f"{entry.workflow.purpose} DUT {dut}.",
            "inputs": object_field(fields, "inputs"), "preparation": object_field(fields, "preparation"),
            "env": object_field(fields, "env"), "submission_key": submission,
            "launch_mode": fields.get("launch_mode", "process"), "use_zip_workspace": False}
        for name in ("backend", "output", "master", "workspace_base"):
            if fields.get(name, "").strip():
                req[name] = fields[name].strip()
        settings = SuperProfile(task=object_field(fields, "workflow_settings")).task
        if req["agent_role"] == "super":
            profile = req["profile"]
            profile["task"] = {**profile.get("task", {}), **settings}
            if "backend" in req:
                profile.setdefault("super", {}).setdefault("agent", {}).setdefault("backend", {})["key_name"] = req.pop("backend")
            launch_keys = {"loop", "loop_msg", "no_embed_tools", "exit_on_completion"}
            launch = {key: req.pop(key) for key in launch_keys if key in req}
            if launch:
                profile.setdefault("super", {}).setdefault("launch", {}).update(launch)
            profile = SuperProfile.model_validate(profile)
            req.update(profile=profile.model_dump(exclude_unset=True), preparation_timeout=profile.preparation_timeout,
                resources=profile.resources, owner_session_id="web", request_id=submission,
                execution_policy=global_policy(self.cfg).execution_policy(),
                execution_config={"layers": [], "overrides": []})
        else:
            req.update(agent_mode="single", override=settings)
        from ucagent.runtime.agent_sessions import CONFIG_APPLICATION_SOURCES_ENV
        req["env"][CONFIG_APPLICATION_SOURCES_ENV] = json.dumps({
            name: item.source if item.python_import_root is not None else item.selector
            for name, item in catalog.plugins.items() if item.plugin.kind == "application"})
        labels = entry.workflow.source_categories
        for category in entry.workflow.required_source_categories:
            if list(req["source_categories"].values()).count(category) != 1:
                raise ValueError(f"Tag exactly one selected DUT file as {labels[category]}")
        backend = fields.get("backend", "").strip()
        if not backend and req["agent_role"] == "single":
            # Single inherits this flag during normalization. Super uses its profile.
            backend = self.cfg.get_value("launch.default_args.backend")
        names, resolved = self._manual_child_settings(catalog, entry, req)
        backend = backend or resolved.get_value("agent.backend.key_name")
        if entry.workflow.validate_launch_source:
            output = resolved.get_value("output")
            if output is not None and not isinstance(output, str):
                raise ValueError("The task output must be a directory path.")
            entry.workflow.validate_launch_source(
                source=Path(req["source_workspace"]), dut_name=dut, categories=req["source_categories"],
                output=output, cfg=resolved)
        if backend and backend not in names:
            raise ValueError(f"Unknown backend {backend!r}. Select a backend declared in the task configuration.")
        return req

    def _start_manual_launch(self, fields):
        """Submit explicit form settings through the existing managed task queue."""
        return self._run_task_launch(self._manual_launch_request(fields))

    def _preview_manual_launch(self, fields):
        """Reuse the executor's command builder without reserving or starting a task."""
        from ucagent.util.redaction import REDACTED, redact_config, redact_command
        req = self._normalized_launch_request(self._manual_launch_request(fields))
        from ucagent.runtime.workspace_preparation import resolve_task_workflow
        self._validate_workflow_request(req, resolve_task_workflow(req))
        req.update(task_id="<task-id>", workspace_id="<workspace-id>", client_id="<client-id>")
        req = self._managed_launch_request(req)
        if "override" in req:
            req["override"] = redact_config(req["override"])
        req["master"] = fields.get("master", "").split()[0] if fields.get("master", "").strip() else "<master-address>"
        req["export_cmd_api"] = "<cmd-api-address> [redacted]"
        for key in ("web_console", "web_terminal"):
            value = req.get(key)
            if isinstance(value, str) and len(value.split()) > 1:
                req[key] = value.split()[0] + " " + REDACTED
        prepared = {"workspace_dir": str(Path(self.workspace) / "<task-directory>"), "dut_name": req["dut_name"]}
        argv, _ = self._build_ucagent_command(req, prepared,
            {"host": "<host>", "port": "<port>", "password": REDACTED})
        return {"command": shlex.join(redact_command(["ucagent", *argv[2:]]))}

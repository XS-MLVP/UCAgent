"""Adapt explicit Web launch forms to the shared task queue."""
from __future__ import annotations

import copy
import json
import shlex
from pathlib import Path, PurePosixPath
import shutil
import uuid

from ucagent.core.multi_agent.global_agent.catalog import GlobalWorkflowCatalog
from ucagent.core.multi_agent.global_agent.session_contracts import SuperProfile
from ucagent.interfaces.server.api_master.common import _plain_config_value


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
                      "inputs": dict(entry.workflow.inputs), "unavailable": entry.unavailable}
                     for entry in catalog.entries.values()]
        return catalog, workflows, profiles

    def _manual_launch_source(self, fields):
        """Resolve a selected DUT directory from an allowed source root."""
        root = self._get_launch_root(fields.get("source_root", ""))
        if not fields.get("source_path") and root["path"] == str(Path(__file__).resolve().parents[4] / "examples"):
            raise ValueError("Choose a DUT directory under examples")
        source = Path(self._safe_under_root(root["path"], fields.get("source_path", ""))).resolve(strict=True)
        if not source.is_dir():
            raise ValueError("Select a DUT source directory")
        return source

    def _manual_source_files(self, fields, source):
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
        if set(categories.values()) - {"main_verilog", "rtl_extra", "requirement", "spec", "config", "misc"}:
            raise ValueError("Selected DUT file has an invalid category")
        if list(categories.values()).count("main_verilog") != 1:
            raise ValueError("Tag exactly one selected DUT file as Main RTL")
        if list(categories.values()).count("requirement") != 1:
            raise ValueError("Tag exactly one selected DUT file as Verification Needs")
        return selected


    def _cleanup_manual_upload(self, request):
        """Remove only an upload directory created by the manual Launch endpoint."""
        cleanup_path = request.get("source_cleanup_path", "") if isinstance(request, dict) else ""
        if not cleanup_path:
            return
        source = Path(cleanup_path).resolve()
        upload_root = (Path(self.workspace) / ".ucagent" / "manual_launch_uploads").resolve()
        if source.is_relative_to(upload_root):
            shutil.rmtree(source)
            self._launch_roots[:] = [root for root in self._launch_roots if root["path"] != str(source)]

    def _manual_upload_files(self, files):
        """Store browser uploads in an isolated source directory for one launch."""
        token = uuid.uuid4().hex
        source = Path(self.workspace) / ".ucagent" / "manual_launch_uploads" / token
        source.mkdir(parents=True, exist_ok=False)
        names = set()
        for upload in files:
            name = Path(upload.filename or "").name
            if not name or name in names:
                shutil.rmtree(source)
                raise ValueError("Uploaded files must have unique file names")
            names.add(name)
            destination = source / name
            destination.write_bytes(upload.file.read())
        if not names:
            shutil.rmtree(source)
            raise ValueError("Select at least one file to upload")
        root = self._add_launch_root(str(source))
        return {"root": root, "files": [{"name": name, "path": name, "size": (source / name).stat().st_size}
                                         for name in sorted(names)], "upload_id": token}

    def _manual_apply_yaml(self, root_id, path):
        """Read launch settings and categorized file references from a server YAML file."""
        import yaml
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
                if isinstance(value, (str, int, float)) and str(value).strip():
                    fields[target] = str(value)
                    break
        buckets = {"main_verilog": [], "rtl_extra": [], "requirement": [], "spec": [], "config": [], "misc": []}
        file_map = data.get("files", {})
        if isinstance(file_map, dict):
            for category, values in file_map.items():
                normalized = str(category).lower().replace("-", "_")
                target = {"main": "main_verilog", "main_rtl": "main_verilog", "rtl": "rtl_extra",
                          "extra_rtl": "rtl_extra", "requirements": "requirement", "verification_needs": "requirement",
                          "docs": "spec"}.get(normalized, normalized)
                if target not in buckets:
                    target = "misc"
                buckets[target].extend(values if isinstance(values, list) else [values])
        elif isinstance(file_map, list):
            for entry in file_map:
                if isinstance(entry, dict):
                    category = str(entry.get("type", entry.get("category", "misc"))).lower().replace("-", "_")
                    values = entry.get("path", entry.get("paths", []))
                    target = {"main": "main_verilog", "main_rtl": "main_verilog", "rtl": "rtl_extra",
                              "extra_rtl": "rtl_extra", "requirements": "requirement", "verification_needs": "requirement",
                              "docs": "spec"}.get(category, category)
                    buckets[target if target in buckets else "misc"].extend(values if isinstance(values, list) else [values])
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
                buckets[category].extend(value if isinstance(value, list) else [value])
        root_path = Path(root["path"]).resolve()
        source_dir = root_path
        yaml_dir = yaml_file.parent
        config_ref = fields.get("config")
        if config_ref:
            config_path = (yaml_dir / config_ref).resolve()
            if config_path.is_file() and config_path.is_relative_to(root_path):
                buckets["config"].append(config_path.relative_to(root_path).as_posix())
                fields["config"] = config_path.relative_to(root_path).as_posix()
        selected, categories = [], {}
        for category, paths in buckets.items():
            for raw in paths:
                if not isinstance(raw, str) or not raw.strip():
                    raise ValueError("YAML file references must be non-empty paths")
                candidate = (yaml_dir / raw).resolve()
                if not candidate.is_relative_to(root_path):
                    raise ValueError(f"YAML file reference must stay within the selected source root: {raw}")
                if not candidate.is_file():
                    raise ValueError(f"YAML referenced file does not exist: {raw}")
                relative = candidate.relative_to(source_dir).as_posix()
                if relative not in categories:
                    selected.append(relative)
                    categories[relative] = category
        return {"source_path": "", "fields": fields, "source_files": selected,
                "source_categories": categories}

    def _manual_launch_request(self, fields):
        """Adapt form choices for both command preview and task submission."""
        mode = fields.get("agent_mode")
        if mode not in {"single", "multi"}:
            raise ValueError("Select Single or Multi mode")
        catalog, _, profiles = self._manual_launch_definitions()
        entry = catalog.resolve(fields.get("workflow", ""))
        dut = fields.get("dut_name", "").strip() or fields.get("selected_module", "").strip()
        task_name = fields.get("task_name", "").strip() or None
        advanced = object_field(fields, "launch_options")
        allowed = set(_plain_config_value(self.cfg.get_value("launch.default_args", {}))) | {"extra_args"}
        allowed -= {"task_name", "agent_mode", "applications", "launch_mode", "use_zip_workspace",
                    "config", "backend", "output", "master", "workspace_base"}
        if set(advanced) - allowed:
            raise ValueError(f"Unknown launch options: {sorted(set(advanced) - allowed)}")
        submission = uuid.uuid4().hex
        req = {**advanced, "agent_role": "super" if mode == "multi" else "single",
            "workflow": entry.ref, "applications": [entry.ref], "application_sources": [entry.owner.selector],
            "dut_name": dut, "task_name": task_name, "instruction": f"{entry.workflow.purpose} DUT {dut}.",
            "inputs": object_field(fields, "inputs"), "preparation": object_field(fields, "preparation"),
            "env": object_field(fields, "env"), "submission_key": submission,
            "launch_mode": fields.get("launch_mode", "process"), "use_zip_workspace": False}
        for name in ("config", "backend", "output", "master", "workspace_base"):
            if fields.get(name, "").strip():
                req[name] = fields[name].strip()
        settings = SuperProfile(task=object_field(fields, "workflow_settings")).task
        if mode == "multi":
            profile_name = fields.get("launch_profile", "standard")
            if profile_name not in profiles:
                raise ValueError(f"Unknown Multi launch profile: {profile_name}")
            profile = copy.deepcopy(profiles[profile_name])
            profile["task"] = {**profile.get("task", {}), **settings}
            if "config" in req:
                profile["config"] = req["config"]
            if "backend" in req:
                profile.setdefault("super", {}).setdefault("agent", {}).setdefault("backend", {})["key_name"] = req.pop("backend")
            launch_keys = {"loop", "loop_msg", "no_embed_tools", "exit_on_completion"}
            profile.setdefault("super", {}).setdefault("launch", {}).update({key: req.pop(key) for key in launch_keys if key in req})
            profile = SuperProfile.model_validate(profile)
            req.update(profile=profile.model_dump(exclude_unset=True), launch_profile=profile_name,
                config=profile.config, preparation_timeout=profile.preparation_timeout,
                resources=profile.resources, owner_session_id="web", request_id=submission,
                execution_config={"layers": [], "overrides": []})
        else:
            req.update(agent_mode="single", override=settings)
        from ucagent.runtime.agent_sessions import CONFIG_APPLICATION_SOURCES_ENV
        req["env"][CONFIG_APPLICATION_SOURCES_ENV] = json.dumps({
            name: item.source if item.python_import_root is not None else item.selector
            for name, item in catalog.plugins.items() if item.plugin.kind == "application"})
        source = self._manual_launch_source(fields)
        req["source_workspace"] = str(source)
        req["source_files"] = self._manual_source_files(fields, source)
        if fields.get("upload_id"):
            req["source_cleanup_path"] = str(source)
        return req

    def _start_manual_launch(self, fields):
        """Submit explicit form settings through the existing managed task queue."""
        return self._run_task_launch(self._manual_launch_request(fields))

    def _preview_manual_launch(self, fields):
        """Reuse the executor's command builder without reserving or starting a task."""
        from ucagent.util.redaction import REDACTED, redact_config, redact_command
        req = self._normalized_launch_request(self._manual_launch_request(fields))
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

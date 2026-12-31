"""Discover workflow declarations without activating business Agents or their tools."""
from dataclasses import dataclass
from pathlib import Path

from ucagent.core.plugins import (
    LOCAL_PLUGIN_MANIFEST, configured_plugin_search_paths, installed_plugin_names,
    load_plugin, validate_plugin, validate_workflow_dependencies,
)
from pydantic import Field, field_validator

from ucagent.core.agent.settings import plain
from ucagent.core.task.contracts import StrictContract, canonical_bundle_dir, canonical_file, check_input_overlap
from ucagent.util.log import warning


class WorkflowFilter(StrictContract):
    """An empty restriction leaves the caller's existing scope intact."""

    allowed_workflows: list[str] = Field(default_factory=list)

    @field_validator("allowed_workflows")
    @classmethod
    def validate_references(cls, values):
        """Reject ambiguous or duplicate application workflow references."""
        if len(set(values)) != len(values) or any(
                ref.count(":") != 1 or not all(part.strip() for part in ref.split(":")) for ref in values):
            raise ValueError("allowed_workflows requires unique application-ID:workflow-name references")
        return values


class CatalogSettings(WorkflowFilter):
    """Trusted providers used to discover workflows without activating them."""

    application_selectors: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class CatalogEntry:
    """Describe an available workflow without instantiating its tools or resources."""

    ref: str
    owner: object
    workflow: object
    unavailable: str | None = None

    def describe(self):
        """Expose only task metadata and dependency diagnostics to catalog consumers."""
        data = {"workflow_ref": self.ref, "purpose": self.workflow.purpose,
                "inputs": dict(self.workflow.inputs), "outputs": dict(self.workflow.outputs),
                "unavailable": self.unavailable}
        if self.workflow.optional_inputs:
            data["optional_inputs"] = dict(self.workflow.optional_inputs)
        if self.workflow.input_bundles:
            data["input_bundles"] = dict(self.workflow.input_bundles)
        return data


class WorkflowCatalog:
    """Keep independently usable workflows even when another plugin cannot load."""

    def __init__(self, cfg, *, selectors=(), plugins=(), allowed_workflows=()):
        """Discover installed and configured sources; explicit selections resolve conflicts."""
        try:
            settings = CatalogSettings.model_validate(plain(cfg.get_value("management.catalog", {})))
        except ValueError as error:
            raise ValueError(f"Invalid management.catalog.allowed_workflows or application_selectors: {error}") from error
        # None means unrestricted. A disjoint intersection must stay empty.
        self.allowed = set(settings.allowed_workflows) or None
        if allowed_workflows:
            requested = set(allowed_workflows)
            self.allowed = requested if self.allowed is None else self.allowed & requested
        self.entries, self.errors = {}, []
        self.plugins = {item.plugin.name: item for item in plugins}
        explicit = list(dict.fromkeys([*selectors, *settings.application_selectors]))
        roots = list(configured_plugin_search_paths(cfg))
        bundled = Path(__file__).resolve().parents[2] / "applications"
        if bundled.is_dir():
            roots.append(bundled)
        discovered = []
        for root in dict.fromkeys(roots):
            candidates = [root] if (root / LOCAL_PLUGIN_MANIFEST).is_file() else sorted(root.iterdir())
            discovered.extend(str(child.resolve()) for child in candidates
                              if child.is_dir() and not child.is_symlink() and (child / LOCAL_PLUGIN_MANIFEST).is_file())
        discovered.extend(installed_plugin_names())
        explicit_names = set(self.plugins)
        conflicts = set()
        for selector in dict.fromkeys([*explicit, *discovered]):
            try:
                item = load_plugin(selector, search_paths=roots, check_dependencies=False)
                name = item.plugin.name
                previous = self.plugins.get(name)
                if previous and previous.plugin.root != item.plugin.root:
                    if name in explicit_names and selector not in explicit:
                        continue
                    conflicts.add(name)
                    raise ValueError("Multiple application sources; pin one with management.catalog.application_selectors")
                self.plugins[name] = item
                if selector in explicit:
                    explicit_names.add(name)
            except Exception as error:
                warning(f"Workflow catalog: {selector}: {error}")
                self.errors.append({"plugin": selector, "error": "Plugin could not be loaded; inspect operator logs."})
        for name in conflicts:
            self.plugins.pop(name, None)
        for item in self.plugins.values():
            plugin_unavailable = None
            try:
                validate_plugin(item.plugin)
            except Exception as error:
                warning(f"Workflow requirements: {item.plugin.name}: {error}")
                plugin_unavailable = "Plugin requirements are unavailable; ask the operator to repair the environment."
            for workflow in item.plugin.workflows:
                ref = f"{item.plugin.name}:{workflow.name}"
                if self.allowed is not None and ref not in self.allowed:
                    continue
                unavailable = plugin_unavailable
                try:
                    for path in workflow.inputs:
                        canonical_file(path, inputs_only=True)
                    for path in workflow.optional_inputs:
                        canonical_file(path, inputs_only=True)
                    for path in workflow.input_bundles:
                        canonical_bundle_dir(path)
                    check_input_overlap({**workflow.inputs, **workflow.optional_inputs}, workflow.input_bundles)
                    for path in workflow.outputs:
                        canonical_file(path)
                    validate_workflow_dependencies(item.plugin.name, workflow)
                except Exception as error:
                    warning(f"Workflow requirements: {ref}: {error}")
                    unavailable = "Workflow requirements are unavailable; ask the operator to repair the environment."
                self.entries[ref] = CatalogEntry(ref, item, workflow, unavailable)
        for ref in (self.allowed or set()) - self.entries.keys():
            self.errors.append({"workflow": ref, "error": "Allowed workflow was not found in the discovered plugins."})

    def resolve(self, selector):
        """Resolve an exact or unambiguous workflow selection under the configured policy."""
        if ":" in selector and self.allowed is not None and selector not in self.allowed:
            raise ValueError(f"Requested workflow {selector!r} is outside management.catalog.allowed_workflows or the session scope")
        matches = [entry for ref, entry in self.entries.items()
                   if ref == selector or (":" not in selector and entry.workflow.name == selector)]
        if len(matches) != 1:
            raise ValueError(f"Workflow {selector!r} is missing or ambiguous; select an available application-ID:workflow-name")
        entry = matches[0]
        if entry.unavailable:
            raise ValueError(entry.unavailable)
        return entry

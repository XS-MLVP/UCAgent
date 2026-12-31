
# Application and Plugin Development

UCAgent classifies an extension by the capabilities it declares.

- **Application** declares at least one workflow in `Plugin.workflows`. Projects such as `toffee-ut` and `formal` provide complete task entry points and can launch with `ucagent run SOURCE --app <app-id>`.
- **Plugin** leaves `Plugin.workflows` empty and can join a task through `--plugin <id-or-path>`. It can contribute Tools, Checkers, Skills, guide_doc, commands, or hooks. Applications can contribute the same capabilities.

Both use the `Plugin` descriptor, the `ucagent.plugins` entry point group, and the local `ucagent-plugin.toml` manifest. UCAgent discovers installed distributions through entry points and source projects through configured search paths. Global builds its workflow catalog from discovered descriptors. A task activates the selected extensions and its workflow's owning application.

When selecting an application or plugin by ID, the loader checks installed distributions and configured search paths first. A match from both sources is an error. If neither matches, it searches `ucagent/applications/` in the framework installation or source tree.

The `ucagent/applications/RTL2Spec/` directory provides a documentation generation application. `ucagent/applications/DesignWithPPA/` demonstrates custom Tools, Checkers, templates, Skills, and workflows.

An application can set `default_workflow="review"` on its `Plugin` descriptor. The value must name a workflow in that application's `workflows` list. Launches use an explicit workflow name in the selector first, then the declared default, then the workflow matching the application ID, then the first declared workflow. The `default_workflow` field in `plugin validate` shows the effective default.

## Application selection and composition { #application-selection }

Repeat `--app` with an application ID or `application-ID:workflow-name`. One bare application uses its default workflow. Multiple applications require exactly one explicit workflow; the others contribute only application-level capabilities. Selection does not depend on order. Duplicate applications, empty workflow names and multiple workflow entries fail.

```bash
ucagent run Adder --root ./workspace --app toffee-ut
ucagent run Adder --root ./workspace --app toffee-ut:ut --app formal
```

The second command also loads the application-level capabilities of Formal, which must be discoverable. Use `--plugin` for extensions without workflows.

Configuration uses the same selectors:

```yaml
applications:
  - formal
  - toffee-ut:ut
plugin:
  selectors: []
  search_paths: []
```

`plugin.search_paths` supplies local application/plugin projects or collection directories; discovery does not activate them. Application selectors use manifest IDs, with local sources located through search paths. CLI application and plugin lists replace `applications` and `plugin.selectors`, respectively, in full. `ucagent/setting.yaml` supplies `[toffee-ut]`. Personal, project and workspace settings can replace that list. Set `applications: []` for a framework-only workspace.

Application tasks enable the bundled `dvspec` plugin by default. Run `ucagent --plugin-help dvspec` to locate the design and verification specification, or use `ReadDVSpec` during a task. The example's `plugin.selectors: []` disables the default plugin. To use it alongside other plugins, include `dvspec` in the list. Tasks without an application do not enable it automatically.

Additional applications contribute application-level capabilities such as Tools, Checkers, shared guide_docs, Skills, commands, and hooks. Their workflow YAML, stages, templates, workflow-specific resources, and dependencies are not activated. Shared capabilities must satisfy their own configuration and dependency requirements. Task tool filters still apply. Choose names distinct from built-ins and other active extensions.

The internal `workflow_ref` is the resolved identity such as `toffee-ut:ut`, used for recovery checks and Global task-result validation. It is not an additional user option. `workflow_config_file` is a separate file-baseline interface and cannot select a different workflow alongside application selection. `management.catalog.application_selectors` supplies catalog sources, not execution selections; the unique-workflow rule applies to individual tasks.

## Python imports and public interfaces

Framework internals import their own modules directly, while plugins should rely only on the explicit public interfaces below. Relative imports are fine within a plugin's own modules; internal unit tests may import implementations directly, whereas public interface tests exercise these entrypoints.

The package root exports:

`AgentBackendBase`, `Argument`, `BaseReadWrite`, `BatchTask`, `Checker`, `CommandRequirement`, `CommandSpec`, `Config`, `EmptyArgs`, `ExecutionRequest`, `ExecutionResult`, `LocalExecutor`, `ManagerTool`, `OperationCancelled`, `OperationFailure`, `PLUGIN_API_VERSION`, `Plugin`, `PluginContext`, `PluginError`, `PluginLaunchContext`, `PluginLaunchHooks`, `PluginWorkflow`, `PreparationOptions`, `ProcessDispatcher`, `ProcessExecutor`, `UCTool`, `VerifyAgent`, `WorkspacePreparation`, `load_runtime_config`, `prepare_new_task`, `read_workspace_identity`, `runtime_progress_path`, `stop_task_execution`, `task_directory`, `resolve_agent_config`, `explain_agent_config`, `to_mcp_tool`.

A dedicated application launcher can call `prepare_new_task(workspace_root=..., source=..., dut=..., workflow_ref=..., workflow=...)` once to prepare a numbered Single. Keep the returned path. For a restart, resolve the saved identity with `task_directory(root, task_id, dut_name, workflow, task_name=None)` and check the mode, DUT, workflow and prepared state with `read_workspace_identity(path)`. Use `atomic_json(path, value)` for an application-owned binding and close each `DirectoryLease(lock_path)` after use.

Supervisors can locate progress with `runtime_progress_path(path)`. After checking the observation ID, pass the task and execution IDs from that snapshot to `stop_task_execution(root, task_id, client_id)`. This returns only after Master confirms process termination. If the execution changed, inspect the task again before taking action.

Version and package information retains `__version__`, `__author__`, `__email__`,
`__description__`, `banner`, and `SOURCE_TREE_RUNTIME`. Package-location discovery
may read `ucagent.__file__`; framework code imports version information from
`ucagent.version`.

```python
from ucagent import Checker, UCTool, Plugin, PluginWorkflow
from ucagent import OperationCancelled, OperationFailure
from ucagent.util.file_policy import is_file_writeable
from ucagent.util.log import info, warning
```

Plugin commands use
`OperationCancelled` and `OperationFailure` for runtime cancellation and failure;
these are the exact types handled by the runtime. Root exports load on demand;
basic extension imports must not initialize application, UI, or model providers.

Specialized modules support only the names listed below. Use the root entrypoint
for types already exported there. The `ucagent.core.checkers` namespace can be
passed to short-class-name resolution. Existing fully qualified configuration
class paths remain valid.

| Module | Supported names |
| :--- | :--- |
| `ucagent.core.checkers` | `BashScriptChecker`, `BatchTask`, `Checker` |
| `ucagent.core.checkers.base` | `format_stage_args_examples` |
| `ucagent.core.plugins` | `load_plugin` (load a dependency application's Python capabilities without activating its workflow) |
| `ucagent.core.workspace.preparation` | `rtl_source`, `picker_export_command`, `PICKER_SIMULATORS`, `simulator_rw_mode` |
| `ucagent.util.config` | `get_config` |
| `ucagent.util.persistence` | `atomic_json`, `DirectoryLease` |
| `ucagent.util.diff_ops` | `append_ignore_file`, `get_current_branch`, `get_dirty_files`, `get_untracked_files`, `git_add_and_commit`, `has_untracked_files`, `init_git_repo`, `is_dirty`, `new_branch` |
| `ucagent.util.file_policy` | `deepest_matching_write_entry`, `is_file_writeable`, `normalize_relative_path`, `resolve_workspace_path`, `wildcard_entry_overlaps`, `write_entry_has_wildcards` |
| `ucagent.util.functions` | `dump_as_json`, `find_files_by_glob`, `find_files_by_pattern`, `fmt_time_stamp`, `import_class_from_str`, `load_json_file`, `load_ucagent_info`, `make_llm_tool_ret`, `match_pattern_list`, `rm_workspace_prefix`, `save_json_file` |
| `ucagent.util.log` | `debug`, `echo`, `echo_g`, `echo_r`, `echo_y`, `error`, `info`, `log_msg`, `str_error`, `str_info`, `warning` |
| `ucagent.util.markdown` | `ensure_markdown_file_heading_spacing`, `ensure_markdown_heading_spacing` |
| `ucagent.util.test_tools` | `ucagent_lib_path` |
| `ucagent.util.waveform_viewer` | `WAVEFORM_METADATA_LOCK`, `WAVEFORM_VIEWER_MARKER`, `WaveformViewerProtocolError`, `build_waveform_metadata`, `build_waveform_viewer_markdown_link`, `build_waveform_viewer_url`, `load_waveform_metadata`, `normalize_waveform_viewer_payload`, `parse_waveform_viewer_markdown_link`, `resolve_workspace_path`, `serialize_waveform_metadata`, `validate_waveform_metadata`, `waveform_viewer_semantics`, `write_waveform_metadata` |

For plugins that require relative paths, use `ucagent.util.file_policy.normalize_relative_path` to reject absolute paths and traversal outside the workspace, then `resolve_workspace_path` from the same module to check for symlink escapes. Used alone, the latter treats a leading `/` as the workspace root. These checks do not replace read/write authorization.

For example, inspect the descriptor of the bundled application:

```python
from ucagent.core.plugins import load_plugin

loaded = load_plugin("toffee-ut")
print(loaded.plugin.name, [flow.name for flow in loaded.plugin.workflows])
```

Access the descriptor through `.plugin` on the result of `load_plugin`. To resolve a local project by ID, pass a search path such as `search_paths=["./my-apps"]`. Plugin dependencies are checked by default. `check_dependencies=False` lets you inspect declarations without establishing that the workflow can run.

`WAVEFORM_METADATA_LOCK` is the same shared lock in the framework and plugins;
plugins must not copy it or create a substitute during import. Module aliases for
`functions`, `diff_ops`, and other listed modules may access the supported names;
importing a module does not make all its attributes public.

For example, import logging with `from ucagent.util.log import info` and use
`ucagent.util.waveform_viewer.resolve_workspace_path` for waveform path resolution.
`RuntimeHost`, `Console`, and private UI components are framework internals. Plugins use the public extension protocols.

Plugin templates, Skill source scripts, and generated Python strings follow the
same contract. `tests/test_plugin_import_boundaries.py` checks plugin sources and
the supported-name inventory; `tests/test_public_api.py` checks object identity,
error propagation, and cold imports.


## Co-located Bundled and Optional Plugins

The loader in `ucagent/core/plugins.py` discovers applications and the workflow-free DVSpec plugin under `ucagent/applications/`, and capability plugins such as Lemmas under `ucagent/plugins/`. The framework wheel bundles ToffeeUT, DVSpec, and Lemmas. The standalone distributions of ToffeeUT and Lemmas require `UCAgent>=2.8.0,<4.0.0`. Each plugin manages its own dependencies, entry points, configuration, resources, tests, and maintenance commands; it does not add plugin-specific entries to core dependencies, defaults, or Tool and Checker exports.

| Content | Maintenance Location |
| :--- | :--- |
| Plugin API, loading mechanism, license, copyright notices, general contribution process, and vulnerability reporting channels | UCAgent core and repository root directory |
| Manifest, packaging configuration, dependencies, implementation, workflows, resources, and tests | Individual plugin directories |
| Plugin-specific ignore rules, editing conventions, file attributes, and usage/maintenance instructions | Individual plugin directories, inheriting repository-wide rules |
| Core and repository public CI | Root directory `.github/workflows/` |
| Plugin installation, verification, packaging, and installed-state test commands | Scripts or Makefiles in plugin directories |

Subdirectory `.gitignore`, `.editorconfig`, and `.gitattributes` files are optional maintenance aids rather than required runtime files; keep them focused so plugin-specific rules do not leak across the repository. Maintainers verify plugins locally against the same UCAgent commit without adding root CI workflows for new plugins—only update core files when public plugin interfaces or repository-wide infrastructure change.

The table lists the current co-located applications. See each README for runtime dependencies, examples, and maintenance commands:

| Project | Application Selectors | Primary Purpose |
| :--- | :--- | :--- |
| [ToffeeUT](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/README.md) | `toffee-ut:ut` / `toffee-ut:adopt` / `toffee-ut:review` / `toffee-ut:fix` / `toffee-ut:bug_review` | DUT unit testing, project adoption, per-case review and candidate fixes, and standalone debugging |
| [Formal](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/README.md) | `formal:formal` | SystemVerilog assertion-based formal verification |
| [DesignWithPPA](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/README.md) | `design-with-ppa:unit-design-tdd` / `design-with-ppa:repo-module-tdd` | Test-driven RTL design and PPA optimization |
| [RTL2Spec](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) | `rtl2spec:xiangshan-design-document` / `rtl2spec:generic-design-document` and their `-fmagent` variants / `rtl2spec:xiangshan-fmagent-analysis` | Produce a Chinese design specification and a separate verification plan from supplied RTL or XiangShan source |
| [UniUVM](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/README.md) | `uniuvm:verify` | Plan verification, build SystemVerilog UVM testbenches, run regressions and target coverage gaps |
| [ACT4](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/README.md) | `act4:privileged-suite-generation` / `act4:unprivileged-suite-generation` / `act4:xiangshan-v3-handoff` | Generate, validate, and hand off RISC-V ACT4 test assets |

The [UniUVM guide](../04_case/uniuvm.md) covers the `ucagent-uniuvm` distribution. It requires `UCAgent>=2.10.0,<4.0.0`. With a compatible release installed, install the generator and the application together from the repository root.

```bash
app=ucagent/applications/UniUVM
python -m pip install "./$app/packages/ucuvmgen" "./$app"
ucagent plugin validate uniuvm
```

The framework wheel bundles the ToffeeUT workflows. The `toffee-ut prepare-review` command for preparing a separate `toffee-ut:bug_review` workspace comes from the standalone `ucagent-toffee-ut` package. For a development checkout, use [matched development wheels](../01_start/00_installation.md#local-wheels). The RTL2Spec example below requires `UCAgent>=2.6.0,<4.0.0`.

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent plugin validate rtl2spec
```

Select `--app rtl2spec:xiangshan-design-document`. For local source development, configure `plugin.search_paths` with `ucagent/applications/RTL2Spec`. The selected workflow locates and copies its packaged resources into the independent workspace.

### Repository Policy and Plugin-Specific Notes

Co-located plugins use the root directory's `LICENSE`, `NOTICE.md`, `CONTRIBUTING.md`, `SECURITY.md`, and `CODE_OF_CONDUCT.md`. General contribution processes, code of conduct, and vulnerability reporting channels are maintained only in the root directory; plugins reference these via links, requiring no duplicate files in each plugin. CLA and CCLA terms also follow repository conventions. License and attribution statements attached to third-party code or assets must still be retained.

Keep plugin-specific technical notes in the plugin directory and write for the reader's task. The `README.md` shows a first-time user how to start and where to find results. Put operator procedures, settings and troubleshooting in the application's `docs/`; put entry points, rules, tests and packaging in `docs/development.md`. [Diátaxis](https://diataxis.fr/) distinguishes tutorials, how-to guides, reference and explanation; a small plugin does not need four separate files.

Runtime `guide_doc/`, stage prompts and tool diagnostics serve the Agent doing the work. Give the inputs, actions, artifacts, acceptance conditions and the next step when evidence is missing. Keep complete, usable artifact examples. Development history, retired protocols, unimplemented proposals and machine setup notes do not belong in runtime guides. Maintain each specification once and link to it elsewhere.

### Licenses in Distribution Packages

Distribution license metadata must match the code and assets shipped. RTL2Spec and DesignWithPPA use the root Apache-2.0 license. Their `setup.py` copies the root `LICENSE` and `NOTICE.md` before building and removes the temporary copies afterward. The sdist includes both files and the build script, so a wheel built from an unpacked sdist can use the bundled copies. The wheel stores them in `.dist-info/licenses/`. Preserve any additional licenses and attribution for separately licensed files.

Declare in the plugin's `pyproject.toml`:

```toml
[project]
license = "Apache-2.0"
license-files = ["LICENSE", "NOTICE.md"]
```

Paths in `license-files` are relative to the plugin project directory and cannot be written as `../../LICENSE`. Files must be prepared before setuptools reads project configuration, supporting standard installation, editable installation, and source distribution rebuild. Before release, verify that text in sdist and wheel matches the root directory files byte-for-byte; do not maintain a second copy of the license manually.

## Naming Conventions

A plugin typically has four names serving directory, Python packaging, plugin selection, and code import respectively:

Co-located plugin project directories are recommended to use PascalCase (camel-up), such as `DesignWithPPA` and `RTL2Spec`. This is a directory style convention; the loader does not depend on directory name casing.

| Level | DesignWithPPA Example | RTL2Spec Example | Purpose |
| :--- | :--- | :--- | :--- |
| Project Directory | `DesignWithPPA` | `RTL2Spec` | File system path |
| Distribution Name | `ucagent-design-with-ppa` | `ucagent-rtl2spec` | pip installation and distribution metadata |
| Plugin ID | `design-with-ppa` | `rtl2spec` | entry point, manifest, CLI selector |
| Python Package Name | `design_with_ppa` | `rtl2spec` | Python `import` path |

The Plugin ID must match `^[a-z0-9]+(?:[._-][a-z0-9]+)*$`: use lowercase letters and numbers, with separators `-`, `_`, and `.` appearing only between non-empty segments. IDs must remain unique within the same Python environment and single UCAgent run. Plugins should not retain compatibility entry points for deprecated names, as this can cause ambiguity in discovery results and configuration.

The manifest `name`, the key and provider in the `ucagent.plugins` entry point, and the `Plugin.name` returned by the provider must be completely consistent. The manifest `entry` and the value of the entry point should also point to the same provider. Project directories and Python package names need not match the Plugin ID literally; casing in documentation examples and the `ucagent-` prefix are not additional loading rules. `--plugin` accepts Plugin IDs or project paths, but cannot be replaced by distribution names or Python package names. Workflow names follow the same ID character rules, are unique within their parent plugin, and are selected as `<Plugin ID>:<Workflow Name>`.

## Standard Project Structure

```text
DesignWithPPA/
├── ucagent-plugin.toml
├── pyproject.toml
├── README.md
├── Makefile
├── cases/
├── scripts/
├── src/
│   └── design_with_ppa/
│       ├── __init__.py
│       ├── plugin.py
│       ├── ppa.py
│       ├── assets/
│       ├── checkers/
│       ├── workflows/
│       ├── guide_doc/
│       ├── templates/
│       └── skills/
└── tests/
```

Create only actual resource directories for release. Tool, Checker, Skill and guide_doc extensions without workflows are plugins; projects declaring workflows are applications. Additional contributions can be added in the same distribution later without modifying the UCAgent core package. Runtime scripts can be placed in `scripts/` within the package; test and maintenance configurations belong in the plugin project root. Co-located plugins follow the same structure, with the project root located at `ucagent/applications/<Project Directory>/`. The loader locates the project via the manifest, independent of the parent directory name. The standard structure does not require empty directories to be retained.

### Split modules by what changes

[Modularity in ISO/IEC 25010](https://www.iso.org/standard/78176.html) concerns how far a change to one component affects others. Use these three questions when choosing boundaries; the example directory tree is not a loader requirement.

| Design question | Application to an extension |
|---|---|
| Which decisions change independently? ([Parnas: information hiding](https://doi.org/10.1145/361598.361623)) | Keep stage order and prompts in the workflow, acceptance criteria in domain rules, and source or run inspection in the module that understands that evidence. Changing how a report is read should not require rewriting the rule in every Checker. |
| How much must a caller know to answer one domain question? ([Ousterhout: deep modules](https://web.stanford.edu/~ouster/cgi-bin/cs190-winter18/lecture.php?topic=modularDesign)) | Expose an answer such as “which build produced this execution?” Let the evidence reader handle paths, revisions and provenance. Keep a simple predicate directly in its rule rather than wrapping it in a class. |
| How many places must be edited to change one decision? ([DRY: one source for each piece of knowledge](https://media.pragprog.com/titles/tpp20/dry.pdf)) | A stage Checker, tool and offline command that make the same decision should call the same rule. Workflows that read the same report may still grant different permissions or accept different outcomes. |

Reuse the framework's stage management, batch processing and tool interfaces. When another application reads the same file format, check what it treats as success. Share an applicable evidence reader without importing that application's entire workflow or permissions.

Name entry points after the command or domain object a reader expects. In a multi-workflow application, startup code can live beside its YAML and be registered explicitly in `plugin.py`; a tool-only plugin needs no workflow directory. Two quick checks validate maintainability: ask someone new to locate the implementation from the workflow or tool name alone, and test the rule against a counterexample that looks plausible on the surface but must fail. See [From a stage goal to an acceptance rule](07_checkers.md#from-a-stage-goal-to-an-acceptance-rule).

## Local Source Manifest

The source project root must include `ucagent-plugin.toml`:

```toml
schema_version = 1
name = "design-with-ppa"
entry = "design_with_ppa.plugin:get_plugin"
python_path = "src"
```

The manifest allows only these four fields:

- `schema_version`: must be `1` for the current version;
- `name`: the stable Plugin ID, must match `Plugin.name` returned by the provider exactly;
- `entry`: the provider in `module.path:provider` format;
- `python_path`: A nonempty import path or a nonempty list of paths. The first entry must be inside the project root and contain the provider. Later entries can point to dependency projects (for example, `../OtherApplication/src`). Relative paths resolve from the project root.

The manifest and `python_path` are used only for local source loading. Installed wheels use distribution entry points and do not depend on the local manifest, though the same project manifest can be retained in the wheel for source development and review.

## Installed Automatic Discovery

The following is a current DesignWithPPA metadata excerpt, showing its `ucagent.plugins` entry point. Use your plugin's own distribution name, version, and dependency constraints rather than copying these project-specific values:

```toml
[project]
name = "ucagent-design-with-ppa"
version = "0.4.7"
requires-python = ">=3.11"
dependencies = [
  "UCAgent>=2.6.0,<4.0.0",
  "uc-toffee[runner]>=2.4,<3",
  "vcdvcd>=2.3.5,<3.0.0",
  "pylibfst>=0.2.1,<0.3.0",
]

[project.entry-points."ucagent.plugins"]
design-with-ppa = "design_with_ppa.plugin:get_plugin"
```

Both the core and plugin must be installed in the same Python environment. Install the core first according to UCAgent instructions, then install the plugin's local directory, wheel, or published distribution package; do not assume the example package is published on PyPI. `requires_ucagent` and the distribution package's UCAgent dependency ranges should be consistent, using the lower bound of a version verified in practice.

Python's distribution metadata makes the installed application discoverable. Run the following from the repository root with a UCAgent version in the range above. If the core in your checkout has an earlier version number, follow the paired source installation steps in `ucagent/applications/DesignWithPPA/README.md` instead.

```bash
python3 -m pip install ./ucagent/applications/DesignWithPPA
ucagent plugins
ucagent plugin validate design-with-ppa
```

Before launching a design task, follow the DesignWithPPA README linked above to prepare the workspace and the external tools for the selected workflow.

`plugins` lists discoverable applications and plugins. Each row contains the extension ID, kind (`application` or `plugin`), and a brief description, separated by tabs. The description comes from `Plugin.description`. UCAgent folds whitespace onto one line and caps the description at 80 characters, with `...` marking truncation.
`apps` uses the same format and shows applications only. Both load providers to read their descriptors and skip dependency availability checks. Provider output and load failure diagnostics go to stderr.
`plugin validate <id-or-path>` checks the extension's API, resources, manager tool declarations, and extension-level Python and command requirements. Source-tree runs skip the `requires_ucagent` version check. Before release, also validate outside the checkout with the framework wheel installed. The JSON includes `kind`, `launch_hooks`, and `workflows`. This command lists workflow-specific dependencies without checking them.

## Source State Configuration Search

To use source projects, set `plugin.search_paths` in user settings, workspace settings, or an explicit `--config` file. The application workflow baseline loads only after selection:

```yaml
plugin:
  search_paths:
    - "/opt/ucagent-plugins"
    - "{WORKSPACE}/local-plugins"
```

This field must be a string list, processed through normal configuration layering and `{WORKSPACE}` template resolution. Each path may:

- Directly point to a plugin project containing `ucagent-plugin.toml`;
- Point to a collection directory containing multiple plugin projects. UCAgent checks only immediate subdirectories that are not symbolic links.

Paths must exist. The loader reads manifests without recursively scanning the directory tree, and imports the selected provider after matching its `name` exactly. If an installed entry point and a configured search path share an ID, startup fails and lists the installed distribution and local manifest path.

Relative `plugin.search_paths` entries resolve against the declaring YAML file. A relative path supplied by `--override` starts at the invocation directory. Use `{WORKSPACE}` to refer to the workspace.

Master/Global forwards resolved application providers to child tasks, pinning local providers to absolute manifest paths. Children retain those providers across working-directory changes and installed-name collisions. Providers used only for configuration references do not activate workflows or runtime extensions.

Use the source application from the repository root. This example prepares the default DesignWithPPA case in `./workspace`. Resolve any conflict with an installed provider of the same ID before launching by ID.

```bash
ucagent plugin validate ./ucagent/applications/DesignWithPPA
make -C ucagent/applications/DesignWithPPA prepare-verilog-case VERILOG_WORKSPACE="$PWD/workspace"
ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --app design-with-ppa --override 'plugin.search_paths=["./ucagent/applications/DesignWithPPA"]'
```

If `./config.yaml` already lists `./ucagent/applications/DesignWithPPA` under `plugin.search_paths`, use that configuration to discover and launch the application:

```bash
ucagent plugins --config ./config.yaml
ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --config ./config.yaml \
  --app design-with-ppa
```

The configuration list is processed according to UCAgent's overall replacement semantics. When workspace configuration overrides user configuration, write out the complete expected search path list.

## Provider and Runtime Context

A provider returns the package root's `Plugin` descriptor. This excerpt shows how DesignWithPPA's factory creates `AnalyzePPA`. The actual provider registers the factory with `tool_factories=(create_tools,)` as well as its workflows and other capabilities.

```python
from ucagent import PluginContext

from .ppa import AnalyzePPA, resolve_ppa_config


def create_tools(context: PluginContext) -> list[AnalyzePPA]:
    """Bind the area, timing, and power tool to this task."""
    return [
        AnalyzePPA(
            workspace=str(context.workspace),
            output_dir=context.output_dir,
            write_dirs=list(context.write_dirs),
            un_write_dirs=list(context.un_write_dirs),
            analysis_config=resolve_ppa_config(context.cfg),
        )
    ]
```

The required descriptor identity fields are `name`, `version`, `description`, and `root`. Optional compatibility and dependency fields are:

| Field | Meaning |
| :--- | :--- |
| `requires_ucagent` | Compatible UCAgent version range |
| `python_requirements` | Python dependencies checked before plugin activation |
| `command_requirements` | External commands and optional versions/subcommands checked before plugin activation |
| `assets` | Required extension paths, all contained within `root` |

`plugin validate` checks these paths and extension-level dependencies. All `Plugin` capability fields default to empty:

| Field | Contribution Contract |
| :--- | :--- |
| `tool_factories` | Creates one or more `UCTool` instances; does not depend on workflows |
| `checkers` | Registers one or more `Checker` subclasses; does not depend on Tools or workflows |
| `guide_doc_paths` | Includes runtime `guide_doc` files or directories when the plugin is activated |
| `skill_paths` | Copies the Skill collection directory when the plugin is activated and Skill functionality is enabled |
| `skill_entry_point_groups` | `Plugin` and `PluginWorkflow` accept a tuple of Skill entry-point groups, e.g. `("ucagent.skill_packages",)`. Providers return a directory of Skill subdirectories with `SKILL.md`. Targets must be unique within the plugin. |
| `workflows` | Optional complete configuration entry points and workflow-specific resources |
| `manager_tools` | Register `ManagerTool` subclasses that accept no constructor arguments; the framework attaches the task through `bind(manager)` |
| `runtime_hooks` | Register [runtime hook](#runtime-hooks) factories for snapshots, stage entry, and handoff |
| `command_factories` | Contribute Console/TUI/HTTP commands to the instance's shared registry |
| `launch_hooks` | Contribute custom help and a startup callback through `PluginLaunchHooks` |

Capability fields may all start empty so you can publish and validate plugin metadata, dependencies, and asset paths incrementally, though a production release should provide at least one capability or asset useful to users.

The workflow must list a stage manager tool by name in YAML `manager_tools` to enable it. For example, `toffee-ut:ut` sets `manager_tools: [RunToffee]`. `plugin validate` checks the manager tool's type, name, and no-argument construction. Multiple plugins may register the same `ManagerTool` class; it is registered once. Different classes cannot share a name. Task startup rejects repeated names in the workflow YAML and name conflicts with other tools assembled for the task. Use `tool_list` to confirm availability and verify an actual invocation.

`PluginContext` is passed to the tool factory after configuration parsing and contains:

| Field | Contract |
| :--- | :--- |
| `workspace` | Absolute `Path` of the current workspace |
| `dut_name` | DUT name for the current task |
| `output_dir` | Relative output directory within the workspace |
| `write_dirs` | Tuple of final resolved writable directories |
| `un_write_dirs` | Tuple of final resolved non-writable directories |
| `cfg` | Final resolved, frozen UCAgent configuration; must not be written to logs or reports in whole |
| `plugin_root` | Absolute `Path` of the current plugin provider package directory |
| `processes` | The Agent's `ProcessDispatcher`, shared with its authorized Sub tools |

Tools must inherit `UCTool`, use a Pydantic `BaseModel` as `args_schema`, and follow workspace path and write policies. A factory may return a single tool, a list, or a tuple. UCAgent rejects non-`UCTool` instances and names that collide with other plugin, core, or external tools. The same `tools.ignore_tools` and `tools.selected_tools` filters apply to Agent and MCP tools.

Tools may declare files or directories owned by dedicated publication or repair operations through `UCTool.managed_artifacts`—for example, `{"out/published": "Use PublishResult to publish or repair this artifact."}`. Keys must be canonical workspace-relative paths without wildcards, and values specify an actionable owning operation. Assembly collects these declarations even when a Sub lacks the owning tool:

- **Protected scope**: Generic file tools block writes, moves, clearing, and deletions within these roots as well as deletion of ancestor directories, while reads, copying out, unrelated drafts, and creating ancestor directories remain allowed. Split file tasks cannot publish these paths as ordinary outputs.
- **Permission boundaries**: `managed_artifacts` only restricts generic file tools; it grants no extra authority and does not constrain arbitrary shell, Skill, or external backend-native writes. The owning tool must still enforce workflow write policy and validate content. When a stage lists a managed file as an input, valid updates by the owning tool within the write policy remain acceptable.
- **Intended use**: Only declare artifacts maintained through dedicated tools—do not list drafts the model must edit directly or use this mechanism to auto-delete damaged material.

### Running processes from a plugin tool

A tool factory can capture `context.processes` even when `RunBashCommand` is disabled. The plugin chooses a logical profile for each call. The Python host maps profiles to executors through `VerifyAgent(processes=...)`. Keep placement decisions out of model-facing arguments.

```python
from ucagent import ExecutionRequest

request = ExecutionRequest(("iverilog", "-V"), cwd=str(context.workspace), timeout_s=10)
result = context.processes.run(request, profile="compile")
```

- `LocalExecutor` passes `argv` literally without a shell. Set `cwd` explicitly to run in the workspace. Omitting it uses the host process's current directory. Each call inherits a fresh copy of the host environment and applies `env_overrides` only to that call.
- A `ProcessExecutor` returns an `ExecutionResult` with `returncode`, `stdout` and `stderr` even for a nonzero exit. The tool decides whether the evidence is valid. Launch errors (`OSError`) and timeouts (`subprocess.TimeoutExpired`) propagate to the caller.
- Omitting `profile` selects `default`. `ProcessDispatcher()` maps only `default` to a local executor. An explicit mapping replaces this mapping. An unknown profile raises `ValueError` before launch. The dispatcher never retries a failed call locally.

Run this example from the repository root with `iverilog` and `vvp` on `PATH`. The tool in `examples/ProcessPlugin/src/process_demo.py` requires a fresh, nonempty image before simulation and checks for `PASS` in the output. The two local executors share the workspace, plugin files and temporary directory.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from ucagent import LocalExecutor, ProcessDispatcher, VerifyAgent

processes = ProcessDispatcher({"compile": LocalExecutor(), "simulation": LocalExecutor()})
with TemporaryDirectory() as workspace:
    Path(workspace, "Adder").mkdir()
    Path(workspace, "out").mkdir()
    agent = VerifyAgent(
        workspace, "Adder", "out", processes=processes, no_embed_tools=True, no_history=True,
        cfg_override={
            "applications": [],
            "plugin.selectors": [str(Path("examples/ProcessPlugin").resolve())],
            "common.agent.backend.key_name": "langchain",
            "common.agent.langfuse.enable": False,
            "skill.enabled": False,
            "tools.ignore_tools": ["RunBashCommand"],
            "stage": [{"name": "smoke", "desc": "Smoke test", "task": ["Check the adder"], "checker": []}],
        },
    )
    print(agent.get_tool_by_name("RunIcarusSmoke").invoke({}))
```

## Runtime hooks {#runtime-hooks}

List zero-argument factories in `Plugin.runtime_hooks`. Factories run in plugin and declaration order. Only the first instance of each hook class is retained; different classes with the same name cause an error. Keep construction free of task actions because factories may run more than once. All methods below are optional:

| Method | When it runs and what to return |
| :--- | :--- |
| `snapshot_sections(cfg)` | Return a `dict` derived from the resolved configuration, with unique nonempty string keys. Values must be JSON-safe and contain no secrets. Reserved or duplicate keys stop startup. |
| `validate_runtime_snapshot(data)` | Check the full snapshot after all contributions and framework validation, before writing `.ucagent/runtime_config.json`. Raise `ValueError` on invalid data. Calling `load_runtime_config` separately does not rerun plugin validation. |
| `on_stage_start(workspace)` | Runs before the stage's entry commands when first reached. Restoring an already reached stage does not repeat this call. |
| `stage_work_handoff_blocker(manager)` | Read-only check only before StageWork pauses an unfinished stage for external input. Return `None` to continue checking or a nonempty instruction to defer handoff. The first blocker wins; exceptions and invalid returns also defer handoff. This cannot grant acceptance or human approval. |

Reserved keys: `schema_version`, `DUT`, `OUT`, `ucagent_python_path`, `plugin_python_paths`, `runtime_options`, `plugin_options`, `launch_context`. This example declares the task YAML section `audit` in `config_sections` and uses `runtime_hooks` to export `audit.enabled` as `example_audit.enabled` in the snapshot:

```python
from pathlib import Path

from ucagent import Plugin


class AuditHook:
    """Expose the resolved audit setting to workspace scripts."""

    def snapshot_sections(self, cfg):
        """Export only the audit flag."""
        return {"example_audit": {"enabled": cfg.get_value("audit.enabled", False)}}

    def validate_runtime_snapshot(self, data):
        """Reject a non-boolean setting before publishing the snapshot."""
        if not isinstance(data["example_audit"]["enabled"], bool):
            raise ValueError("audit.enabled must be a boolean")


def get_plugin() -> Plugin:
    """Register the task configuration section and its snapshot hook together."""
    return Plugin(
        name="example-audit",
        version="1.0.0",
        description="Publish a validated audit flag.",
        root=Path(__file__).resolve().parent,
        config_sections=("audit",),
        runtime_hooks=(AuditHook,),
    )
```

## Launch hooks and custom help

Applications and plugins can set `Plugin.launch_hooks`. Both callbacks in `PluginLaunchHooks` default to `None`.

| Callback | Timing and return value |
| :--- | :--- |
| `cli_help()` | Returns a string appended to `ucagent run --app <app-id> --help`. `ucagent plugin show <id-or-path>` displays the extension description and this text for either kind. |
| `before_launch(context)` | Runs after workspace preparation, configuration resolution, and launch plan validation, before constructing the Agent or starting services. Return `None` to continue startup. Return an integer in `0..255` to end this launch with that CLI exit status. |

`PluginLaunchContext` exposes `cfg`, absolute `workspace` and `plugin_root` paths, `dut_name`, the resolved `output_dir` setting, and `workflow` (`app-id:workflow-name` or `None`). Read individual settings with `context.cfg.get_value(...)` after UCAgent has applied YAML layers, environment variables, template substitution, and CLI overrides. Treat this configuration as read-only and access only the fields the callback needs.

Startup callbacks run synchronously in extension activation order. An exit status or exception stops further callbacks and releases temporary workspaces and other resources owned by startup. This hook applies to actual task launches through the launcher, including the selected workflow's Super process started by Global. Managed Supers must return `None` so the framework can complete verification and deliver its result. `runtime_hooks` covers extension points during Agent execution, including configuration snapshots and stage start.

This example defines `inventory`, a plugin without workflows. Activate it with `--plugin`. Its launch hook reads the declared `inventory` section from YAML and lists the DUT directory. When `inventory.only` is `true`, the CLI exits after printing the list.

```python
from pathlib import Path

from ucagent import Plugin, PluginLaunchContext, PluginLaunchHooks


def cli_help() -> str:
    """Describe the optional inventory-only mode."""
    return "Set inventory.only in YAML to list the DUT directory and exit."


def before_launch(context: PluginLaunchContext) -> int | None:
    """Print the DUT files when inventory is configured."""
    options = context.cfg.get_value("inventory")
    if options is None:
        return None
    for path in sorted((context.workspace / context.dut_name).iterdir()):
        print(path.name)
    return 0 if options.get_value("only", False) else None


def get_plugin() -> Plugin:
    return Plugin(
        name="inventory",
        version="1.0.0",
        description="List DUT workspace contents before launching a task.",
        root=Path(__file__).resolve().parent,
        config_sections=("inventory",),
        launch_hooks=PluginLaunchHooks(cli_help=cli_help, before_launch=before_launch),
    )
```

```yaml
inventory:
  only: true
```

## Runtime Commands

Plugins can register interaction commands through `Plugin.command_factories` without changing Console, TUI, or HTTP. Each factory receives the instance's `Controller` and returns a sequence of `CommandSpec` declarations. `RuntimeHost` invokes the factories while assembling the registry and rejects names or aliases conflicting with core commands or other plugins.

This read-only command reuses an existing stage query without creating tasks or threads:

```python
from ucagent import Argument, CommandSpec


def create_commands(controller):
    return (
        CommandSpec(
            name="project_stage",
            summary="Inspect a stage in this instance.",
            owner="project",
            arguments=(Argument("index", "int", None),),
            handler=controller.task_detail,
            completion="stages",
        ),
    )
```

Add `command_factories=(create_commands,)` to the plugin's existing `Plugin(...)` declaration. Once activated, users can run `help project_stage` and `project_stage 2`; HTTP `/api/cmd` uses the same declaration.

A supplied `handler` is called directly. Otherwise, the runtime looks up an executor by `owner` and calls `execute(spec.name, arguments, session)`. In this case `owner` cannot be empty, `control` or `registry`. A call without the corresponding executor returns `unavailable`.

For ordinary slow handlers that do not reserve the model slot, declare `blocking=True` so the registry submits work to the shared executor. Commands needing model exclusion, progress, or cancellation context should explicitly submit an operation to that executor, use cancellation boundaries such as `context.checkpoint()`, and return serializable results. Do not own threads or manipulate TUI objects. `CommandSpec.model=True` is scheduling metadata and does not itself reserve the model slot; the operation submission must also specify `model=True`.

A command contribution does not automatically become an MCP Tool. Use `tool_factories` or the stage manager tool contract for MCP exposure. Both interfaces can reuse a business implementation without bypassing Check/Complete gates. See [Architecture](02_architecture.md) for ownership and [Runtime Control](../02_usage/10_runtime_control.md) for usage.

## Checker

Each item in `checkers` must subclass the package root's `Checker`. After activating the provider, a stage can use its short class name even in another application's workflow. This example uses a Checker registered by DesignWithPPA:

```yaml
stage:
  - name: check_report
    desc: Check the Markdown report
    task: ["Generate the Markdown report with real line breaks and blank lines around headings"]
    output_files: ["{OUT}/report.md"]
    checker:
      - name: report_format
        clss: DesignMarkdownFileFormatChecker
        args:
          markdown_file_list: "{OUT}/report.md"
          no_line_break: true
```

UCAgent explicitly passes the plugin Checker registry to the stage parser, without writing the class to the global `ucagent.core.checkers` module. Checker class names must be unique across all activated plugins and cannot match core Checker names. Full dotted paths can still be used for regular importable classes, but formal `checkers` declarations provide startup type checking, short-name referencing, conflict detection, and plugin summaries.

### Isolated Execution Code Generation

Checkers must not import or execute workspace-generated Python modules in the UCAgent main process. ToffeeUT executes tests with `RunToffee`. If checking structures obtainable only via execution is required, use a subprocess with timeouts, output limits, and side-effect isolation.

When starting an isolated subprocess with `python -I`, do not rely on `PYTHONPATH`: the isolated mode ignores this environment variable. The parent process must explicitly pass trusted import roots to the subprocess, which must add them to `sys.path`. These roots must include at least:

- The precise UCAgent import root derived from the currently loaded `ucagent` package location;
- The current running source plugin import root;
- The target generated module directory and workspace, added only after the above trusted runtime paths.

Import order is part of the safety contract. The current UCAgent root must precede the workspace to prevent a similarly named `ucagent` package in generated directories from shadowing the running implementation. Do not guess the UCAgent path from the current directory name, repository name, environment variables, or another installed distribution; source runs, editable installs, and wheel installs must all resolve to the same running package.

Testing for such Checkers must simultaneously prove: the source plugin can import the current UCAgent in an isolated subprocess; the target module does not appear in the parent process's `sys.modules`; modifications to environment variables, module global state, and bytecode in the subprocess do not pollute the main process or workspace; and import failures, timeouts, and excessive output return bounded diagnostics.

## Independent guide_doc and Skill

`guide_doc_paths` and `skill_paths` take effect when the plugin is selected, without requiring `--app`. A `guide_doc` path can name a file or directory. Skill paths must be collection directories containing at least one valid `SKILL.md`. Its YAML frontmatter must have a `name` matching the directory name, at most 64 characters long and matching `[a-z0-9]+(?:-[a-z0-9]+)*`. For example, `spec-review` is valid; `spec_review` fails plugin validation. Supply a nonempty `description` of at most 1024 characters.

`guide_doc` contributions require `guide_doc.enable: true` in the final configuration. Disabling runtime guides rejects plugins that supply them. Plugin Skills are copied to:

```text
<workspace>/.ucagent/skills/ext/<plugin-id>/
```

Skills are always optional capabilities. Setting the final configuration `skill.enabled: false` or CLI `--no-skills` will skip all plugin Skill copying, tool usage, and evidence gates, but will not disable the same plugin's Tools, Checkers, guide_docs, or workflows. Plugin-level `guide_doc` contributions will still load normally. Stage configurations reference copied plugin Skills via `ext/<plugin-id>/<skill-relative-path>`.

### guide_doc Copy Policies { #guide-doc-copy-policies }

The framework's language settings do not ship base `guide_doc` files. When `--guide-doc-path` supplies base documents, applications and plugins can combine them with contributed documents using `guide_doc.core_copy_policy`. In this example the base set contains `common.md`, `interface.md`, and `obsolete.md`, and the extension supplies a replacement `interface.md`:

```yaml
guide_doc:
  core_copy_policy:
    default_action: ignore
    retain:
      - common.md
    override:
      - interface.md
    ignore:
      - obsolete.md
```

All four fields must be present simultaneously, with the following meanings:

| Field | Behavior |
| :--- | :--- |
| `default_action` | Unlisted base documents use `retain` or `ignore` |
| `retain` | Copy the base document if absent from the workspace. A retained plugin document with different contents at the same path causes startup to fail |
| `override` | Replace the base document with the plugin document. The plugin must provide and retain a file at the same path |
| `ignore` | Omit the base document and remove its old workspace copy. The plugin may not retain a document at that path |

List items are exact POSIX file paths relative to the `guide_doc` root. Paths must be canonical: no absolute paths, `..`, backslashes, leading or trailing whitespace, or duplicates. The three action lists must be disjoint. Every explicitly listed path must exist in the selected base document set. Plugin documents without a corresponding base path are selected only by the plugin document policy below.

The normal precedence applies: a workflow can set defaults, then workspace configuration, explicit `--config`, and CLI `--override` can replace them. Provide the full action list when overriding it. All base documents are retained by default.

Documents contributed by the plugin itself can be selected via `guide_doc.plugin_copy_policy`. This policy is suitable for selectively exposing only the language or target documents required by the current workflow in the final configuration: template variables are replaced before policy parsing:

```yaml
guide_doc:
  plugin_copy_policy:
    default_action: ignore
    retain:
      - "{RTL_CODING_GUIDE_FILE}"
      - design_ut_contract.md
    ignore: []
```

The example uses DesignWithPPA filenames. All three fields must be present. `default_action` and the explicit actions can only be `retain` or `ignore`. The base policy's path rules apply, and explicit paths must come from active extensions. When no base document has the same path, `ignore` also removes any old workspace copy of the plugin document. A retained plugin document that shares a base path must satisfy `guide_doc.core_copy_policy`.

## Workflows and Their Exclusive Resources

An application declares one or more `PluginWorkflow` entries in `Plugin.workflows`. Workflows in the same application share application-level Checkers and assets; only the selected workflow's YAML and dedicated resources are loaded. This excerpt is from DesignWithPPA's workflow declaration. The corresponding `unit_design_tdd.yaml` sets `template: unit_design`:

```python
from pathlib import Path

from ucagent import CommandRequirement, PluginWorkflow

from .rtl import build_rtl_template_context

root = Path(__file__).resolve().parent
workflow = PluginWorkflow(
    name="unit-design-tdd",
    config_file=root / "workflows" / "unit_design_tdd.yaml",
    guide_doc_paths=(root / "guide_doc",),
    template_dir=root / "templates" / "unit_design",
    template_target="{OUT}",
    template_context_factory=build_rtl_template_context,
    skill_paths=(root / "skills",),
    command_requirements=(
        CommandRequirement("Picker", ("picker",), version_args=("--version",), required_subcommands=("export",)),
    ),
    runtime_config_keys=("design_with_ppa.max_optimization_iterations",),
)
```

Use the prepared example and project configuration from above. `--app` activates the application and selects its workflow:

```bash
ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --app design-with-ppa:unit-design-tdd \
  --config ./config.yaml
```

`--app` and `--config` can be combined. Configuration precedence is package defaults and language, selected workflow baseline, personal preferences, managed defaults, selected project file, task workspace settings, launch profile and explicit request. A selected workflow replaces the default baseline. Runtime `launch_context` records `config_file`, `applications`, ordinary `plugin_selectors`, `workflow_ref` and `workflow_config_file`; declared non-secret plugin scalars are stored separately in `plugin_options`.

Declare top-level business configuration sections with `Plugin(config_sections=("design_with_ppa",), ...)`. Names must be unique lowercase identifiers using letters, digits and underscores, beginning with a letter. Undeclared root fields fail at startup. This field belongs to `Plugin` and declares configuration ownership without exporting data to the runtime snapshot. Config-only providers can declare sections without activating runtime extensions.

`PluginWorkflow` requires `name` and `config_file`; other resource and dependency fields are optional:

| Field | Behavior After Workflow Selection |
| :--- | :--- |
| `config_file` | Independent workflow configuration layer; must be a YAML file within the plugin root |
| `purpose` | Describe when to use the workflow in the Global catalog. Defaults to an empty string. |
| `inputs` | Map handoff file paths to descriptions, e.g. `{"inputs/spec.md": "Accepted specification"}`. Paths must be under `inputs/`. The keys supplied to Global must match this declaration exactly. |
| `outputs` | Map workspace-relative handoff files to descriptions, e.g. `{"output/review.md": "Review report"}`. |
| `in_place_for` | Tuple of workflow names in this application whose prepared Single tasks can run this workflow explicitly without replacing their declared workflow. |
| `prepare_workspace` / `preparation_schema` | Callback for preparing a new workspace and the type of its options. A schema requires the callback and must subclass `PreparationOptions`. |
| `manual_launch` | Defaults to `True`. Set it to `False` for workflows that must open an existing project. Web Launch omits them and rejects direct preview and start requests. This flag applies only to creating tasks through Web Launch. |
| `source_categories` / `source_suffixes` | Map role IDs to labels and roles to tuples of suffixes. The browser matches suffixes case-sensitively in declaration order. Web supplies `config` and `misc`. |
| `required_source_categories` | Tuple of distinct declared roles, each requiring exactly one file. Defaults to `()`. |
| `validate_launch_settings` | Preview and submission call the read-only `validate_launch_settings(cfg)` with the resolved child configuration. Raise `ValueError` for invalid settings. |
| `resume_blocker` | For workflows that require a new task, explain why and give the next action. Empty by default. |
| `validate_launch_source` / `launch_source_help` | After checking the required roles, Web preview and submission call the optional read-only validator with keyword arguments `source`, `dut_name`, `categories` (relative path to file category), `output` and `cfg` (the resolved child configuration). Raise `ValueError` for invalid selections. Help text only provides instructions. |
| `guide_doc_paths` | Appends this workflow's exclusive runtime guide_doc |
| `template_dir` | The specific template directory, e.g., `root / "templates" / "unit_design"`. Rendering looks under its parent for the workflow YAML's `template: unit_design` |
| `template_target` | Workspace-relative target template, e.g., `{OUT}`; must stay inside the workspace and must not be its root or overlap a read-only directory |
| `template_context_factory` | Optional trusted function; returns additional template variables based on final configuration and core template context, cannot override core values like `DUT`, `OUT`, `WORKSPACE` |
| `preview_context_factory` | Optional read-only preview of staged inputs. Receives `cfg, context` and keyword arguments `source, files, categories`. Use only selected source files and project their prepared locations without writing to the task. |
| `skill_paths` | Optional set of workflow Skills appended when Skills are enabled |
| `skill_packages` | Map declared Python distributions to top-level packages, e.g. `{"uc-toffee": "toffee"}`. Only the selected workflow with Skills enabled loads their `skills/` directories, using the same plugin namespace and collision checks as local Skills. |
| `python_requirements` | Workflow-specific Python dependencies |
| `command_requirements` | Workflow-specific external command requirements |
| `runtime_config_keys` | Explicitly allowed non-secret scalar paths to write into runtime snapshot `plugin_options` |

For Global, use canonical relative file paths such as `inputs/spec.md` in both `inputs` and `outputs`. Separate components with `/`. Avoid absolute paths, backslashes, `./`, `..`, repeated slashes, hidden components and top-level `guide_doc/`. After `plugin validate`, check `ListWorkflows` in Global. An invalid path can still make the catalog entry unavailable.

For single-task startup, plugin-level dependencies are checked when the plugin is activated, and workflow dependencies are checked after selecting a workflow. Using only `AnalyzePPA` does not require Picker, while selecting `unit-design-tdd` checks for the `picker` console command. Global catalog discovery prechecks dependencies for every discovered workflow, marking unavailable entries even before a request selects one. Do not declare speculative PyPI versions for unverified tools; instead, verify actual console commands, version output, and subcommands required by the workflow.

A workflow's `guide_doc_paths` and `skill_paths` are appended to plugin-level resources only when that workflow is selected (duplicate paths are deduplicated); `template_dir` stays workflow-exclusive so template rendering matches the active workflow entry point. Different Skill roots cannot place Skills at the same relative path within a plugin—target collisions fail at startup instead of silently overwriting.

Keep these resource boundaries in mind:

- **Root containment and doc conflicts**: All declared workflow configurations, `guide_doc`, templates, Skills, and assets must exist inside `Plugin.root` (including symlink targets). Contributed `guide_doc` files with differing content at the same path fail startup; files sharing a base document path follow `guide_doc.core_copy_policy` (no silent `override` unless explicitly configured, while identical retained files reuse idempotently).
- **Optional Skills**: Plugin Skills are an optional accelerator—under `--no-skills`, Skill copying is skipped, so workflow prompts, tools, and Checkers must still support the full non-Skill path under the same acceptance criteria.
- **Template target protection**: When `template_target` is set, the renderer writes only template-supplied files and checks for overlaps with `un_write_dirs` directories or wildcards before writing. Individually protected files with an extension inside the target can be initialized and then protected by the write policy; extensionless paths are checked as directories. See [Template Files](04_template.md) for rendering and overwrite options.

`template_context_factory(cfg, base_context)` is called after merging at the final configuration layer, before stage and template rendering. It is suitable for selecting prompt variables, template filenames, and template content simultaneously based on already-parsed language, target platform, and other configurations. The return value must be a finite JSON mapping with non-empty string keys; the factory cannot override the core context. Dynamic values have higher priority than the static `template_overwrite` in the workflow YAML, but explicit `--template-values` can still override the final file render value.

Explicitly include non-Python resources in the package data of `pyproject.toml`, for example:

```toml
[tool.setuptools.package-data]
design_with_ppa = [
  "assets/*.lib",
  "assets/*.md",
  "assets/*.json",
  "assets/*.txt",
  "workflows/*.yaml",
  "guide_doc/*.md",
  "templates/**/*",
  "skills/**/*",
]
```

`sdist` should also recursively include the same resource set via `MANIFEST.in`, as well as the local `ucagent-plugin.toml` and tests; it cannot rely solely on files that happen to exist in the source tree.

## Verification, Build, Install, and Publish

First, prepare external tools declared by the plugin. The following commands verify the same core and plugin source code from the UCAgent repository root:

```bash
python3 -m pip install -e .
python3 -m pip install build pytest
python3 -m pip install 'vcdvcd>=2.3.5,<3'
python3 -m py_compile ucagent/applications/DesignWithPPA/src/design_with_ppa/*.py
PYTHONPATH=ucagent/applications/DesignWithPPA/src python3 -m pytest -q ucagent/applications/DesignWithPPA/tests
python3 -m ucagent plugin validate ./ucagent/applications/DesignWithPPA
python3 -m build ./ucagent/applications/DesignWithPPA
```

This example also needs `vcdvcd`. For other plugins, install their own `pyproject.toml` dependencies and substitute the correct project paths. By default, `python3 -m build` builds an sdist and then a wheel from that sdist to avoid stale files from the checkout's `build/` cache. The default `uv build` process is equivalent. Avoid running only `python3 -m build --wheel` on a tree with old caches.

Also verify the wheel outside the checkout. Set `UCAGENT_WHEEL` to the absolute path of a framework wheel that meets the version constraint in DesignWithPPA’s `pyproject.toml`. For local integration tests use [matched development wheels](../01_start/00_installation.md#local-wheels) in a separate environment. Release verification still requires a framework in the declared range.

```bash
python3 -m venv /tmp/design-with-ppa-verify
/tmp/design-with-ppa-verify/bin/python -m pip install "$UCAGENT_WHEEL" ucagent/applications/DesignWithPPA/dist/ucagent_design_with_ppa-*.whl
cd /tmp/design-with-ppa-verify
/tmp/design-with-ppa-verify/bin/ucagent plugins
/tmp/design-with-ppa-verify/bin/ucagent plugin validate design-with-ppa
mkdir -p workspace
cp -R share/ucagent-design-with-ppa/cases/LowPrecisionMatMul2x2 workspace/
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power \
/tmp/design-with-ppa-verify/bin/ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --app design-with-ppa:unit-design-tdd --output design --backend opencode --mcp restricted --ui tui --loop
```

Release checklist:

1. The `name`, entry point name, and `Plugin.name` must be completely consistent;
2. `Plugin.version` must match the package version, and `requires_ucagent` must cover the actual tested version;
3. Python dependencies must appear in both the package metadata and the `Plugin.python_requirements` verification declaration;
4. External commands must provide accurate names and acceptable executable alternatives;
5. The wheel must include copies of all configurations, documents, templates, Skills, scripts, assets, and root directory licenses and copyright notices;
6. The sdist must include `ucagent-plugin.toml`, tests, copies of licenses and copyright notices, and all files required to build an independent wheel;
7. Local paths, configuration search paths, and installation entry points must all be tested via the three discovery methods;
8. Each Tool must be tested via direct invocation, failure boundaries, MCP schema conversion, and tool filtering;
9. Each Checker must be tested via type validation, short name resolution, lifecycle, and name conflict tests;
10. Independent guide_doc, Skill, and workflow must each pass activation tests when no other capabilities are provided;
11. Each workflow must complete with Skills enabled and with Skills explicitly disabled and no workspace `.ucagent/skills/` directory;
12. Installation-state tests must run from the wheel, not relying on the `src` path within the repository;
13. After releasing a new version, update using `python3 -m pip install --upgrade <package or wheel path>`, then run `ucagent plugin validate <plugin ID>`.

## Common Failures

- `UCAgent plugin was not found`: Check the extension ID, installation environment, and final `plugin.search_paths`; the `available` list in the error names discovered IDs;
- `manifest name ... does not match`: The local manifest ID does not match the provider's `Plugin.name`;
- `requires Python package`: The current UCAgent Python environment is missing plugin dependencies or the version is unsatisfiable;
- `requires command`: The external analysis tool is not in the current process's `PATH`;
- `must remain inside plugin root`: The provider declares a path outside the package or a symlink that resolves there;
- `selector is ambiguous`: Multiple entry points, local plugins, or workflows use conflicting names; the error will list candidate distributions or manifest paths. You should uninstall, remove search paths, or explicitly use a unique source project path;
- `Duplicate plugin Checker name`: Two activated plugins declare a Checker with the same name;
- `conflicts with a core Checker`: The plugin Checker class name occupies a core Checker short name;
- Tool not in Agent/MCP: Confirm the provider was activated with `--plugin` or `--app`. For stage manager tools, also check the workflow declaration. Check `tools.ignore_tools` and `tools.selected_tools`.

## Open Contract for Workflow Execution

Resource preparation, backend permissions, and cleanup boundaries apply to plugin development. Line mapping, functional coverage, and bug documentation belong to the individual workflows. The generic batch engine is `BatchTask`; see [Custom Checkers](07_checkers.md). Declare plugin dependencies when reusing workflow implementations.

Include the specifications needed by the current stage in `reference_files`. For example, a source-line mapping stage should provide both its format guide and the input it maps.

At startup, UCAgent resolves stage configuration and template context, checks dependencies, and prepares workspace resources. Restart after changing plugin YAML, `guide_doc`, or templates. Update generated template files as needed on restart. When keeping an existing project, check that the source, hashes, and language selection match the current configuration and evidence.

If a workflow confines testing, transformation, or analysis to trusted Tools and Checkers, configure the command-line backend to disable its native shell and deny paths outside the workspace. Use restricted file tools for authorized workspace reads and writes. Use `ReadTextFile` for reference reads that the stage must record. Run tests and external commands through public MCP Tools. Verify that the backend enforces the restrictions in a real session.

For example, DesignWithPPA's `unit-design-tdd` refinement checks the entire document for unique FG/FC/CK IDs, consistent parent-child paths, and valid line-mapping references. Use full canonical CK paths in `stage_args.refined`; `CurrentTips` lists the priority batch. See that workflow's `guide_doc/design_ut_contract.md` for formats.

Declaring a CK in the coverage model and associating a test function with that CK are separate evidence. The template stage checks real associations and placeholder assertions. `Check` verifies the current batch and validates and retains valid templates completed ahead of it. Reconcile progress from current files and test reports when source documents or test associations change.

The coverage structure stage declares an explicit `lambda _env: False` placeholder for each functional CK. During predicate implementation, prioritize the current batch; valid predicates already implemented for other batches can also count. The Checker distinguishes placeholders, valid implementations, and constant-true conditions. Placeholders do not count as implemented, and constant-true conditions are invalid. Reachability still requires coverage hits from later pytest runs.

Apply each workflow's acceptance rules to Toffee outcomes. ToffeeUT unit testing retains a DUT FAIL confirmed by evidence; DesignWithPPA requires all tests to pass in separate Python reference and RTL regressions. Batch gates should check exact node outcomes, associations, and hits. Unverified work must remain incomplete after the Checker is rebuilt.

When implementing DesignWithPPA's Python tests in batches, edit existing template functions in place. Check the full file's AST for unique top-level test function names and verify that `mark_function` refers to the right function. A later duplicate `def` would hide the earlier definition from pytest and misrepresent which implementation is associated with coverage.

Fenced YAML in specification documents must be pre-validated with a real YAML parser. Natural language values containing colons, hashes, braces, templates, or other YAML syntax characters should be explicitly quoted; for example, `packing: "element k occupies bits [8*k+7:8*k+0]"`, to prevent colons from being parsed as new mappings. Do not treat Markdown text that "looks like YAML" as valid evidence; when a Check fails, fix the specific field and re-parse the entire fenced block.

External tool dependencies should declare the actual console command, version arguments, and required subcommands, returning a clear next step when missing, mismatched, or unavailable. Keep workflow-specific dependencies out of standalone Tool loading and check them only when the corresponding workflow is selected. Temporary files produced during testing, conversion, and analysis should be managed by trusted Check/Complete child processes so the stage LLM works only with public source languages, Python tests, and result summaries.

Plugin cleanup entry points are development conveniences and must not rely on Git status to decide what to delete. Restrict cleanup targets to explicit output, build, and cache directories inside the plugin root, reject attempts to widen the scope via overridable workspace or output parameters, and leave tracked source files and local source edits untouched. Before release, verify in a temporary directory that target caches are removed, unrelated files remain intact, and paths outside the plugin root are never touched.

## Workflow workspace preparation

For selected inputs, use `ctx.includes(path)` during layout discovery. `ctx.source_categories` maps relative source paths to file categories. Use `ctx.copy(source, destination)` so preparation can locate staged configuration files and verify the contents of selected non-`misc` inputs.

`PluginWorkflow.prepare_workspace` optionally declares a callback that takes one `WorkspacePreparation` context. If supplied, `preparation_schema` must subclass `PreparationOptions` (strict Pydantic validation) and requires a callback. Global exposes the schema through `ListWorkflows`. When Global prepares a task with no hook, the runtime copies the supplied source workspace safely.

The context supplies `source`, a fresh `workspace`, `dut_name`, validated `options`, `progress(text)`, `check_cancelled()`, and `run_command(argv, cwd=...)`. Use the context's `copy(source, destination)` for cancellable copying. Write only inside the destination, check cancellation in loops, and run child commands through the supplied runner. Raise an exception on failure. Preparation only creates the workspace; normal Check/Complete gates still apply.

For new tasks submitted through the CLI, Web or Global, Master runs the workflow’s `PluginWorkflow.prepare_workspace` hook before dispatch. See ToffeeUT's `prepare_toffee_workspace` and Formal's `prepare_formal` for examples. Test success, malformed options, source boundaries, failure, cancellation, and retry. See the [Global guide](../02_usage/13_global_agent.md) for operational behavior.

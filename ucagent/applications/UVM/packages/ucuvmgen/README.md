# ucuvmgen

[简体中文](README.zh-CN.md)

`ucuvmgen` builds reusable VIP and complete UVM testbenches for AI-assisted SystemVerilog verification. `testbench.yaml` defines the environment structure and DUT connections. Editable SV fills implement stimulus, sampling, checks, coverage, and tests. The generator assembles these inputs into a testbench ready for compilation.

```text
+----------------+
| testbench.yaml |
| Structure      |--+
+----------------+  |   +-----------+   +---------------+
                    +-->| Generator |-->| UVM Testbench |
+----------------+  |   +-----------+   +---------------+
| SV fills       |--+
| Implementation |
+----------------+
```

**This generation model provides a formally constrained implementation structure for the entire UVM testbench.**

These rules define the component hierarchy, naming, interface connections, and implementation hooks. Projects can share these conventions and add or replace compatible VIP through configuration. An AI agent can use `testplan.yaml` to update the environment description and fills. Engineers can review those input changes and rebuild the testbench from the same version.

## Installation and dependencies

Use Python 3.11 or later. From the repository root, enter `packages/ucuvmgen/` and install the generator there. PyYAML loads YAML, and pyslang reads DUT port declarations from SystemVerilog.

```bash
cd packages/ucuvmgen
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
ucuvmgen help
```

Source generation requires the Python dependencies above. For compilation, use a SystemVerilog simulator with the bundled [Accellera UVM 1.2](src/ucuvmgen/_vendor/accellera_uvm_1_2/README.md) and [UnityChip base packages](src/ucuvmgen/sv).

Use these commands to locate the sources installed with the generator.

```bash
python -c 'from ucuvmgen.resources import uvm_home; print(uvm_home())'
python -c 'from ucuvmgen.resources import base_source_root; print(base_source_root())'
```

## Quick start

From the `ucuvmgen` package directory, generate the complete Adder testbench from its bundled VIP, test plan, and SV fills.

```bash
ucuvmgen testbench generate examples/adder/testbench.yaml \
  --testplan examples/adder/testplan.yaml -o output/adder-demo
```

The output includes VIP, Env, DUT wiring, Coverage, Scoreboard, tests, and the RTL file list. For VCS commands and expected results, see the [Adder example](examples/adder/README.md).

[Build a complete Adder testbench step by step](docs/TUTORIAL.md) · [简体中文](docs/TUTORIAL.zh-CN.md)

The [YAML format reference](docs/YAML.md) lists the fields supported in `vip.yaml`, `testbench.yaml`, and `testplan.yaml`.

## Command reference

| Command | Purpose |
| --- | --- |
| `help` | Show the top-level help and command groups. |
| `vip init` | Create an editable VIP scaffold and fill templates. |
| `vip generate` | Generate a complete VIP from its description and fills. |
| `vip check` | Validate a standalone VIP description, fills, and SystemVerilog syntax. |
| `vip sequence` | Add or remove a reusable Flat Sequence. |
| `testbench init` | Create a testbench description and shared Scoreboard fill. |
| `testbench agent` | Add, update, or remove an agent instance. |
| `testbench coverage` | Sync or remove functional coverage. |
| `testbench tests` | Sync or remove generated tests. |
| `testbench preview` | Refresh the wired testbench and local VIP previews. |
| `testbench generate` | Generate the complete testbench and test sources. |
| `testbench check` | Validate the testbench configuration and report errors and incomplete fields. |

### `help`

Use the top-level help to see the command groups. Add `--help` to a group or command to see its options.

```bash
ucuvmgen help
ucuvmgen testbench agent --help
```

### `vip init`

```text
vip init <name> [-o <directory>] [--response] [--sequence <operation>]
```

```bash
ucuvmgen vip init my_bus \
  --response --sequence read --sequence write -o output/my_bus_vip
```

- `<name>` is the VIP name used to derive generated type and package names. `-o` selects a new output directory and defaults to `<name>_vip/`.
- `--response` creates an independent response type and its fill. Repeat `--sequence` to add Flat Sequence operations. Omit it to start with an empty `sequences` map.
- The scaffold contains `vip.yaml`, `README.md`, empty fills, and SV fill scaffolds under `preview/`. Complete the interface, transaction, transactor, and sequence fills before running `vip generate`.

### `vip generate`

```text
vip generate <vip.yaml> [-o <directory>]
```

```bash
ucuvmgen vip generate examples/adder/vip/adder_vip/vip.yaml \
  -o output/adder-vip-sv
```

- Pass a VIP description whose referenced fills are ready. Fill paths are relative to `vip.yaml`.
- The default output is `generated/` alongside `vip.yaml`. It contains the interface, transaction packages, Agent components, and the Agent package that ties them together. A VIP with registered Flat Sequences also produces a sequence package.

### `vip check`

```text
vip check <vip.yaml>
```

```bash
ucuvmgen vip check output/adder_vip/vip.yaml
```

Validate a standalone VIP before integrating it into a testbench. The command requires nonempty implementations for the interface, Monitor, Driver, and any generated request or response transaction and registered Flat Sequences. It checks that `interface.drives` names declared interface signals and parses the generated SystemVerilog with its includes. Use simulation tests to validate protocol behavior.

The report also checks the VIP's `preview/` against `vip.yaml` and identifies missing, changed, or obsolete generated files.

The command writes a JSON report to standard output. Each entry in `issues` contains a `check` category of `vip`, `syntax`, or `preview` and a diagnostic `message`. The `pending` array is always empty.

Exit status `0` indicates success, and `1` indicates a validation error. Syntax-check sources are written to a separate temporary directory and removed when validation finishes.

The Adder VIP produces the following report when validation succeeds.

```json
{
  "issues": [],
  "pending": []
}
```

An empty Driver fill produces a diagnostic identifying the required field and file.

```json
{
  "issues": [
    {
      "check": "vip",
      "message": "/project/adder_vip/vip.yaml: agent.driver.drive_trans still needs an implementation (fills/adder_drive_trans.svh)"
    }
  ],
  "pending": []
}
```

### `vip sequence`

```text
vip sequence -a <vip.yaml> <operation>
vip sequence -d <vip.yaml> <operation>
```

```bash
ucuvmgen vip sequence -a output/my_bus_vip/vip.yaml burst
ucuvmgen vip sequence -d output/my_bus_vip/vip.yaml burst
```

- `-a` (`--add`) registers the operation under `sequences` and creates `fills/sequences/<vip>_<operation>_seq.svh` if it is missing. Implement the Sequence in that file.
- `-d` (`--delete`) removes the registration. The fill file stays available for reuse.
- Both operations refresh `preview/`. Removing the last Sequence removes its preview package. Run `vip generate` to expand the completed fills.

### `testbench init`

```text
testbench init <name> [-o <directory>]
```

```bash
ucuvmgen testbench init adder -o output/adder_dv
```

- `<name>` is the project name used by generated Env and Test classes. The directory defaults to `<name>_dv/`. You can point to a directory that already contains `testplan.yaml`. The command protects an existing `testbench.yaml`.
- The command creates `testbench.yaml` with placeholders for the DUT module and RTL file list, an empty agent map, and the shared `fills/scoreboard_checks.svh` file.
- The YAML includes commented examples for DUT wiring, optional clock and reset, the TB Top fill, and environment and test entries. Replace the corresponding empty map when using a commented example for agents, coverage, or tests.
- `preview/` initially contains the Env, TB Top, and shared test scaffolds. The `testbench agent`, `testbench coverage`, and `testbench tests` commands refresh this preview as the configuration grows. DUT details can be filled later. Initialize or reuse a VIP before registering its Agent instances.
- Fill in the DUT properties and wiring as the interface becomes available. See the [YAML format reference](docs/YAML.md#testbenchyaml).

### `testbench agent`

```text
testbench agent -a <testbench.yaml> <instance> --spec <vip.yaml> [--mode active|passive]
testbench agent -u <testbench.yaml> <instance> [--spec <vip.yaml>] [--mode active|passive]
testbench agent -d <testbench.yaml> <instance>
```

```bash
ucuvmgen testbench agent -a output/adder_dv/testbench.yaml agent \
  --spec ../../examples/adder/vip/adder_vip/vip.yaml --mode active
ucuvmgen testbench agent -u output/adder_dv/testbench.yaml agent --mode passive
ucuvmgen testbench agent -d output/adder_dv/testbench.yaml agent
```

- `-a` / `--add` creates a new entry under `env.agents`. The spec path is relative to `testbench.yaml` and must reference an existing VIP description. The default mode is `active`. Different instance names can reference the same VIP.
- `-u` / `--update` requires an existing instance and at least one of `--spec` and `--mode`. It changes the supplied fields and requires the resulting VIP spec to exist.
- `-d` / `--delete` deletes the instance and its entries in `tb.dut.ports` and `tb.dut.unconnected`. VIP sources and implementation fills remain available for reuse. Review references to the removed instance in test or analysis fills before regenerating.

### `testbench coverage`

```text
testbench coverage [-s] <testbench.yaml> --testplan <path>
testbench coverage -d <testbench.yaml>
```

```bash
ucuvmgen testbench coverage -s output/adder_dv/testbench.yaml --testplan plans/adder.yaml
ucuvmgen testbench coverage -d output/adder_dv/testbench.yaml
```

- `-s` (`--sync`) takes the plan path via `--testplan`. It syncs covergroup IDs into `env.coverage.groups`. It creates missing fills under `fills/coverage/` and retains paths for still-registered groups.
- `-d` (`--delete`) removes the `env.coverage` section, the Coverage component and its connections from `preview/`. The plan and existing fills remain available. Re-syncing a removed section uses the default fill paths.

### `testbench tests`

```text
testbench tests [-s] <testbench.yaml> --testplan <path>
testbench tests -d <testbench.yaml>
```

```bash
ucuvmgen testbench tests -s output/adder_dv/testbench.yaml --testplan plans/adder.yaml
ucuvmgen testbench tests -d output/adder_dv/testbench.yaml
```

- `-s` (`--sync`) takes the plan path via `--testplan`. It syncs the planned case IDs into `tests.cases` and registers `tests.hierarchical_sequences`. It creates missing fills under `fills/tests/` and retains paths for still-registered cases.
- `-d` (`--delete`) removes the `tests` section and the Test and Virtual Sequence sources from `preview/`. The plan and existing fills remain available. Re-syncing a removed section uses the default fill paths.

### `testbench preview`

```text
testbench preview <testbench.yaml> --testplan <path>
```

Refresh the preview after editing DUT wiring or a fill path in `testbench.yaml`.

```bash
ucuvmgen testbench preview output/adder_dv/testbench.yaml \
  --testplan output/adder_dv/testplan.yaml
```

The command reads the supplied test plan, requires valid DUT wiring and existing registered fills, and updates the project and local VIP `preview/` directories. Coverage and test registrations can be filled in later. It prints the written paths to standard output.

### `testbench generate`

```text
testbench generate <testbench.yaml> [-o <directory>] [--testplan <path>]
```

```bash
ucuvmgen testbench generate output/adder_dv/testbench.yaml
```

- Complete DUT wiring and the referenced VIP and testbench fills before running this command. Run `testbench coverage` and `testbench tests` to bring registered IDs up to date with `testplan.yaml`.
- Use `--testplan` when generating to add plan descriptions and validate registered IDs. Synchronization uses its plan path for that invocation and stores the registrations in the YAML.
- The command reads each referenced VIP description and generates the complete source set. The default output directory for complete sources is `generated/` alongside `testbench.yaml`. Use `preview/` to find the fill insertion points. Use `-o` to select a different directory.
- Use `tb_top.sv`, `rtl.f`, and the generated `agents/`, `env/`, and `tests/` sources as inputs to compilation and simulation. See the [Adder example](examples/adder/README.md) for a VCS command.

### `testbench check`

```text
testbench check <testbench.yaml> [--testplan <path>]
```

Validate the environment skeleton, VIP references, RTL file list, configured DUT port mappings, and the project and local VIP previews. External VIPs are checked through the assembled project preview. The command also checks SystemVerilog syntax, including the wired TB Top when port mappings are configured. An omitted port map is reported as pending.

Pass `--testplan <path>` to compare plan-dependent content in coverage and test previews and include planned test sources in the syntax check.

```bash
ucuvmgen testbench check output/adder_dv/testbench.yaml
ucuvmgen testbench check output/adder_dv/testbench.yaml \
  --testplan output/adder_dv/testplan.yaml
```

The command writes a JSON report to standard output. Exit status `0` indicates that `issues` is empty, including when `pending` contains fields to complete. Exit status `1` indicates a validation failure.

| Field | Type | Meaning |
| --- | --- | --- |
| `issues` | Array | Empty when validation reports no errors. |
| `issues[]` | Object | An individual diagnostic in the `issues` array. |
| `issues[].check` | String | Diagnostic category. See the table below. |
| `issues[].message` | String | Diagnostic text, with a file path or source location when available. |
| `pending` | Array of strings | YAML field paths for incomplete configuration entries. |

| Category | Meaning |
| --- | --- |
| `structure` | Invalid configuration, VIP reference, RTL file list, or configured port mapping. |
| `preview` | Missing or inconsistent VIP, Agent, Env, or TB Top skeleton preview. |
| `preview_wiring` | Missing or stale DUT wiring or RTL file list preview. |
| `preview_implementation` | Missing or stale coverage or test preview. |
| `syntax` | SystemVerilog syntax check failed. |

An environment with a pending DUT port map and a matching preview returns the following report.

```json
{
  "issues": [],
  "pending": ["tb.dut.ports"]
}
```

A missing referenced VIP description produces a structured diagnostic.

```json
{
  "issues": [
    {
      "check": "structure",
      "message": "/project/testbench.yaml：env.agents.agent.spec references a missing VIP description: vip/adder_vip/vip.yaml. Initialize the VIP or reference an existing description."
    }
  ],
  "pending": []
}
```

## Python API

Import functions from the modules listed below. Pass file and directory paths as `pathlib.Path`. For `configure_agent`, `spec` is a string relative to `testbench.yaml`.

### Configuration, generation, and validation

Configuration and generation functions return the affected paths as a `list[Path]` and raise Python exceptions on failure. Validation returns a report.

For `refresh_testbench_preview`, the optional `check_path(Path)` callback can reject a write or removal by raising an exception before any preview file is changed.

| Function | Module | Behavior | CLI equivalent |
| --- | --- | --- | --- |
| `init_vip(name, output=None, *, response=False, sequences=None)` | `ucuvmgen.vip` | Initialize a VIP description, fills, and preview. | `vip init` |
| `configure_sequence(description, action, operation)` | `ucuvmgen.vip` | Register or remove a Flat Sequence. Actions are `add` and `remove`. | `vip sequence` |
| `generate_agent(description, output=None)` | `ucuvmgen.vip` | Generate complete VIP sources from `vip.yaml`. | `vip generate` |
| `init_testbench(name, output=None)` | `ucuvmgen.testbench` | Initialize `testbench.yaml`, shared fills, and preview. | `testbench init` |
| `configure_agent(description, action, instance, *, spec=None, mode=None, testplan=None)` | `ucuvmgen.testbench` | Add, update, or remove an Agent instance. The resulting VIP spec must exist for `add` and `update`. | `testbench agent` |
| `configure_coverage(description, *, testplan=None, delete=False)` | `ucuvmgen.testbench` | Synchronize covergroup registrations with the given `testplan`, or remove them with `delete=True`. | `testbench coverage` |
| `configure_tests(description, *, testplan=None, delete=False)` | `ucuvmgen.testbench` | Synchronize test registrations with the given `testplan`, or remove them with `delete=True`. | `testbench tests` |
| `refresh_testbench_preview(description, *, testplan, check_path=None)` | `ucuvmgen.testbench` | Refresh the preview for a wired testbench and return the written paths. | `testbench preview` |
| `generate_tb(description, output=None, *, testplan=None)` | `ucuvmgen.testbench` | Generate the complete testbench and tests. | `testbench generate` |
| `check_testbench(description, *, testplan=None)` | `ucuvmgen.testbench` | Return validation results. | `testbench check` |

Generate the bundled Adder testbench from the `ucuvmgen` package directory.

```python
from pathlib import Path

from ucuvmgen.testbench import generate_tb

project = Path("examples/adder")
files = generate_tb(
    project / "testbench.yaml",
    output=Path("output/adder-python"),
    testplan=project / "testplan.yaml",
)
```

## Regression tests

Run the CLI tests from the `ucuvmgen` package directory after installing it. They cover initialization, configuration, full generation, and byte-for-byte restoration after reversing an edit.

```bash
python -m unittest discover -s tests -v
```

## Source layout

The paths below are relative to `src/ucuvmgen/`.

| Path | Responsibility |
| --- | --- |
| `__main__.py` | CLI arguments and dispatch to the package APIs |
| `vip/` | VIP API, scaffolding, and SystemVerilog rendering for a single VIP |
| `testbench/config.py` | Testbench initialization, YAML edits, and fill registration |
| `testbench/` | Testbench API, DUT mapping, Agent and Env assembly, coverage, and tests |
| `templates/` | SystemVerilog assets used in generated environments |
| `component.py`, `plan_schema.py` | Description validation and SystemVerilog fill handling |
| `_config_edit.py`, `output.py` | YAML edits and publication of generated files |
| `sv/` | SystemVerilog base packages shipped with the generator |
| `_vendor/accellera_uvm_1_2/` | Pinned Accellera UVM library and license notices |

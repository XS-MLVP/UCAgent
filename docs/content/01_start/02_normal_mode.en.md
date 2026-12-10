
# Normal Mode

This chapter starts a `toffee-ut:ut` verification task directly with a single agent. First complete [installation, model setup, and simulation tool setup](00_installation.md). The CLI examples below use a pip installation. Source users can run `make test_Adder` from the repository root for the bundled example, with artifacts in `workspace/Adder/ut_project/`. OpenCode runs the model and calls verification tools over MCP. To open UCAgent first and specify the DUT in one sentence, see [Global Agent](../02_usage/13_global_agent.md).

This chapter uses a 64-bit adder example where the `sum` bit width is intentionally truncated. The example is used to illustrate the workflow; actual projects should replace it with their own RTL and verification requirements.

## 2.1 Prepare the DUT

Create the RTL input directory in the project directory:

```bash
mkdir -p Adder
```

`Adder/Adder.v`:

```verilog
module Adder #(
    parameter WIDTH = 64
) (
    input  [WIDTH-1:0] a,
    input  [WIDTH-1:0] b,
    input              cin,
    output [WIDTH-2:0] sum,
    output             cout
);
    assign {cout, sum} = a + b + cin;
endmodule
```

Also prepare `Adder/README.md` to clearly define the expected behavior, for example:

```markdown

# Adder Verification Requirements

Verify a 64-bit unsigned combinational adder with no clock and no reset.

- Inputs: `a` and `b` are each 64 bits; `cin` is a 1-bit carry input.
- Expected Outputs: `sum` is the lower 64 bits of the result; `cout` is the 65th bit (carry out).
- Operation Rule: The full result equals the unsigned `a + b + cin`; no result bits may be lost.
- Verification Scope: Zero values, maximum values, carry cases, boundary combinations, and random inputs.
```

The RTL here intentionally provides one fewer bit for `sum` to demonstrate detecting inconsistencies with the specification. In actual projects, interfaces, timing, and constraints should be clearly documented; the README is a workflow input, and the Agent should not be allowed to guess the specification on its own.

## 2.2 Prepare the ToffeeUT Workspace

In this command, `--source` is the original input directory, `--workspace` is the prepared task directory, and `--dut` is the DUT name: `Adder`, `workspace/Adder`, and `Adder` respectively. After installing the prerequisites, run this from the project directory:

```bash
ucagent prepare-workspace --application toffee-ut:ut \
  --source Adder --workspace workspace/Adder --dut Adder
```

To use the bundled example instead, run the command from the source repository root and replace `--source Adder` with `--source examples/Adder`. The prepared workspace contains:

```text
workspace/Adder/
└── Adder/
    ├── Adder.v
    └── README.md
```

Preparation preserves the RTL, specifications, and relative include paths. ToffeeUT inventories inputs, initializes the project, then invokes Picker and Verilator through `BuildToffeeDUT` during the build stage. For a complex DUT, register its specifications and build recipe using `--config`; workflow purposes and task recipes are in the [ToffeeUT user guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md).

## 2.3 Configure the Model

If you already configured a model and authentication in OpenCode, reuse those settings. For an OpenAI-compatible service, you can also configure the connection through environment variables:

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

You can also write `common.agent.openai.model_name`, `common.agent.openai.openai_api_key`, and `common.agent.openai.openai_api_base` in `config.yaml`. See [Workflow Configuration](../03_develop/03_workflow.md#3-configuration-loading-and-template-variables) for configuration loading order and override rules.

The built-in configuration treats `--no-embed-tools` as enabled by default, meaning embedded/retrieval tools are disabled. If you need to use these tools, pass it explicitly:

```bash
--no-embed-tools false
```

This only affects embedded tools, not regular file and test tools.

## 2.4 Start Verification

From the project directory, start verification in the `workspace/Adder/` workspace prepared above:

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

`--loop` starts execution after the TUI is ready. If you omit it, enter `loop` or `loop "additional requirements"` in the console. To reopen the same task, use the same workspace, DUT, and output directory.

## 2.5 Intervention During Execution

Type `status` at the bottom of the TUI to view the phase status, and type `current_tips` to view guidance for the current phase. To intervene, press `Ctrl+C` to request foreground cancellation and wait for it to finish. Repair files or the environment, run `tool_invoke Check`, then wait for its result before entering `loop`. See [Human-in-the-Loop Verification](../02_usage/02_assit.md) and [TUI](../02_usage/04_tui.md) for complete commands and the human review process.

## 2.6 Result Locations

ToffeeUT writes to `workspace/Adder/ut_project/` by default. Specifications and verification summaries are in `docs/`. Actual build and test logs, per-case results, coverage, and available waveforms are in `results/`. See [Result Analysis and Workflow Summary](06_summary.md) for details.

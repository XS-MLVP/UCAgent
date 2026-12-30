# YAML format reference

[简体中文](YAML.zh-CN.md)

| File | What to put in it |
| --- | --- |
| [`agent.yaml`](#agentyaml) | A reusable Agent's interface, transaction types, Driver, Monitor, and Flat Sequences |
| [`testbench.yaml`](#testbenchyaml) | DUT wiring, Agent instances, and implementation file paths for one environment |
| [`testplan.yaml`](#testplanyaml) | Planned DUT behaviors, test cases, and functional coverage |

Use unique string keys in each mapping and spaces for indentation. Quote text that YAML might parse as a boolean or number, such as `"on"`. Paths inside `agent.yaml` and `testbench.yaml` are relative to the directory containing the respective file. Put SV implementation in the fill files referenced by those paths.

## agent.yaml

| Field | Rule |
| --- | --- |
| `name` | Required. SystemVerilog identifier used as the prefix for generated types and packages. |
| `interface.declarations` | Required. SV fill for the interface body. |
| `interface.drives` | Required list of interface signal names that the Driver drives when the Agent is active. Use `[]` for an Agent that only observes signals. |
| `transaction.definition` or `item_type` | Supply exactly one. `transaction.definition` is the fill for a generated request transaction. `item_type` is an existing SV type, such as `bus_pkg::request_t`. |
| `response_transaction` | Optional. Supply either `definition` for a generated response transaction or `item_type` for an existing SV type. By default, the response uses the request type. |
| `agent.driver.drive_trans`, `agent.monitor.collect_trans` | Required SV fills for the driving and sampling task bodies, respectively. |
| `sequences` | Optional mapping from operation name to Flat Sequence fill. Omit it or use `{}` to generate an Agent without reusable sequences. The fill goes inside the generated Sequence class and can define parameters and `body()`. |

The Adder Agent drives `a` and `b`, and its Monitor samples `sum`. Its `add` operation produces the `adder_add_seq` class. [Adder Agent example](../examples/adder/agents/adder_agent/agent.yaml)

```yaml
name: adder
interface:
  declarations: fills/adder_if_declarations.svh
  drives:
  - a
  - b
transaction:
  definition: fills/adder_txn_definition.svh
sequences:
  add: fills/sequences/adder_add_seq.svh
agent:
  driver:
    drive_trans: fills/adder_drive_trans.svh
  monitor:
    collect_trans: fills/adder_collect_trans.svh
```

## testbench.yaml

| Field | Rule |
| --- | --- |
| `name` | Required. Prefix for generated Env, Test, and package names. |
| `work_dir` | Optional project-relative directory for the local Agent library, previews, and default fill paths. Defaults to the current directory. Explicit paths stay relative to `testbench.yaml`. Generated sources still default to `tb/`. |
| `tb.dut.module`, `tb.dut.filelist` | Required for full generation. Give the DUT's RTL module name and the relative path to its RTL file list. |
| `tb.dut.ports` | Required for full generation. Map `<agent_instance>.<interface_signal>` to a DUT port name. Use `{}` when no Agent endpoints connect to the DUT. RTL supplies the widths. |
| `tb.dut.unconnected` | Optional. Give the reason for each interface endpoint left disconnected. List each interface signal in `ports` or `unconnected`. Interface-local SystemVerilog events need no entry. |
| `tb.dut.clock` | Optional. Give a single-bit DUT input `port` and a positive integer `period_ns` when TB Top drives the shared clock. |
| `tb.dut.reset` | Optional. Requires `clock`. Give a different single-bit DUT input `port`, boolean `active_low`, and a positive integer `cycles` for the reset hold time. |
| `tb.top_fill` | Optional SV code inserted into TB Top after the DUT instance and generated connections. |
| `env.agents` | Required mapping, which can be empty. Each instance has a `spec` pointing to an existing `agent.yaml` and a `mode` of `active` or `passive`. An active instance drives the signals listed in its Agent's `interface.drives`. A passive instance observes the interface. |
| `env.scoreboards` | Required mapping, which can be empty. Each entry names a Scoreboard instance, gives its `checks` fill path, and can specify a `reference_model` header. The generator includes the model header inside the Scoreboard class before the checks. Paths are relative to `testbench.yaml`. |
| `env.coverage` | Optional. `groups` maps planned covergroup IDs to SV fill paths. `{}` is the initial placeholder. |
| `tests` | Optional. When populated, it contains both `cases`, which maps planned case IDs to Virtual Sequence `body()` fills, and `hierarchical_sequences`, the shared SV Sequence fill. `{}` is the initial placeholder. |

Several Agent instances can reference the same Agent definition or observe the same DUT signal. For each DUT input, choose one driver. If TB Top generates clock or reset, connect the relevant Agent endpoints as observers. [Adder testbench example](../examples/adder/testbench.yaml)

```yaml
name: adder
tb:
  dut:
    module: Adder
    filelist: rtl/adder.f
    ports:
      agent.a: a
      agent.b: b
      agent.sum: sum
env:
  agents:
    agent:
      spec: agents/adder_agent/agent.yaml
      mode: active
  scoreboards:
    scoreboard:
      checks: fills/scoreboard_checks.svh
      # reference_model: fills/reference_model.svh
  coverage:
    groups:
      addition_cg: fills/coverage/addition_cg.svh
tests:
  cases:
    wrap_to_zero: fills/tests/wrap_to_zero_body.svh
    adder_smoke: fills/tests/adder_smoke_body.svh
  hierarchical_sequences: fills/tests/hierarchical_sequences.svh
```

## testplan.yaml

| Section | Fields |
| --- | --- |
| `dut_behaviors` | Each expected behavior has `id`, `name`, and `desc`. |
| `testpoints` | Each testpoint has `id`, `name`, `desc`, and `cases`. Each case has a globally unique `id`, along with `name`, `stimulus`, `check`, `behavior_refs`, and `coverage_refs`. |
| `covergroups` | Each group has `id`, `name`, `desc`, and `coverpoints`. Each point has `id`, `name`, `sample`, and `bins`. Each bin has `id`, `name`, and `condition`. Describe sampling and bin conditions in natural language. |

Use lower snake case for IDs and Chinese text for `name` in a complete UCAgent plan. Use behavior IDs in `behavior_refs` and `<group_id>.<point_id>.<bin_id>` in `coverage_refs`. UCAgent checks that every planned behavior and bin has at least one case and that each case references at least one behavior. `ucuvmgen` takes group IDs from `covergroups` and case IDs from `testpoints[].cases[]`. [Adder test plan example](../examples/adder/testplan.yaml)

```yaml
dut_behaviors:
- id: unsigned_add_modulo
  name: 无符号加法低位结果
  desc: 两个已知 32 位输入稳定后，sum 等于数学和的低 32 位。
testpoints:
- id: arithmetic_result
  name: 算术结果检查
  desc: 检查普通加法和 32 位边界处的回绕。
  cases:
  - id: wrap_to_zero
    name: 加法回绕到零
    stimulus: 发送 0xFFFF_FFFF + 1。
    check: Scoreboard 在稳定采样后检查 sum 等于 0。
    behavior_refs:
    - unsigned_add_modulo
    coverage_refs:
    - addition_cg.sum_range.at_limit
  - id: adder_smoke
    name: 三类算术和冒烟测试
    stimulus: 依次发送 2 + 3、0xFFFF_FFFF + 1 和 0xFFFF_FFFF + 2。
    check: Scoreboard 检查稳定后的三个结果依次为 5、0 和 1。
    behavior_refs:
    - unsigned_add_modulo
    coverage_refs:
    - addition_cg.sum_range.below_limit
    - addition_cg.sum_range.at_limit
    - addition_cg.sum_range.above_limit
covergroups:
- id: addition_cg
  name: 加法结果范围
  desc: 覆盖数学和相对于 32 位边界的三个范围。
  coverpoints:
  - id: sum_range
    name: 完整数学和
    sample: 从 Monitor 的事务读取两个操作数，零扩展到 33 位后相加。
    bins:
    - id: below_limit
      name: 低于回绕边界
      condition: 数学和小于 2^32。
    - id: at_limit
      name: 恰好回绕到零
      condition: 数学和等于 2^32。
    - id: above_limit
      name: 高于回绕边界
      condition: 数学和大于 2^32。
```

Pass the plan to the sync command with `--testplan`. The command resolves the argument from the current directory and writes the registered IDs and fill paths into `testbench.yaml`. The plan's own path is a command argument. Pass `--testplan` to full generation to validate registrations and include descriptions from the same plan.

From the `ucuvmgen` package directory, copy the example before synchronizing its configuration.

```bash
mkdir -p output
project="$(mktemp -d "$PWD/output/adder-sync-XXXXXX")"
cp -R examples/adder/. "$project/"
ucuvmgen testbench coverage -s "$project/testbench.yaml" --testplan "$project/testplan.yaml"
ucuvmgen testbench tests -s "$project/testbench.yaml" --testplan "$project/testplan.yaml"
```

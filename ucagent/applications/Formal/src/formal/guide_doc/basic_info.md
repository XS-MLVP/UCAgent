
# DUT 基本信息记录契约

在 `{OUT}/.formal_records.yaml` 中维护 `basic_info`，调用 `Check` 后核对 `{OUT}/02_{DUT}_basic_info.md`。后者是派生产物，不要直接编辑。所有列出的映射、列表和字段均须存在；无适用条目的列表写 `[]`，无时钟/复位的信号名写空字符串。组合 DUT 的 `clock_count` 写整数 `0`。

## 完整 YAML 示例

以下示例描述组合反相器，可整体作为 `basic_info` 的参考结构；实际任务必须依据当前 RTL 和规格替换信号、位宽和描述。

```yaml
basic_info:
  module_type: combinational inverter
  is_top: true
  design_type: combinational
  ports:
    inputs:
      - name: a
        width: "1"
        signal_type: data
        desc: Input bit to invert.
    outputs:
      - name: b
        width: "1"
        signal_type: data
        desc: Bitwise inverse of a.
        potential_issue: ""
  parameters: []
  core_functions:
    - Invert input a and drive output b.
  correctness_requirements:
    - b equals bitwise NOT of a for both input values.
  clock_reset:
    clock_signal: ""
    clock_count: 0
    clock_type: none
    cdc_note: none
    reset_signal: ""
    reset_type: none
    reset_init_state: not applicable
  architecture:
    ascii_diagram: "a -> NOT -> b"
    datapath: One combinational inverter connects a to b.
    control_logic: none
  parameter_impact: []
  special_units:
    arithmetic: []
    storage: []
  env_config_notes:
    clock_constraints: []
    reset_sequence: none
    input_constraints: []
  conclusion: The combinational output is the inverse of the input.
```

## 字段要求

- `module_type`、`design_type`、`conclusion` 是非空文本；`is_top` 是 YAML 布尔值。
- `ports.inputs` 与 `ports.outputs` 是列表，每项须包含 `name`、`width`、`signal_type`、`desc`；输出项另含 `potential_issue`。`parameters` 是列表，每项含 `name`、`default`、`range`、`desc`。
- `core_functions`、`correctness_requirements`、`parameter_impact` 是文本列表。
- `clock_reset` 包含 `clock_signal`、整数 `clock_count`、`clock_type`、`cdc_note`、`reset_signal`、`reset_type`、`reset_init_state`。
- `clock_count` 是非负整数。有时钟时填写主时钟输入端口的准确名称。时钟和复位必须对应两个不同的顶层输入，不能填写输出名或内部信号。生成环境使用 `clk` 和 `rst_n`，检查别名是否与其他 DUT 端口同名。
- 按 RTL 的复位条件明确填写 `reset_type`，例如 `异步低有效` 或 `同步高有效`。如 `rstn` 或 `reset_b` 在低电平复位，就填低有效。对照输入条件核对生成的复位连接、断言禁用条件和脚本中的有效电平。
- `architecture` 包含非空文本 `ascii_diagram`、`datapath`、`control_logic`。
- `special_units.arithmetic` 与 `special_units.storage` 是列表；每项含 `unit_type`、布尔 `exists`、文本 `note`。
- `env_config_notes.clock_constraints` 与 `input_constraints` 是文本列表；`reset_sequence` 是文本。

## 验收

阶段提示、RTL 和独立规格共同决定实际内容。写完后调用 `Check`；只有当前记录通过字段校验且成功重建基本信息文档，才可记录阶段日志并调用 `Complete`。技能启用时，按 `SetSkillUsage` 的当前结果登记；技能关闭时直接遵循本契约和普通文件工具。

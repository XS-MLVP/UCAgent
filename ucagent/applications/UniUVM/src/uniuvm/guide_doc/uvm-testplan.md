# testplan.yaml 编写规范

`testplan.yaml` 记录 DUT 的预期行为、功能覆盖场景和测试用例。以 DUT 规格及接口约定为依据，结合 RTL 确认可驱动的输入、可观察的输出和时序。激励、检查和采样在本文档中用自然语言描述，代码写入对应的实现文件。

## 文件结构

| 根级列表 | 内容 |
| --- | --- |
| `dut_behaviors` | DUT 对外承诺的可观察行为。 |
| `covergroups` | 仿真中需要覆盖的场景，细化到覆盖点和 bin。 |
| `testpoints` | 验证目标及其名下的用例。每条用例分别引用要检查的行为和计划命中的 bin。 |

使用空格缩进，同一映射中的键保持唯一。完整计划包含上述三个非空列表，未完成的章节可省略。各条目使用 `id` 作为稳定的引用标识符，格式为 `[a-z][a-z0-9_]*`。`name` 使用简短的中文标题，可保留协议缩写和信号名。更新仍适用的条目时保留 `id`，并核对相关引用。

## 三份清单的设计与关联

验证规划要分别确认三件事。`dut_behaviors` 回答“DUT 应该怎样表现”，`covergroups` 回答“验证应该采样哪些场景”，`testpoints` 回答“怎样驱动和检查才能验证这些行为与场景”。分别维护它们，可以逐项审阅规格是否表达完整、场景是否覆盖关键边界，以及每个用例是否有明确的激励和通过条件。

同一条行为经常适用于多个场景。例如，32 位 Adder 的低位加法规则同时适用于普通加法、恰好回绕和回绕后结果非零。反过来，同一个覆盖场景也可能需要检查多个独立的行为。行为清单和覆盖清单因此独立维护，关联统一由 `testpoints[].cases[]` 中的用例建立。

| 用例引用 | 关联关系 | 审阅依据 |
| --- | --- | --- |
| `behavior_refs` | 用例与预期行为是多对多关系。 | 用例的 `check` 应能判断每条被引用的行为。也可以按行为 ID 反查所有检查它的用例。 |
| `coverage_refs` | 用例与覆盖 bin 是多对多关系。 | 用例的 `stimulus` 应能达到每个被引用的 bin 条件。也可以按 bin 路径反查所有计划命中它的用例。 |

`testpoint` 按验证目标组织用例，具体引用写在 `case` 上。比如 Adder 示例中的 `wrap_to_zero` 和 `adder_smoke` 都检查同一条低位加法行为，且都包含恰好回绕的场景。`adder_smoke` 还会触发另外两个 bin，因此一条用例可以承接多个覆盖目标。

规划用例时，先选出有验证意义的行为与场景组合，再确定激励和判断依据。计划层面的完整性要求是每条行为都有检查、每个 bin 都有对应的激励。审阅具体风险时，还要核对关键场景下适用的行为是否确实在用例中被检查。

## DUT 预期行为

每条 `dut_behaviors` 只填写 `id`、`name` 和 `desc`。`desc` 写清适用条件、预期的可观察结果，以及结果应当出现的时序。

将共享同一规格规则的场景合并。能独立违反、且无法从另一条规则推出的要求可以单列。逐条回查规格，确认对外承诺均有条目承接。对于只有 `sum` 输出的 32 位组合加法器，一条“输入稳定后 `sum` 等于数学和的低 32 位”即可涵盖正常加法和溢出回绕。如果规格另外规定了独立的 `carry_out` 输出，可以单列进位输出的规则。

## 功能覆盖率

| 层级 | 字段 | 填写规则 |
| --- | --- | --- |
| 覆盖组 `covergroups[]` | `id`、`name`、`desc`、`coverpoints` | 将相关场景归为一组。`desc` 写明覆盖范围及关键边界。新建提纲时填写 `id`、`name` 和 `desc`。 |
| 覆盖点 `coverpoints[]` | `id`、`name`、`sample`、`bins` | 围绕一个观察量或有明确意义的条件组合。`sample` 写明采样事件、来源及计算方式。 |
| 覆盖分档 `bins[]` | `id`、`name`、`condition` | `condition` 定义该档的命中条件，写明必要的范围、边界和组合条件。 |

围绕规格行为选择适用的常规路径、边界、错误、状态变化和联合场景。覆盖组按验证意图组织，分档要有可以区分的覆盖目标。关键联合场景可以用普通覆盖点的多个 bin 表达，条件来自同一次采样。细化后回查 `desc`，确认每个关键边界和联合场景都有 bin 承接。

## 验证目标和用例

`testpoints` 以验证意图分组。提纲条目填写 `id`、`name` 和 `desc`，其中 `desc` 说明要验证的目标。共享验证意图的行为和场景可以归入同一目标。完整计划中，每个 `testpoint` 包含一个或多个可独立实现的 `cases`。

| Case 字段 | 填写规则 |
| --- | --- |
| `id` | 在整个计划中唯一，用于标识后续实现的用例。 |
| `name` | 简短的中文用例标题。 |
| `stimulus` | 描述初始条件、输入、操作步骤或随机约束。 |
| `check` | 描述观察对象、预期结果和判断时机，明确通过条件。 |
| `behavior_refs` | 引用一条或多条 `dut_behaviors[].id`。每个引用都须有对应检查。 |
| `coverage_refs` | 引用用例有意命中的 bin，格式为 `"<覆盖组ID>.<覆盖点ID>.<bin ID>"`。用例只有行为检查目标时填 `[]`。 |

引用使用带双引号的字符串，同一列表内保持唯一。为每个 bin 指明能够达到其条件的激励。定向用例可以指定边界输入，约束随机用例要说明输入范围、关键约束和完成条件。宽范围随机用例如需承担稀有边界，应写明如何通过约束或操作步骤达到该边界。

## 完整性检查

- 每个 DUT 预期行为至少关联一个实际检查它的用例。
- 每个覆盖 bin 至少关联一个有明确触发方式的用例。
- 从每个用例反查 `stimulus` 与 `coverage_refs` 的对应关系，以及 `check` 与 `behavior_refs` 的对应关系。计划引用表达覆盖意图，实际 bin 命中由仿真报告确认。

## Adder 示例

下面的计划用一条行为描述组合加法规则，用三档覆盖描述数学和与 32 位边界的关系。普通加法和回绕用例可以检查同一条 DUT 行为。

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
    - "unsigned_add_modulo"
    coverage_refs:
    - "addition_cg.sum_range.at_limit"
  - id: adder_smoke
    name: 三类算术和冒烟测试
    stimulus: 依次发送 2 + 3、0xFFFF_FFFF + 1 和 0xFFFF_FFFF + 2。
    check: Scoreboard 检查稳定后的三个结果依次为 5、0 和 1。
    behavior_refs:
    - "unsigned_add_modulo"
    coverage_refs:
    - "addition_cg.sum_range.below_limit"
    - "addition_cg.sum_range.at_limit"
    - "addition_cg.sum_range.above_limit"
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

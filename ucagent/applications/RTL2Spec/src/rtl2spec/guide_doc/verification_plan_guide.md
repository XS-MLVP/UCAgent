
# 验证计划写作指南

**交付物**：`{OUT}/{DUT}_verification_plan_zh.md`。填写 scaffold（通用 RTL 用 generic_scaffold）生成的验证计划骨架，写清楚怎样检查当前设计，不预测测试结果。在开头链接同目录的设计文档；引用其中的行为 `P-*` 和接口。两份文档共用的证据 `E-*` 和开放项 `OPEN-*` 在本计划各定义一次。

## 从行为写检查点

先读组件的“功能和特性描述”确定配置和能力边界，再逐条跟踪“接口和数据流”下的 `P-*`。区分请求被接受、结果可用和对端消费；同一组件的多条流程分别建立检查，不能用组件名替代行为编号。

若设计图帮助定位采样点，从设计附录“图示依据”引用对应的 `FIG-*` 图 ID，写明哪个事件触发、何时比较、禁止推断哪些周期；不重画图，不以示意图替代 RTL 依据或仿真结果。设计文档中的参考草图只用于专家复核，不是已证实的设计图；如它影响某个检查，只引用其 `OPEN-*` 并注明依赖的资料，不当作已有图号或执行证据。

1. 按风险列出验证目标、优先级、观察者及采样时刻。在“功能分组”定义 `FG-*` 与 `FC-*`；在 Testplan 每行定义一个 `CK-*`（包括 Cover），给出关联 FC、P、激励、可判定的预期结果、覆盖/场景和关闭条件。用端口和事务历史描述采样，不把内部控制 FSM 当作激励或完成事件。
2. 区分接受、等待、结果消费和取消。完成分箱按有效握手采样；等待或饥饿分箱按有效等待条件采样，不能要求同时完成握手。只在对应检查通过时计入覆盖。这是采样规则，不是已采集的覆盖率。
3. 分开写环境 Assume、设计 Assert 和可达性 Cover；即使未实现也要说明适用条件、预期观测或限制。验证策略与这三个段落均需有实质说明。附录 B 的场景写参与者、前置条件、动作、观察和验收标准；需要寄存器时引用设计文档内置寄存器的字段，不重复定义地址。

## 按操作复用知识库

先从本模块找出一笔操作的发起者、接受条件、可观察结果、允许的间隔和取消条件。可调用 `RTL2SpecCommand(action='knowledge', module='{DUT}')` 查看目录，加 `knowledge_id='back_to_back'` 按场景反查，或传一个主题或行为 ID。核实 `applies_when`、`confirm`、`requires` 和引用的版本。用 `fault` 检查激励能否暴露错误，按 `stimulus`、`sample`、`coverage`、`check` 细化激励、采样、分档和判据。没有合适条目也要按本指南从原始资料独立规划。

多笔请求在途时可查 `transaction`。写清接收和完成的采样沿、按队首或标识匹配、同号复用和同拍撤销优先级。既核对每个返回的归属，也从接受开始逐笔追踪应完成而未完成的操作。说明等待计时和对端前提，无依据不设超时。

采证后可用以下参数调用 `RTL2SpecCommand`，一次只描述一个接口。替换为真实模块、配置、端口和依据；香山用 `instantiate`，通用 RTL 用 `generic_instantiate`。这是只读调用，不要求新增文件。

```json
{
  "action": "generic_instantiate", "module": "GenericBlock", "config": "Generic",
  "operation": {
    "kind": "enabled_register",
    "ports": {"clock": "clock", "reset": "reset", "enable": "enable", "data": "data_in", "result": "data_out"},
    "source": "rtl",
    "basis": "GenericBlock.sv:11-16：同步复位优先，非复位沿仅由 enable 控制整字写入；未见额外等待条件。",
    "scenarios": {"back_to_back": "allowed", "after_reset": "allowed", "unselected_change": "allowed"}
  }
}
```

两个模板都限定为上升沿、同步高有效清零、整字直接采入，输入 `clock`、`reset`、`data`，等宽输出 `result`。核实不存在额外写入、屏蔽、撤销或重试。不要为套用模板而省略条件。

| `kind` | 其余端口角色与条件 | 可评估的场景 |
| --- | --- | --- |
| `enabled_register` | 输入 `enable` 为 1 时写入，否则保持 | `back_to_back` 连写；`after_reset` 解除后首沿可写；`unselected_change` 禁写时改变输入 |
| `ready_valid_sink` | 输入 `valid` 与 DUT 输出 `ready` 同为 1 才接收；输出 `commit` 在该沿更新为二者的逻辑与，仅标记接收，不表示处理器提交 | `back_to_back` 连续接收；`wait_resume` 需单独分析阻塞与恢复 |

`basis` 写明资料位置及判断理由。`source` 填 `rtl`（实现推导，待确认）、`spec`（有可回查的独立要求）、`conflict`（冲突）或 `unknown`（缺证）。逐项判断 `scenarios`：`allowed` 允许、`forbidden` 禁止并说明依据、`unknown` 或省略表示待确认。连续两拍请求不等于连续两拍接受，不能驱动 DUT 的输出制造握手。

- 复读 `evidence` 对应行及上下文，单独核实 `basis`。工具匹配不能证明规格正确、场景可达或方向以外的协议义务。`design` 经核实写入设计文档的 `P-*`；`verification` 里的 `case`、`check`、`sample` 分别用于 `CASE-*`、`CK-*`、`COV-*`，引用同一行为。例：连续写入时两次更新都要比较，不只比较末值；先识别相邻写入事件，关联检查通过才计入覆盖。
- `open` 回查后仍未解决的在验证计划登记 `OPEN-*`；`excluded` 说明排除原因；`manual` 单独补写。未匹配不表示没有该功能。不要粘贴调用记录、引入知识库 ID 作为文档标签，或把候选当作执行结果。

## 追溯与签核自查

- 每个设计行为至少关联一个检查，或在设计行为中引用仍为 Open/Deferred 的 `OPEN-*` 解释规划缺口。不要求每个行为都有独立恢复场景、formal 属性或覆盖项。发现行为缺证时在本计划登记，再引用该项，不另编一套编号。
- `COV-*` 在 Coverage Summary、`CASE-*` 在场景标题定义。一个检查可关联多个行为、场景和覆盖项。附录 A 中 FC 的分组和行为、CK 的 FC/CASE/COV 要与 Testplan 一致；Testplan 行号从 1 开始，可写 `1,3-5`。例如下方的 `P-FORWARD` 由 `CK-EVENT-RESULT` 检查，组合输出稳定且等值检查通过后才采样 `COV-NORMAL`。
- 本工作流没有运行仿真、formal、综合或覆盖统计。Coverage 状态使用 Planned、Unrun、Open、Blocked 或 NotApplicable；属性/CK 实现状态使用 Planned、Implemented、Unrun、Blocked 或 NotApplicable，签核使用 OPEN、Blocked 或 NotApplicable。NotApplicable 必须有相邻的适用性说明；Implemented 仅表示已写实现，不表示已编译或通过。正式属性类型为 Assume、Assert 或 Cover。
- 验证计划保留全部签核行。Formal / assertion 和 Regression / coverage 使用 Unrun、Open、Blocked、Planned 或有说明的 NotApplicable。I/O mapping、Testplan 等文档检查可以 Pass；文档状态可为 Draft、Review、Frozen，但 Frozen 不代表硬件验证完成。质量报告若重复记录状态，使用 `项目 | 状态 | 依据`（英文可用 `Item | Status | Evidence`）表，并与验证计划一致。Proved、Covered、验证 Pass/Closed 等声明不能由自述文字或文件名证明。
- 删除模板注释和占位符，保留规范表头、列顺序及标题前后空行。两份草稿就绪后按 guide_doc/quality_review_guide.md 另写质量报告。运行 metadata/generic_metadata 同步基线；需要诊断时运行 validate/generic_validate，再按 guide_doc/source_review_guide.md 逐项复核。

## 设计依据与范围

- 在“适用性”给出软件寄存器映射、软件配置各自的 Present 或 None，及关键时序涉及的 P-* 列表（纯组合等无需图时填 None）。每行解释理由并引用 E-*。两个 Present 决定是否保留“内置寄存器”及附录“寄存器明细”、是否单列软件配置，二者独立判断；每个关键时序行为须有对应时序图。
- “开放项”逐项记录未证实内容、影响、关闭动作及 Open、Deferred 或 Closed。没有开放项时保留表头。文档状态与签核表一致；设计图数包括正式架构定位图，不计参考草图。定位图只说明功能位置，不从底图读取验证参数或采样时刻。
- “证据索引”给出每个 E-* 的本地路径、从 1 开始的行范围、基线和结论。相关源代码使用清单中的 E-REL-*，填写该文件自己的路径与 SHA-256；不能用顶层摘要替代。计划不复制设计图源，复现时将图 ID、驱动、采样与期望写进相应 CASE 和 CK。

## 完整验证计划示例

以下计划对应 guide_doc/design_document_guide.md 的 ExampleBlock 设计文档及输入 RTL。沿用其中的端口、`P-FORWARD` 和 `E-RTL-01`，不把示例结论套用到当前 DUT。需要带寄存器、等待条件或分次访问的配套实例时，见 guide_doc/peripheral_example.md 和 guide_doc/counter_example.md。

`ExampleBlock_verification_plan_zh.md`：

````markdown

# ExampleBlock 验证计划

> 模板结构版本：v21.0.0

接口与功能见[设计文档](ExampleBlock_design_document_zh.md)。

## 验证策略与 Testplan

### 验证策略

用已知输入值验证组合等值关系；覆盖全零、全一和代表性的中间值。复位切换时仍检查等值关系，不制造不存在的恢复事务。

**优先级原则**

- `P0`：组合等值检查及输入有效性约束。
- `P1`：全零/全一边界及复位不影响路径的检查。
- `P2`：补充随机已知值，提高数据取值覆盖。

### 验证架构与采样点

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| `stimulus` | 产生合法和边界值 | `input.data` | 输入值 |
| `monitor` | 采集组合输出 | `output.data` | 输出值 |
| `checker` | 比较输入和输出 | 输入 / 输出 | 等值检查 |
| `formal harness` | 不适用 | N/A | 未执行 |

### 功能分组

`<FG-API>`

- FC-INPUT-CONTRACT：采样前输入为稳定的已知 8 位数据。

`<FG-CORE>`

- FC-BEHAVIOR：组合输出始终与稳定输入一致。

`<FG-RECOVERY>`

- FC-RECOVERY：确认复位未参与数据路径，没有取消或恢复事务。

### Testplan


| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | `FC-INPUT-CONTRACT` | `CK-API-INPUT` | Assume | `P-FORWARD` | Assertion | 输入为已知 8 位值 | output.data | `COV-NORMAL` / `CASE-NORMAL` | 测试通过 |
| P0 | `FC-BEHAVIOR` | `CK-EVENT-RESULT` | Seq | `P-FORWARD` | Scoreboard | 输入变化 | 输出等于输入 | `COV-NORMAL` / `CASE-NORMAL` | 测试通过 |
| P1 | `FC-RECOVERY` | `CK-RECOVERY` | Seq | `P-FORWARD` | Scoreboard | 保持非零输入并切换复位 | 输出仍等于输入 | `COV-RECOVERY` / `CASE-RECOVERY` | 两种复位电平下等值检查通过 |
| P1 | `FC-BEHAVIOR` | `CK-COVER-BOUNDARY` | Cover | `P-FORWARD` | Coverage | 驱动全零和全一数据 | 稳定输出与输入一致 | `COV-BOUNDARY` / `CASE-BOUNDARY` | 两个边界分箱在等值检查通过后命中 |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `COV-NORMAL` | 正常组合路径 | 组合稳定后的等值检查 | 0x55、0xaa | 输入取值 | 未知输入不采样 | 等值检查通过 | 两个代表值均命中 | Planned |
| `COV-BOUNDARY` | 全零/全一边界 | 组合稳定后的等值检查 | 0x00、0xff | 输入 x 输出 | 未知输入不采样 | 等值检查通过 | 两个边界值均命中 | Planned |
| `COV-RECOVERY` | 复位不影响转发 | 复位切换后组合稳定 | reset=0、reset=1 | 复位电平 x 非零输入 | 未知输入不采样 | 等值检查通过 | 两种复位电平均命中 | Planned |

## 形式化属性契约

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | 时钟和复位输入均未用于数据路径 | `E-RTL-01` |
| X 态与未知值 | 仅采样已知输入 | `OPEN-FORMAL-01` |
| 公平性与等待界限 | 不适用，无仲裁 | `E-RTL-01` |
| Harness 边界 | 组合输入到输出 | `E-RTL-01` |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | Assume | 输入为已知值 | 未实现 | Planned | OPEN |
| `CK-EVENT-RESULT` | Assert | 输出等于输入 | 未实现 | Planned | OPEN |
| `CK-RECOVERY` | Assert | 复位任意电平下输出等于输入 | 未实现 | Planned | OPEN |
| `CK-COVER-BOUNDARY` | Cover | 边界值可达 | 未实现 | Planned | OPEN |

### Assume

CK-API-INPUT：比较时输入不含 X/Z。仿真驱动需给组合逻辑稳定的时间；形式化检查使用组合约束，无公平性假设。

### Assert

CK-EVENT-RESULT：已知输入条件下输出等于当前输入。CK-RECOVERY：复位保持任意电平时该关系仍成立，不依赖复位历史。属性尚未实现或运行。

### Cover

CK-COVER-BOUNDARY：在组合等值关系成立时分别到达全零和全一输入。此处仅定义目标，尚无覆盖结果。

## 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | `E-RTL-01` |
| Testplan | Review | `FC-BEHAVIOR` |
| Formal / assertion | Unrun | `OPEN-FORMAL-01` |
| Regression / coverage | Unrun | `OPEN-FORMAL-01` |
| 当前文档状态 | Draft | `OPEN-FORMAL-01` |

## 设计依据与范围

### 适用性

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | None | 无软件访问接口，E-RTL-01 |
| 软件配置 | None | 直连路径没有软件使能，E-RTL-01 |
| 关键时序 | None | 无采样边沿或事务顺序，E-RTL-01 |

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| `OPEN-FORMAL-01` | 未运行形式化工具 | Formal / assertion | 编译并运行属性，保存工件 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 文档状态 | Draft |
| 适用配置 | `DefaultConfig` |
| 设计图数 | 0 |

### 证据索引

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| `E-RTL-01` | RTL/ports | `outputs/evidence/ExampleBlock.sv:1-8` | `fixture/DefaultConfig` | `组合转发` |

## 附录 A：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| `FC-INPUT-CONTRACT` | `FG-API` | 已知且稳定的输入 | `P-FORWARD` | 1 |
| `FC-BEHAVIOR` | `FG-CORE` | 组合等值 | `P-FORWARD` | 2,4 |
| `FC-RECOVERY` | `FG-RECOVERY` | 复位不影响等值 | `P-FORWARD` | 3 |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | `FC-INPUT-CONTRACT` | 数据一致 | Assume | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-EVENT-RESULT` | `FC-BEHAVIOR` | 数据一致 | Assert/Seq | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-RECOVERY` | `FC-RECOVERY` | 数据一致 | Assert/Seq | Planned | `CASE-RECOVERY` | `COV-RECOVERY` | OPEN |
| `CK-COVER-BOUNDARY` | `FC-BEHAVIOR` | 全零和全一可达 | Cover | Planned | `CASE-BOUNDARY` | `COV-BOUNDARY` | OPEN |

## 附录 B：场景视角 Test Case


### CASE-NORMAL：转发数据

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 生产者、DUT、检查器 | 组合路径稳定 | `input.data` | `output.data` 等于输入 | `FC-BEHAVIOR`, `CK-EVENT-RESULT` |

**参与者与前置条件**：生产者驱动已知数据；检查器等待组合传播稳定后采样。

1. 产生合法 input.data。
2. 组合路径稳定。
3. 观察 output.data。

**验收标准**：output.data 等于 input.data；引用 P-FORWARD、CK-EVENT-RESULT、COV-NORMAL。

### CASE-BOUNDARY：取值边界

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 生产者、DUT、检查器 | 输入可取全零和全一 | `0x00`, `0xff` | 输出保持等值 | `FC-BEHAVIOR`, `CK-COVER-BOUNDARY` |

**参与者与前置条件**：输入取全零和全一。

1. 施加边界值。
2. 观察输出一致。

**验收标准**：输出与输入一致；引用 P-FORWARD、CK-COVER-BOUNDARY、COV-BOUNDARY。

### CASE-RECOVERY：恢复适用性

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 生产者、DUT、检查器 | 输入稳定为非零值 | 切换 control.reset | 输出保持等于输入 | `FC-RECOVERY`, `CK-RECOVERY` |

**参与者与前置条件**：该组合模块没有恢复资源；本场景只检查复位不影响组合路径。

1. 保持 input.data 为 0x55。
2. 分别驱动 control.reset 为 0 和 1，等待组合传播稳定。
3. 两次均比较 output.data 与 input.data。

**验收标准**：两种电平均保持等值；引用 P-FORWARD、CK-RECOVERY、COV-RECOVERY。


### CASE-EXTRA：其他场景

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| N/A | 无额外场景 | N/A | N/A | N/A |

无额外场景。
````

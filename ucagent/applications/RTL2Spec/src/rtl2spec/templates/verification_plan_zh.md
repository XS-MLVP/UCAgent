
# [DUT] 验证计划

> 模板结构版本：v21.0.0

<!-- 输出 {OUT}/{DUT}_verification_plan_zh.md。按 guide_doc/verification_plan_guide.md 写作，开头链接同目录的设计文档。引用各组件“接口和数据流”中定义的 P-* 和逻辑接口，在本计划统一定义 E-* 与 OPEN-*。用公开可观察事件写检查和场景；不把内部控制 FSM 作为采样点。删除模板说明。 -->

[配套设计文档](design_document_zh.md)

## 验证策略与 Testplan

### 验证策略

[按 P0/P1/P2 风险说明使用 assertion、scoreboard、reference model、simulation、formal 或 coverage 的原因。不要在这里重新定义功能行为。]

**优先级原则**

- `P0`：[数据、顺序、死锁或恢复失败风险。]
- `P1`：[边界、竞争、配置或性能风险。]
- `P2`：[可观测性和非关键覆盖风险。]

### 验证架构与采样点

<!-- GENERATOR: 对需要图解的场景，引用设计附录“图示依据”中的 FIG- 图 ID，说明何时采样、比较什么、什么情况不检查，不复制图源。待专家补图及参考草图只引用其 OPEN-*，不作为波形或执行证据。 -->

<!-- GENERATOR: 描述验证组件的职责和可复核工件，不把验证环境实现细节写成 DUT 设计事实。 -->

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| `stimulus` | [产生合法和边界事务] | [逻辑接口] | [输入采样条件] |
| `monitor` | [采集接受、完成、取消事件] | [逻辑接口 / 状态] | [事件或 transaction] |
| `checker` | [按队首或事务标识核对结果、顺序和撤销；从接受沿追踪未返回项] | [monitor / reference] | [完成期限、计时前提及检查工件] |
| `formal harness` | [定义时钟、复位、约束和观察范围] | [DUT / assumptions] | [属性编译或证明工件] |

### 功能分组

`<FG-API>`

- FC-INPUT-CONTRACT：[接口和协议风险。]

`<FG-CORE>`

- FC-BEHAVIOR：[核心行为风险。]

`<FG-RECOVERY>`

- FC-RECOVERY：[取消、错误和恢复风险。]

### Testplan

<!-- GENERATOR: 每行一个 CK；激励条件、观察结果和关闭条件必须可判定，并引用设计文档定义的 P-*。复用候选时分别写出场景触发、逐次判断和计入覆盖的条件。缺证或冲突引用 OPEN-*。 -->

| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | `FC-INPUT-CONTRACT` | `CK-API-INPUT` | Assume | `P-[NAME]` | Assertion | [合法协议条件] | [逻辑接口观察] | `COV-NORMAL` / `CASE-NORMAL` | [可判定条件] |
| P0 | `FC-BEHAVIOR` | `CK-EVENT-RESULT` | Seq | `P-[NAME]` | Scoreboard | [事务激励] | [结果和顺序] | `COV-NORMAL` / `CASE-NORMAL` | [可判定条件] |
| P1 | `FC-RECOVERY` | `CK-RECOVERY` | Seq | `P-[NAME]` | Assertion + scoreboard | [flush/replay/cancel/error] | [存活/取消事务结果] | `COV-RECOVERY` / `CASE-RECOVERY` | [可判定条件] |
| P1 | `FC-BEHAVIOR` | `CK-COVER-BOUNDARY` | Cover | `P-[NAME]` | Coverage | [边界输入] | [可观察结果] | `COV-BOUNDARY` / `CASE-BOUNDARY` | [覆盖关闭条件] |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `COV-NORMAL` | [正常事务] | [完成且通过检查的事件] | [代表值] | [功能交叉] | [忽略条件] | [checker/scoreboard 通过] | [命中要求] | Planned |
| `COV-BOUNDARY` | [边界和背压] | [边界握手或等待事件] | [满/空/最大并发] | [边界交叉] | [忽略条件] | [结果有效] | [命中要求] | Planned |
| `COV-RECOVERY` | [恢复和错误] | [恢复完成事件] | [flush/replay/error] | [恢复类型 x 在途事务历史] | [非法激励] | [恢复检查通过] | [命中要求] | Planned |

## 形式化属性契约

<!-- GENERATOR: 公式可写为伪代码，但必须绑定逻辑接口和 P-/CK-ID；未编译、未证明或未覆盖不得声称通过。 -->

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | [时钟、复位极性、释放条件] | [E-* / OPEN-*] |
| X 态与未知值 | [采样、屏蔽或禁止规则] | [E-* / OPEN-*] |
| 公平性与等待界限 | [仲裁、公平性或最大等待周期] | [参数 / OPEN-*] |
| Harness 边界 | [绑定层级、假设输入、观察输出] | [路径 / OPEN-*] |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | Assume | [协议和输入稳定] | [待实现/位置] | Planned | OPEN |
| `CK-EVENT-RESULT` | Assert | [结果和顺序] | [待实现/位置] | Planned | OPEN |
| `CK-RECOVERY` | Assert | [取消与恢复隔离] | [待实现/位置] | Planned | OPEN |
| `CK-COVER-BOUNDARY` | Cover | [边界路径可达] | [待实现/位置] | Planned | OPEN |

### Assume

[写时钟、复位、历史有效条件和输入假设；不约束 DUT 输出正确性。]

### Assert

[写每个 Assert 的触发、结果、存活事务、取消事务、顺序和同周期优先级。]

### Cover

[写每个 Cover 的有效采样事件、分箱、交叉和关闭工件。]

## 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | [Pass / Blocked] | [设计文档端口明细的证据或开放项] |
| Testplan | [Pass / Review] | [FC / CK 追溯] |
| Formal / assertion | [Unrun / Open / Blocked / Planned / NotApplicable 及理由] | [编译、证明或 OPEN-*] |
| Regression / coverage | [Unrun / Open / Blocked / Planned / NotApplicable 及理由] | [测试或覆盖工件] |
| 当前文档状态 | [Draft / Review / Frozen] | [质量报告或 OPEN-*] |

## 设计依据与范围

### 适用性

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | [Present 或 None] | [有无地址映射的理由及 E-*] |
| 软件配置 | [Present 或 None] | [有无软件配置路径的理由及 E-*] |
| 关键时序 | [需配图的 P-* 列表或 None] | [关键采样边界或无需时序图的理由及 E-*] |

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-[NAME] | [未证实的结论] | [影响范围] | [补充证据和验收动作] | [Open/Deferred/Closed] |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 适用配置 | `[config]` |
| 文档状态 | [Draft/Review/Frozen] |
| 设计图数 | [正式图数量] |

### 证据索引

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| E-[NAME] | [来源类型] | [文件路径与行号] | [基线及配置] | [支持的结论] |

## 附录 A：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| `FC-INPUT-CONTRACT` | `FG-API` | [目标] | `P-[NAME]` | [row] |
| `FC-BEHAVIOR` | `FG-CORE` | [目标] | `P-[NAME]` | [row] |
| `FC-RECOVERY` | `FG-RECOVERY` | [目标] | `P-[NAME]` | [row] |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | `FC-INPUT-CONTRACT` | [目标] | Assume | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-EVENT-RESULT` | `FC-BEHAVIOR` | [目标] | Assert/Seq | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-RECOVERY` | `FC-RECOVERY` | [目标] | Assert/Seq | Planned | `CASE-RECOVERY` | `COV-RECOVERY` | OPEN |
| `CK-COVER-BOUNDARY` | `FC-BEHAVIOR` | [目标] | Cover | Planned | `CASE-BOUNDARY` | `COV-BOUNDARY` | OPEN |

## 附录 B：场景视角 Test Case

<!-- GENERATOR: 场景只描述参与者动作、前置条件、阶段结果和验收标准；功能算法只引用设计文档中的 P-*，不在这里重新定义。CASE-NORMAL、CASE-BOUNDARY 和 CASE-RECOVERY 按 DUT 实际能力和本次覆盖范围选择，不适用时删除对应段并在范围或开放项中说明。 -->

<!-- STRUCTURE: repeat min=0 -->

### CASE-NORMAL：[正常场景]

<!-- CONDITIONAL: 若软件或上游必须按顺序操作，给出适用配置、初始条件及可执行步骤：步骤｜软件/上游动作｜等什么事件｜应观察什么。用寄存器/字段名引用设计文档“内置寄存器”，不重复地址定义。有可验证的误用时，在边界场景对照仅改变一个条件的结果。 -->

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [初始事务历史、配置和资源] | [逻辑接口 / transaction] | [输出或状态] | [`FC-*`, `CK-*`] |

**参与者与前置条件**：[生产者、DUT、消费者和初始事务历史。]

1. [产生合法输入。]
2. [完成接受和处理。]
3. [观察输出或状态结果。]

**验收标准**：[引用 `P-*`、`CK-*` 和 `COV-*` 的可判定结果。]

<!-- STRUCTURE: repeat min=0 -->

### CASE-BOUNDARY：[资源边界场景]

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [满/空、背压、最大并发或竞争] | [边界 transaction] | [保持、优先级和结果] | [`FC-*`, `CK-*`] |

**参与者与前置条件**：[满/空、backpressure、最大并发或同周期竞争。]

1. [施加边界条件。]
2. [观察保持、优先级和结果。]

**验收标准**：[引用 `P-*`、`CK-*` 和 `COV-BOUNDARY`。]

<!-- STRUCTURE: repeat min=0 -->

### CASE-RECOVERY：[异常或恢复场景]

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [flush、replay、cancel、error 或不适用] | [恢复 transaction] | [存活/取消事务和恢复结果] | [`FC-*`, `CK-*`] |

**参与者与前置条件**：[flush、replay、cancel、error 或说明不适用。]

1. [施加恢复事件。]
2. [区分存活事务和取消事务。]
3. [观察恢复后的新事务。]

**验收标准**：[引用 `P-*`、`CK-*` 和 `COV-RECOVERY`。]

<!-- STRUCTURE: repeat min=0 -->

### CASE-[NAME]：[其他场景]

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [场景前置条件] | [逻辑接口 / transaction] | [可观察结果] | [`FC-*`, `CK-*`] |

[补充场景的前置条件、动作、结果和验收标准。]

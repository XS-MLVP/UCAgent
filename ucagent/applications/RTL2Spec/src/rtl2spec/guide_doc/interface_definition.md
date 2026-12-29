

# 可选输入：用户接口定义

如果你知道一组端口连接谁、使用什么协议，或在什么条件下传输数据，可以把这些约定交给 RTL2Spec。它会把约定写入设计文档，并逐条记录 RTL 证据或待确认的问题。可以只写已确认的接口或端口。只有 RTL 时，直接启动即可。

## 文件放在哪里

在 `rtl2spec.yaml` 中找到 `rtl2spec.workspace` 和 `rtl2spec.module`。启动前，在该工作区的 `inputs/` 下新建 `<模块名>.interfaces.json`，用 UTF-8 保存。比如模块名是 `GenericBlock`，文件就是 `inputs/GenericBlock.interfaces.json`，与放源码的 `inputs/GenericBlock/` 目录同级。通用 RTL、香山及各自的 FM-Agent 流程都从这里读取，无需在 YAML 中登记路径。

## 怎样填写

顶层只写 `module` 和 `interfaces`。`module` 与启动配置中的模块名完全一致，区分大小写。`interfaces` 是非空数组，一组共同完成某个功能的端口写成一项，例如一组数据传输信号，或一条独立的错误通知线。

| 每个接口的字段 | 填写方法 |
| --- | --- |
| `name` | 给这组信号起一个唯一的逻辑名，如 `stream.in`。这个名字会出现在附录“接口分组”和端口明细。 |
| `purpose`（可选） | 用一句话说明整组端口协同完成的工作。例如 `gpio.a` 的用途可以是“读取外部引脚、输出数据并控制每一位引脚的方向”。协议身份由 `kind` 和标准接口的 `protocol` 单独记录。没有用途声明时省略此键即可。 |
| `kind`、`protocol`、`version` | 已确认采用某个标准时，填 `"kind": "standard"`，同时写具体的协议名和版本。只知道协议名时，`version` 可写 `"未指定"`。项目自行约定的接口填 `"kind": "custom"`，省略 `protocol` 和 `version` 两个键。仅凭 `valid`、`ready` 等信号名无法判断标准时，可先略过这一组。 |
| `peer` | 从 DUT 看，对端是谁、负责什么，如 `上游发送方`。 |
| `clock`、`reset` | 写明采样时钟和边沿，以及复位的有效电平、同步或异步方式及对本接口的影响。纯组合接口可据实写 `组合输出，无采样时钟`、`无复位`。 |
| `ports` | 至少列一个端口。每项的 `name` 抄当前配置下 RTL 顶层的实际端口名，`shape` 填方向和位宽，`role` 说明信号作用，如 `接收就绪`。每个物理端口在整个文件中只能列一次。共用时钟和复位可在各接口的 `clock`、`reset` 中引用。 |
| `rules` | 至少写一条，每条单独成一个字符串。写清条件、责任方和可观察结果。例如将“支持反压”写成“等待接收期间，上游保持有效和数据。”这样评审时能区分 DUT 的保证和对端的义务。 |

只有用户确认或权威设计资料明确给出协议名和版本时，才把接口标为 `standard`。仅凭 `valid`、`ready`、信号命名或相似时序不能认定符合某个标准；无法确认时，按已知约定标为 `custom`，或暂不声明该组。标准接口的 `rules` 还应写明当前设计支持的特性及不支持、旁路或改写的特性，避免把“使用某协议”误写成“完整支持该协议”。

`shape` 把方向和位宽用 `/` 连接，方向从 DUT 看。`input logic enable` 写 `I/1`，`output logic [31:0] data_out` 写 `O/32`。双向端口 `inout wire [7:0] bus [0:3]` 写 `IO/8[0:3]`。参数化位宽使用**本次构建配置生效后的数值**。

使用严格 JSON，键名和字符串用双引号，末项后不加逗号，文件中不写注释。键名和同一接口内的规则不能重复。描述文字用非空单行纯文本，每项最多 1024 字符，词间只用一个空格，避免首尾空白、反引号、反斜杠、HTML 注释和 Markdown 加粗标记。

### 按需填写每根信号的属性

在 `ports` 的对应项里加一个 `attributes` 对象，只填已知的属性，各值都是字符串。不掌握任何属性时省略整个对象。接口级 `clock`、`reset` 描述整组约定，信号级属性描述具体引脚。例如总线在上升沿传输，同组复位输入仍可以异步断言。

| `attributes` 中的键 | 怎样填写 | 核对时看什么 |
| --- | --- | --- |
| `active_state` | `high` 高有效、`low` 低有效、`not_applicable` 无有效电平（如数据总线）。 | 看复位或使能的实际判定条件。数据总线的零值也可能是有效数据。 |
| `synchronous_to` | 写 IP 内部采样输入或驱动输出的时钟及已知边沿，如 `pclk 上升沿`。异步输入写 `asynchronous`，无对应时钟的组合直通或时钟引脚本身可写 `none`。 | 顺着端口找采样点或驱动点。外部接收方应在哪个沿采样，可另写入 `rules`。 |
| `registered` | `yes` 表示端口直接连接 IP 边界内的寄存器（简单缓冲除外），`no` 表示没有直接寄存连接。明确不适用时写 `not_applicable`，未知则省略。 | 看端口到寄存器之间是否经过组合逻辑。`no` 的信号也可能属于同步接口。 |
| `exists_when` | 始终引出时写 `always`，条件引出时写构建条件，如 `HAS_ERROR_PORT == 1`。 | 结合参数或生成源码确认引脚本身是否存在。运行时使能可能只屏蔽功能。 |
| `power_domain` | 写集成约定中的电源域名，如 `PD_GPIO`。 | 单时钟域不能推出单电源域。若用户给了域名但输入源码无法佐证，保留声明并登记开放项。 |

文件针对**当前配置**。只列本次 RTL 中实际存在的端口，即使填写了 `exists_when`，缺少这个端口仍会报错。该条件作为待核对的文字保存，工具不会执行表达式。若裁剪影响接线，在“接口分组”说明适用配置和缺少的通路。

## 完整输入示例

以下为虚构模块 `StreamBridge` 的完整输入，可作为同时含两种接口的填写样板。上游按 AXI4-Stream 约定发送数据，独立的错误通知线按项目自己的脉冲约定工作。套用样板时，要把端口名、形状和行为换成自己模块的实际约定。

```json
{
  "module": "StreamBridge",
  "interfaces": [
    {
      "name": "stream.in", "kind": "standard", "protocol": "AXI4-Stream", "version": "未指定",
      "purpose": "从上游接收可暂停的数据流",
      "peer": "上游发送方", "clock": "aclk 上升沿采样", "reset": "aresetn 低有效，复位期间不接收",
      "ports": [
        {"name": "s_valid", "shape": "I/1", "role": "数据有效",
         "attributes": {"active_state": "high", "synchronous_to": "aclk 上升沿"}},
        {"name": "s_ready", "shape": "O/1", "role": "接收就绪"},
        {"name": "s_data", "shape": "I/32", "role": "数据"}
      ],
      "rules": ["有效与就绪同时为高时，接收方在采样沿接收一笔数据。", "等待接收期间，上游保持有效和数据。"]
    },
    {
      "name": "error.notify", "kind": "custom", "peer": "错误收集器",
      "clock": "aclk 上升沿更新", "reset": "aresetn 低有效，通知清零",
      "ports": [{"name": "err_pulse", "shape": "O/1", "role": "错误通知",
                 "attributes": {"registered": "yes", "exists_when": "HAS_ERROR_PORT == 1", "power_domain": "PD_ERR"}}],
      "rules": ["每次独立错误产生一拍通知，无需对端应答。"]
    }
  ]
}
```

## GenericBlock 示例

运行 README 中的通用 RTL 示例时，可将下面的 JSON 原样保存为 `inputs/GenericBlock.interfaces.json`。示例的 `rtl2spec.json` 已把 `WIDTH` 设为 32。这里仅声明写入接口，`data_out` 仍会由 RTL 端口映射补全。

```json
{
  "module": "GenericBlock",
  "interfaces": [
    {
      "name": "reg.write",
      "purpose": "使能时将上游数据写入寄存器",
      "kind": "custom",
      "peer": "上游写入方",
      "clock": "clock 上升沿采样",
      "reset": "reset 高有效，同步复位时 data_out 清零",
      "ports": [
        {"name": "enable", "shape": "I/1", "role": "写使能",
         "attributes": {"active_state": "high", "synchronous_to": "clock 上升沿"}},
        {"name": "data_in", "shape": "I/32", "role": "待写入的数据"}
      ],
      "rules": [
        "在 clock 上升沿，若 reset 为低且 enable 为高，DUT 将 data_in 锁存到 data_out。",
        "在 clock 上升沿，若 reset 为低且 enable 为低，DUT 保持 data_out 原值。"
      ]
    }
  ]
}
```

## 生成与核验

1. 采集时会逐个核对已声明端口的名称、方向和位宽。例如 `reg.write/data_in: defined I/8, RTL I/32` 表示定义写了 8 位，而当前配置生成了 32 位。先确认本次要评审的配置，再修正有误的输入。开始采集后若增加、删除或改动接口定义，应恢复原件，或在新的空输出目录重新生成。
2. 附录“接口分组”每组一行。将 `ports.md` 中已提供的 `purpose` 原文填入同名组的“接口用途”列，生产者和消费者写 `对端 / DUT` 或 `DUT / 对端`，对端名取 `peer`。未提供用途时，沿 RTL 的驱动和采样关系说明这一组能做什么。用户用途与实现不符时保留原文，在正文说明差异并登记开放项。
3. 端口明细中，同一逻辑接口的所有端口相邻排列。`ports.md` 先按输入文件中的接口和端口顺序列出已声明项，再按 RTL 顺序列出其余端口。根据 RTL 为剩余端口归组，整行移动以保留名称、方向、位宽和源码位置。说明采用 `role`，时钟域优先使用 `synchronous_to`，否则使用该组 `clock`。没有定义文件时也按功能与对端归组，无需预先指定分类目录。
4. 端口明细的用户要求表每条规则恰好一行，前七列保留原文。末列按 `E-*：具体实现观察` 或 `OPEN-*：具体差异或待确认的问题` 填写。`E-*` 必须指向设计附录的证据索引登记的实现源码。看不到对端、发现冲突或缺少证据时，在“开放项”中登记 Open/Deferred 项，在“缺口或问题”列点名逻辑接口，记录影响和关闭动作。正文、Testplan 和属性应区分 DUT 保证与环境义务。

`StreamBridge` 示例在端口明细生成两张补充表。以下假设设计附录的证据索引已登记相应源码，开放项中已登记发送端和电源域的证据缺口。

| 用户定义接口 | 类型 | 协议及版本 | 对端 | 采样域 / 边沿 | 复位约定 | 用户要求 | RTL 核对依据或开放项 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `stream.in` | `standard` | `AXI4-Stream (未指定)` | `上游发送方` | `aclk 上升沿采样` | `aresetn 低有效，复位期间不接收` | `有效与就绪同时为高时，接收方在采样沿接收一笔数据。` | E-RTL-01：接收计数器只在两者同时有效的上升沿递增。 |
| `stream.in` | `standard` | `AXI4-Stream (未指定)` | `上游发送方` | `aclk 上升沿采样` | `aresetn 低有效，复位期间不接收` | `等待接收期间，上游保持有效和数据。` | OPEN-SENDER-01：当前输入不含发送端，无法核实其等待期间的保持行为。 |
| `error.notify` | `custom` | `自定义` | `错误收集器` | `aclk 上升沿更新` | `aresetn 低有效，通知清零` | `每次独立错误产生一拍通知，无需对端应答。` | E-RTL-02：独立错误在下一拍使通知置位，无错误的下一拍清零。 |

| 逻辑接口 | 精确 RTL I/O | 信号属性 | 属性值 | 来源 | 核对依据或开放项 |
| --- | --- | --- | --- | --- | --- |
| `stream.in` | `s_valid` | `active_state` | `high` | 用户定义 | E-RTL-01：接收条件直接检测 s_valid 为高。 |
| `stream.in` | `s_valid` | `synchronous_to` | `aclk 上升沿` | 用户定义 | E-RTL-01：接收计数器在 aclk 上升沿采样有效信号。 |
| `error.notify` | `err_pulse` | `registered` | `yes` | 用户定义 | E-RTL-02：输出直接由错误通知寄存器驱动。 |
| `error.notify` | `err_pulse` | `exists_when` | `HAS_ERROR_PORT == 1` | 用户定义 | E-GEN-01：生成源码仅在参数为 1 时创建该引脚，本次配置为 1。 |
| `error.notify` | `err_pulse` | `power_domain` | `PD_ERR` | 用户定义 | OPEN-DOMAIN-01：已有 RTL 未标注此输出所属的电源域。 |

每个已声明属性占一行，前五列保留原值。声明有冲突或无法确认时，在“开放项”的“缺口或问题”列点名 `端口.属性`，如 `err_pulse.power_domain`，并记录由谁提供什么资料来关闭。对用户未声明的属性（包括只有 RTL 的任务），可在同表添加有源码依据的观察，来源填 `RTL`，末列给出 `E-*：具体观察`。没有已知属性时省略该表。

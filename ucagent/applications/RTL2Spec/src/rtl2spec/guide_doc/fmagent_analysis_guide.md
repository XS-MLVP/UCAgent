
# FM-Agent 分析参考

先读 `evidence/manifest.json` 确定 DUT、构建配置和捕获范围。`evidence/fmagent_handoff.json` 记录实例路径和 Scala 映射，`evidence/fmagent_ports_summary.md` 汇总各模块的端口。核对具体实例时，查看清单列出的 RTL、保留行号的预处理视图和端口 CSV。标为截断的模块可能还有未捕获的实例。

建模时用 `{OUT}/evidence/{DUT}.preprocessed.sv` 盘点生效的顶层赋值和连接，按本次构建选择条件分支。预处理前后摘要不同时，为引用的活动行段单独登记实现 `SRC-*`，不要用未生效分支作为依据。

顶层 Scala 类应能唯一解析。需要显式映射时，在 `fmagent.analysis.scala_map` 下按 RTL 模块名配置 `path` 和 `class`。`path` 相对于工作区，指向 `third_party/XiangShan/src/main/scala` 内的文件。子模块映射标为 `unresolved` 时，仍可用已捕获的 RTL 检查其实现。

建模、起草和源码复核时，阅读当前阶段列出的分析卡、约束及领域上下文，定位相关的实现路径和前置条件。用实例树确认组件边界，把共同完成一项职责的实例合并描述。香山定位图从核内父模块和实际对端核对功能区，不能把实例树层级直接画成流水顺序。画微架构图时只保留影响本次事务的连接；“接口概述”选对外接口，内部连线放在组件内。“功能和特性描述”只写已核实的能力；“接口和数据流”沿跨实例连接追踪请求和反馈，区分内部端点与可接线的端口。香山项目资料的适用范围见 guide_doc/xiangshan_input_guide.md。逐项回到当次构建的 RTL 核实，把行为与 E-* 的对应关系列在附录“行为依据”。设计行为沿用模型的 BEH-*，在设计附录登记 E-* 与 OPEN-*，用实现 SRC-* 回查源码。

## 端口明细

先在设计文档附录的“接口分组”表定义各逻辑接口。把 `evidence/ports.md` 提供的接口用途原样带入对应接口行，把用户要求表和信号属性表带入“端口明细”。根据本次 RTL 给每项填写实现 `E-*` 或适用的 `OPEN-*` 和核对结果。

执行 `RTL2SpecCommand(action='fill_ports', module=..., config=...)`。默认读取输出目录中的 `port_mapping.json`，可用工作区相对路径 `port_rules_file` 指定其他文件。

```json
{
  "rules": [
    {"match": "^io_req_", "logical_interface": "请求", "description": "有效拍的请求载荷", "clock_domain": "clock"},
    {"match": "^clock$", "logical_interface": "时钟与复位", "description": "上升沿采样时钟", "clock_domain": "clock"},
    {"match": "^reset$", "logical_interface": "时钟与复位", "description": "高有效复位", "clock_domain": "clock"}
  ],
  "overrides": {
    "io_req_valid": {"logical_interface": "请求", "description": "为高时请求有效", "clock_domain": "clock"}
  }
}
```

`overrides` 按端口名精确匹配，其余端口取 `rules` 中首个正则 `match` 命中。明确每项的 `logical_interface`、`description` 和 `clock_domain`。用户声明的端口按 `interfaces.json` 排列并保留逻辑接口、角色和采样域，宽规则跳过这些端口。全部已声明时可省略默认文件或提供 `rules: []`。

未覆盖端口、未知接口、覆盖声明字段或把未声明端口归入用户接口都会报错。工具只插入或替换“端口明细”直属的一张规范表，保留辅助表及核对结果。若有多张表或表在子节内，先按行号消除歧义再重试；需按组折叠时在填表后处理。

## RTL 赋值与复位观察

以下事实可用于 `guide_doc/source_review_guide.md` 中的行为复核。

- 多事件控制下的赋值可记录为确定性事实，条件是各事件均为边沿事件且赋值具有可提取的 `if` 守卫。例如 `always_ff @(posedge clock or posedge reset)` 中 `if (reset) ready_q <= 1'b0;`。按源码填写完整事件控制、外到内守卫及赋值范围。
- 模块级 `wire ready = ready_q;` 声明赋值使用 `process: continuous`、`operator: "="`、`event: null` 和 `guards: []`。
- 对子模块事实引用清单中的该模块 RTL 或预处理视图，并用实例树区分 DUT 连接与子模块实现。预处理视图可用于公开状态证据。MMIO 译码的 `E-*` 指向 DUT 的 `.preprocessed.sv` 或原始 `.sv` 对应的生效行。编号型 CSR 按 guide_doc/verification_model.md 对照 `.csr.sv`，不要用截断的交接树推断寄存器清单。

`review` 的 `reset_observation` 从根预处理视图提取复位输入、可识别的同步/异步极性及少量源码样例。`mixed`、`undetermined` 和 `unobserved_in_top` 要结合具体赋值核查。缺少 `fmagent.analysis.review_reset_port` 指定的输入时会注明状态核验跳过的原因。

## 公开状态

在附录“编码、状态与复位”中只列会影响外部观察的状态或编码。`review_states` 开启且存在配置的复位输入时，每个状态行对应一条 `semantic_review.json.states` 记录。

- 单一有复位寄存器填写 `reset.fact`，`supports` 必须含 `reset`，匹配最外层复位分支并与该行驱动 `E-*` 相交。在复位单元格用反引号引用精确 RHS，例如 `1'b0`。
- 单一无复位寄存器填 `{"id":"STATE-02","register":"status_q","reset":"none"}`。引用该寄存器的边沿触发赋值，核对其事件、守卫和 RHS 是否直接使用复位输入，并在状态行明确写“无复位”。间接依赖结合源码判断。
- 组合逻辑或多寄存器公开编码填 `{"id":"STATE-03","register":null,"reset":{"open":"OPEN-STATE-03"}}`。同一状态行的证据列同时引用驱动结构的 `E-*` 和该 `OPEN-*`；在设计附录的“开放项”中说明驱动结构和待核对范围，状态保持 `Open` 或 `Deferred`。

复位端口、状态表、相关证据定义和开放项整行都进入复核基线。修改文档或复核配置后重新运行 `review`，补充失效条目，再执行 `lint` 和 `finalize`。

以下为完整 `states` 数组示例。路径、行号、表达式及引用 ID 应取自当前文档和证据。

```json
[
  {
    "id": "STATE-01",
    "register": "ready_q",
    "reset": {"fact": {
      "kind": "assignment", "supports": ["reset"], "lhs": "ready_q", "rhs": "1'b0", "operator": "<=",
      "process": "always_ff", "event": "@(posedge clock)",
      "guards": [{"condition": "reset", "branch": "then"}],
      "evidence": [{"path": "outputs/evidence/Dut.preprocessed.sv", "start_line": 18, "end_line": 18}]
    }}
  },
  {"id": "STATE-02", "register": "status_q", "reset": "none"},
  {"id": "STATE-03", "register": null, "reset": {"open": "OPEN-STATE-03"}}
]
```


# 源码语义复核

有 `spec-review/intent.yaml` 时按 `guide_doc/initial_specifications.md` 回看初始原文，逐项核对适用配置、检查时刻、实际实现与未决项。规格引用不能替代赋值事实的 RTL 证据。核对设计和计划的差异编号一致，尤其检查是否把独立预期改成了当前错误输出。

本阶段逐项核对设计文档、验证计划与源码。不能用文档中的结论给同一结论作证。逐组件核实“功能和特性描述”的能力与限制；在“接口和数据流”中从真实驱动追到对端采样，区分内部连线与顶层端口。对每个 BEH-* 重新定位对应实现，逐一核对模型中的行为、判据、覆盖和场景。

从附录“行为依据”逐行对照 guide_doc/design_document_guide.md 复核行为与证据，再按 guide_doc/verification_plan_guide.md 核对相同行为对应的检查、覆盖和场景：省略内部控制 FSM 的定义与运转，以端口、事务历史和可观察事件检查功能、时序及恢复要求。semantic_review.json 的 facts、guards 和 evidence 保留真实内部 RTL 表达作为源码证据；每段事实和复核证据都须与该行为的设计 `E-*` 和实现 `SRC-*` 指向的同一源码范围相交。

逐个核对公开输出的实际驱动式、完整条件及寄存延迟，区分内部控制退出条件与公开完成输出；确认配置分支确实影响该输出。内部条件可保留在源码分析和复核证据中，图中用于解释结果的内部状态必须有建立条件和驱动依据，不用逐状态清单代替时序说明。将发现的差异同步核对至行为、`BEH.CHK`、分档和场景；参考 spec/info 与实现冲突时如实登记，保留原始参考资料。

只读概览，能否用自己的话说明开头的问题、举例中的结果和本模块不负责的工作？香山定位图逐个标记对照所在子系统、实例和连接，检查图例清晰、没有遮住目标，正文说明了版本差异。底图不能证明接线、容量或时序。

核对“接口概述”每一行的方向、类型和对端是否符合附录与实际连接；组件内的接口表以组件为观察点。逐行检查条件表的优先级和初始化表的进入条件。正文或图源有变动时先重跑 metadata/generic_metadata，再打开设计文档确认 SVG 能显示，复核图与正文是否一致。

收到反例或测试日志时，分别核实规格要求、当前 RTL 和实际观测。先查配置、激励和采样点。确属文档错误才修正模型和设计说明；实现违背明确规格时保留判据，不能为了让测试通过而改写预期。证据不足或相互矛盾时保留原始依据，登记 `OPEN-*` 并说明如何确认。

有编号型 CSR 时，按 guide_doc/verification_model.md 的“盘点按编号访问的 CSR”从选择信号追到所有读写、权限及间接访问路径。香山可引用本次 `{OUT}/evidence/{DUT}.csr.sv` 中的子模块赋值和直接网线初始化，按合并后的行号填写完整赋值范围，另核实父子接线。对照附录和计划逐项复核保留位、别名、复位与硬件更新；反查排除项，确认未把尚未分析的内容排除。自动清单不证明字段语义，也不证明间接编码已穷尽。

## 七类复核项

从复位释放跟到首个合法输入与有效结果，核对并行启动条件、共享握手和外部责任。若引用外部资料，检查出处、代际与本次 RTL 的差异；若有图，逐条核实箭头、内部观察点与实际端口；同一场景下按采样沿核对总线值、状态和模式分歧。只有事件的依据不得画成连续电平。从图名跳到附录“图示依据”，核对条件、行为和证据，对照验证计划中的采样事件，检查是否把可变等待误判为固定延迟。

从实际地址译码、配置输入和采样沿复核设计附录中三项适用性，尤其核对是否漏掉软件配置或关键时序图。有软件视图时逐行核对内置寄存器：地址单位、译码方向、作用的字段及别名等价性要沿实际读写路径核实，不能仅靠常量相等。用不同周期的数据检查分次读取是否来自同一快照、分次写入何时整体生效。定量关系用边界算例复算；随相位而变的已知结果集合按实际采样条件检查，只有缺证据才记 OPEN-*。

- acceptance：逐个接口区分入口、目标与响应缓冲的接受和消费事件，核对等待、完成边沿与沿后结果；有软件访问时从地址译码跟到读数据选择和写使能，核对读写副作用、保留位、未命中与同拍优先级。
- storage_backpressure：占用、满空、释放条件、同周期入出队与背压期间的有效性/载荷保持。
- bypass：空状态或同周期请求/响应旁路；没有所有者记录是否真的会屏蔽响应。
- configuration：分别核对当前构建参数和运行时使能；端口被裁剪、读回零、写被忽略和输出保持不能互相推出。控制是锁存还是实时输入，等待期间是否需要稳定？结论不得超出已核实配置。
- reset_recovery：复位/取消对输出、数据有效性、接受条件及在途事务的影响，是否需要外部隔离旧事务，ready 是否真的要求为零。
- assumptions：按接口域区分 RTL 保证与集成方的采样、复位释放、输入稳定、合法响应、互斥或公平性义务；不能凭同步器缺失推断系统连接。
- verification_plan：`BEH.CHK` 触发及预期与行为一致；每个覆盖分箱的采样事件确实可达，等待或空选择不要求完成握手。

复核端口明细的信号属性时，从对应端口追到采样点或驱动点，分别核对时钟、极性与边界寄存。对存在条件查当前构建配置及生成源码。用户声明与观察不符时，按 guide_doc/interface_definition.md 保留原值并登记具体差异。

## 证据能支持什么

每条赋值都要填非空且不重复的 `supports`：`trigger` 触发、`data` 数据或状态更新、`timing` 采样时序（须有显式事件）、`cancellation` 取消或屏蔽、`reset` 复位。例如写回指针锁存只支持 `data`，要描述撤销还须追到屏蔽条件与最终有效位，证据不足就记录开放项。用途由人复核，局部赋值不能证明整个行为。

## 记录流程

1. 修订文档和质量报告后执行 metadata/generic_metadata，再运行 review/generic_review；工具在 `{OUT}/semantic_review.json` 创建绑定当前证据的复核问题。
2. 每个行为先填写 `fact_status` 和 `facts`。使用 `fact_status: asserted` 时，每条事实的 `kind` 为 `assignment`，填写 `lhs`、`rhs`、`operator`、`process`、`event`、`guards` 和 `evidence`。`operator` 为 `=` 或 `<=`；`process` 为 `continuous`、`always`、`always_ff`、`always_comb` 或 `always_latch`。连续赋值的 `event` 为 null、`guards` 为 []；`always_comb`/`always_latch` 使用隐式事件控制时，`event` 为 null，但仍须填写全部外层 if/else 条件；普通 `always` 以及其他显式时序赋值必须填写真实事件（如 `@(posedge clock)`）；`always_ff` 还必须使用包含 `posedge`、`negedge` 或 `edge` 的事件。异步复位可用两个不同信号的边沿（如 `@(posedge clk or negedge rst_n)`），最外层 `if (!rst_n)` 与复位沿同极性，复位及正常路径分别写 `then`、`else`，不能删掉复位沿；所有过程赋值都要记录从外到内的全部条件，每个条件包含 `condition` 与 `branch: then/else`。无事件控制的普通 `always` 或 `always_ff` 不属于当前确定性范围。引用范围必须覆盖目标模块的完整赋值，不能引用注释或只引用一段条件；每个 fact 的 path/line 范围必须与附录“行为依据”中该 BEH-* 引用的 E-* 范围相交，七类 check 的每段 evidence 也必须与该行引用的至少一个 E-* 范围在同一文件内相交。通用输入存在宏、include 或条件编译时引用捕获的 `{OUT}/evidence/{DUT}.preprocessed.sv`，不能重新猜测宏配置。工具核对真实赋值、条件极性和时钟事件。case、循环、generate、函数体内赋值、额外延迟或多重事件控制及其他复杂性质不属于当前确定性检查范围；函数调用 RHS 可以记录为赋值事实，但工具不展开或证明被调用函数的内部行为，依赖该内部行为的结论仍应使用 `no_deterministic_fact`。此时使用 `facts: []` 和具体 `fact_reason`，并在原因中引用一个状态为 `Open` 或 `Deferred` 的 `OPEN-*`，按七类问题继续人工复核，不能宣称机器已证明结论。
3. 每个行为的七个 checks 均填写 status、conclusion 和 evidence。status 为 reviewed、not_applicable 或 open；不适用仍需说明源码理由。每项至少引用一个捕获 RTL 或已登记相关源文件的真实非空范围，每段不超过 100 行。asserted 和 no_deterministic_fact 均须满足与该行 E-* 范围相交的要求；OPEN-* 解释判定缺口，不能替代实际源码引用。
4. `open` 项还须填写 `open_id`，指向设计附录开放项表中状态为 Open 或 Deferred 的记录。工具已在 `checks.verification_plan.bindings` 列出该行为的全部目标、场景、检查、分档以及继承解析后的 `checked_ports` 和 `prerequisites`。逐项核对，不手改关联。没有关联时，说明不适用原因或登记开放项，不能填 `reviewed`。
5. 不改 `baseline` 或 `fingerprint`。修订模型后重新生成计划和索引，更新设计和质量报告，再运行 metadata 和 review（通用任务加 `generic_` 前缀）。模型、输入或共享条件改变须重新复核全部行为；仅修改局部设计时，按 `changed_behaviors` 重填受影响的记录。需要诊断时运行 lint/generic_lint，然后记录日志并 Complete。

格式、引用、摘要校验只证明复核记录完整且对应当前工件，不证明结论的语义正确，更不代表仿真或形式化通过。

香山的原始 RTL 和 `SYNTHESIS` 视图逐行对应。核对事实时看 `{OUT}/evidence/{DUT}.preprocessed.sv`，即使引用原始文件也只能使用生效分支。视图缺失或摘要不符时重新采证，不用 `no_deterministic_fact` 绕过输入检查。未采集编译上下文的其他来源只做辅助说明，不自行猜测宏值。

## 完整记录示例

下例展示单个组合行为的完整记录。摘要和行为指纹为演示值，实际 baseline 必须使用 review 为本次工件生成的值，不能复制演示值。

```json
{
  "schema_version": 5,
  "baseline": {
    "module": "ExampleBlock",
    "config": "Generic",
    "document_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "verification_plan_sha256": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
    "model_files": {
      "ExampleBlock_model.yaml": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
      "ExampleBlock_trace.md": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    },
    "manifest_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "sources": {
      "outputs/evidence/ExampleBlock.sv": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    },
    "behavior_fingerprints": {
      "BEH-FORWARD": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    }
  },
  "behaviors": [
    {
      "id": "BEH-FORWARD",
      "fingerprint": "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
      "fact_status": "asserted",
      "facts": [
        {
          "kind": "assignment", "supports": ["data"],
          "lhs": "io_result",
          "rhs": "io_data",
          "operator": "=",
          "process": "continuous",
          "event": null,
          "guards": [],
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 7,
              "end_line": 7
            }
          ]
        }
      ],
      "checks": {
        "acceptance": {
          "status": "reviewed",
          "conclusion": "该路径没有 ready/valid 接受事件，输入变化直接影响输出。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 7,
              "end_line": 7
            }
          ]
        },
        "storage_backpressure": {
          "status": "not_applicable",
          "conclusion": "组合转发路径没有存储或握手状态；输出直接由输入连续赋值。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 7,
              "end_line": 7
            }
          ]
        },
        "bypass": {
          "status": "not_applicable",
          "conclusion": "组合转发路径没有存储或握手状态；输出直接由输入连续赋值。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 7,
              "end_line": 7
            }
          ]
        },
        "configuration": {
          "status": "not_applicable",
          "conclusion": "顶层无参数和条件编译指令，数据宽度由端口声明固定为 8 位；不存在运行时配置输入。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 1,
              "end_line": 8
            }
          ]
        },
        "reset_recovery": {
          "status": "not_applicable",
          "conclusion": "时钟和复位端口没有用于连续赋值，模块无状态，复位不能清零输出，也不存在待恢复事务。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 1,
              "end_line": 8
            }
          ]
        },
        "assumptions": {
          "status": "reviewed",
          "conclusion": "比较输出时要求输入为已知值并等待组合传播稳定；这些是验证采样前提，不是 RTL 对生产者的保证。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 7,
              "end_line": 7
            }
          ]
        },
        "verification_plan": {
          "status": "reviewed",
          "conclusion": "BEH-FORWARD.compare 比较当前输入输出，CP-DATA.low 按稳定后的低电平采样，不要求不存在的握手。",
          "evidence": [
            {
              "path": "outputs/evidence/ExampleBlock.sv",
              "start_line": 7,
              "end_line": 7
            }
          ],
          "bindings": [
            {"target":"TP-DATA","scenario":"SCN-STABLE","check":"BEH-FORWARD.compare","bins":["CP-DATA.low"],"checked_ports":["io_result"],"prerequisites":null}
          ]
        }
      }
    }
  ]
}
```

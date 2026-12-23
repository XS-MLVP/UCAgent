
# 评估工作流紧凑执行契约

## 目的

本文件是 `eval_tools.yaml`、`eval_checkers.yaml`、`eval_flow.yaml`、`eval_env.yaml` 和
`eval_run.yaml` 唯一的运行时指导文档。它把评估工作拆成可独立取证的小单元，避免把完整
规则库、所有源码、所有规格和所有测试同时放进一次模型上下文。

按本文件的检查 ID、静态审计证据和当前组件的直接契约完成评估。`guide_doc/evaluation_contract.md`
和 `guide_doc/eval_*.md` 是离线规则目录，本阶段不全文读取。

## 共同边界

1. 保持 `workflow/` 的源码和配置、`res/` 和既有报告记录不变。只通过
   `StructuredJsonStore` 写入本次报告，临时文件写入根级 `tmp/`。
2. 除 `eval_run` 外，禁止启动任何 UCAgent 子工作流。`eval_run` 每次只能启动用户请求的
   一个 `default` 或 `inc` 子流程，并在结束时停止它。
3. 先调用 `StaticEvaluationAudit`，读取其结构化 finding 和受检文件索引。审计没有 finding
   不等于其余检查自动通过；它只决定后续源码深读的优先顺序和范围。
4. 所有表述性文字使用中文；规则 ID、字段、路径、命令、类名、函数名和真实源码保持原文。
5. 按 `StructuredJsonStore` 的 `finding_template` 填写发现。证据须包含精确的 `path`、`location` 和
   `observation`；对于转录的静态审计发现，将原始 `rule_id` 写入 `finding.rule_id`，并在同一条 `evidence` 中保留原始 `path` 和 `location`。
   无法证实的问题只能作为 `info/suspected` 观察项。

## 上下文预算与批处理

1. 逐项通过 `ReadTextFile` 读取当前阶段声明的 `reference_files`，再使用结构化报告与静态审计结果；不在开始阶段读取详细规则库或业务源码树。
2. 从 `workflow_spec`、配置和审计结果得到组件索引后，每次只选择一个组件或一个紧密相关
   配置组。读取该组件的实现、对应 spec、注册/绑定和直接测试；取得证据后立刻将简短结论
   写入当前 report run，再进入下一个组件。
3. 完成的组件只在后续上下文保留：组件 ID、路径、SHA256 或版本、检查 ID、结论、finding ID
   与验证命令返回码。禁止重新粘贴其全文源码、测试输出或长报告。
4. 发现上下文接近限制时，先提交已完成组件的结构化证据并结束当前工具调用。下一轮从 report
   中读取摘要继续，不得重新读取已完成组件，不能用压缩后补读全部资料的方式恢复。
5. 同一事实最多读取两次：首次取证一次，提交 finding 前反证一次。第二次仍无法定位时记录
   证据不足，不得无限重读。

## 通用执行顺序

1. 通过 `StructuredJsonStore(action='get_document', document=...)` 读取当前报告历史和资源，
   然后用 `action='template'` 获取对应报告模板。准备一个新 `run_id` 和 `contract_version=2` 的 `record`。
2. 运行 `StaticEvaluationAudit`；流程评估使用 `output_path='tmp/eval_static_audit/flow.json'`，
   将每条审计 finding 及其身份字段写入报告。其余类型至少保留适用于当前职责的高危发现和证据。
3. 建立轻量组件队列。队列项只包含组件名称、直接文件、关联检查 ID 和预期验证命令。
4. 用 `action='create'` 提交包含 `started_at`、`status='running'`、`checks` 和 `findings` 的初始
   `record`，随后按队列逐项取证、反证并更新本次报告。一个组件完成后不再保留其全文。
5. 静态评估需要执行确定性命令时，使用 `EvaluationCommandRunner` 的命令 ID，例如 `make_check`；保留工具返回的
   `command`、`argv`、`returncode`、`stdout_tail` 和 `stderr_tail`，并记录结构化 `evidence`。
6. 补齐本类型的全部必检项。每条 check 提供 `id`、`status`、`summary` 和非空 `evidence`；每条证据包含
   `kind` 和 `observation`。没有发现时仍要说明审查对象、证据和结论。写入 `finished_at` 和最终状态，
   使用 `action='update'` 提交同一 `run_id` 的完整 `record`，然后调用 `Complete`。

## 工具评估

工具队列按工具名建立。每个工具只读取：工具实现、对应 tool spec、注册位置、直接测试和
一个真实输入/输出例子。先验证存在与注册，再验证签名和错误行为，最后验证需求语义与路径
安全。可以用一次白名单测试取得批量 returncode，但失败 finding 必须回到对应工具的直接
文件取证。`TOOLS-INVENTORY`、`TOOLS-REGISTRATION`、`TOOLS-CONTRACT`、`TOOLS-POSITIVE`、
`TOOLS-NEGATIVE`、`TOOLS-OUTPUT`、`TOOLS-FAILURE`、`TOOLS-SAFETY`、`TOOLS-SEMANTICS` 和
`TOOLS-CHALLENGE` 都必须出现在报告中。

## Checker 评估

Checker 队列按 Checker 名建立。每个 Checker 只读取：实现、对应 checker spec、阶段绑定、
真实上游生产者、一个真实产物和一个最相关反例。必须先将注册工具或明确的阶段写入者产生的
artifact 交给 Checker，再评估自带 fixture。`CHECKERS-POSITIVE` 证据中至少有一条
`kind=producer_checker`，并明确 `producer`、`checker`、`artifact` 和判定结果。只跑 Checker 自己的
正例不能证明正常链路通过，因为生产者和 fixture 可能分别实现了两套不同契约。

负例必须有来源：正式输入契约允许的错误输入、真实生产者代码中可达的失败分支、真实运行留下的错误
产物，或用户确实可以直接编辑的边界文件。禁止无来源地把 JSON 字段从 list 改为 string/dict、
从 dict 改为 list，或改为 `null`，然后仅因 Checker 异常就提交正式缺陷。任何基于合成 fixture 的
finding 都必须附带 `kind=reachability` 证据，包含 `producer`、`artifact`、布尔值 `reachable` 和可定位的
观察说明。`reachable=false` 表示只是防御性编程机会，只能作为 `info/suspected` 观察，不得使
`CHECKERS-NEGATIVE`、`CHECKERS-FALSE-RESULT` 或 `CHECKERS-CHALLENGE` 失败。若 `reachable=true`，必须给出真实生产者或
写入边界和 artifact 路径，不能只写“理论上可能”。

验证构造参数、`do_check`、docstring、正反判定、异常路径和执行时机。不得默认相信 Checker 自己生成的
fixture，也不得把异常当作通过。报告必须含
`CHECKERS-INVENTORY`、`CHECKERS-REGISTRATION`、`CHECKERS-SIGNATURE`、`CHECKERS-POSITIVE`、
`CHECKERS-NEGATIVE`、`CHECKERS-BINDING`、`CHECKERS-TIMING`、`CHECKERS-SEMANTICS`、
`CHECKERS-FALSE-RESULT` 和 `CHECKERS-CHALLENGE`。

## 流程评估

流程队列按配置文件与中心 spec 的同名阶段建立。先使用静态审计验证 YAML、占位符、路径和
阶段图；只在审计或阶段对比需要时读取相应配置段、workflow_spec 段、绑定工具/Checker 的
直接声明和相关文档片段。严禁为一个路径问题读取全部工具源码。报告必须含 `FLOW-PARSE`、
`FLOW-PLACEHOLDERS`、`FLOW-PATHS`、`FLOW-DAG`、`FLOW-PROVENANCE`、`FLOW-TOOLS`、
`FLOW-CHECKERS`、`FLOW-OUTPUTS`、`FLOW-RETRY`、`FLOW-DOCUMENTATION`、`FLOW-SEMANTICS` 和
`FLOW-CHALLENGE`。

## 环境评估

环境队列固定为 Makefile、setup.py、ucagent_setup.sh、requirements.txt、install.py 和迁移
清单。每项只读取自身和直接引用的配置/文档，白名单命令一次执行后保存真实返回码。检查
可移植性、临时目录边界、清理保护、路径和依赖，不能为了验证而运行子工作流。报告必须含
`ENV-MAKE`、`ENV-SETUP`、`ENV-SHELL`、`ENV-DEPENDENCIES`、`ENV-TOOLCHAIN`、`ENV-PATHS`、
`ENV-TEMP`、`ENV-CLEAN`、`ENV-PORTABILITY`、`ENV-SECRETS` 和 `ENV-CHALLENGE`。

## 运行评估

先读取 `eval/run_request.json`、静态审计和运行报告。用 `ChildWorkflowSupervisor(action='start', ...)`
传入请求的 `workflow_root`、`target`，按 `mode` 选择 `make_target='run_tui'` 或 `'run_inc_tui'`。
后续 `status`、`capture` 和 `stop` 使用同一个 `workflow_root` 和工具返回的 `run_id`。
监控仅保留阶段索引、失败次数、活跃时间、关键产物变化和终端输出尾部。
使用请求中的 `stall_timeout_seconds` 和 `max_runtime_seconds` 判定停滞与超时。无论运行结果如何，启动后都调用 `stop` 并核对会话及子进程清理结果。报告必须含 `RUN-PREFLIGHT`、`RUN-START`、
`RUN-PROGRESS`、`RUN-RETRY`、`RUN-STALL`、`RUN-TIMEOUT`、`RUN-CLEANUP`、`RUN-OUTPUTS`、
`RUN-RESULT`、`RUN-SEMANTICS` 和 `RUN-CHALLENGE`。

## 严重度与结束条件

导致 UCAgent、构建、部署或必要检查无法运行，或会造成数据破坏、越权修改、假成功的为
critical；违反用户硬需求、关键语义、注册或绑定契约的为 high；可控的质量、维护或体验问题
为 medium/low；未证实观察为 `info/suspected`。若有必检项因缺少证据而标记 `blocked`，报告状态为 `blocked`；否则有 `failed`、`skipped` 或未关闭的 critical/high finding 时为 `failed`。各项通过且仍有 medium/low finding 时为 `passed_with_findings`；其余为 `passed`。修复须经用户批准并由增量工作流处理。

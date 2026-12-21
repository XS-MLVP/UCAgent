
# ACT4 资产生成

提供两个独立入口：状态序列/异常场景使用 `privileged-suite-generation`，无 trap 的表驱动
指令测试使用 `unprivileged-suite-generation`。这是生成机制而非 ISA 类别的划分：DeveloperGuide
中的 ZicsrF 等非规则化非特权测试也可采用 priv-style。两者共享资源准备、规范快照和原生贡献验收，但不强行共用
测试计划格式或 generator。已有模块通过同一生成入口进行 [增量审查和修复](review.md)。
共用编写约定在运行时 `guide_doc/act4_asset_authoring_guide.md`，设计记录示例在
`guide_doc/act4_template/native_asset_design_template.md`；不需要启用 Skill。
先按 [AI agent 执行指南](agent-run.md) 检查 UCAgent、插件和 Codex 启动条件，再按本文执行。

按进度表 Test Suite 列指定需求时，参考 [规范驱动补全说明](support-boundaries.md)
和 [逐项工作清单](support-inventory.csv)。AI 根据规范和原生入口解析位宽变体、组合场景及
供应方名称；CLI 的 DUT 必须选择 [Test Suite 目录](test-suites.md) 中的 CLI target，
启动时先校验并在终端显示原名、来源和状态。原始需求及映射范围记录在补全计划中。
缺现成资产、模板、免费工具、模型或适配器属于本轮实施工作，不是“不支持”。

## 1. 准备运行配置

使用 [统一 YAML 配置](run-configuration.md) 指定目标、路线、工作区、版本、每类来源与策略及限制。
不要预先在工作区复制 ACT 仓库：资源阶段共享下载，独立 ISA 计划验收后才按所选来源建立可写副本。
外部干净源码用 upstream 配置；本地未提交成果或上轮输出用类别级 source: local。

## 2. 运行生成

```bash
act4-run ucagent/applications/ACT4/examples/generation.yaml --print-command
act4-run ucagent/applications/ACT4/examples/generation.yaml
```

先运行预检，并按[启动和复用](run-configuration.md#启动和复用)确认输出参数与核心 CLI 匹配，再执行第二条命令。
`workspace` 指定本次运行的专用根目录。预检不分配编号，首次预览用 `<task-directory>` 占位。预检和启动都会拒绝其他任务的目录。
实际启动后以 `configuration.workspace` 为准，输出位于 `<workspace>/<task-directory>/<output>/`。例如示例配置首次分配到 `task-1` 时，输出为 `output/act4-Sstc/task-1@Sstc@act4@privileged-suite-generation/act4_assets/`。恢复时使用相同配置，新策略使用新工作区。

### 非特权指令生成

在同一配置格式中选择 `workflow: unprivileged-suite-generation`，并设置相应 `suite`。
权威计划是原生 testplans CSV，其中 `RV32`、`RV64` 列标识适用 XLEN，`ExtraExtensions` 区分额外扩展，coverpoint 列声明所需覆盖点及变体。
场景型入口使用原生 YAML 及状态序列生成器；两条路线都可复用、修复或重生成已有资产。

## 3. 工作流与产物

场景型路线共 17 个阶段，表驱动路线共 14 个阶段。两者共用前 7 个阶段和最后 5 个阶段，中间按生成机制分开。

| 阶段（按执行顺序） | 主要工作 |
| --- | --- |
| `prepare_resources` → `review_plan` → `import_asset_sources` | 固定资源版本，只读 ISA 和用户范围来确定应测行为，再将所选资产导入独立副本。 |
| `prepare_environment` → `prepare_generation_inputs` | 探测并准备工具，保存原生计划、规则与规范原文快照。 |
| `review_audit` → `plan_missing_capabilities` | 在改动前按所选配置运行适用的生成、构建、模型和覆盖率检查。对照独立计划记录已有证据和缺口，将可修复的发现列入本轮计划。 |
| 场景型第 8–12 阶段 | 优化原生 YAML 计划和 coverpoints → 映射规范规则 → 按子场景判定 VM 资源 → 实现 generator 并预检所选源码 → 生成汇编、编译 ELF 并检查签名。每个场景型 suite 都经过 VM 资源判定，仅需要地址翻译的子场景才规划页表。 |
| 表驱动第 8–9 阶段 | `instruction_plan` 确定原生 CSV 中的指令、位宽和覆盖目标。`instruction_assets` 生成对应汇编与 coverage，完成规则、适用参数映射和 CTP 集成。 |
| `review_repair` → `verify_completed_capabilities` | 逐项修复并复验问题，确定最终源码。随后按补全计划和九类资产清单核验文件与实际执行证据。 |
| `prepare_to_contribute` → `validate_native_contribution` | 整理贡献文件，在干净副本应用贡献集，验证原生生成、源码检查、参数/CTP 和所选配置的编译运行。 |
| `generate_final_human_report` | 核对报告、补丁和收据，在同一阶段发布专家审核包。 |

以下路径均相对启动时显示的编号任务目录（`configuration.workspace`），`<OUT>` 对应 `--output`，`<Suite>` 对应 suite 名：

| 路径 | 内容 |
| --- | --- |
| `<OUT>/intermediate/<Suite>/` | 原生资产契约；场景型路线另保存派生 CSV、人类 testplan、coverage 草稿、VM/resource 和 coverage intent |
| `<OUT>/intermediate/<Suite>/inputs/` | 原生计划、规范、规则 JSON 和固定来源收据 |
| `<OUT>/intermediate/<Suite>/completion_plan.yaml` | 用户范围到原生入口、各类缺项的实施与验证计划 |
| `<OUT>/intermediate/<Suite>/completion-validation/` | 补全任务的实际命令结果、日志和可复核收据 |
| `capabilities/<name>/` | 工作区内供本轮实现的模型、激励/观察适配器或独立框架增强；其独立验证证据由补全计划引用，补丁不混入 ACT suite 补丁 |
| `<OUT>/final.md` | 人工复核入口、结论、复现命令及限制 |
| `<OUT>/changes.patch` | 相对本轮输入基线的 ACT 贡献差异，包含纳入贡献集的新增、修改和删除。复用原文件且无需改动时可为空。 |
| `<OUT>/<Suite>-expert-review.zip` | 可离线阅读的审核包，含报告、补丁、改后源码和关键收据。原始日志和覆盖数据库保留在工作区。 |
| `<OUT>/dependency-patches/` | 按需生成、独立验证的规范/UDB/RVVI/平台支持/Sail 等仓库补丁，不混入 ACT suite patch |
| `<OUT>/prs/PR-NN/` | 按问题准备的有序 ACT4 PR 草案：`changes.patch` 为该步差异，`message.md` 第一行为英文标题，其余为提交正文。单一问题可以只交一个，空补丁不造 PR。 |
| `<OUT>/intermediate/<Suite>/asset_checklist.yaml` | 九类资产的复用、生成、修复、报告或不适用决策及类别检查 |
| `<OUT>/intermediate/<Suite>/asset-validation/` | 隔离检查日志、结果收据及供 final.md 引用的 checklist |
| `<OUT>/intermediate/<Suite>/reports/` | 累积 AI review、validation state、基线、switch audit、file manifest 和 checker 报告 |
| `<OUT>/intermediate/<Suite>/experimental/` | 与正式生成链隔离的实验资产 |
| `riscv-arch-test/coverpoints/{priv,unpriv,norm,param}/` | 正式 coverage/init 和 normative mapping |
| `<OUT>/intermediate/<Suite>/asset_contract.yaml` 中的 `extension_sources` 所列原生路径 | 正式 generator、模板等；允许已有、共享、子目录实现及独立新配置 |
| `riscv-arch-test/tests/` | 场景型生成汇编位于 `priv/<原生 suite>/`。表驱动路线按目标生成到 `rv32i/`、`rv64i/` 或对应的 `rv32e/`、`rv64e/`。 |
| `riscv-arch-test/work_itgen_<Suite>/` | 特权流程的独立构建目录。未跟踪的 ELF、签名和日志保留作证据，不进入源码审查或 PR；已受 Git 跟踪的文件仍参与审查。请勿将贡献源码放在此目录。 |

### 专家如何审核

整轮完成后，发送 `<OUT>/<Suite>-expert-review.zip` 即可。例如 `act4-status` 返回的 `workspace` 为 `output/act4-Zicfiss/task-1@Zicfiss@act4@privileged-suite-generation` 时，默认审核包位于该目录下的 `act4_assets/Zicfiss-expert-review.zip`。

1. 解压后从 `README.md` 进入 `final.md`，确认输入基线、贡献范围、九类资产的处理结果和验证限制。在解压目录运行 `sha256sum -c SHA256SUMS` 可核对文件完整性。
2. 看 `final.md` 开头的 Reading guide 和 PR index：逐项核对问题、补丁、可直接使用的提交说明及其关联证据。按编号从导入基线依次应用；有共享文件也可拆分。根 `changes.patch` 与整组最终结果等价，不要再叠加应用。原生验证是整组结果，不代表每片独立跑过 CI。`sources/` 提供改后源码，其他仓库的补丁仍在 `dependency-patches/`。插件不代为提交、签名或创建远程 PR。
3. 在包内 `intermediate/<Suite>/review-results/final.md` 逐项核对发现和修复，在 `intermediate/<Suite>/native-validation/receipt.json` 查看各配置实际执行的任务。模型运行通过数按 ELF 计，覆盖率按测量目标和 bin 计。
4. 在 `intermediate/<Suite>/review/final-accepted.json` 查看留存的生成文件摘要和 `coverage_delta`。`compared` 分列共同 bin 的命中变化（`gained`、`lost`）和定义变化（`added`、`removed`）。`unverified` 给出无法比较的原因，即使候选版本已采集覆盖率也可能出现。需要追查单次实验时，到完整工作区的 `<OUT>/intermediate/<Suite>/review/evidence-experiment-<ID>.json` 查看。

修改已审源码时从 `review_repair` 复验。只改最终报告时使用普通 `Check`，按源码、配置、工具和验证器身份核对已有收据。
`approved_with_limitations`、`contribution_ready`、参考模型执行和 Sail/RVVI coverage
表示不同范围的结论。未运行的工具、未验证的目标、框架能力缺口和实验内容必须保留限制，
不得宣称外部 DUT 验证、全量认证、远程 CI 通过或人工审批。
参考模型失败不能直接缩减资产生成范围；缺免费验证能力时先安装或实现并独立验证。
商业许可可选；真实外部输入缺失时说明具体子场景与用户帮助请求。正式 ACT 副本中的
受保护核心代码变化仍阻塞；确需通用增强时生成独立补丁与回归，在隔离副本验证。

补全任务的验收方法、完整计划示例和最终 `scope_completion` 结果见
[补全运行指南](../src/ucagent_act4/guide_doc/act4_checker_guide/act4_generation_completion_checker.md)。
该结果与原生资产的 `generation_result` 分开，不能用资产文件齐全宣称完整执行或覆盖率。

具体阶段契约见[运行指南](../src/ucagent_act4/guide_doc/act4_privileged_suite_workflow_guide.md)，
checker 边界见[checker 总览](../src/ucagent_act4/guide_doc/act4_checker_guide/README.md)。

## 4. 贡献边界与结论

两种流程均交付原生计划、规范映射、条件适用的参数映射、CTP 集成和对应生成源码。
生成 `.S` 是否随源码贡献遵循固定 ACT 的 Git tracked/ignore 规则，不再一概排除。
测试修复仍在 generator 中完成并重新生成；ELF、日志、工具和本地证据不进入贡献 patch。

最终报告区分资产齐备、实际验证、人工提交前提。真实原生验证收据与 generation_result
摘要须一致。免费原生依赖缺失时安装或补齐后重试；商业许可可选，未执行的验证如实记录。
命令失败和零 ELF 不是通过；DCO、加密签名和维护者审批
由贡献者完成，不由 AI 冒充。suite 级原生验证不等于完整上游 CI，尤其共享模板/decoder
变化需扩大回归。公开规则发布版本与 manual HEAD 独立，规则文本仍需人工/语义核对。

共同契约和完整示例见 [原生生成指南](../src/ucagent_act4/guide_doc/act4_generation_guide.md)。

## 5. 九类资产的按需补全

两个生成工作流均评估九类资产，但不是九项生成任务。Testplan、CTP、Coverpoints、Tests 按 suite 需要复用、生成或修复；Norm Rules、UDB/Params、RVVI、RVMODEL Macros、Sail 是共享输入，默认不改。只有原基线可复现、候选修复通过同一检查时才交付其修复。仅作参考的资料不要求额外执行兼容性测试，也不报告为通过。真实外部阻塞和
范围外问题可以报告。不是每轮都重写九类资产，也不能以 ACT 参数映射代替 UDB 定义、
以签名观察代替 RVVI 信号、以 Python 模型或 Spike 代替 Sail 实现。

在 `plan_missing_capabilities` 阶段先冻结清单中独立 Git 仓库的干净基线，再进入源码修改。每类变更有专属检查要求，
并要求独立预期来源、反例、回归和实际非空结果。缺项补全验收时，在隔离副本执行这些检查；
源码、模式、脚本、环境、输出或补丁变化会使既有证据失效。最终报告摘要后必须包含检查结果
生成的九类 checklist，分别显示 referenced（仅核对来源）、reused、generated、repaired、reported、not applicable、范围和
未解决事项的下一步。required 的报告项不能被写成完整范围已完成。

配套项目修改按仓库交付独立补丁。商业动态 coverage 仍可选；本地类别检查不代替维护者审查、
上游合入、全量 CI、100% 动态覆盖或真实 DUT 认证，也不是任意程序正确性的形式化证明。
操作和完整格式见 [九类资产验收指南](../src/ucagent_act4/guide_doc/act4_checker_guide/act4_asset_checklist_checker.md)。

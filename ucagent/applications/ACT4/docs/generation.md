
# 生成缺失资产与审查上游套件

UCAgent-ACT4 先根据指令集规范列出应测行为，再对照已有资产，最后在工作区副本中补缺、修复和复验。生成和审查使用相同的入口，不会自动改写上游或创建远程 PR。

首次使用请先[安装应用](quickstart.md)。已有本地源码或上次的输出？见[本地套件审查](review.md)。收到审核包后可直接跳到[专家如何审核](#专家如何审核)。

## 1. 准备运行配置

从[套件目录](test-suites.md)复制一个 `suite` 名称，保留大小写。按要测的行为选择 `workflow`：需要设置状态或检查异常时用特权工作流；按位宽和操作数组合检查普通指令结果时用非特权工作流。

下面两份配置**任选一份**，保存为 `run.yaml`。新任务使用独立的 `workspace`，相对路径从配置文件所在目录算起。

### 非特权指令生成

**需求一：补齐上游缺失的测试代码。** 以 `I` 的普通整数指令为例，显式写出 `tests` 的默认策略，便于按需修改。示例不预设该套件真的缺少测试。

```yaml
schema_version: 1
suite: I
workflow: unprivileged-suite-generation
workspace: output/act4-I
assets:
  tests:
    source: upstream
    mode: improve
    on_missing: generate
```

`source` 决定从哪里读，`mode` 决定如何处理已有内容，`on_missing` 决定整类资产找不到时怎么办。已有测试只缺几个场景时由 `improve` 补齐；整类 `tests` 缺失时才触发 `generate`。**只写 `tests` 不会锁定其他类别**，配套的计划或覆盖点也可能需要改动。只想重做某一类时见[重做测试计划](review.md#5-只重做测试计划)。

### 特权场景审查

**需求二：找出上游已有资产的问题并准备修复。** 以需要检查访存异常的影子栈套件 `Zicfiss` 为例：

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/review-Zicfiss
```

省略 `assets` 时，四类套件资产默认按上例的策略处理，五类共享输入只允许修复可复现的缺陷。没有单独的只读审查开关。若只关心修复前的问题，查看[初审记录](review.md#2-核对导入记录和修复前后证据)。完整选项见[运行配置](run-configuration.md#按类别选择)。

**想针对指定的上游提交投稿？** 默认资源缓存不会自动拉取分支最新提交。可在配置的 `upstream` 下指定 `act4_ref` 为目标提交的完整 SHA。工作流会记录实际使用的提交，无需提前往工作区复制仓库。详见[源码资源复用](environment.md#源码资源复用)。

## 2. 运行生成

在 `run.yaml` 所在目录先执行 `act4-run run.yaml --print-command`，核对解析后的配置。正式运行时执行：

```bash
act4-run run.yaml
```

在另一个终端用 `act4-status output/act4-I` 查看需求一的进度；需求二改用 `act4-status output/review-Zicfiss`。YAML 的 `workspace` 是运行根目录，首次预览用 `<task-directory>` 占位，正式启动才分配编号。工作流结束后，在 `act4-status` 返回的 `workspace` 下打开 `act4_assets/final.md`，核对实际改动和验证限制。出现中断时按[续跑说明](review.md#7-续跑与重新审查)处理。

## 3. 工作流与产物

场景型路线共 18 个阶段，表驱动路线共 15 个阶段。两者共用前 7 个阶段和最后 6 个阶段，中间按生成机制分开。

| 阶段（按执行顺序） | 主要工作 |
| --- | --- |
| `prepare_resources` → `review_plan` → `import_asset_sources` | 固定资源版本，只读 ISA 和用户范围来确定应测行为，再将所选资产导入独立副本。 |
| `prepare_environment` → `prepare_generation_inputs` | 探测并准备工具，保存原生计划、规则与规范原文快照。 |
| `review_audit` → `plan_missing_capabilities` | 在改动前按所选配置运行适用的生成、构建、模型和覆盖率检查。对照独立计划记录已有证据和缺口，将可修复的发现列入本轮计划。 |
| 场景型第 8–12 阶段 | 优化原生 YAML 计划和 coverpoints → 映射规范规则 → 按子场景判定 VM 资源 → 实现 generator 并预检所选源码 → 生成汇编、编译 ELF 并检查签名。每个场景型 suite 都经过 VM 资源判定，仅需要地址翻译的子场景才规划页表。 |
| 表驱动第 8–9 阶段 | `instruction_plan` 确定原生 CSV 中的指令、位宽和覆盖目标。`instruction_assets` 生成对应汇编与 coverage，完成规则、适用参数映射和 CTP 集成。 |
| `review_repair` → `verify_completed_capabilities` | 逐项修复并复验问题，确定最终源码。随后按补全计划和九类资产清单核验文件与实际执行证据。 |
| `prepare_to_contribute` → `validate_native_contribution` | 按问题拆分 PR。从同一导入基线分别验证整组和每份 PR，检查源码、原生生成、参数/CTP 和所选配置的编译运行。 |
| `validate_pr_mutations` | 对原版和每份独立草案运行相同的 Spike 指令故障，核对新增检出和回退。 |
| `generate_final_human_report` | 核对报告、补丁和收据，在同一阶段发布专家审核包。 |

以下路径均相对启动时显示的编号任务目录（`configuration.workspace`），`<OUT>` 是配置中的 `output`（默认 `act4_assets`），`<Suite>` 是套件名。审核包只收录其中一部分文件。

| 路径 | 内容 |
| --- | --- |
| `<OUT>/intermediate/<Suite>/` | 计划、覆盖草稿、设计记录和验证证据。特权场景以原生 YAML 为准，非特权指令以原生 CSV 为准。 |
| `<OUT>/intermediate/<Suite>/inputs/` | 原生计划、规范、规则 JSON 和固定来源收据 |
| `<OUT>/intermediate/<Suite>/completion_plan.yaml` | 用户范围到原生入口、各类缺项的实施与验证计划 |
| `<OUT>/intermediate/<Suite>/completion-validation/` | 补全任务的实际命令结果、日志和可复核收据 |
| `capabilities/<name>/` | 工作区内供本轮实现的模型、激励/观察适配器或独立框架增强；其独立验证证据由补全计划引用，补丁不混入 ACT suite 补丁 |
| `<OUT>/final.md` | 人工复核入口、结论、复现命令及限制 |
| `<OUT>/changes.patch` | 相对本轮输入基线的 ACT 贡献差异，包含纳入贡献集的新增、修改和删除。复用原文件且无需改动时可为空。 |
| `<OUT>/<Suite>-expert-review.zip` | 可离线阅读的审核包，含报告、补丁、改后源码和关键收据。原始日志和覆盖数据库保留在工作区。 |
| `<OUT>/dependency-patches/` | 按需生成、独立验证的规范/UDB/RVVI/平台支持/Sail 等仓库补丁，不混入 ACT suite patch |
| `<OUT>/prs/PR-NN/` | 每份 PR 解决一个完整问题。`changes.patch` 单独应用于本轮导入基线，`message.md` 第一行是英文标题，其余为提交正文。空补丁不造 PR。 |
| `<OUT>/intermediate/<Suite>/mutation/` | `plan.yaml` 指定指令故障，`receipt.json` 记录逐份补丁、故障条件、两版 ELF 结果及日志摘要。审核包内含收据，原始日志保留在工作区。 |
| `<OUT>/intermediate/<Suite>/asset_checklist.yaml` | 九类资产的复用、生成、修复、报告或不适用决策及类别检查 |
| `<OUT>/intermediate/<Suite>/asset-validation/` | 隔离检查日志、结果收据及供 final.md 引用的 checklist |
| `<OUT>/intermediate/<Suite>/reports/` | 设计审查、验证状态、基线和文件清单等。初始化的 `design_review.md` 骨架不代表已经审查。 |
| `<OUT>/intermediate/<Suite>/experimental/` | 与正式生成链隔离的实验资产 |
| `riscv-arch-test/coverpoints/{priv,unpriv,norm,param}/` | 正式 coverage/init 和 normative mapping |
| `<OUT>/intermediate/<Suite>/asset_contract.yaml` 中的 `extension_sources` 所列原生路径 | 正式 generator、模板等；允许已有、共享、子目录实现及独立新配置 |
| `riscv-arch-test/tests/` | 场景型生成汇编位于 `priv/<原生 suite>/`。表驱动路线按目标生成到 `rv32i/`、`rv64i/` 或对应的 `rv32e/`、`rv64e/`。 |
| `riscv-arch-test/work_itgen_<Suite>/` | 特权流程的独立构建目录。未跟踪的 ELF、签名和日志保留作证据，不进入源码审查或 PR；已受 Git 跟踪的文件仍参与审查。请勿将贡献源码放在此目录。 |

### 专家如何审核

以需求二为例，发送编号任务目录下的 `act4_assets/Zicfiss-expert-review.zip`。解压后可运行 `sha256sum -c SHA256SUMS` 核对文件完整性。打开 `final.md`，先读结论、资产清单和限制，再按 **Expert review focus** 选择要核对的 PR。无需先审或应用其他编号的补丁。

**Review first** 标出该补丁中建议先看的文件、关键逻辑和误判风险。**ISA Manual** 列出对应需求、可识别的章节标题和原文行号；离线可在 `intermediate/<Suite>/review/isa-plan-accepted.json` 按需求 ID 查 `basis` 引文，完整手册留在工作区。未关联条款时需另行确认，不能据此判定 ISA 违规。对照 **Final review** 的复审结论和目标配置，再按 **DUT focus** 与 **DUT scenario** 核对激励、架构状态及预期结果。它们是核查建议，不代表 DUT 已经实测。未解决的问题见 **Open finding**。

选定 PR 后，到 **PR index** 按同一编号核对证据：

| 审查步骤 | 打开索引中的链接 | 要确认的问题 |
| --- | --- | --- |
| 1. 看依据 | **Submission message** → `prs/PR-NN/message.md`，以及同一条目下的依据链接 | 为什么需要改？补缺对照规范要求，修复对照问题位置、复现记录和原因。 |
| 2. 查改动 | **Patch** → `prs/PR-NN/changes.patch` | 补丁是否只处理这个问题？测试计划、实际输入、预期结果和覆盖条件是否一致？ |
| 3. 核对实测 | **Standalone native validation** → `intermediate/<Suite>/native-validation/receipt.json` | 核对上游提交、补丁 SHA-256、实际运行的配置、模型结果以及本次要测的场景。 |
| 4. 核对检错能力 | **Mutation testing** → `intermediate/<Suite>/mutation/receipt.json` | 故障是否对应本 PR 的主张？原版是否漏检，新版是否因预期的自检失败而检出？ |

**选对验证记录。** 例如有多份草案时，`PR-02` 查 `prs.PR-02.results`，根级 `results` 是整组结果，不能代替单份验证。只有一份草案时，单份与整组共用根级 `results`。`basis.pr_patches` 给出各补丁摘要。根目录 `changes.patch` 和 `sources/` 反映全部改动，不能用来判断某一份具体改了什么。

包内 `intermediate/<Suite>/review-results/final.md` 可查逐项发现与处置。`LINKS.md` 标明哪些证据仅在原工作区。若缺少判断所需的日志，请任务执行者提供对应记录，不要仅凭 `fixed` 或 `passed` 下结论。

### 怎样判断测试能否抓住错误

在 **Mutation testing** 中按 `PR-NN` 找到配置和故障。每份草案只应用于导入基线，重新构建两套测试。两套 ELF 都要在正常 Spike 上通过，再用相同的变异模型运行各自的 ELF，不改预期签名。核对触发数、失败程序，以及自检日志提供的用例、实际值和期望值。

例如让 `c.fsd` 遇到指定 NaN 时漏写内存。旧测试没有这个输入，可能仍通过。如果测试的目标槽已预填预期值，即使新增了 NaN 用例也会漏检。先将目标槽置零，再执行存储并读回，才能观察到实际值 `0x0` 和期望值 `0x7ff0000000000001` 的差异。这不证明真实处理器存在该缺陷，也不证明能检出另一种 NaN 错误。

| 原版在故障下 | PR 在故障下 | 判定 |
| --- | --- | --- |
| 通过 | 自检失败 | `new_detection`，新增检出 |
| 自检失败 | 自检失败 | `already_detected`，原版已能检出 |
| 通过 | 通过 | 新版触发了故障但漏检为 `survived`，未触发为 `not_triggered` |
| 自检失败 | 通过 | `regression`，丢失已有检出 |

只有实际注入且模型退出码与自检失败一致才算检出。每份非豁免草案至少要有一项新增检出，且不能有回退。只修复 `repair_only` 共享原件的 PR 自动豁免；混有套件改动时仍要验证。没有 ACT4 草案时记录不适用。没有可比的原版 ELF、不支持所选 Spike 配置、工具缺失或超时都不能作为通过依据。见[环境准备](environment.md)和[变异计划示例](../src/ucagent_act4/guide_doc/act4_checker_guide/act4_mutation_checker.md)。

### 怎样判断本轮改动是否测到了

**程序通过数和场景命中数是两个指标。** 前者按测试程序（ELF）计，后者按覆盖模型定义的场景（bin）计。对于选定的 Sail 配置，UCAgent-ACT4 调用 ACT4 原生 `make coverage`，用 Verilator 在 Sail 的执行轨迹上运行覆盖模型，再用 `verilator_coverage` 读回结果。这不是芯片 RTL 覆盖率。

**审查示例：影子栈普通写入应被拒绝。** 在 3 个子页分别做普通读、普通写、压栈和出栈核对，共有 12 种目标组合。即使两个参考模型的程序全部通过，也要核对每个子页的普通写是否触发了预期的存储访问异常，而不是任意异常。12/12 只说明这 12 种组合均命中。

`final.md` 的 `generation_result.coverage_closure.status` 汇总本轮改动，不设整个套件的固定覆盖率门槛：

| 状态 | 含义 | 审查动作 |
| --- | --- | --- |
| `closed` | 可比范围内未发现本轮缺口，仍可能有历史漏测。 | 核对目标配置和场景，不能据此宣称全覆盖。 |
| `limited` | 有覆盖缺口或复验差异。 | 看哪些目标受影响，优先排查已有命中回退、本轮目标未命中或定义被删除。 |
| `unverified` | 缺少可比证据。 | 核对配置、测量记录及原因，不能当作已命中或未命中。 |

覆盖任务的 `passed` 表示成功采集并读回数据；`coverage_unavailable` 表示本次未测量。工具可带限制交付报告，但编译、运行、读回失败或证据被改动仍须处理。**本次要补的场景若没有命中证据，先保留草案。**

### 怎样把漏测变成可贡献的改动

默认的 `improve` 会检查已有资产的漏测。先核对规范与配置是否允许该场景。确实缺少用例时，在实验预算内尝试补测；已有用例时，先追踪是否执行以及覆盖模型是否采对了信号。实验通过不等于正式修复通过，仍需用最终补丁复验。一个漏测不一定是缺陷，也不一定值得单独提交。

需要追查时，从审核包的 `intermediate/<Suite>/` 进入：

- `review/final-accepted.json`：`coverage_opportunities` 是待调查线索，`coverage_closure.gaps` 是本轮缺口，`historical_misses` 单列未变的历史漏测。`coverage_delta` 区分同名场景命中变化（`gained`、`lost`）与定义增删（`added`、`removed`）。
- `native-validation/receipt.json`：在所选 PR 的覆盖任务中查 `bin_checks`。`compared` 表示完成对照，不代表全覆盖。索引中的 `same-bin gains` 只统计基线未命中、修复后和本次复验均命中的同名场景，具体示例见该套件的 `gained_examples`。新增场景不能用这个数字衡量。

单次实验记录在完整工作区的 `<OUT>/intermediate/<Suite>/review/evidence-experiment-<ID>.json`，操作细节见[覆盖缺口处置步骤](../src/ucagent_act4/guide_doc/act4_extension_review_guide.md#如何处理本轮覆盖缺口)。

## 4. 贡献边界与结论

**先看 PR index 的基线标记。** `Clean upstream base` 表示验证用的是报告所列的上游提交。审查通过后，在该提交的干净投稿分支上按索引中的命令只应用选中的 `prs/PR-NN/changes.patch`，再用 `git diff --cached` 核对暂存改动。不要再应用总补丁。`Local inputs included` 表示验证依赖导入的本地输入，不能直接把该结果当作上游验证。含本地输入、投稿基线改变或补丁改动时，先在目标版本上复验。

**再按目标仓库的要求投稿。** 参照 [ACT4 贡献指南](https://github.com/riscv/riscv-arch-test/blob/act4/CONTRIBUTING.md#ai-assisted-contributions)和[非维护者投稿说明](https://github.com/riscv/riscv-arch-test/blob/act4/AGENTS.md#before-opening-an-issue-or-pull-request)：

1. 查重并与维护者确认议题和解决方案。每份 PR 关联一个已获同意的上游 issue；报告中的 `PR-02`、`F3` 等不是上游 issue 号。
2. 测试改动需重新生成 `tests/` 和 `coverpoints/`，核对受 Git 跟踪的生成结果，确认 Sail 和至少一个其他模型通过，并展示目标场景命中证据。所选配置通过不等于上游完整 CI 或真实 DUT 通过。
3. 核对 `message.md` 的标题、正文、署名和复现方法。`and Reviewed by Expert [TO FILL]` 表示待审。专家实际同意后，在投稿副本中将整行替换为确认过的 `Reviewed-by: Name <email>`，保留 `Co-authored-by`。由贡献者本人完成 DCO 签署和提交签名，在 PR 中关联议题、说明 AI 辅助和实测范围。不要提交本地日志、ELF 或审核压缩包。

如需检查规则来源，查阅[原生生成指南](../src/ucagent_act4/guide_doc/act4_generation_guide.md)。公开规则索引与规范原文可能对应不同版本，未正式发布的规则不能当作已发布编号。

## 5. 九类资产的按需补全

两个生成工作流都评估九类资产，但不一定要改九类文件。**前四类是套件资产**，默认 `improve`，已有内容正确时直接复用。**后五类是共享输入**，只允许 `repair_only`，缺失时不会自行生成。

| `assets` 配置键 | 资产 | 它解决什么问题？ |
| --- | --- | --- |
| `testplan` | 测试计划 | 要测哪些指令、操作数组合或异常场景？ |
| `tests` | 测试用例和生成器 | 如何构造输入、执行指令并检查结果？ |
| `coverpoints` | 覆盖点及映射 | 如何从执行轨迹判断某条规范要求对应的场景是否命中？ |
| `ctp` | 认证测试计划文档 | 如何把测试计划、规范条款和参数表纳入对应章节？ |
| `norm_rules` | 规范规则 | 架构规范对目标行为提出了哪些明确要求？ |
| `udb_params` | 架构配置参数定义 | 哪些参数决定目标配置支持什么行为？ |
| `rvvi` | 执行轨迹接口 | 通过哪些信号观察指令执行和架构状态变化？ |
| `rvmodel_macros` | 平台适配宏 | 不同测试平台如何启动、结束测试或报告结果？ |
| `sail` | 指令集参考模型 | 依据架构语义，执行测试程序应得到什么结果？ |

例如，给套件补上已有规则到覆盖点的映射，改的是 `coverpoints`，不是 `norm_rules`。若共享输入本身有误，须在原基线复现缺陷，再用同一项检查验证修复。配套仓库的修复单独交付在 `<OUT>/dependency-patches/`，不混入套件补丁。

**核对实际结果时看 `final.md` 的资产清单，而不是配置中的意图。** `referenced (identity only)` 仅核对来源，不代表实测兼容；`reused`、`generated`、`repaired` 分别表示复用、生成和修复。`reported` 表示仅记录问题，应查看影响和下一步；`not applicable` 表示该范围不适用。必要项仍有未解决的问题时，不能认定全部完成。具体证据要求见[九类资产验收指南](../src/ucagent_act4/guide_doc/act4_checker_guide/act4_asset_checklist_checker.md)。

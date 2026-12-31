
# ACT4 已有 Extension 审查与自动修复

两个生成工作流都先按 ISA 独立设计，再审查导入基线，实施增量修复或计划内的新生成，最后复验。
输入为固定版本 ACT checkout、按类别选用的本地资产及只读 ISA 规范；支持 privileged/unprivileged 资产。
两个生成入口共同使用本审查契约；来源和写入边界见 `guide_doc/act4_run_guide.md`。
最终报告 `{OUT}/final.md` 和补丁 `{OUT}/changes.patch` 放在输出根目录；其余审查资料位于
`{OUT}/intermediate/{DUT}/review/` 和 `review-results/`，原始资产始终不修改。
不要求在线 CTP 必须有 Google Sheet；现有计划、CTP、规范和当前版本的源码共同确定边界。
Skill 不参与必需流程。

## 1. 范围与证据

任务中的 `ACT4_SUITE_SCOPE` 提供原始 Test Suite 名称、说明和来源行，用于确定 ISA 范围，
不直接决定输入资产路径。保留同名条目的全部来源范围；独立计划不参考进度状态推断已有测试或覆盖。

先完成 `prepare_resources`，按 `guide_doc/act4_resources_guide.md` 读取并保留选定 ISA 原文。
在 `review_plan` 仅用 ISA 和用户范围独立设计，见 `guide_doc/act4_extension_review_guide.md section 10`。
Complete 冻结之后依次进行 `import_asset_sources`、`prepare_environment`、`prepare_generation_inputs`，再在 `review_audit` 审查已选的 CTP、coverage、generator、用例、mapping 和 CI。工具摘要位于 `{OUT}/intermediate/{DUT}/environment/summary.md`。
审查阶段包含范围盘点与基线验证，修复阶段包含复验与最终报告。
进入 `review_plan` 后立即调用 Check，即使还没有 isa-plan.yaml，也会生成 `environment.json`，
记录 Questa、VCS、Xcelium 的路径发现和实际 covergroup 编译/仿真结果。缺少程序为 not_found，
编译、运行、许可或超时问题为 unusable，最小测试完成为 available。可用不代表原生 ACT4 coverage 已通过。
这些可选工具缺失不阻止继续审查，不要求下载安装商业软件；需要实测覆盖率时才考虑补齐工具和许可。
独立计划验收后建立 `scope.yaml`，再 Check 冻结原始文件内容和模式；Git 输入还记录 HEAD 及子模块。
scope 校验返回 `errors` 时，一起修复其中各项 `field`，再调用 Check。
每项包含问题和 `next_action`；最多展示 20 项，`error_count` 为总数，`errors_omitted`
为未展示数量。父字段格式错误时，修复后可能出现依赖该字段的新诊断；校验通过前不会冻结基线或运行命令。
已有未提交变更属于本轮基线，不得擅自丢弃；忽略目录中的必要输入也须列入 assets。
Git 输入的所有子模块必须预先初始化。不要使用到输入目录外的符号链接、绝对符号链接或共享工作树。
本地目录完整保存文件快照，不虚构 HEAD；使用仅包含该模块及所需共享依赖的专用输入目录。
资产、`context_files`、命令 `source` 和 `cwd` 均使用相对于导入基线 `act4-inputs/` 的路径；候选命令保持同一目录布局，补丁也以导入内容为基准。
目录内必须提供真实验证入口或说明不可执行的 lane；缺少 CI 布局不会被推断成上游 CI 通过。
冻结后核对实际版本及本地变更，区分上游已有资产与另外保留的本地输入。
更新输入版本后创建新的审查输出，重新发现资产、读取 CI 和验证工具要求；旧结论不适用于新提交。

逐项发现 test plan、CTP、norm mapping、coverage 定义/初始化、generator、测试源码、
目标配置及其依赖。`assets` 的五类路径必须齐全，不存在的类写 `[]` 并检查其是否是遗漏。
`discovery` 记录搜索路径/命令及选取或排除理由，不能只挑选容易通过的文件。
`references` 记录规范版本、章节、CTP 和计划来源；`targets` 覆盖所有适用 XLEN、特权级、
扩展依赖和目标配置。
`context_files` 必填，无背景文件写 `[]`。只用于理解共享规则或解析外部覆盖组的文件放这里，
不要为了提供背景而把 H/Sm/S 的完整 mapping 加进本 suite 的 `assets.mappings`。
同一路径不能同时出现在 assets 和 context_files。context_files 中的 SV 定义可用于核验 mapping 的
外部 group/point/bin，但不会扩张本轮逐点审查清单，也不代表已验证相关 suite。
`shared_assets` 必填，无共享资产写 `[]`。每项包含 `path`、`consumers` 字符串列表和 `boundary`：
该路径须在 assets 或 context_files 中，每个 context_files 路径都须登记边界，列出使用它的 suite，说明本轮覆盖及排除的配置。共享 mapping/generator 的
外部引用不可直接当成本 suite 缺陷；修改前检查相关消费者并安排验证，不因文件共享而自动等待人工批准。
`reference_files` 必须列出实际读取的规范、CTP、元数据原文在工作区内的确切相对文件路径，
不得指向审查输出或符号链接。Check 将这些文件冻结到 `references/<原相对路径>`，
同时核对原件及副本；原文缺失写 `[]`，不能据此判定规范义务完整或覆盖点语义正确。
外部网址和章节说明写在 `references`，不能代替可核验的规范原文。

`reference_scope` 必填，其键与 reference_files 完全一致；无原文时写 `{}`。
每份文件指定 `reviewed_lines: [[起始行, 结束行], ...]`（从 1 开始、含边界、递增且不重叠）
和 `excluded_reason`。全文件适用时选取全部行，排除理由可为空；只选相关章节时必须解释其余
章节为何不适用，不能为减少工作量而漏掉依赖规则、异常和边界。完整原文仍冻结保存。
排除范围生成单独的 boundary 任务，须引用被排除章节核验边界；不能静默丢掉规范。
同一个测试计划同时列在 test_plans 和 reference_files 时仅建立一份全量计划来源任务。
scope 必须保留 isa-plan.yaml 中的 ISA reference_files 及原 reference_scope，可增加其他来源，
不能在看到已有资产后缩小独立计划。需要改变初始 ISA 范围时创建新一轮输出。

每个 target 都必须有 `environment/generation/build/reference_model/coverage/lint` 六种 purpose 的 job。
读当前 `.github/workflows`、README 和 DeveloperGuide 确定原生命令；job.source 是 ACT4
内的确切 CI/文档路径。不存在或无法运行的 lane 也要列出，标记 `not_applicable` 或
`unavailable`，给出原因、影响和补齐前提。环境 job 必须标为 `run`，先实际探测。
禁止用空操作冒充验证。
命令使用 argv 列表、相对于隔离 checkout 的 cwd 和 1..3600 秒超时，cwd 不得越出副本。
每个 target 的 `environment` job 用 `probe: [程序, 参数, ...]` 检查本轮命令副本内项目模块的
导入路径和实际可运行性；可用 `expected_output` 检查明确的成功标记。该 job 是项目级复核，
不替代首阶段的公共工具准备。uv、编译器、参考模型等复用
`{OUT}/intermediate/{DUT}/environment/activate.sh` 中的安装，不得在每个 target 重复下载。
不能沿用外部 editable 安装或继承的 `PYTHONPATH` 指向另一份 ACT4；Python 依赖按选定版本锁文件
在隔离命令副本中同步。`{TOOLS}` 仅供额外项目专属工具和临时文件，其 `bin` 位于共享工具 PATH 之前。
所有安装不得写入原始输入或修改其版本校验。
生成流程优先用原生 Sail/Verilator。每个适用 Sail 配置单独声明 `make coverage`、`CONFIG_FILES=<单个配置>`、`COVERAGE_SIMULATOR=verilator`，用 `kind: coverage` 保留本套件的 `.dat` 和含逐 bin 明细的 `work/<target>/reports/<suite>_report.txt`，失败时留存 `dat_work/verilator.log`。不能用构建目录里其他 `.dat` 或 Sail 通过数充当命中证据。
商业仿真器的 coverage job 使用 `optional_tool: questa`、`vcs` 或 `xcelium`，保持
`disposition: run` 和完整的原生命令、输入、产物；不要手写 unavailable 代替探测。也允许为
额外 simulator environment job 标记 optional_tool，但不得带 install。可选工具不可用时
仅对应 jobs 记录 unavailable，独立任务继续。generation/build/reference_model/lint 及其环境
不能依赖这些可选 jobs。不能把 Questa 不可用等同于 VCS 不可用；选择与当前原生命令匹配的工具。
可选 simulator 状态取自 environment.json，不能手改；安装或配置变化后，在 review_audit 使用
`Check(stage_args={"refresh_tools": true})` 重新探测，然后重新收集前后证据。
普通 Check 复用已保存的探测，不重复占用许可。许可证在探测后失效时，实际 job 仍可能失败，保留真实结果。

`needs: [job-id, ...]` 声明依赖，按依赖顺序执行而非列表顺序；未知依赖和循环依赖会失败。
environment 只依赖其他 environment jobs，全部环境任务先于其他 lane。
每个可运行的非 environment job 都依赖本 target 的环境；build 还必须依赖 generation。
没有 ELF 时先原生生成测试，再构建签名 ELF、运行 Sail 生成签名、重编译为自检 ELF，然后实际执行。
不能用旧 ELF、空目录或仅一次编译替代该流程。任一前置 job 失败/不可用时，依赖 job 记录
`blocked`，不会空跑；修复环境后显式重新收集证据。

在 review_audit 完成 scope 校验后，调用 `Check(stage_args={"prepare_environment": true})`。
该调用复用首阶段已准备的工具，在命令副本内执行 environment 的 probe、必要的 install 和复验，
检查其他可运行命令的 cwd 与启动程序；不执行 generation、build、reference_model、coverage 或 lint。
Python probe 应核验当前 ACT4 要求的版本及实际模块导入来源。不要重复安装首阶段的公共工具。
结果写入 `execution-preparation.json`，日志使用 `prepare-before-*` 前缀，不覆盖正式证据或审查报告。
返回最多 20 项失败任务和 20 项限制，以及各自总数、省略数；完整任务结果在该报告中。
可选仿真器不可用只增加 limitations，不使预检失败；明确声明不可用的验证 lane 也保留为限制。
修复可处理的必需环境或路径问题后重复预检；无法补齐的必需工具进入正式证据和审查限制，
仍需执行 `Check(stage_args={"run_commands": true})` 收集可用验证和阻塞记录，不在预检中反复重试。
其他 lane 的 status 为 `not_run`：`preparation.status: entry_ready` 只表示目录和启动程序可用；
`deferred` 表示缺失路径可能由原生前置任务生成，正式执行必须复查；`blocked` 表示环境前置未通过。
预检不能验证包装命令内部程序、命令参数、产物或测试正确性，也不替代正式取证及完整审查。
`prepare_environment` 必须为布尔值，仅允许 review_audit 的 Check，须先验收独立 ISA 计划并创建 scope；
不能与 run_commands、refresh_tools、experiment 或 Complete 同用。正式取证仍重新执行环境任务。

`artifacts: [{path: ..., kind: ...}]` 中 kind 为 `coverage/elf/signature/results/generated/other`。
path 为命令副本内精确相对路径，也可指定目录与 `pattern: "**/*.elf"`，禁止越界匹配。
`min_count` 默认为 1，可按测试计划提高；产物必须非空，ELF 必须有 ELF 文件头。
build 必须声明 ELF 产物。执行 job 的 `elf_inputs: [build-id, ...]` 必须指向同 target 的依赖构建，
只使用本轮构建的 ELF，并验证构建后字节未变。coverage 必须保留真实 coverage 产物。
reference_model 必须声明 results 产物及 `pass_pattern`/`fail_pattern` 正则，从当前运行器的
结果格式确定模式。匹配到失败/signature-only 结果、零次通过或通过数不等于输入 ELF 数均失败。
ACT4 `run_tests.py` 的 summary.log 每个 ELF 一行，可以匹配 `RVCP-SUMMARY: TEST PASSED`
并拒绝 `RVCP-SUMMARY: TEST (FAILED|SIGRUN)`。不要用控制台“进程退出成功”代替测试结果。
成功退出但缺少声明产物仍判失败；每个 job 运行前清除其声明的旧产物，保留各 job 的独立证据。
命令本身失败时先根据退出码和日志诊断；附带的产物缺失记录不能掩盖原始构建/执行失败。
`succeeded` 等构建摘要统计的是构建任务，不能转换成签名成功数、ELF 数或测试通过数。
报告的模型通过数仅来自实际 results，前置阻塞的 job 没有执行结果。

为失败诊断另设 `diagnostics: [{path: work/<target>/build, pattern: "**/*.sig.log"}]`，
也可按当前源码补充签名、模拟器日志等选择器。选择器仅含 path 和可选 pattern，安全路径规则
与 artifacts 相同。匹配文件会在临时目录删除前复制到 `diagnostics-before/` 或 `diagnostics-after/`，
成功、失败和超时均保留；没有匹配文件不改变原生命令结果，必需产物仍须写入 artifacts。
每个 job 最多保留 50 个文件，优先选择命令日志明确提及的路径；每个文件最多保留末尾 256 KiB。
证据记录原路径、原大小、截断标志、已保存内容的 SHA-256 及省略/截断数量。截断片段只用于
诊断，不是完整签名或 coverage 证据；文件被省略时缩小匹配范围后重跑，不能声称现场已完整保留。
命令前清除本 job 声明的旧产物及诊断文件，防止把旧日志作为本次结果。
命令副本的 Git 索引会纳入全部冻结源码，包含未提交和显式纳入的忽略文件，让基于 git ls-files 的
lint 检查覆盖这些输入；原始仓库的索引和工作区不变。仍应检查当前 CI 是否需要 make lint、
mise run prek 或显式文件列表等多种检查，不可用单一格式检查替代全部 CI。

在 audit 调用 `Check(stage_args={"run_commands": true})`。审查中发现的资产错误不会阻止
交付报告；报告契约、边界或证据错误会阻塞。审查证据包括可复用的资产格式/一致性结果、
generator 独立性、SV coverpoint/cross 定义、cross 输入 default bins 和 bit-walk bins 的
结构规则、assembly 静态可达性、字节重复候选及每个 job
的真实退出码/日志/产物。
字节相同仅是重复候选；需确认测试义务、约束和配置等价后才建议删除。
首次取证后使用普通 Check 校验报告和证据完整性。仅修改 `scope.references`、`scope.discovery`
或 review 文字可复用原生命令证据；源码、资产边界、targets 或 jobs 变化均要求重新取证。
冻结的 `reference_files` 名单或内容变化须开始新一轮审查，不沿用原判断。
修改说明后校验更新的报告即可继续修复。显式 `run_commands: true` 始终重跑
完整矩阵，不会因为已有缓存而跳过执行；不要为修正报告文字重复下载工具和构建。
`review.md`/`final.md` 先展示自然语言摘要、问题性质与处置数、每项修复/未修复原因和用户协助，
再展示验证限制；逐 job 状态、ELF/模型通过数、失败命令和诊断链接放在可展开的技术详情中。
完整逐点追踪、资产清单和原生结果分别保留在 review.yaml/final.yaml、scope.yaml 与 evidence JSON，
通过报告链接查看，避免把大块原始证据在报告内重复展开。

审查至少覆盖以下八类，`review.checks` 不得缺项：

- `act4_compliance`：原生目录、命名、宏/API、CTP/norm 接口、生成器拆分与贡献独立性。
- `omissions`：规范义务、异常/边界/非法组合、XLEN/特权级、配置矩阵和所有资产间追踪。
- `redundancy`：重复义务/用例/生成路径、过度交叉和无意义 bins；保留必要的配置差异。
- `coverpoint_quality`：采样事件、iff、bins/ignore/illegal、cross、不可达/恒真点和语义正确性。
- `test_coverage`：定义→规范→生成器→精确用例→构建→执行/实际命中的完整对应。
- `ci`：原生生成、构建、参考模型、coverage、格式/静态检查与 CI 版本/矩阵的一致性。
- `reproducibility`：HEAD、规范/工具版本、随机种子、命令、依赖、产物和环境限制。
- `contribution_quality`：无私有工作区依赖、可维护性、命名、生成文件来源、范围与许可证。

### 从规范和计划建立义务清单

`evidence.obligation_sources` 独立于现有 coverage 和 generator：它将全部已声明的 test_plans
及 reference_scope 选定的原文范围划成最多 80 行的来源区块，保留原路径和行号。这样某个义务即使两端都没有
实现，也仍有来源审查任务。区块是阅读边界，不是自动解析出的规范结论；结合相邻段落、表格、
配置和条件提取所有适用义务，不能将一整个复杂区块用一句泛泛描述或 unverified 草草带过。
非文本/空输入保留 0-0 区块，说明无法读取的限制并引用 evidence JSON 中相应信息，不能漏掉它。

review.yaml 和 final.yaml 均有 `obligations` 列表，每项包含：

- `id`：唯一 O<number>，修复后保留原 ID，允许新增，不可删去原缺口。
- `sources`：来自 obligation_sources 的确切 ID 列表；所有来源区块至少有一项义务或有理由的排除。
- `requirement`、`targets`、`reason`：具体行为/预期结果、适用目标列表、映射或排除理由。
- `coverpoints`：实际 group/name 列表；`implementation`：evidence.implementation_sources 中的
  generator/testcase 源码路径列表，不能拿规范、计划或报告本身代替实现。
- `status`：implemented/gap/unverified/not_applicable；implemented 必须有覆盖点和实现链接，
  仍不代表实测命中。gap 即使两个实现端都为空，也必须关联 finding。
- `findings`：相关 F<number> 列表，无问题为 []。

所有 `source:*` 任务引用自身区块内的原文；另外对每项 `obligation:<ID>` 评审来源与实现，
status 分别对应 passed/issues/unverified/not_applicable。基线与修复后路径分别使用
baseline/、candidate/；规范均为 references/。若 source/obligation 仍有未知或缺口，
omissions 总结不得标为 passed。没有规范和计划时 obligations 可空，但不代表完整性已获证明。
共享资产由 `shared:<path>` 任务专门审查消费者与影响边界。
implemented 的判断还须引用关联覆盖点的定义行；gap 的判断须关联该义务对应的 findings。

例如某份已冻结计划第一行明确要求“H 存在而 Sstc 不存在时，STCE 为只读零”，但 coverage
和 generator 都没有对应测试。该项必须写入义务清单，不能因为没有现成 coverpoint 就漏审。
下列为 obligations 的完整单项示例，实际 source ID 和 target 以本轮证据为准：

```yml
obligations:
  - id: O1
    plan_items: [I1]
    sources: ["source:plan:testplans/priv/Sstc.yaml:1-80"]
    requirement: With H present and Sstc absent, STCE must read as zero and ignore writes.
    targets: [rv64-h-without-sstc]
    status: gap
    reason: The plan defines this configuration, but no corresponding coverage or generator case was found.
    coverpoints: []
    implementation: []
    findings: [F1]
```

F1 的 classification 可以是 confirmed_defect；调查若已确认目标配置尚未建立，diagnosis
取 cause_identified，在补齐可验证的修复方案前不列 changes。若没有找到确切测试实现，
但宏或共享 helper 仍未查清，则先用 suspected_defect/unverified，不抢先宣称确定缺失。
原文已经明确预期行为时，后续 blocker 应描述配置/实现工作，不能写“缺少权威预期”。
其中 I1 必须是本轮已验收独立 ISA 计划中相应的条目；后续才发现的义务写 `plan_items: []`。
审查和复审时用 `findings` 关联实际涉及该义务的问题。生成流程的专家报告按义务 ID 保留修复前后的问题关联，以复审后的 `plan_items` 定位 ISA 原文。不要为填满报告而关联无关条款。
每条 obligation 均须声明 plan_items，并逐项覆盖所有独立计划 ID。独立计划可能有误，
用 not_applicable、reason 和规范引文解释纠正，不删除原 ID，也不因初稿提出某项就直接确认缺陷。
关联独立计划的 obligation 判断须同时引用 isa-plan.yaml 和该条目的 isa-references 原文，
再对照现有实现；正常的 references/ 来源审查仍须完成。

`traceability` 必须逐一列出所有扫描到的 `group/coverpoint`。coverage 只能为
`measured/static/gap/unverified`；每项提供规范 obligation、testcases 列表和 evidence。
`static` 的 testcases 必须是 `evidence.testcase_links` 中的精确 `原文件路径::标签`，
evidence 引用对应的保留源码路径；已证明不可达、条件未知或解析有疑点的标签不进入此集合。
源码用例与本轮生成的 `.S` 都会检查，不能凭空填写 testcase；无法建立静态对应时记 unverified。
`measured` 引用 `evidence.coverage_points` 中有该点实际命中的原生详细报告路径。套件测量的 `testcases` 填 `[]`。
精确到用例的静态关联使用 `static` 和对应的保留源码。只有每个选定目标上每个点的所有 bin 都有命中证据时才可声明 `test_coverage: passed`。这不是任务完成条件：部分命中时整体判断可用 `unverified`，写明限制和建议下一步；有明确缺陷时用 `issues` 并关联 finding。
实验和正式修复的 `coverage_delta` 按目标、命令和报告比较基线。`lost` 和 `gained` 是共同 bin 的命中变化，
`added` 和 `removed` 是定义变化。读取完整组名、点名和 bin，调查回退并在最终审查中说明取舍。缺少可比较的读回结果时记录 `unverified`。
无法解析的宏生成点、动态 generator、外部计划或语义差异明确记为 unverified，人工补查，
不得宣称静态 checker 已证明所有规范义务或实际命中。

### 如何处理本轮覆盖缺口

1. 初审读 `evidence-before.json` 的 `coverage_opportunities`；修复阶段用 `Check(stage_args={"run_commands": true})` 正式复验后读 `evidence-after.json` 的同名列表。每个点给出定义位置，各配置的 `observations` 分开保留。先查命中回退（`lost`），再查本轮目标（`added_miss`、`target_miss`）和其他实测漏测（`miss`）。`hit_example` 是同点已命中的对照，不是用例归因。摘要只展示前三个点。
2. 对照 `obligations`、ISA、生成的汇编和采样条件。多个配置缺同一场景时先查共同根因。已有激励时追踪是否执行、Sail 到 RVVI 的轨迹及 SV 采样，不重复加例。定义减少（`removed`）或目标未出现（`unobserved`）先查配置与定义，不当作漏测。分配置统计、完整变更缺口见 `coverage_closure.reports` 和 `gaps`；`refined` 是追加交叉维度后仍有命中对应的旧组合。
3. 对规范允许、配置支持、确实缺少激励的场景，优先挑 1–3 个独立问题按 `guide_doc/act4_extension_review_guide.md` 第 7 节试补最小自检用例。初审和修复共享预算，预留正式复验时间。不重复相同尝试；无可信线索、未命中或缺少证据时，将限制和下一步按原因汇总到 `remaining_risks`，无需逐 bin 豁免或反复试到全中。不得删除合法 bin、弱化采样条件或用其他配置的命中掩盖缺口。

例如，某点实测 8/12，本轮补的是其中一个场景。核对该 bin 的名字和命中状态；若未命中，报告“该目标未验证”，不能用另外 8 个命中证明修复。若已命中，说明证据位置，不必为另外 4 个无关缺口反复生成。

### 静态事实与 AI 语义审查

先读取 `evidence-before.json`，再由你对机器不能判定的内容逐项给出判断。两类证据的职责如下：

| 内容 | 可机械核验的事实 | 你必须审查的语义 |
| --- | --- | --- |
| 资产契约 | 格式解析、映射/符号引用、注册扫描、独立性 | 与当前 ACT4 API/贡献约定是否一致，诊断是否受扫描范围或语法限制影响 |
| 完整性 | 声明资产、点集合、规范原文快照 | 从规范义务反查计划、激励、异常、边界、XLEN/特权配置，找出未建模的义务 |
| 冗余 | 字节相同候选 | 对比前置状态、义务、配置和预期结果，判断重复是否必要；不同字节也可能语义重复 |
| 覆盖点 | 表达式、条件、bins、cross 成员 | 采样时机、iff、值域、illegal/ignore bins、cross 维度是否合理 |
| 用例对应 | descriptor/label、条件可达性、真实构建/运行/产物 | 激励和断言是否实现义务，是否真正触发对应 bin，哪些结论只来自静态链接 |
| 测试选择 | test_headers 中的原生 header、嵌套条件、字段及重复键诊断 | 扩展/参数/hart 约束是否符合规范和目标，是否合理排除或意外漏测 |
| CI | 依赖矩阵、退出码、非空 ELF、执行计数和日志 | 当前上游矩阵是否列全，排除项是否适用，结果与声明是否一致 |

独立 ISA 计划冻结后，复用 `guide_doc/act4_asset_authoring_guide.md` 审查生成纪律和原生
测试头。声明的 `.S`/`.c` 用例及命令保留的生成用例都做 header 预检；tests/env 支持文件不当作独立测试。
header 失败进入同一批 diagnostic 审查任务，不额外启动仿真；先判定资产错误或接口差异，
不要把语法通过当成目标可运行证明。修复设计沿用既有 repair_plan，不另建重复报告。

`review_tasks` 是本轮必需审查清单，包含 `topic:<八类主题>`、`point:<group/name>`、
`diagnostic:<事实标识>`、`reachability:<保留路径>`、`duplicate:<编号>`、`source:*`、`shared:*`、`boundary:*`。
同一诊断事实的重复出现合并成一个任务，`occurrences` 保留每次出现的报告索引、规则及目标；
不能把一条判断泛化到不同的诊断事实。静态分析无法执行时另有 diagnostic 失败任务。
boundary 判断必须引用被排除范围内的原文，确认不适用时使用 not_applicable/confirmed；
无法证实时记 issues 或 unverified，并指出补充审查范围的具体动作，不能标 passed。
在此基础上，两轮判断均须增加全部 `obligation:<ID>` 和 `finding:<ID>`，最终轮还须覆盖 change 任务。
只使用本轮实际出现的 ID，不自行猜测或沿用上一轮的编号。每项必须在 `semantic_review.judgments`
中出现且只出现一次；义务和依据相同的任务可以合并。逐点判断必须引用其定义行，
不能用一段通用结论覆盖所有覆盖点。带 path 的任务必须引用该源码，重复候选须引用全部候选。
静态诊断逐一说明是资产缺陷、扫描限制、范围偏差还是
证据不足；原始错误/告警始终保留，AI 的解释不能将失败的机器结果改成通过。

### 分批编辑与校验

收集 before 证据后调用 `ACT4ReviewDocument(action="initialize")` 创建明确未完成的审查骨架，
然后普通 Check。读取 `progress-audit.json`（最终复核为 `progress-final.json`）或调用
`ACT4ReviewDocument(action="status", document="review")` 获取当前批次、任务输入与文档 SHA-256。
每批默认最多 12 项；完整缺项索引保存在 progress 文件的 missing_tasks 中，不需要反复读取整份证据。
source 任务同时需要义务清单关联和原文判断；point 任务同时需要 traceability 和定义行判断。
已有有效记录继续保留，但记录删除、来源变化或证据失效后必须重新校验，不能凭进度数字跳过。

证据更新或 Check 报引文失效时，先调用 `ACT4ReviewDocument(action="preflight", document="final")`（审计阶段用 `document="review"`）。它只读扫描已写的引文，返回失效总数、首批记录及来源行。核对原文并重新判断受影响的结论；用 `update` 提交路径、行号与观察，省略 `quote` 即可精确提取。修完一批再查。预检通过不代表语义正确，也不能只改证据摘要后跳过正式 Check。

用 `ACT4ReviewDocument(action="quote", citations=[{"path": "baseline/generators/H.py", "lines": [1, 2],
"observation": "这两行说明的具体事实"}])` 提取原文。每次最多 12 处，每处最多 100 行。
工具验证保留来源的字节后填入 quote，避免手工抄写缩进、引号和换行。
quote 只能选取非空 UTF-8 原文；提供了 quote 时也必须逐字一致。final 的引用可以包含修复前后的
evidence JSON、命令日志与产物；环境探测和已保留实验的证据同样可以引用。

用 `ACT4ReviewDocument(action="update", document="review", expected_sha256="status返回的SHA-256",
changes={...})` 合入本批记录。findings、obligations 按 id 更新，traceability 按 coverpoint 更新，
semantic_review.judgments 按 tasks 更新；替换合并判断时须同时提交它原有的全部 task ID，不能丢掉旁支任务。
checks 可逐主题更新，其他字段整体替换。basis 中提供 path、lines、observation 即可自动补精确 quote；
推理、结论、状态、置信度和限制必须自己填写。工具不会替你生成语义裁定或完成标记。
修复后的 final.yaml 使用 `document="final"` 和 after 的 evidence_digest；不存在时 update 的
expected_sha256 为空，并按下方完整示例提供文档字段。若其他操作已修改文件，先重新 status，不能覆盖外部改动。
写入期间若证据、引用来源或报告变化，本次更新会被拒绝并保留原报告或外部修改。
重新读取指出的文件；来源变化时先 Check 收集当前证据，再复核受影响判断并提交当前 evidence_digest。
不能只替换 digest 沿用旧结论。写入成功只表示记录已保存，仍须普通 Check 验收。

每批更新后普通 Check，当前批次通过后继续下一批；所有批次及完整报告通过后才能 Complete。
错误会定位具体文档字段、任务或引用；先处理该位置，不要因为文档缺项而重跑原生命令。
连续 8 次 Check/Complete 返回相同校验诊断且无有效进展时暂停，即使发生在同一轮模型调用内也生效。
记录具体阻塞原因交给操作者处理，解除阻塞后再继续，不无限重试。
工具不可用时可用普通文件工具编辑同一文档，验收要求完全相同；Skill 开关不影响此流程。

`semantic_review` 必填 `reviewer: ai`、当前证据的 `review_digest` 作为 `evidence_digest`，
以及非空 `judgments`。每个判断包含：

- `tasks`：本轮确切 task ID 字符串列表。
- `status`：passed/issues/unverified/not_applicable；`confidence`：confirmed/inferred/unverified。
  passed 只能搭配 confirmed；issues 必须关联已有 finding。confidence 表示本轮依据的充分程度。
- `reasoning`、`conclusion`：从引用的事实与规范/要求比较后得出的推理和结论，不能只重复状态。
  对已有证据做实质分析；缺少原文或执行条件时明确划出不能判断的部分，不能批量填未知了事。
- `limitation`：unverified、not_applicable 或非 confirmed 时必填，说明具体边界。
  `next_action`：issues/unverified 时必填，说明补什么证据或做什么修复。
- `findings`：关联的 F<number> 列表，无问题可为 `[]`。
- `diagnostics`：该判断覆盖的 diagnostic task ID 到 asset_defect/scanner_limitation/scope_mismatch/unresolved
  的映射；无 diagnostic task 时省略或写 {}。asset_defect 必须是 issues 并关联 finding，unresolved 不能 passed。
- `basis`：非空引用列表，每项提供 `path`、`lines: [起行, 终行]`、`quote`、`observation`。
  path 相对于 review 目录，只能引用冻结源码/规范、本轮 evidence JSON 或保留日志/产物；不能用自己写的报告作证明。
  源文件为空或二进制无法逐行引用时，引用 evidence JSON 中对应文件身份/诊断并说明限制。
  行号从 1 开始，最多 100 个物理行，quote 必须与选定行逐字一致，使用 `|-` 避免多余末尾换行。
  observation 说明原文证明了什么，不能把引用中没有的内容当作事实。

规范完整性或覆盖点质量的总审查标为 passed 时，必须引用冻结的 `references/` 原文。
推断不能写成确认通过；AI 不能证明未运行的 CI 成功，也不能把源码标签升级为实测命中。
报告顶层 checks 不能在相关 AI 判断仍为 issues/unverified 时写 passed。
证据重收集后使用新 digest；仅按 `guide_doc/act4_extension_review_guide.md section 8` 复用获准的未变判断，
其余重新审查。普通 Check 校验现有判断，不额外调用模型。

## 2. 自动修复与最终报告

所有 `evidence` 字段使用非空字符串列表；结论、位置、义务、风险和原因使用非空文本，
不能用布尔值或数值充当说明。`testcases`、change 的 `findings` 和 `validation_jobs`
使用字符串列表。

完整审查写 `review.yaml`，Check 生成 `review.md` 和 `evidence-before.json`。
每个 finding 使用唯一 `F<number>`，分别记录：

- `classification`：confirmed_defect/suspected_defect/validation_gap/not_a_defect。缺少仿真器是验证限制，不能算确认的测试资产错误。
- `diagnosis`：symptoms_only/cause_identified/repair_ready。确认现象、确认根因、能安全修复是不同进度。
- `investigation`：非空列表，每次包含实际 `action`、`result` 和与语义判断同格式的精确 `basis` 引用。
  先搜索并阅读现有规范、计划、共享代码和目标配置；有运行失败时分析真实失败用例、指令/PC、
  CSR 状态、预期异常与模型能力。不同失败不得未经分析合并成一个根因。

confirmed_defect 在尚未 fixed 时，其 finding 判断仍应为 issues/confirmed 并关联自身 ID，
不能因暂缓修复而把已确认的问题降成“未知”。not_a_defect 需要 confirmed 的排除判断。

每个 confirmed_defect 在 review.yaml 和 final.yaml 中都必须有 `repair_plan`。先设计缺失的
测试，而不是因为没有现成测试就停止。字段为 `expected_behavior`、`stimulus`、`observation`、
`resources`、`restoration`、`next_action`（均为非空说明），`paths`（精确候选修改路径）、
`validation_jobs`（已声明任务 ID）及 `basis`（精确引用）。尚未确定路径或验证入口时列表可为空，
但 repair_ready 时必须非空。未知条件写具体调查动作，不猜测预期值。

在生成工作流的初审中，每个非 `not_a_defect` finding 还要说明 `parameter_pair`。若要区分两个独立布尔参数是否接错，在 finding 上按 `[应控制观察值的参数, 可能误用的参数]` 列出原生名称，并从规范说明异值组合的预期；无此问题写 `[]`。同为开启的两个 max 配置不能区分开关接错。补全计划的执行示例见 `guide_doc/act4_checker_guide/act4_generation_completion_checker.md`。

例如针对 CSR 测试缺口，先从规范和目标配置确定合法写值，设计能区分不同指令效果的初值与操作，
说明签名比较及 CSR 恢复方法，再补生成器和覆盖；不因编译通过就宣称验证了指令语义。
按“预期行为 → 激励/观察 → 资源与恢复 → 最小实验 → 正式修复”推进，每步保留实际来源。
先评估 suite-local 实现、可运行子集、已有原生入口，以及缺失工具是否只影响验证。
只补本轮问题涉及的资产，不重跑完整资产生成流程、不覆盖已有 suite、不擅改共享基础设施。

修复类 change 关联 `confirmed_defect` 且 `repair_ready` 的 findings；计划内的新生成可用 `findings: []`，并以 `requirements` 引用非空的已验收 I 编号。
每项都声明确切的文件路径、动作、风险和复验 job IDs。只修改这些声明路径；没有问题也无需生成时允许 `findings: []`、`changes: []`。
有发现但缺少规范、预期行为、配置或复现证据等必要信息时，在 recommendation 中说明
缺失信息、待确认根因、补齐动作和风险，不猜测修复。只把有充分依据的修复列入 changes，
其余 finding 保留到最终报告；所有问题都无法安全修复时 changes 可为空。
`post_assets` 必须列出修复后的五类完整资产集合，无变化时逐类复制 `scope.assets`。
新增或删除的集合成员必须在 changes 声明的路径内；不能从集合中隐藏仍然存在的原始资产。
新增 coverage 定义也必须列入，最终 traceability 才能按真实修复后的定义复验。

基线审查 Complete 后进入生成阶段；生成完成后进入 `review_repair`。先 Check 同步 `candidate/`，此时缺少
修复后证据或 final.yaml 的提示表示下一步尚待完成；在 riscv-arch-test 中实施已声明的修复，再运行
`Check(stage_args={"run_commands": true})`；命令生成物保留到 evidence 所指位置，不能把
日志/缓存误当贡献源码。generated `.S` 应由 generator 重生成，不手工弱化断言。
发现额外问题时，先更新 review.yaml 的 findings、changes、post_assets 和相应判断，Check
校验后继续修复。必要信息不足时保持相关资产不变，记录原因并继续其它工作。
暂缓某项原定修复时保留其 finding，将 changes 和 post_assets 更新为实际实施的计划与资产集合。
重启后读取现有报告与证据继续；基线或证据完整性失败时按 Check 提示恢复或重新取证。

`final.yaml` 的 summary 用易懂的自然语言回答检查了什么、发现什么、修复什么、剩余问题及原因。
不得以静态告警数代替缺陷数，也不能以空补丁暗示审查没有价值。
每一个 finding 保留 classification、diagnosis、investigation，并交代 fixed/deferred/not_fixed/dismissed、evidence 及 reason。
每个 final finding 必须独立填写 `repair_progress`：not_started（实现未开始）、designing（调查/设计中）、
implemented（已有候选实现）、validated（正式修复验证通过）、not_applicable（排除疑点，无需修复）。
fixed 只允许 validated，dismissed 只允许 not_applicable；其余处置只允许前三种。
implemented 必须有声明的实际源码变化，或已完成实验中保留的候选修改，不能仅凭计划自称已实现。
可在 review finding 中登记 `root_cause_key`（1..120 个字母、数字、下划线、点、冒号、连字符），
用于跨模块关联同一规则缺口；final 不得自行替换该身份，也不合并各模块的证据。
deferred/not_fixed 的 reason 说明缺失信息或未修复原因及影响，next_action 说明需要补齐的
资料、配置或验证动作；不得为了完成流程强行修改。fixed 必须有声明路径的实际变化且
关联复验 jobs 全通过。工具缺失/CI 失败仍可交付部分修复报告，必须
保留 remaining_risks，`ci_passed: false`，不得伪报全部完成。最终 traceability 针对修复后的
全部 coverpoints，并列出 coverage_changes（即使无变化也写 `[]`）。
`coverage_changes` 每项包含 `coverpoint: group/name` 和 `reason`；新增、删除的每个点必须
有一项说明，已有点的 bins/约束/义务变化也在这里解释，不能通过删除 coverpoint 隐藏缺口。

deferred/not_fixed 另需 `blocker`：kind 为 specification/configuration/reproduction/tooling/implementation；
detail 写确切缺项或未完成的工作，impact 写影响，why_not_resolved 解释现有资料和已尝试动作为何
尚不能解决，owner 为 agent/user/upstream。行为已由规范明确但测试没写，应归 implementation，
不能谎称缺规范。共同源码的影响分析、失败诊断等普通工作归 agent；只有确实需要外部输入时
才归 user，同时写 request（具体可提供的资料/配置/工具能力）和 reason_user_needed。
例如缺少许可证只限制 measured coverage，不足以解释为何不修一个已有规范依据的 mapping 错误。

每个 blocker 还须写 `stop_reason`：`external_dependency` 表示真实外部阻塞，
`unfinished_work` 表示内部设计或实现未完成，`budget_exhausted` 表示有明确用量证据的预算停止。
后两类 owner 必须为 agent，next_action 必须说明从何处继续，不能要求用户代做普通排查。
`alternatives` 为列表；每项包含唯一 `route`（suite_local/positive_subset/native_entrypoint/validation_only）、
`status`（tried/ruled_out/pending）、`result` 和精确 `basis`。外部阻塞必须覆盖全部四条路径且无 pending，
owner 为 user/upstream；明确不可执行时可用来源排除，不要求无意义运行。其它停止允许空列表。
在两条生成路线，`unfinished_work` 默认返回定向修复队列；排除一条替代路线不是停工许可。只有操作方在启动配置 `accepted_partial_findings` 点名接受的项目才可这样部分交付，且已确认缺陷至少有一条 tried 或有来源的 ruled_out。
tried 必须填写本问题已完成的 `experiment_id` 并引用对应实验日志/产物或 evidence-experiment-ID.json；
源码调查能明确排除的路径用 ruled_out，不伪造执行记录。
预算停止另写 `budget: {resource: seconds|tokens|experiments, limit: 正整数, consumed: 不小于limit的整数, basis: 引用列表}`。
限额和用量必须有实际记录；不能编造数字来跳过调查。每类未完成工作仍需保留真实限制。
生成流程只接受 `experiments.json` 可核对的实际次数或耗时；没有 token 用量凭证不能据此停止。
如果缺项是漏审已冻结资料，不要伪造源码修改或改写初审范围。在 `review.yaml` 中可增加例如
`scope_repairs: {F2: {manual.adoc: [[81, 96]]}}`：F2 必须是已验收的 `validation_gap`，只追加原 `reference_files` 中确实遗漏、未重叠的物理行段。
重新收集 after 证据、评估新增块和义务，在 `finding:F2` 的复核中逐段引用新增原文；已关联的遗漏资料不能只补一个文件，新增块仍是 unverified 时也不能报 fixed。已读原文不等于已实现其要求。
对于返回的本地待办，修改生成器或映射等来源、重新生成，回到最早受影响的生成/验证阶段重取证据，再运行审查阶段的 `Check(stage_args={"run_commands":true})`；不要只改最终报告或重复相同的 Check。
dismissed 用于经过调查排除的疑点，必须 classification 为 not_a_defect 且语义复核 confirmed，
它不计为修复，也不需要制造源码改动。CI 总状态仍反映全部声明 lane，可选 lane 缺失时 ci_passed
仍为 false；报告另列必要验证是否通过，流程可以完整交付。
最终 `semantic_review` 必须覆盖 `evidence-after.json.review_tasks`，未获准复用的判断重新评估，使用 after 的
`review_digest`，并额外覆盖每个 `finding:<ID>` 及 `change:<确切变更路径>`。
修改项引用 candidate 中的源码，删除项引用 baseline；可同时引用基线进行前后比较。
fixed finding 的 AI 复核必须为 passed/confirmed，仍为 issues/unverified 的结论不能称为已修复。
所有未解决的语义疑点及推断也须写入 remaining_risks，即使命令均通过也不能省略。
`review_repair` 验收后，在 `{OUT}/intermediate/{DUT}/review-results/` 生成 `final.md` 和 `changes.patch`，包含原始审查、前后验证、逐项处置、精确变更、
未修复原因、后续动作及风险。修复阶段 Complete 要求这些报告通过校验；已完整披露的
未修复项允许交付，无可安全修复项时输出空补丁。补丁支持 UTF-8 文本源码及模式变更，
不支持二进制或符号链接变更。
输出根目录的 `final.md` 与 `changes.patch` 在最终报告阶段发布。应用前重建本轮实际导入基线并运行 `git apply --check`；应用后按目标版本运行所需原生验证。隔离副本的验收不代表远端 GitHub CI 通过。

## 3. 完整规范示例

以下是一轮完整、诚实的“环境暂缺，暂不修复”审查。假设 `generators/H.py` 已存在，
所选提交 `README.md` 说明工具准备。示例展示整个必填格式，不是可照抄的测试结论；
实际任务必须替换全部路径、target、义务、证据、命令和结论。
以下不完整 generator 的原文用于演示精确引用；真实审查不能用它代替已有的生成器：

```python
"""Native H generator fixture."""
VALUE = 1
```

示例假定本轮仅产生八类主题任务及 mapping 缺失、generator 未注册两个诊断任务。
实际必须以 evidence.review_tasks 为准；将示例 evidence_digest 替换为相应证据的 review_digest。

`scope.yaml`：

```yaml
schema_version: 1
suite: H
assets:
  test_plans: []
  coverage: []
  generators: [generators/H.py]
  test_cases: []
  mappings: []
targets: [rv64-example]
references: ["ISA manual commit and H chapter recorded in stage journal"]
reference_files: []
reference_scope: {}
context_files: []
shared_assets: []
discovery: ["Searched plans, coverpoints, generators and tests; only generators/H.py exists"]
jobs:
  - id: env
    target: rv64-example
    source: README.md
    purpose: environment
    disposition: run
    probe: [act4-example-missing-python-runtime, --version]
    timeout_seconds: 30
    reason: "Public native Python runtime is not yet prepared; inspect this commit's setup instructions and install into review/tools"
  - {id: gen, target: rv64-example, source: README.md, purpose: generation, disposition: unavailable, reason: "Native generator dependencies not installed; generation remains unverified"}
  - {id: build, target: rv64-example, source: README.md, purpose: build, disposition: unavailable, reason: "Cross compiler absent; ELF validation remains unverified"}
  - {id: model, target: rv64-example, source: README.md, purpose: reference_model, disposition: unavailable, reason: "Reference model absent; runtime remains unverified"}
  - {id: cov, target: rv64-example, source: README.md, purpose: coverage, disposition: unavailable, reason: "Coverage runner absent; no measured hits"}
  - {id: lint, target: rv64-example, source: README.md, purpose: lint, disposition: unavailable, reason: "Native lint dependencies absent; lint remains unverified"}
```

`review.yaml`：

```yaml
schema_version: 1
suite: H
summary: Existing assets are incomplete and native validation is unavailable; no repair proposed yet.
checks:
  act4_compliance: {status: issues, evidence: [evidence-before.json], conclusion: "Review deterministic findings; native conformance not established"}
  omissions: {status: issues, evidence: [scope.yaml], conclusion: "No declared coverage, plan or generated cases"}
  redundancy: {status: unverified, evidence: [generators/H.py], conclusion: "No testcase matrix available to establish semantic duplication"}
  coverpoint_quality: {status: unverified, evidence: [scope.yaml], conclusion: "Coverage definition missing"}
  test_coverage: {status: unverified, evidence: [evidence-before.json], conclusion: "No measured coverage"}
  ci: {status: unverified, evidence: [evidence-before.json], conclusion: "All native validation lanes unavailable"}
  reproducibility: {status: issues, evidence: [baseline.json, scope.yaml], conclusion: "Sources frozen but toolchain not prepared"}
  contribution_quality: {status: unverified, evidence: [generators/H.py], conclusion: "Need upstream API and dependency review"}
findings:
  - id: F1
    topic: omissions
    severity: high
    location: scope.yaml
    evidence: [scope.yaml, evidence-before.json]
    problem: No coverage or generated tests are available for the selected target.
    recommendation: "Locate authoritative assets and prepare native validation before proposing edits. Root-cause ownership is unconfirmed; speculative repairs risk changing intended test semantics."
    classification: suspected_defect
    diagnosis: symptoms_only
    investigation:
      - action: Read the declared generator and compare with the missing asset categories.
        result: This file contains no generator implementation; intended ISA obligations remain unknown.
        basis:
          - path: baseline/generators/H.py
            lines: [1, 2]
            quote: |-
              """Native H generator fixture."""
              VALUE = 1
            observation: The entire fixture only defines a constant.
changes: []
obligations: []
post_assets:
  test_plans: []
  coverage: []
  generators: [generators/H.py]
  test_cases: []
  mappings: []
traceability: []
semantic_review:
  reviewer: ai
  evidence_digest: REPLACE_WITH_BEFORE_REVIEW_DIGEST
  judgments:
    - tasks: ["topic:act4_compliance", "topic:omissions", "diagnostic:9df1bf87bc70fcf5", "diagnostic:9c68dd947341f07e", "finding:F1"]
      diagnostics: {"diagnostic:9df1bf87bc70fcf5": unresolved, "diagnostic:9c68dd947341f07e": unresolved}
      status: issues
      confidence: inferred
      reasoning: "The declared generator only defines a constant, while the static report finds no native mapping or H registration. Together with the empty declared plans/coverage/tests this indicates incomplete assets in the selected scope. It does not establish which ISA obligations are missing."
      conclusion: The selected assets do not yet provide a reviewable H test suite.
      limitation: Authoritative specification and complete asset discovery are still required.
      next_action: Locate the native mapping, registration and authoritative test assets before proposing repairs.
      findings: [F1]
      basis:
        - path: baseline/generators/H.py
          lines: [1, 2]
          quote: |-
            """Native H generator fixture."""
            VALUE = 1
          observation: The entire declared generator contains no stimulus or registration.
    - tasks: ["topic:ci", "topic:contribution_quality", "topic:coverpoint_quality", "topic:redundancy", "topic:reproducibility", "topic:test_coverage"]
      status: unverified
      confidence: unverified
      reasoning: "A constant-only generator provides no sampling, bins, testcase obligations, expected outcomes or native integration to compare. Missing tool execution and specification sources prevent assessing the remaining requirements. Similarity alone cannot justify deleting tests."
      conclusion: No semantic correctness, necessary duplication or measured coverage claim can be established.
      limitation: No declared coverpoints/testcases, pinned specification text or runnable native validation.
      next_action: Obtain the actual suite and pinned specification, prepare tools, then inspect stimulus and retained coverage results.
      findings: []
      basis:
        - path: baseline/generators/H.py
          lines: [1, 2]
          quote: |-
            """Native H generator fixture."""
            VALUE = 1
          observation: There are no coverage definitions or testcase generation operations in this source.
```

有证据支持的修复提案填入 `changes`，例如（不是第二套格式）：

```yaml
changes:
  - findings: [F1]
    paths: [generators/H.py]
    action: Add the missing boundary subcases through the native generator API.
    risk: Generated testcase count and expected signatures will change.
    validation_jobs: [gen, build, model, cov, lint]
```

下面是部分交付的 `final.yaml` 完整示例；在生成流程中该 `unfinished_work` 示例的前提是启动配置已明确 `accepted_partial_findings: [F1]`：

```yaml
schema_version: 1
suite: H
summary: Review delivered without source changes; validation and coverage remain unverified.
findings:
  - id: F1
    status: deferred
    repair_progress: designing
    evidence: [review.yaml, evidence-after.json]
    reason: The pinned specification and complete native assets are missing; expected behavior cannot be established safely.
    next_action: Obtain the specification and authoritative suite inputs, prepare the native environment, and repeat validation.
    classification: suspected_defect
    diagnosis: symptoms_only
    investigation:
      - action: Reinspect the unchanged candidate after native validation.
        result: No implementation or authoritative specification was recovered.
        basis:
          - path: candidate/generators/H.py
            lines: [1, 2]
            quote: |-
              """Native H generator fixture."""
              VALUE = 1
            observation: The candidate still only defines a constant.
    blocker:
      kind: specification
      stop_reason: unfinished_work
      alternatives: []
      detail: No pinned H specification or authoritative suite has been provided in this fixture.
      impact: Cannot establish the intended behavior or propose a safe semantic repair.
      why_not_resolved: Inspecting the declared generator and selected assets did not recover the missing requirements.
      owner: agent
obligations: []
ci_passed: false
remaining_risks: ["Native CI unavailable; no claim of ACT4 compliance or measured coverage"]
coverage_changes: []
traceability: []
semantic_review:
  reviewer: ai
  evidence_digest: REPLACE_WITH_AFTER_REVIEW_DIGEST
  judgments:
    - tasks: ["topic:act4_compliance", "topic:omissions", "diagnostic:9df1bf87bc70fcf5", "diagnostic:9c68dd947341f07e"]
      diagnostics: {"diagnostic:9df1bf87bc70fcf5": unresolved, "diagnostic:9c68dd947341f07e": unresolved}
      status: issues
      confidence: inferred
      reasoning: "The specification and complete native assets are missing. The candidate remains a constant-only generator and after-evidence still reports missing mapping and registration, so the original asset gap remains."
      conclusion: The original conformance and asset completeness issues remain open.
      limitation: The specification and complete native assets have not been recovered.
      next_action: Obtain the authoritative suite inputs and derive a concrete repair plan.
      findings: [F1]
      basis:
        - path: candidate/generators/H.py
          lines: [1, 2]
          quote: |-
            """Native H generator fixture."""
            VALUE = 1
          observation: The candidate still contains no native test generator implementation.
    - tasks: ["topic:ci", "topic:contribution_quality", "topic:coverpoint_quality", "topic:redundancy", "topic:reproducibility", "topic:test_coverage", "finding:F1"]
      status: unverified
      confidence: unverified
      reasoning: "There is still no stimulus, expected outcome or coverage definition to compare with ISA requirements. The deferred F1 cannot be called fixed; after-validation provides no missing semantic or execution evidence."
      conclusion: Deliver an unchanged candidate with explicit unresolved risks.
      limitation: No pinned specification, full suite or real coverage run.
      next_action: Recover the required inputs and tools, then repeat review and validation.
      findings: [F1]
      basis:
        - path: candidate/generators/H.py
          lines: [1, 2]
          quote: |-
            """Native H generator fixture."""
            VALUE = 1
          observation: The reviewed candidate provides no testcase semantics or bin-hit evidence.
```

这轮没有足够依据修改源码，直接输出空的 `changes.patch` 和完整 `final.md`，注明缺失信息，
不能将 deferred 或 unavailable 偷换成 fixed/passed。

## 4. 环境准备与构建执行示例

以下完整 scope 示例以提交 `0a29a3afdaba96b04f77e6e2559030475720a9b2` 的 H、
sail-rv64-max 为例：其 CI 使用 Sail 0.16、GNU 工具链发行版 2026.08.27。
其它提交必须重新读取实际版本约束和命令，不要将此示例当成版本自动发现结果。
审查资产仅示范 generator；实际任务应列全已有资产。公共 Python 工具由环境首阶段准备；
下面的 `runtime` job 只验证副本内项目模块导入及原生入口，不重复安装公共依赖。
示例故意把 coverage 放在 build 前，依赖关系仍保证先生成和构建。Questa 的
最小编译/仿真由开始时的 Check 完成，coverage 的 optional_tool 声明与原生命令匹配。
安装失败也会继续收集不依赖它的检查，之后在完整 review.yaml/final.yaml 中如实报告。

```yaml
schema_version: 1
suite: H
assets:
  test_plans: []
  coverage: []
  generators: [generators/testgen/src/testgen/priv/extensions/H.py]
  test_cases: []
  mappings: []
targets: [sail-rv64-max]
references: ["Pinned ISA manual H chapter; record actual commit in the review"]
reference_files: []
reference_scope: {}
context_files: []
shared_assets: []
discovery: ["Illustrative generator-only boundary; expand to all existing H assets in a real review"]
jobs:
  - id: runtime
    target: sail-rv64-max
    source: pyproject.toml
    purpose: environment
    disposition: run
    probe: [uv, run, --frozen, python, -c, "import act, testgen, covergroupgen; from pathlib import Path; assert all(Path(module.__file__).resolve().is_relative_to(Path.cwd()) for module in (act, testgen, covergroupgen)); print('ACT4_REVIEW_RUNTIME_PASS')"]
    expected_output: ACT4_REVIEW_RUNTIME_PASS
    reason: "Public tools come from prepare_environment; this target job verifies only the isolated ACT4 Python imports."
    timeout_seconds: 3600
  - id: coverage
    target: sail-rv64-max
    source: Makefile
    purpose: coverage
    optional_tool: questa
    disposition: run
    needs: [build]
    elf_inputs: [build]
    argv: [make, coverage, EXTENSIONS=H, COVERAGE_SIMULATOR=questa, CONFIG_FILES=config/sail/sail-rv64-max/test_config.yaml, JOBS=2]
    timeout_seconds: 3600
    artifacts: [{path: work/sail-rv64-max/reports/H_report.txt, kind: coverage}]
    diagnostics: [{path: work/sail-rv64-max, pattern: '**/*.log'}]
  - id: generation
    target: sail-rv64-max
    source: Makefile
    purpose: generation
    disposition: run
    needs: [runtime]
    argv: [make, tests, EXTENSIONS=H, JOBS=2]
    timeout_seconds: 3600
  - id: build
    target: sail-rv64-max
    source: Makefile
    purpose: build
    disposition: run
    needs: [runtime, generation]
    argv: [make, elfs, EXTENSIONS=H, CONFIG_FILES=config/sail/sail-rv64-max/test_config.yaml, FAST=True, JOBS=2]
    timeout_seconds: 3600
    artifacts: [{path: work/sail-rv64-max/elfs, pattern: '**/*.elf', kind: elf}]
    diagnostics:
      - {path: work/sail-rv64-max/build, pattern: '**/*.sig.log'}
      - {path: work/sail-rv64-max/build, pattern: '**/*.sig'}
  - id: model
    target: sail-rv64-max
    source: .github/workflows/regress.yml
    purpose: reference_model
    disposition: run
    needs: [build]
    elf_inputs: [build]
    argv: [./run_tests.py, 'sail_riscv_sim --config config/sail/sail-rv64-max/sail.json', work/sail-rv64-max/elfs, --jobs, '2']
    timeout_seconds: 3600
    artifacts:
      - path: work/sail-rv64-max/summary.log
        kind: results
        pass_pattern: 'RVCP-SUMMARY: TEST PASSED - Test File'
        fail_pattern: 'RVCP-SUMMARY: TEST (FAILED|SIGRUN)'
    diagnostics: [{path: work/sail-rv64-max, pattern: '**/*.log'}]
  - id: lint
    target: sail-rv64-max
    source: Makefile
    purpose: lint
    disposition: run
    needs: [runtime]
    argv: [make, lint]
    timeout_seconds: 3600
```

## 5. 修复设计字段示例

下例是 finding 内的 `repair_plan` 字段示例，不是 ISA 正确性证明。路径、任务和引文必须替换为
本轮实际来源；上面的完整 review/final 示例展示的是尚未确认缺陷的分支。

```yaml
repair_plan:
  expected_behavior: The fixture must exercise the missing boundary.
  stimulus: Generate one boundary case through the native entry point.
  observation: Compare the expected signature and inspect the emitted operation.
  resources: Use the selected target and its existing signature support.
  restoration: Restore modified state before returning to the native harness.
  paths: [generators/H.py]
  validation_jobs: [generation, build, model]
  next_action: Locate the required boundary in the specification before implementing it.
  basis:
    - path: baseline/generators/H.py
      lines: [1, 2]
      quote: |-
        """Native H generator fixture."""
        VALUE = 1
      observation: This fixture has no implemented stimulus or assertion.
```

## 6. 验证计划核对

scope 编写后先 Check 并读取 `validation-plan.json`。它列出目标的 ci.yaml、test_config.yaml、
run_cmd.txt 来源指纹、启用/排除情况，以及每个 job 的 `ci_alignment`。reference_model lane
执行最终 ELF 时必须使用该目标原生 run_cmd；构建过程中生成参考签名的 ref_model_exe 不能替代它。
已知排除或执行器不匹配会在运行前报错；若确需额外诊断，在该 job 写非空 `diagnostic_reason`，
结果只算 diagnostic，不能据此声称上游 CI 失败或资产存在缺陷。

`native_subset` 只表示已核对的局部入口，`local_only` 表示局部 lint，`unverified` 表示
尚未确定原生一致性。仍须阅读当前 discovery/matrix 和工作流核对动态选择、参数及依赖。
未知布局不会被猜测为原生通过。普通 Check 不运行命令；计划纠正后再显式取证。
完整 CI 覆盖不能从本轮局部命令推导，命令通过也不能替代真实 SV bins 命中。

## 7. 有界最小实验

用 `ACT4ReviewDocument(action="context", finding_id="F1")` 获取关联义务、候选路径、任务和实验记录，
再 quote/read 实际来源。返回数量有界，不能把没有列出的依赖当成不存在。context 不作语义判断。
在 review.yaml 声明实验，可通过 ACT4ReviewDocument update 按 ID 更新：

```yaml
experiments:
  - id: E1
    findings: [F1]
    question: Can the existing generator emit and execute one missing boundary case?
    success_criterion: Inspect the emitted operation and expected signature; compilation alone is insufficient.
    paths: [generators/H.py]
    jobs: [model]
    assets:
      test_plans: []
      coverage: []
      generators: [generators/H.py]
      test_cases: []
      mappings: []
```

**补测示例：先试验，再判断是否有缺陷。** 初审从 `evidence-before.json`、修复从已同步且完成正式复验的 `evidence-after.json` 选择一个 `observations[].coverage_probe`。下例假设 `H_cg/cp` 的 `edge` 已实测未命中，现有生成器缺少对应边界值。按实际记录替换任务名、报告路径和 bin；`assets` 原样复制初审的 `scope.assets` 或修复时的 `review.post_assets`。只有这种补测实验允许 `findings: []` 且不要求预先认定缺陷。

```yaml
experiments:
  - id: E2
    findings: []
    coverage_probe: {job: coverage, report: H_report.txt, point: H_cg/cp, bin: edge}
    question: Does the missing legal boundary value exercise the edge bin on this target?
    success_criterion: Check the emitted operand, expected signature, model pass and edge hit without losing existing hits.
    paths: [generators/H.py]
    jobs: [reference_model, coverage]
    assets:
      test_plans: []
      coverage: [H.svh]
      generators: [generators/H.py]
      test_cases: []
      mappings: []
```

`jobs` 参考 `suggested_jobs`，包含同配置已通过的参考模型任务和目标覆盖任务。调用 `Check(stage_args={"experiment":{"action":"prepare","id":"E2"}})`，只在返回副本的本 suite 测试生成器增加最小用例，不改覆盖模型、共享输入或配置。涉及共享生成器时先排查受影响的消费者，有缺陷依据后走普通缺陷实验。再调用 `Check(stage_args={"experiment":{"action":"run","id":"E2"}})`。

查看 `coverage_probe.status`：`hit` 是相同配置、任务和报告的目标 bin 从未命中变为命中；`missed` 仍未命中；`unverified` 不能确认。`model_tests` 列出同目标模型实际执行数，空表不能证明自检通过。检查 `lost`、`removed`、生成的指令、模型日志和签名，排除无关改动。试验结果只支持调查，不自动合入。

命中且无未解释的回退时，将有依据的增补纳入 `changes`：已有缺陷关联 `confirmed_defect` 且 `repair_ready` 的 F 编号；计划内新增场景引用已验收的 ISA requirement。若需新增初审发现，先回到初审更新并重验受影响的计划。正式源码修改后重新生成、复验，在正式证据中确认相同目标命中；只对独立可复现的问题准备贡献草案。

普通缺陷实验同理。调用 `Check(stage_args={"experiment":{"action":"prepare","id":"E1"}})` 准备独立的
`experiments/E1/candidate/`，只修改声明 paths，再调用 action=run。jobs 引用 scope 中已有任务，
自动包含其 needs 依赖；新增配置或诊断命令须先声明 scope，不能私下替换原生命令。
action=status 查看当前状态。实验可在 audit 或 repair 的普通 Check 中进行，不允许借 Complete 执行。
实验不写正式 candidate，不修改原始输入、共享框架、环境宏、CI/构建入口或手写生成的 `.S`。
现有依赖须先列入 assets/context_files，配置实验须明确声明修改路径。

`experiments.json` 和 `evidence-experiment-E1.json` 保存实际用量、输入指纹、命令、日志、生成源码、
ELF/签名等声明产物。实验引用可通过 ACT4ReviewDocument quote/update 提取；修改已完成的实验
或证据将使引用失效。失败保留为失败，不自动判定资产缺陷，也不自动将 finding 标为 fixed。
按 success_criterion 阅读产物、解释结果，然后更新 repair_plan、investigation；正式修复仍须
更新 changes/post_assets、修改 riscv-arch-test、Check 同步 candidate 并取得独立 after 证据。

默认本轮最多执行 6 次实验，累计实验时间上限 1800 秒；以本轮运行配置的 `limits.experiments`、`limits.experiment_seconds` 为准。
每个 ID 只能执行一次，完成或中断后用新 ID
重试，防止覆盖历史证据。达到预算可诚实交付部分成果，next_action 写精确续跑步骤；experiments
用量必须与实际记录一致。普通 Check 和文档修改不会重新执行实验。

## 8. 依赖未变的最终复核

初审完整验收后保留 `review-accepted.json`。final 普通 Check 生成 `reuse-final.json`，列出可复用
的具体任务、原判断及来源。创建 final.yaml 并运行一次 Check 后，可调用
`ACT4ReviewDocument(action="reuse", document="final", expected_sha256="当前文档摘要")`，
将可复用任务引用写入 `semantic_review.reused_tasks`；不复制或重新编造判断。新写判断优先，
文档工具更新某任务时移除它对应的复用引用。完整 final 示例中不使用复用时可省略此列表。

执行输入和结果都不变时，只复用任务定义和引文仍匹配的判断。生成源码或执行结果变化时，只有只引用单个冻结规范块、未关联缺陷、覆盖或实现、且义务映射未变的单任务判断仍可复用。其余依赖不明者重审。
结论保持原值，unverified 不会因此变成 passed；finding、change 和义务最终状态始终重新判断。
普通 Check 会重新核验所有复用身份、当前引文和关联关系；伪造、重复、过期或缺少快照的复用失败。
这减少无变更审查的重复撰写，不跳过最终任务或执行验证。详情记录 reused_from，便于追溯。

## 9. 阅读最终结果

报告开头依次展示自然语言摘要、问题处置与实施进度、用户协助、分目标验证程度，再展开详细问题和日志。
审查完成不等于修复全部完成；implemented 不等于 validated；生成/编译成功不等于自检通过，
coverage job 成功也不等于所有 bin 已测量命中。ci_passed 反映本轮声明 lanes 的执行状态，
不是完整上游 CI 认证。查看 CI alignment 区分原生子集、局部 lint、额外诊断和未核实入口。
内部未完成工作和预算停止保留明确续跑动作，不自动转成用户必须提供资料，也不包装成“无法修复”。

## 10. ISA 优先的独立测试设计

这个前置计划回答“应验证什么、适用于什么条件、如何激励、观察什么”，不是 CI 命令清单。
只读用户给定的扩展、XLEN、特权级范围和 ISA 原文；不要先读既有 CTP、生成器、coverage、
mapping、用例、CI 或历史报告。未知目标能力以条件形式列出，后续再核对，不按现有用例裁剪需求。
ISA 原文须放在输入资产目录之外，不能把输入目录内的计划或说明文件声明为独立 ISA 来源。
这能降低既有资产对本轮推理的引导，但不保证模型没有先验知识，也不证明初稿完整或正确。

用 `EditTextFile` 创建 `isa-plan.yaml`，填写 schema_version、suite、target_context、reference_files、
reference_scope、limitations；requirements 和 source_reviews 先写 []。普通 Check 保存
isa-references 原文并生成 isa-plan-context.json，然后提示补齐设计。来源按行分块，包含选区和
排除区；排除理由也要引用原文核对。不要只凭目录标题断定某段没有验证义务。

逐条填写 requirements 的 I<number>、requirement、applicability、stimulus、observation 和 basis。
逐块填写 source_reviews 的 source、requirements、reason 和 basis：有义务列其 IDs，无义务列 []
并解释原因。每条 requirement 必须关联实际来源；每个选区和排除区都需要判断。准确引用格式
与 review 相同，path 使用 isa-references/ 前缀，lines 为不超过 100 行的闭区间，quote 必须逐字一致。

`ACT4ReviewDocument(document="isa-plan", action="status")` 返回摘要，完整来源清单在
isa-plan-context.json；action="quote" 提取 ISA 引文，action="update" 按 requirement ID 或
source ID 更新自己的设计，须带当前 expected_sha256。没有文档工具时可直接编辑同一 YAML。
Check 验证完成后 Complete 才接受并生成 isa-plan-accepted.json；接受后不可重写原计划或规范。
后续新增、纠错和适用性变化写进 review/final 的 obligations，以 plan_items 保留可追溯的对照。

下例是完整格式示例，不是真实扩展规则。假设工作区 isa-fixture.adoc 只有一行：
`When feature X is absent, register Y reads as zero and ignores writes.`

```yaml
schema_version: 1
suite: H
target_context: User requests feature X absent on RV64; this is a synthetic format example.
reference_files: [isa-fixture.adoc]
reference_scope:
  isa-fixture.adoc:
    reviewed_lines: [[1, 1]]
    excluded_reason: ""
limitations: [Synthetic rule illustrates the format only; actual reviews must cite the selected ISA version.]
requirements:
  - id: I1
    requirement: Y reads zero and ignores writes when X is absent.
    applicability: RV64 configurations without feature X; confirm legal access privileges later.
    stimulus: Read Y, write a nonzero value using an architecturally legal access, then read Y again.
    observation: Both reads must return zero; a write must not change the architectural value.
    basis:
      - path: isa-references/isa-fixture.adoc
        lines: [1, 1]
        quote: When feature X is absent, register Y reads as zero and ignores writes.
        observation: The rule specifies both the read value and write behavior.
source_reviews:
  - source: isa:isa-fixture.adoc:1-1
    requirements: [I1]
    reason: The single selected rule requires checking reads before and after a write.
    basis:
      - path: isa-references/isa-fixture.adoc
        lines: [1, 1]
        quote: When feature X is absent, register Y reads as zero and ignores writes.
        observation: No selected rule is left without a test objective.
```

没有可读 ISA 原文时，reference_files、reference_scope、requirements、source_reviews 分别为
[]、{}、[]、[]，limitations 必须说明缺什么和影响。可以继续资产审查，但报告不能声称已完成
ISA 独立设计或证明覆盖完整。上面无修复的完整 review/final 示例使用这种明确缺源的分支。

## 11. 本地模块入口

输入通过运行配置逐类选择 upstream/local；本地原输出只读，导入及隔离步骤见
`guide_doc/act4_run_guide.md section 2`。scope 相对 act4-inputs；修改写入 riscv-arch-test，
复验 Check 自动同步 candidate，不直接编辑 candidate。独立计划先于已有资产审查。

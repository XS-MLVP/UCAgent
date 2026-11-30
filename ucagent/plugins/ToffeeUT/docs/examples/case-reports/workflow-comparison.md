
# Bug Review 与 ToffeeUT：阶段、配置和交付模板对照

比较基线：UCAgent 独立插件 [`bug_review:analysis`，提交 `a544de43`](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/workflows/analysis.yaml)，以及当前工作区的 [`toffee-ut:bug_review`](../../../src/toffee_ut/workflows/bug_review.yaml)。后者由 UT 提供 CASE，复现与修复仍是同一个工作流的两种模式。第 4 节是拆分建议。

## 1. Stage 与验收对象

| 工作 | 原版 stage / 工具 / 产物 | ToffeeUT stage / 工具 / 产物 |
|---|---|---|
| 接收 | `input_inventory`：`PrepareReviewInputs` 归档 UnityTest、原报告、规范资料，登记缺件。 | 启动前 `toffee-ut prepare-review` 核验原签名运行与 CASE 身份、准备副本；`review_intake` 读取准备结果。同批 CASE 必须来自同一原运行。 |
| 建立声明清单 | `claim_inventory`：`SubmitReviewClaims` 给每条原主张分配 `claim_id`，保留原文、出处、关联 CASE 和关联理由。 | 没有对应的声明盘点阶段。已有 CASE 报告给出原主张，计划按精确 pytest nodeid 组织。这样省去了格式归一化，但没有独立的逐声明裁决对象。 |
| 定向复现 | `targeted_review`：收集关联 CASE，按 invocation 导入真实结果，检查测试、模型、独立要求、采样和首错行。不能运行时可记录阻塞并使用明确标为 historical 的材料。 | `reproduce_and_diagnose`：`ReviewCase(reproduce)` 使用原版 DUT 和相同选择重跑，写 `<CASE>/reproduce.md`。发布阶段核验真实复现执行；不能只凭旧 FAIL 完成“已复现”。 |
| 波形调查 | `waveform_review`：可选，默认跳过；启用后按 CASE 绑定取得的观察或说明未分析原因。 | 没有独立波形 stage。交接时 UT 的 `rtl` 报告已在原 FST 上核值；Review 配置禁用直接调用 `WaveInfo`。这两件事不能混为“Review 已完成一次同等的波形分析”。 |
| 裁决 | `decisions`：每条声明判 `confirmed/refuted/inconclusive`；另记 CASE 分类，必要时多条声明引用同一 `root_id`。确认违例可暂时没有内部根因；排除需要反证。 | 合在 `reproduce_and_diagnose`。按 nodeid 记 `same_failure` 和 `rtl/verification/inconclusive`。`rtl` 还要求确实运行原生 DUT、执行 call 失败、setup/teardown 正常并核对种子。 |
| 修复 | 无此阶段；分析过程中原 RTL 只读。 | `rebuild_and_verify_fix`：仅 `fix` 模式启用。对当前所选节点均判 `rtl` 的组，在候选副本修改允许的 RTL，用原配方新建 DUT 包并复跑原例。实际差异存为 `candidate.patch`。 |
| 发布 | `publish`：`RenderBugReviewReport` 生成 HTML，`verify_only=true` 回查；检查器遍历原声明裁决及来源。 | `publish_review`：按 CASE 核对 `reproduce.md`，有修后运行再核对 `fix.md` 的结果和范围；修后通过只指所选原例。编译或执行被阻塞时不能填 `targeted_pass`。 |

## 2. Config 与实际权限

| 配置项 | 原版 | ToffeeUT 当前 |
|---|---|---|
| 入口 | `--plugin-workflow bug_review:analysis` | `--plugin-workflow toffee-ut:bug_review --output review` |
| 选择内容 | `runtime_options.bug_review_waveform_enabled: false`；`runtime_options.bug_review_full_regression_enabled: false`。控制调查深度和复跑范围。 | `prepare-review --review-mode reproduce\|fix`，默认 `reproduce`。模式写进签名 `review-plan.json`，控制能否修改和重建。`runtime_options.ut_review_session: true` 用来选择工具集，不是 fix 开关。 |
| 执行工具 | `RunTestCases`、记录/裁决工具及按配置开放的波形工具；可选 `claim-review`、`targeted-review` Skills。 | 暴露 `ReviewCase`；`manager_tools: []`。Review 工具自己约束构建/复跑，通用 `RunToffee`、`BuildToffeeDUT` 不作为本会话的直接入口。 |
| 文件权限 | 普通文件写入口为 `{OUT}/notes.md`；正式记录和报告由专用工具产生。 | 复现时只允许写 `<CASE>/reproduce.md`；`fix` 额外允许写 `<CASE>/fix.md` 和 `candidate/` 中签名计划列明的 RTL 文件。测试、模型和原构建保持不变。 |
| 失败证据与结果 | 允许带具体缺口完成资料复核；历史材料不能标为本次复跑。 | 修复须有可比较的原构建配方、受验包身份、原版失败和候选实际构建；发布区分 `reproduction_only`、`no_rtl_fix`、`still_failing`、`targeted_pass`。 |

两边 YAML 都写 `template: null`，它指**启动时的工程骨架**，不能用于判断最终报告有没有模板。配置完成后的实际行为见 [ToffeeUT 的路由、权限及发布校验](../../../src/toffee_ut/bug_review.py)、[构建与复跑校验](../../../src/toffee_ut/review_execution.py) 和[原版 validation](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/core/validation.py)。

## 3. 最终报告模板与语义

| 模板 | 面向读者的固定内容 | 来源和校验 |
|---|---|---|
| 原版 [Bug 页](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/report_templates/bug.html.j2) | 标题、摘要与声明裁决；01 正常行为；02 复现步骤和逐条件的期望/实际；03 原因与根因链接；04 影响、后续行动及范围。右栏展示证据。 | `review.json` 统一渲染为 `report/index.html`、Bug/Case/Root 页面及 manifest。Bug 页显示“未修复”；没有修后对照。 |
| 原版 [Case 页](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/report_templates/case.html.j2) / [Root 页](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/report_templates/root.html.j2) | Case 分列规范预期、测试预期、实际、刺激/采样正确性、未定项；Root 单独说明原因、其他解释和关联声明。 | 失败行须来自所选 invocation；根因引用实际 RTL；静态推断与波形观察标记不同。 |
| ToffeeUT **UT** [13 节 CASE 模板](../../../src/toffee_ut/templates/project/docs/bugs/issue-template.md.j2) | `docs/bugs/open/<CASE>/` 既在册，也直接交付其中的 `report.md`、本例日志和原波形（如有）。第 10 节是候选建议，第 11 节是修前实测、修后预期及修后实测。 | 这是给 Review 的**输入**。填了候选 diff 或修后预期并不表示已执行修复。 |
| ToffeeUT **Review** [裁决与结果格式](../../../src/toffee_ut/Guide_Doc/ut-bug-review.md) | `<CASE>/reproduce.md`：逐例首错、是否同一失败、合法刺激、独立预期、采样、归因、引用和下一步。`<CASE>/fix.md`：复现或候选修复的范围与结果。 | 当前是 Markdown 正文加 `review_decision` / `review_result` 字段校验；结果的 `outcome/replay_run/fix_run/scope` 与执行证据对账，**不会自动把正文渲染成统一的评审或修复版式**。 |

## 4. 建议的两份后续成稿（设计稿）

UT 沿用正式 CASE 报告。以下是拆成独立 Review 和 Fix 任务后各自产出的最小报告，不是已经注册的两个流程。表内 HPM 数值来自已有隔离实验。

### 4.1 Bug Review：复现与裁决书

1. **评审范围**：BUG 号、精确 CASE、原版 DUT 构建、所用规格及原始材料。
2. **逐例复现与裁决**：原主张、原首错、本次同条件观测、是否同一症状、责任归属及证据链接。
3. **独立性与根因边界**：核对刺激/模型/采样，区分功能违例与已定位根因；列反证或未定原因。
4. **移交**：允许进入修复的 CASE 和原版复现记录。不同结论分开移交。

| CASE | 原主张 | 原版复现与证据 | 裁决 | 移交 |
|---|---|---|---|---|
| HPM CASE-001 | lane 0 不匹配的 PID 被计入计数器 22 | 原版定向 run `20261125T110201Z-e3f8e8eb`；cycle 19 期望 `0x3000`，实测 `0x3001`。规范要求完整 PID 相等。 | 同一首错，RTL 违例成立 | 修复 PID 比较分支 |

### 4.2 Bug Fix：补丁与复验报告

1. **修复基线**：引用已确认的 Review、CASE、不可变基线及旧 DUT 失败结果。
2. **实际差异**：受验 RTL 文件/行，修改前后语义，可下载的实际 diff，补丁未合入或已合入的状态。
3. **重建与复验**：原配方、候选构建、原 nodeid 的修前/修后结果，测试和判据是否保持一致。
4. **结论与边界**：按 CASE 列定向通过/仍失败/阻塞、相邻控制与未回归范围。编译失败不能当作测试失败或修复成功。

| CASE | 原版 DUT | RTL 改动 | 重建候选 DUT | 结论 |
|---|---|---|---|---|
| HPM CASE-001 | FAIL，计数器 22 多加一次 | 第 93 行 PID 比较改用未掩码标识，保留 `pv` | `20261125T110857Z-63c19584`，原例 PASS | PID 定向通过 |
| HPM CASE-002 | FAIL，计数器 23 多加一次 | 第 101 行 PSCID 比较改用未掩码标识，保留 `pscv` | 同一候选构建，另一原例 PASS | PSCID 定向通过 |

**拆分所需的接口**：Fix 应接收可独立核验的 Review 基线（原构建、测试与模型指纹、精确节点、原版复现 run、裁决），再授予候选 RTL 写权限。当前模式在 `prepare-review` 时已经锁定，单交一份 `reproduce.md` 不能把 `reproduce` 工作区提升为 `fix`。基线身份没有变化时才值得复用已验证的复现；输入有变则重新复现。

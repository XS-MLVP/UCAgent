
# 各阶段要交付的验证证据

## 阶段顺序与已有工程

`toffee-ut:ut` 有 21 个顶层阶段及相应子阶段，最后一阶段按任务启用。`ut_document_mode`
默认 `auto`：发现规格时按 `provided` 复核资料；没有时按 `derive` 从实际输入推导候选，
没有独立依据的要求保持 `inferred` 或 `open`。已有 schema 2 工程沿用其登记和测试。
首次接手局部任务可先使用 `toffee-ut:adopt`，格式见 `guide_doc/ut_adoption.md`。
主流程默认仍为完整配置；显式 `ut_task` 与 `ut_task_stages` 只选择本次工作时，
不要求认证所有未涉及阶段，也不把它们算作完成。所选检查依赖未满足时报告并确认，
不要自动扩大任务或放松验收；只选子阶段不包含父阶段汇总工作。
逐行映射覆盖原始 `.md`、`.txt`、`.rst` 和盘点生成的 PDF 文本。PDF 要求的 source 引用原件，行映射的 path 填 `results/input_inventory.json` 中该 PDF 对应的 `pdf_text` 条目的 `text` 路径。通过 `pages` 指向的页码索引核对原文，同一文本只映射一次。原件换版后重新盘点并复核映射。没有可映射资料时跳过逐行映射，规格复核仍核对功能点、检查点与现有依据。

`runtime_options.ut_line_coverage` 默认随仿真器决定：Verilator 和 VCS 启用原生行覆盖，
GSim 和 UVS 不支持此阶段。启用后必须有当前数据并复核可定位缺口，具体口径见 `guide_doc/ut_coverage.md`。
`ut_reference_model`、`ut_mock_components`、`ut_human_env_spec_review` 和
`ut_human_env_review` 默认 `false`；如任务需要，请操作者在运行前启用。
启用人工阶段时还需要实际人工审核，文本记录不代替批准。

以下按 YAML 次序列出主要职责。各执行阶段调用 `Check`，修复诊断、记录阶段日志，再
调用 `Complete`。Skill 可选，关闭时按参考文件、代码和实际证据完成同样的检查。

| 阶段 | 对应产物与实际验收 |
|---|---|
| 需求分析与规划 | `UTProject inspect/scaffold` 的输入盘点与可继续维护的设计规格 |
| DUT 功能理解 | 有来源的要求、已登记 DUT 环境、接口/位宽/时序缺口 |
| 功能规格分析 | 先核对行为分组及可判定的功能承诺，再设计每条要求的激励、观察和比较；有原始文本时复用已核对版本的物理行映射，复核其中是否遗漏独立承诺 |
| 规格细化 | 验证规格中完整的类别 × 结果域矩阵与场景处置 |
| 静态 Bug 分析 | `guide_doc/ut_static_review.md` 的逐文件 RTL 分析及候选 |
| DUT 创建与 fixture | 创建阶段核对当前包和构建依据；fixture 阶段核对根注册、公开名称和声明的返回值。父阶段核对该入口与目标 DUT 包的关联。fixture 检查不证明实例已取得或释放；实际运行和专门自检另行核对 |
| 覆盖组、覆盖点与批量检查 | 按 `guide_doc/ut_coverage.md` 核对有 planned 单元的已确认功能检查和引理 CK 与覆盖点或交叉的关联；父阶段核对采样接线，执行阶段核对实际计数 |
| 环境及子阶段 | Bundle、唯一驱动、监视器、env；按 `guide_doc/ut_environment.md` 用正例和单偏差反例自检实际比较器；Mock/人工审核依任务启用 |
| 事务 API | 定义实际接受/完成而非 raw pins 的入口 |
| 参考模型、模型 fixture（两个阶段） | 启用时实现独立答案或性质与模型自检，不照抄 RTL |
| API 功能测试 | 带真实原生 DUT 注册的定向结果 |
| 模板 | 每个 active 场景有测试入口，未实现模板不能意外 PASS |
| 全面测试与分批实现 | 按 active 场景分批，在本任务 seed 下运行真实 DUT，逐场景核对所有 planned 单元的 `ut_check` 比较；父阶段再核对完整选择、归因和晚于全量的同条件定向结果 |
| 用例复核 | 逐 CK 回查实际断言、合法域和正负对照；当前完整运行的功能覆盖按 `guide_doc/ut_coverage.md` 达标 |
| 静态候选动态验证 | 每个候选给当前证据、缺证据或反证，不把静态怀疑称作动态缺陷 |
| 约束随机 | 每个声明场景给出已测节点或不适用理由，核对真实 DUT 和所用种子 |
| 原生覆盖提升 | 用 `CoverageInfo` 审阅本轮原生覆盖；缺少行计数时排查采集 |
| 全局复核 | 对账矩阵缺口、完整选择、后续定向冲突和逐例分类；按 `guide_doc/ut_results.md` 复核 CK 进度和失败证据，跨例 RCA 可选 |
| 缺陷归档 | `UTProject(action="summary")` 生成报告；`rtl` 问题逐节点校验 `WaveInfo` 观察和根因分析，阶段完成仍需功能覆盖达标 |
| 失败用例后续处理 (`follow_up_failed_cases`) | `ut_case_followup` 为 `reproduce` 或 `fix` 时，用 `ReviewUTCase(action="list")` 核对选择，按 `guide_doc/ut_bug_review.md` 逐例交付。本轮未选中失败时无需建立 CASE |

模板阶段可以保留显式失败入口；进入实现验收后，测试体仅含立即 `pytest.fail(...)`、
`assert False`、裸 `raise`、直接抛出内置异常（如 `raise NotImplementedError`）、`pass`、常量断言或 `return None` 的空模板不能计入场景实现或批次完成。
只混用占位语句、添加说明文档或在无条件失败或返回之后写入不可达的激励也不算实现。
单纯格式化文本（如只用内置 `str` 的 `return str(env)`）不算激励。若参数中有调用（如 `str(env.exercise_and_describe())`）、`str` 是同名 fixture 或已重新绑定，或末尾失败消息中调用了回调，要核对这些调用实际执行的激励和比较；返回一段文本本身不能证明测试已实现。
语法检查只能拒绝已知空体。即使 fixture 注册过 native DUT、原始结果是 FAIL，也须核对实际激励、独立 oracle、比较和完成义务，不能只更名错误消息或问题分类。已执行场景后暴露的正确 FAIL 仍保留，不因本检查删断言或变成 PASS。
文件/函数/普通类命名沿用工程 `pytest.ini` 的规则；默认同时识别 `test_*.py`、
`*_test.py` 和 `test` 前缀函数。显式文件路径与目录采用相同实现检查，参数 ID 只作
数据处理；明确不收集的辅助类、`__test__ = False` 类及已重绑定的错误 API 不按空模板误报。

API 功能与随机阶段可接受 PASS，或保留经核验的原始 call 阶段 FAIL：节点须关联已声明
场景，违反对应的 confirmed 要求或本节点实测失败的引理 CK，在当前运行的 `docs/bugs/open/` 中有对应 rtl 问题，并按
`guide_doc/ut_results.md`、`guide_doc/ut_waveform.md` 为每个问题节点提供通过验证的
可从原波形读回的信号取值及事件级分析。失败节点的实际 native class/source 还须匹配本 DUT 的
manifest 构建身份；仅写 rtl 分类或登记其他 native DUT 不足以通过。角色、随机场景
和 seed 也要逐项核对。ERROR、INCOMPLETE、未确认或缺证据的 FAIL
不能使用此接受路径，已知设施错误须先修复；环境、模型和 Mock 自检仍须整体 PASS。
定向 API 验收只核对本次节点，不要求先完成其他模板或全量回归。

条目较多时可按 `guide_doc/ut_batch_writing.md` 使用 `UTBatchWrite` 批量维护结构化记录；
覆盖零点可直接从当前证据展开。Skill 不启用时也可使用，写入不替代分析和 Check。

## 结构化设计规格

在 `kind: design` 块中维护 `behavior_groups`、`requirements` 及可选 `profile` / `channels` / `objects_state` / `operations` / `hazards` / `events` / `lemma_dispositions`。在 `kind: verification` 的 `checkpoints` 中用 `requirement` 引用 FC，或用 `lemma` 和 `target` 实例化引理，也可同时填写。不要另建运行前计划：

```yaml
behavior_groups:
  - id: FG-ORDER
    behavior: 已接受的条目按合同顺序返回
    source: inputs/queue-interface.md#fifo
    responsibility: 本层 DUT；上层仲裁不在本次范围
    requirements: [Q-ORDER]
checkpoints:
  - id: CK-ORDER
    requirement: Q-ORDER
    stimulus: 按合法握手提交不同身份的条目
    observation: 在有效出队握手沿保存输出快照
    comparison: 与独立输入 FIFO 按身份、payload 和顺序比较，并结清在途条目
```

完整 `kind: design` / `kind: verification` 工件、`basis` 与 `epistemic` 状态及 `spec_ledger` 示例见
`guide_doc/ut_contracts.md`。每个要求都需要行为归属和检查点；声明 `operations` 时在 `function_point_definition` 与 `specification_review` 校验七项卡片必填字段及 `profile` 与 `"N/A"` 的一致性，并在 `refine` 对未在 `behavior_matrix` 行回引 `operations` 的操作给出非阻塞 `unlinked_operations` 提示；声明 `events` 时在 `static_bug_analysis` 校验 `predicate` / `rtl` / `sample_at`；声明 `operations[].api` 时在 `basic_api_implementation` 核验对应事务方法存在；声明 `hazards` 时在 `refine` 与覆盖模型阶段核验所有 active 项均有承接与覆盖关联。
标注语义时，若独立启动规范已有明确硬约束而当前 RTL 与之冲突（疑似 RTL 缺陷且规范未挂起裁决），保持 `basis: confirmed` + `epistemic: requirement`（可选附 `sides: {spec, rtl}` 或写入 `spec_ledger`）；资料未明写但影响时序、相位、保留编码或输出掩码等行为的隐含细节须主动列为 `basis: inferred` + `epistemic: impl-fact-pending` 并做探索观察写入 `spec_ledger`，勿仅因文档未写就标 `deferred`；仅在规范本身冲突/挂起待决或缺乏独立依据时才标 `basis: open` + `epistemic: conflict|unknown`。
原始规格的物理行映射在 `checkpoint` 字段可填写 `FC-*`、设计锚点（`OP/CH/ST/HZ/EV`）、`CK-*`，或使用下述 `IGNORE`；标注 `[实现事实-待确认]` / `[冲突/未知]` / `[冲突]` / `[未知]` 的物理行不得映射到 `basis: confirmed` 的要求。

盘点到非空文本原文时，在 `docs/spec/verification/<DUT>-line-map.md` 中按实际路径
记录每条非空物理行；映射可指检查点 ID 或 `IGNORE` 并说明理由。一次区间不超过 100
物理行。内容变化时按实际原文重审相应文件的映射与行号。没有可映射文本时直接核对设计依据。

完整行映射示例使用本轮盘点的来源路径和实际行号。

````markdown

# Queue 来源逐行映射

## 关联与残余

本次对 inputs/queue-interface.md 的非空物理行逐行归类；不存在的行为不作覆盖信用。

```yaml
kind: line_map
dut: Queue
sources:
  - path: inputs/queue-interface.md
    lines:
      - start: 1
        end: 1
        checkpoint: CK-ORDER
      - start: 2
        end: 2
        checkpoint: IGNORE
        reason: 仅为文档标题，不包含 DUT 行为或接口约束；有功能意义的标题须关联检查点
```
````

完成适用的逐行映射后，在规格复核子阶段对照原文、功能要求和检查点，检查引用的含义是否一致、
一段原文里的独立要求是否都已纳入检查方案。修正后同步受影响的引用，在阶段日志记录核对范围、
修正和未确认项。首次提交映射后在 `functional_line_mapping_gap_analysis` 调用 `Check`。

原始文档变更后，请操作者确认新版本并重启任务，用 `UTProject(action="inspect")` 重新盘点。若已恢复到规格复核或后续阶段，先用 `Status` 查找已到达且未跳过的 `functional_line_mapping_gap_analysis`，用 `GoToStage(index=该阶段索引)` 返回。若任务范围未包含该阶段，请操作者调整范围后重启。
在行映射阶段重读变更的原文、修正受影响行，再调用 `Check(stage_args={"reviewed_sources":["inputs/queue-interface.md"]})`。只提交已复核的路径；同样的行号仍适用时，可以保留该条映射。完成后重新核对规格及后续受影响的产物。

## 主观复核的来源

环境、补充测试、覆盖、随机和最终复核写到既有工程
`docs/reviews/<DUT>-stage-evidence.md`。`source` 引用实际的工作区文件，可带 `#章节`。
引用以当轮运行、具体用例及覆盖计数为依据，记录观察与下一步。

完整示例中的路径、运行与观察应使用本任务实际完成的复核内容。

````markdown

# Queue 分阶段复核证据

## 来源与范围

对当前源码、原生构建与运行进行复核。无法独立确认的要求保留残余。

```yaml
kind: stage_evidence
dut: Queue
reviews:
  refine_tests:
    run: results/<actual-run-id>
    source: ut_project/tests/test_resume.py#check_resume
    observation: M-RESUME 在 test_order_after_backpressure 比较已接受序列与实测身份和载荷；test_resume_comparison 保持总量不变，交换、重复的首错分别为第 0、1 项的身份。完成时无未结事务。
    next_action: 保留该对照，修改解码或匹配规则时复验两个节点。
  line_coverage:
    run: results/<actual-run-id>
    observation: 当前 native 报告的零命中路径已逐项归因
    source: ut_project/docs/spec/verification/Queue.md
    next_action: 补充合法激励并重跑 DUT；若合同排除则记录依据
    uncovered:
      - source: inputs/queue.sv
        line: 42
        status: gap
        reason: 合法的在途复位场景尚未执行，需先澄清复位合同
      - metric: toggle
        build: <actual-build-id>
        source: inputs/queue.sv
        line: 42
        group: {scope: source-line}
        status: gap
        reason: 该位置所有零点仍需按instance和bit核对，不能因属于同一行便统一豁免
```
````

在 `reviews` 下为适用阶段分别填写 `env_spec_review`、`env_review`、`refine_tests`、`line_coverage`、`random` 或 `review` 条目。每条写明 `observation`、`source` 和 `next_action`。
人工复核阶段默认跳过，只有明确启用才需真实人工反馈；不得仅写评语即声称人工已批准。
`refine_tests`、`line_coverage` 和综合 `review` 使用当前运行记录的 `run`。`refine_tests` 的
`observation` 记录逐场景断言与完成义务的复核结果。对功能和引理 CK，从矩阵项反查实际节点、触发和有效窗口、独立预期或前态、最终比较字段；区分已采样与已比较。对关键判据说明对应自检节点、仅扰动哪项观测、首错在哪里。相同判据可合并引用；后续变动在 `review` 复查受影响项。

随机阶段的 `random` 条目对每个已声明场景（或按 `operation`、`hazard`、`tier` 分组）在 `strategies` 中登记：每项只填写 `scenario`、`operation`、`hazard` 或 `tier`（`L0`–`L3`）之一。`not-applicable` 需写出具体的输入域或 oracle 限制（不得仅因定向用例已失败就豁免随机补测），`tested` 需当前运行中带 `@pytest.mark.random` 的真实 DUT `nodeid`（分组策略须至少命中该组内的一个场景），且原生 fixture 的已声明 seed 与请求值一致。随机用例应优先覆盖核心/已定义操作与 active 状态/交互路径，不得仅测保留编码或非法默认输入；随机偏移与持续长度区间应包含 `0`、`1` 与周期/状态边界极值，不得为避开边沿歧义人为排除转移沿。显式 `scenario` 条目优先于分组条目；相互矛盾的分组须用显式 `scenario` 裁定。声明值仍不能独自证明 native argv 生效。
随机用例按独立向量或完整交互序列参数化。可用 `@pytest.mark.parametrize("sample_id", range(n))`，在节点内用任务 seed 和 `sample_id` 初始化局部随机源，避免依赖收集或执行顺序。组合输入示例见 `guide_doc/ut_port_width_example.md`。

用实际接受和比较记录核对 `random.observation`，写出相对定向用例新增的组合、未到达的范围及原因。首错中止后，已采样但没比较的输入不算已验证；若单跑与全量结果不同，先核对输入、初态和必要前序。
随机反例与定向用例检查同一义务时，复用同一判据和对应的 `ut_check` 单元。独立的新行为另列，不能借用相近的 id。对定向判据放过的反例，提取最小输入历史补测，复核时引用两侧节点与首次偏差。
随机和原生覆盖一起收尾时，先定向运行随机场景，`random` 条目省略 `run`，由当前 `nodeid`
的适用运行对账；合批全量发布后复核实际节点和 seed。
原生覆盖阶段的 `line_coverage` 条目增加 `uncovered` 数组。本轮 `CoverageInfo` 返回的
每个可定位的零计数物理行记录 `source`、`line`、`status` 与独立 `reason`。`optional` 只能按
`guide_doc/ut_coverage.md` 的项目依据及阈值处置，必验零点用 `gap`。
`CoverageInfo` 返回的 branch/toggle 零点也需处置，可用精确 `metric/point`，或显式
`metric/source/line/group: {scope: source-line}` 组。先用
`CoverageInfo(metric="toggle", view="groups")` 的分页目录取得真实零点数及 selector，
再按 `guide_doc/ut_coverage.md` 的完整合同和示例审阅，不需先将所有 point 读入上下文。
全部选定构建都有行计数且没有已采集零点时使用空数组。缺少行计数时先排查原生采集。
`line_coverage.run` 必须对应当前运行；未复核、失效或仍为 `gap` 的必验缺口阻止该阶段
完成，并进入最终报告，不会通过“已经列出缺口”变成 PASS。使用 `CoverageInfo` 查询
实际计数及位置；多构建时所有条目必须用返回的精确 `build` 区分。任何空组、未知位置、
重复或交叠均无效。整组理由不足时保持 `gap` 或改为精确 point，不能凭同一行统一豁免。

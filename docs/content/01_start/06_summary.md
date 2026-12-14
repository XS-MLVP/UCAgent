
# 结果分析与流程总结

验证完成后，请同时查看阶段状态、测试报告和生成文件。阶段完成表示该阶段的检查和适用的审核已通过；DUT 是否存在缺陷仍要结合测试断言、失败日志和 Bug 证据判断。

## 工作区结构

以普通模式示例的 `workspace/Adder/` 工作区为例：

```text
workspace/Adder/
├── Adder/                   # RTL 和独立需求文档
├── guide_doc/               # 运行时指导文档
├── ut_project/
│   ├── docs/                # 规格、问题与交付报告
│   ├── dut/Adder/           # 构建后的原生 DUT 包
│   ├── tests/               # 用例
│   └── results/             # 构建与测试证据
└── .ucagent/                # 配置快照、历史和运行状态
```

这里的 `workspace/Adder/` 是示例显式指定的 single 项目根，不是 UCAgent 自动追加的外层目录。multi 应查看所属项目中各 Super 的 `output/task-*/workspace/`；Web Projects 沿用相同布局。详见[项目工作区](../02_usage/15_workspaces.md)。

## 主要产物

- `guide_doc/`：运行时参考文档和格式示例。它指导 Agent 编写产物，不是测试结果，也不应作为验证证据。
- `ut_project/docs/spec/`：设计依据、验证范围、场景与检查点。
- `ut_project/results/build-*/`：每次原生构建的配方、结果和日志。
- `ut_project/results/<run-id>/`：每轮测试的日志和工件。查看 `receipt.json` 确认运行条件、输入版本和波形文件记录，查看 `cases.json` 获取逐例结果，查看 `manifest.json` 定位覆盖文件。
- `ut_project/docs/README.md` 与 `ut_project/docs/delivery-summary.json`：交付阶段更新的总览和生成的机器可读摘要。
- `.ucagent/runtime_config.json`：已解析的非敏感运行配置，供 Skill 和其他运行时脚本读取；不要把 API Key 写入其中。

详细目录与证据归属见[单元测试工作流指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)。

## 推荐的复盘顺序

Global 中用 `AgentStatus` 看进度、`ReadAgentArtifact` 读已验收产物。以下控制台命令在单任务或对应的 Super 页面输入，工作流工具由该任务的 Agent 调用。

1. 查看 `task_status`，确认是否还有未完成或跳过的阶段。
2. 用 `UTProject(action="runs")` 找到已发布的全量或相关定向运行，打开对应的 `receipt.json` 和 `cases.json`，确认用例范围，区分测试设施失败和可复现的 DUT 失败。
3. 核对规格、测试、RTL、输入和断言。用 `cases.json` 中完整的 pytest 节点 ID（含参数）调用 `WaveInfo(test_case_name="<nodeid>")`。复核特定轮次时，确认输入仍匹配并传入 `run="results/<run-id>"`。按[波形分析指南](../03_develop/10_waveform_analysis.md)选择可用录制并查询首错窗口。工具不可用时请操作者修复后重试；原始观察无法取得时保留 FAIL 并记录缺口。
4. 核对交付总结和 `ut_project/docs/bugs/open/` 下实际登记的失败案例。
5. 用 `GoToStage` 回到已到达且未跳过的阶段。它不自动撤销后续阶段的验收。改动 RTL 或构建输入时，先按[构建指南](../02_usage/15_simulators.md)重建 DUT 包。用 `RunToffee` 复验并调用 `Check`，重查受影响的后续阶段并更新交付总结。

## 准备自己的任务

至少准备：

```text
<workspace>/
└── <DUT>/
    ├── <top>.v 或 .sv
    └── README.md
```

`<DUT>` 目录还可以包含辅助 RTL、include 文件、参考模型和其他需求文档。按[普通模式](02_normal_mode.md)准备工作区后，用 `ucagent toffee-ut <workspace> <DUT>` 启动。需要从对话发起时，参见 [Global Agent](../02_usage/13_global_agent.md)。

## 验证质量与交付

1. **先明确规格。** 根据独立设计规格和验证要求完善 DUT 的 `README.md`，写清接口、时序、边界和验收目标。可以用 Code Agent 辅助整理，但要人工核对，不能把 RTL 当前行为直接当作预期行为。
2. **选择验证方法。** 根据设计判断是否需要参考模型、Mock 组件，以及适用的 UT/Formal 工作流。各工作流的输入和工具要求见[工作流指南](05_architecture.md)。
3. **闭环处理问题。** 运行 ToffeeUT，逐项确认失败。测试设施问题应修复；可复现的 DUT 缺陷要保留证据并在修复后回归。疑似误报应核对规格和断言，不能只为得到 Pass 而修改预期。
4. **补充独立验证。** 对适合形式验证的性质，可运行 Formal 交叉检查。没有发现更多 Bug 不等于已经证明不存在缺陷。
5. **核对覆盖目标。** 用全量 `RunToffee()` 的 `coverage_reports.functional` 核对各组和覆盖项的 `goal`（默认 100%）。启用原生行覆盖时，查看 `CoverageInfo()` 的 `targets`：默认行覆盖 99%，已采集的分支覆盖 99%、翻转覆盖 90%。按项目实际目标复核未覆盖原因和排除项，达标不能替代功能正确性验证。
6. **整理交付证据。** 交付说明应包含规格版本、验证范围、复现命令、报告位置、已知缺陷和未验证范围，确保接收者能够复跑。

需要提高阶段评审强度时，启用 [LLM 阶段复核](../02_usage/06_llm_check.md)和[人工审核](../02_usage/02_assit.md)。阶段完成路径先执行 Checker，通过后执行已启用的 LLM Pass 复核，再进行所需的人工确认；失败后的 LLM 建议用于辅助修复，不代替重新检查。

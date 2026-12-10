
# 结果分析与流程总结

验证完成后，请同时查看阶段状态、测试报告和生成文件。某个阶段显示完成，只表示该阶段的 Checker 通过；DUT 是否存在缺陷仍要结合测试断言、失败日志和 Bug 证据判断。

## 工作区结构

以普通模式示例的 `output/toffee_Adder/` 工作区为例：

```text
output/toffee_Adder/
├── Adder/                   # RTL 和独立需求文档
├── guide_doc/               # 运行时指导文档
├── ut_project/
│   ├── docs/                # 规格、问题与交付报告
│   ├── dut/Adder/           # 构建后的原生 DUT 包
│   ├── tests/               # 用例
│   └── results/             # 构建与测试证据
└── .ucagent/                # 配置快照、历史和运行状态
```

这里的 `output/toffee_Adder/` 是示例显式指定的 single 项目根，不是 UCAgent 自动追加的外层目录。multi 应查看所属项目中各 Super 的 `output/task-*/workspace/`；Web Projects 沿用相同布局。详见[项目工作区](../02_usage/15_workspaces.md)。

## 主要产物

- `guide_doc/`：运行时参考文档和格式示例。它指导 Agent 编写产物，不是测试结果，也不应作为验证证据。
- `ut_project/docs/spec/`：设计依据、验证范围、场景与检查点。
- `ut_project/results/`：构建日志、真实测试运行与签名回执。每轮测试的 `cases.json` 记录逐例结果；覆盖文件和波形以回执实际登记为准。
- `ut_project/docs/README.md` 与 `ut_project/docs/delivery-summary.json`：交付阶段生成的总览和机器可读摘要。
- `.ucagent/runtime_config.json`：已解析的非敏感运行配置，供 Skill 和其他运行时脚本读取；不要把 API Key 写入其中。

详细目录与证据归属见 [ToffeeUT 用户指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)。

## 推荐的复盘顺序

1. 查看 `status`，确认是否还有未完成或跳过的阶段。
2. 打开本次运行目录的 `receipt.json` 和 `cases.json`，确认用例范围，区分测试设施失败和可复现的 DUT 失败。
3. 对每个失败用例回到测试代码、RTL 和规格，检查输入、断言、日志以及必要的波形证据。
4. 核对交付总结和 `ut_project/docs/bugs/open/` 下实际登记的失败案例。
5. 修复后重新运行相关测试并调用 `Check`；需要回补时使用 `GoToStage` 回到已到达的阶段。

## 准备自己的任务

至少准备：

```text
<workspace>/
└── <DUT>/
    ├── <top>.v 或 .sv
    └── README.md
```

`<DUT>` 目录还可以包含辅助 RTL、include 文件、参考模型和其他需求文档。按[普通模式](02_normal_mode.md)准备工作区后，用 `ucagent toffee-ut` 启动。需要从对话发起时，参见 [Global Agent](../02_usage/13_global_agent.md)。

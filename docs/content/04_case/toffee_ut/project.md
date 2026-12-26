
# 认识 ToffeeUT 验证工程

接手一个验证目录时，先找 `workspace.json`——它所在的目录就是 **Toffee 工程**，里面保存着测试、规格和运行结果。Master 为每个新任务分配一个**任务工作区**，除了工程外还放着原始输入、运行指南和任务进度。默认情况下，工程位于工作区下的 `ut_project/`。

## 先找到任务工作区 {#workspace}

| 启动方式 | 去哪里找 |
| --- | --- |
| [直接启动 single](../../01_start/02_normal_mode.md) | 管理根下按编号分配的任务目录，例如 `workspace/task-1@Adder@toffee-ut@ut/` |
| [Global 提交](../../01_start/first_verification.md) | 按任务编号进入项目下对应的 Single 或 Super 编号任务目录（默认示例为 `workspace/task-1@Adder@toffee-ut@ut/`） |
| Web Master | 在 **Tasks** 查看任务目录。`.ucagent/workspace.json` 保存任务身份，`ut_project/workspace.json` 描述 Toffee 工程。 |

下面以 single 模式的 Adder 为例。刚准备好输入时，目录下通常只能看到 `Adder/`；随着初始化、构建、测试和交付逐步推进，其他目录才会陆续生成：

```text
workspace/task-1@Adder@toffee-ut@ut/             # 任务工作区
├── Adder/                   # RTL 和独立需求
├── guide_doc/               # 给 Agent 的运行指南
├── README.md                # 工作区入口与关键文件路径
├── .ucagent/                # 任务进度、历史和运行配置
└── ut_project/              # Toffee 工程
    ├── workspace.json       # 规格、测试环境和用例的登记位置
    ├── dut/Adder/           # 编译后的 DUT 包
    ├── tests/               # 本例的用例目录
    ├── docs/                # 规格、CASE、Report.md 和机器摘要
    └── results/             # 输入清单、构建和仿真记录
```

注意，老工程的用例未必都放在 `tests/` 下，具体位置以 `workspace.json` 为准。`guide_doc/` 是给 Agent 看的说明，`.ucagent/runtime_config.json` 是供脚本读取的非敏感配置，真正的验证结果都要到工程目录里查。

如果想继续没跑完的任务，保留 `.ucagent/` 和原来的 `--output` 参数，按[原项目方式恢复](../../02_usage/00_lifecycle.md)即可。要是还不清楚哪些已有测试可以复用，先去[接手并梳理工程](adopt.md)。

## 路径相对哪里？ {#paths}

假设已有的 Adder 任务已停止，用以下命令继续该任务。请替换为实际任务目录。

`ucagent resume --path workspace/task-1@Adder@toffee-ut@ut --dut Adder --output ut_project`

| 在哪里看到路径 | 相对哪个目录 | 示例 |
| --- | --- | --- |
| 终端里的工作区参数、`--config` | 启动命令所在目录 | `workspace/task-1@Adder@toffee-ut@ut` 是工作区，`--dut Adder` 指定 DUT 名 |
| `--output`、`ut_documents`、`ut_rtl_dirs`、构建配方的输入 | 任务工作区 | `Adder/README.md` 指向准备好的需求文件 |
| `workspace.json` 中的文件、报告中的 `run`、波形路径 | Toffee 工程 | `results/<run-id>` 位于 `ut_project/` 下 |

如果原工程启动时用了 `--output .`，任务工作区和 Toffee 工程就是同一个目录，工程内路径不用再加 `ut_project/` 前缀；如果用了自定义工程名，把 `ut_project/` 换成实际目录名就行。

## PDF 规格输入

选择 PDF 时，在运行 UCAgent 的环境中提供 Poppler 的 `pdftotext`。盘点使用 `-layout -enc UTF-8` 提取文本，在工程 `results/documents/` 下保存文本和页码索引。`results/input_inventory.json` 的 `pdf_text` 将原件关联到工作区相对路径 `text` 和 `pages`。相同目录下同时选中的同名 TXT 只有在内容匹配时才复用。需求引用原 PDF，逐行映射使用文本路径。

请核对图表、公式和排版。纯扫描件需先做 OCR。提取工具不可用或 PDF 无法读取时，可将 `ut_documents` 改为只选已核对的文本版本，重启后重新盘点。

## 从一轮运行找到文件 {#run-files}

工作区根 `README.md` 列出工程、规格、用例、问题报告和运行结果的关键路径。若启动输入已经提供根级 README，脚手架会保留其原文，不会把生成的导航说明写进来源资料。工程内的 `docs/Report.md` 是交付入口，`docs/delivery-summary.json` 保存机器摘要。同一个工程里通常会跑很多轮测试，先从 `docs/Report.md` 的本轮运行链接或机器摘要中的 `run` 找到对应的运行目录；查中间结果则用 `RunToffee` 返回的运行 ID，不要靠文件修改时间去猜。

`results/<DUT>-runs.json` 记录当前发布的全量和定向结果。每次成功发布都绑定运行回执摘要和用例信息。索引损坏时请保留原始结果，由操作员恢复匹配的索引，或在新工作区重新运行。

| 想核对什么 | 在工程内查看 |
| --- | --- |
| 输入、规格和构建 | `results/input_inventory.json`、`docs/spec/`、`results/build-*/` 下的配方和日志 |
| 本轮实际执行了哪些用例 | `results/<run-id>/receipt.json` 核对输入和选择范围，`cases.json` 核对完整用例 ID 和结果 |
| 覆盖率与波形 | 同轮 `manifest.json` 列出覆盖率文件，`cases.json` 中的 `waveforms` 指向[各用例的录制](waveforms.md) |
| 测试中断或报错 | 同轮的 `stdout.log`、`stderr.log`、`junit.xml`；如果只有 `attempt.json` 而没有回执，先排查中断原因 |
| 已登记的失败 | `docs/bugs/open/<完整 CASE 目录名>/report.md`，按原始运行和用例核对 |

要判断交付结论是否成立，看[核对交付报告](../../01_start/06_summary.md)；要深入追查某个失败用例，看[从 FAIL 到 CASE](failures.md)。

## 从 Global 任务转到复核 {#from-global}

先到 Global 查询任务编号、执行 ID 和已验收的报告。**查证原始证据看验收快照，重新跑测试则去任务工作区**——即便后来有人改过工作区里的文件，原任务的验收快照依然保持原样。查看快照的方法见[核对一次交付](../../01_start/first_verification.md#read-delivery)。

以 `task-1` 为例，找到 `~/ucagent-adder/workspace/task-1@Adder@toffee-ut@ut/`，确认它的 `ut_project/docs/bugs/open/` 下有对应 CASE，且原始运行记录与验收报告一致。在任务详情中确认 Global 提交时选择的模式。外层 `~/ucagent-adder/workspace/` 是管理根。

- **独立复核**。按[独立调试](bug_review.md)从原任务生成交接目录，以交接目录为来源创建新任务。原始运行记录留在原任务。
- **原地处理**。停掉已准备的 Single UT 实例后，在该编号任务目录中执行[盘点](adopt.md)、[复现](review.md)或[试修](fix.md)。辅助流程不会替换主任务的验收结果。
- **整项导入**。从已结束的 Super 任务导入时，用 `SOURCE` 在新管理根创建 Single UT。仅在新任务目录中，将复制来的 `ut_project/dut/<DUT>` 单独归档，保留 `ut_project/results/build-*/` 供查证。重新盘点输入，按原配方用实际源码构建并验证本地 DUT 包，再重跑测试。缺少配方或源码时先补齐，原任务保持不变。

管理根与清理规则见[任务工作区](../../02_usage/15_workspaces.md)。

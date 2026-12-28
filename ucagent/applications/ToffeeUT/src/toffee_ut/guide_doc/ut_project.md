
# 单元测试工程与输入

## 当前阶段的操作

1. 调用 `UTProject(action="inspect")`，阅读返回的资料、RTL 和 DUT 映射。
2. 调用 `UTProject(action="scaffold")`。新工程由 Toffee 初始化；已有工程先执行 Toffee
   布局和引用检查，直接沿用原有目录、规格和 fixtures，不插入占位 Python。此时不要求已经实现环境或用例。
   工具同时生成工作区根 `README.md` 导航和工程内 `docs/Report.md` 报告骨架，按登记路径列出关键文件。
   根 README 已有用户内容时沿用原文。工具生成的导航随再次调用更新，生成导航不计入原始设计资料。
3. 阅读工程内的 `results/input_inventory.json`，结合真实源码和规格确认 top、参数和可驱动/可观察接口。
   首次盘点默认查找 `<DUT>/README.md`、`<DUT>/Doc/`、`<DUT>_Doc/` 和工作区根的 `inputs/docs/`，RTL 来源为 `<DUT>_RTL/`、`<DUT>/` 和工程内的 `rtl/`。
   工作区根有 `<DUT>.v`、`<DUT>.sv` 或 `<DUT>.fir` 时，默认还查找根目录的 `README.md`、`Doc/` 和源码文件。
   `runtime_options.ut_documents` 和 `runtime_options.ut_rtl_dirs` 分别替换整份资料和 RTL 来源列表。使用工作区相对路径；例如原始来源中的 `inputs/queue-interface.md` 随 Queue 复制后是 `Queue/inputs/queue-interface.md`。请操作者把它与需要保留的资料一起登记，重启任务后重新盘点。
   使用 Web Launch 时，按清单中的 `main_verilog` 选择构建主文件。Main RTL 和 Extra RTL 组成源码清单，Verification Needs 和 Spec 组成资料清单。Other Source 只作附加文件。显式配置必须与所选文件一致。
   显式资料须为非空的 `.md`、`.txt`、`.rst` 或 `.pdf`，RTL 也须有内容。更换输入、向所选目录添加文件后，重新盘点并复审受影响的内容。
   输入指纹包含所选路径内的 `.v`、`.sv`、`.vh`、`.svh`、`.scala` 和 `.fir`；头文件变化也须重新盘点和复验。
   已登记构建配方时，核对缺失的文件、目录以及 `outside_review_files` 所列范围外依赖。请操作者恢复缺失输入或确认范围，再重新盘点。不要把范围外的依赖算作已审阅。
   盘点 PDF 后，按 `guide_doc/ut_stages.md` 读取 `pdf_text` 中的文本和页码索引。提取失败时先请操作者补齐可读资料。
4. 按当前阶段处理已有规格或补建候选规格，格式见 `guide_doc/ut_contracts.md`。

文档存在只决定从哪里开始阅读。有文档也可能缺协议、版本或独立 expected；无文档
时可以分析 RTL 继续工作，但候选行为保持 inferred/open，不能自动确认正确性。
工程维护的设计和验证主规格仍供查阅，不计入原始输入资料，也不做原文逐行映射。
骨架文档的 `<!-- toffee-ut:unfilled -->` 标记在完成规格后删除。

构建失败后，按返回的 `diagnostic` 核对首个错误、文件和行号。遇到 `UT_BUILD_TIMING_REQUIRED`，请操作者确认延时仿真设置。保留失败日志和残留包，待操作者归档并确认配方后再调用 `BuildToffeeDUT()`。

## 工程归属

以下是一个独立工程的完整布局示例；职责按需要出现，不要求创建全部目录：

```text
ut_project/
├── conftest.py
├── pytest.ini
├── toffee.toml
├── workspace.json
├── docs/
│   ├── Report.md
│   ├── spec/design/Queue.md
│   ├── spec/verification/Queue.md
│   └── bugs/open/BUG-001-CASE-001-response-order/report.md
├── env/
│   ├── __init__.py
│   ├── agent.py
│   ├── bundle.py
│   ├── driver.py
│   └── monitor.py
├── transactions.py
├── model.py
├── checker.py
├── coverage.py
├── tests/test_response.py
├── dut/Queue/
└── results/<run-id>/
```

env 负责如何交互，transactions 负责身份/数据，model 负责独立答案，checker 负责
比较与不变量，coverage 负责实际观察的统计，tests 只描述场景。简单职责用同名
`.py`，复杂才展开包；同一职责不能同时存在文件和目录。根 `conftest.py` 是唯一
fixture 注册点，不在 DUT 子目录放另一份 `conftest.py` 或 `pytest.ini`。

现有 `testbenches/<DUT>/` 工程沿用其登记的入口。已存在的 shared 自检不是本 DUT 的功能通过证据；不要把新单 DUT 工程搬成分组工程。

工作区根 `README.md` 由模板生成，完整示例见下方。工程根由 `workspace.json` 登记路径决定，表中的规格、用例、审阅和运行工件随对应阶段生成。报告内容及统计由 `UTProject(action="summary")` 生成，按 `guide_doc/ut_results.md` 核对。

````markdown

<!-- toffee-ut-workspace-readme:start -->

# Queue 验证工作区

## 关键文件与目录

本工作区用于验证 Queue。下表中的工件随相应阶段生成，已有工程沿用登记的环境、用例和规格路径。

| 路径 | 说明 |
| --- | --- |
| [ut&#95;project](ut_project) | ToffeeUT 验证工程。 |
| [ut&#95;project/docs/Report.md](ut_project/docs/Report.md) | 验证报告，包含本轮结论、检查进度、覆盖率和逐例问题入口。 |
| [ut&#95;project/docs/delivery-summary.json](ut_project/docs/delivery-summary.json) | 与报告对应的机器摘要。 |
| [ut&#95;project/workspace.json](ut_project/workspace.json) | DUT、环境、用例和规格的路径登记。 |
| [ut&#95;project/conftest.py](ut_project/conftest.py) | pytest 夹具与插件的统一注册入口。 |
| [ut&#95;project/pytest.ini](ut_project/pytest.ini) | 测试发现与运行配置。 |
| [ut&#95;project/env/&#95;&#95;init&#95;&#95;.py](ut_project/env/__init__.py) | Toffee 测试环境。 |
| [ut&#95;project/tests](ut_project/tests) | pytest 用例入口。 |
| [ut&#95;project/docs/spec/design/Queue.md](ut_project/docs/spec/design/Queue.md) | 设计需求、来源、功能分组与检查点。 |
| [ut&#95;project/docs/spec/verification/Queue.md](ut_project/docs/spec/verification/Queue.md) | 验证场景、比较判据、完成条件与计划矩阵。 |
| [ut&#95;project/docs/reviews](ut_project/docs/reviews) | 静态分析、阶段审阅和覆盖缺口的当前记录。 |
| [ut&#95;project/docs/bugs](ut_project/docs/bugs) | 逐例问题报告，按 open、closed 管理。 |
| [ut&#95;project/dut/Queue](ut_project/dut/Queue) | 编译后的原生 DUT 包。 |
| [ut&#95;project/results/input&#95;inventory.json](ut_project/results/input_inventory.json) | 原始资料与 RTL 输入清单。 |
| [ut&#95;project/results](ut_project/results) | 按运行 ID 保存的回执、用例结果、日志和覆盖产物。 |


## 阅读顺序

先打开[验证报告](ut_project/docs/Report.md)，核对本轮运行 ID、交付状态、验证进度和证据缺口。沿报告中的链接阅读设计规格、验证计划、覆盖结果和逐例问题记录。

运行原件位于工程的 `results/<run-id>/`。其中 `receipt.json` 登记输入与运行选择，`cases.json` 保存精确 pytest 节点和阶段结果，`manifest.json` 列出本轮实际产物。按报告引用的运行 ID 查找证据。

<!-- toffee-ut-workspace-readme:end -->
````

## workspace.json 完整示例

```json
{
  "schema": 2,
  "fixtures": "conftest.py",
  "duts": {
    "Queue": {
      "testbench": "queue",
      "environment": "env/__init__.py",
      "tests": ["tests"],
      "design_spec": "docs/spec/design/Queue.md",
      "verification_spec": "docs/spec/verification/Queue.md"
    }
  }
}
```

已有 ucv4xs 工程保留自己的 `workspace.json`、`ucv.json`、命名空间和构建配方。
`workspace.json` 的文件引用相对工程根；`ut_documents`、`ut_rtl_dirs`、`ut_dut_package` 及构建输入路径相对任务工作区。
规格字段可以是路径列表；在列出的首个 Markdown 文档中维护本 DUT 的结构化合同，
保留其他正文和其他 DUT 的内容。不能另建平行计划 JSON。

新工程需要真实原生包。若已通过 `ut_dut_package` 接入，核对包的顶层、接口和任务所选仿真器，无需重建。
没有原生包和登记配方时，对本次实际 RTL 调用 `BuildToffeeDUT(source_file="Queue/Queue.sv", top="Queue")`。已有包不覆盖；
不为验证插件而创建演示 DUT。构建输出只写入当前工程 `dut/<DUT>` 和 `results/build-*`。

操作者可在 `runtime_options.ut_native_build_recipe` 登记以下构建参数。构建子阶段调用
`BuildToffeeDUT()`：缺包则按登记配方构建；已有包须匹配输入、配方和输出哈希才能复用，
否则保留原包和诊断。没有登记配方时，仍可显式传参。

构建参数为 `simulator`（默认使用配置或 Verilator，须与预先选择的仿真器一致）、`source_file`（配方必填，工作区相对路径）、`top=None`（采用工程 `ucv.json` 中 `duts.<DUT>.top`，未指定时用 DUT 名）、
`filelist=[]`（附加的显式 `.v/.sv` 文件）、`jobs=2`（1–32）、`timing=False`、
`build_timeout=None`（省略时沿用 `ut_timeout`；显式值为 1–14400 的整数秒）、
`rtl_defines=[]` 和 `include_dirs=[]`。例如：

```text
BuildToffeeDUT(source_file="provided/top.sv", top="top",
              filelist=["provided/package.sv", "provided/logic.v"], jobs=2, build_timeout=10800,
              timing=True, rtl_defines=["FEATURE", "WIDTH=32"],
              include_dirs=["provided/include", "provided/shared headers"])
```

`build_timeout` 只调整本次原生构建预算，不改变测试预算、编译选项或输入身份；0 不表示无界。
长构建前请操作者提供足够的调用窗口；若窗口不足，工具会在构建开始前拒绝并给出所需秒数。
超时或取消仍终止本次构建并保留原件，不据此认定 RTL 编译错误。已有部分包仍需操作者授权
归档后才能重建，不能覆盖或绕过本工具执行构建命令。

Verilator、VCS 和 UVS 使用 `.v/.sv` 顶层。GSim 使用一个完整 `.fir`，`top` 须与 `circuit` 名一致。若工程默认顶层不同，显式指定 `top`；不传文件列表、宏或 include。`timing=True` 仅用于 Verilator 编译含延时的 RTL。
`rtl_defines` 每项必须是唯一的 `NAME` 或 `NAME=VALUE`，名称是字母或下划线开头的
ASCII 标识符；拒绝空项、空值、重名和控制字符。值只接受可原样传递的单 token RTL
字面量（例如 `WIDTH=32`、`RESET=1'b0`），不接受空白、Make/shell 展开字符或参数分隔符。

`include_dirs` 必须是存在的工作区相对目录；路径可含空格，但不接受会被命令文件或
构建工具重解释的引号、控制字符和元字符。目录及其文件链接不能逃出工作区或形成
目录环。`filelist` 只填源码，不填命令文件或选项。include 目录不能与工程的 `dut/`、`results/` 重叠。给出完整的头文件和可解析的相对 include，含条件分支中的引用；宏计算或绝对 include 不能用作本次构建输入。

## 核对正在使用的 DUT 包

`build.json` 的工程文件以工作区为基准；`cwd` 给出执行位置，`inputs.f` 的相对引用以其所在目录为准。移动工作区后若构建身份不再适用，保留原记录并请操作者确认重建；相对路径不保证原生库可跨工作区或机器复用。

遇到 `UT_BUILD_ERROR` 时先读 `error`：构建前的输入或配方错误可能还没有日志；已有包的证据冲突按下文核对回执。遇到 `DUT_BUILD_FAILED` 时，在工程下按 `logs` 找到该轮 `build.json`、`stderr.log` 和 `stdout.log`，用首个错误核对 `top`、`source_file`、`filelist` 和 `include_dirs`。登记配方或运行环境需要调整时，请操作者处理后再试。

保留成功、失败、取消和超时的 `results/build-*` 原件。按工程工具的 `build_evidence` 核对当前包适用的证据和限制；另一个 DUT 的成功不能替代本 DUT 的证据。

`UTProject(action="audit", phase="wrapper")` 和构建阶段的 `Check` 返回 `build_evidence`：

| `build_evidence.credit` | 适用条件与信用上限 |
|---|---|
| `package-files` | 当前原生包的静态资产与有效成功构建的输出一致，输入和配方也匹配。 |
| `legacy-input-recipe` | 回执只证明当前输入和配方，未提供当时输出的字节身份。 |
| `receipt-free-adoption` | 外部包通过结构检查，没有本 DUT 的构建回执。 |

`RunToffee` 在执行、发布和复用结果前核对构建证据。切换配方、改动 RTL 或替换原生包后，如已有回执不再匹配，先恢复一致的输入和包，或请操作者归档旧包后重新构建。`refresh=true` 也需要构建证据与当前输入一致。

出现 `No current native build evidence` 或配方冲突时，按诊断中的回执路径检查当前包、构建输入和配方。若归属仍不清楚，保留原件并请操作者确认。构建证据不替代后续真实运行和功能验收；授权试修须有可核验的 `package-files` 证据，见 `guide_doc/ut_bug_review.md`。

## 验收边界

`Check` 在输入阶段核对实际文件、输入指纹和 pytest 入口；后续阶段检查规格、代码
和真实运行。已登记 `ut_native_build_recipe` 的工程在最终交付时还要核对当前仿真包、
编译输入和构建记录是否仍与登记配置一致。若不一致，保留原包和记录并请操作者确认，
单独重跑测试不能解决构建不一致。结构完整不等于功能已证明；初始占位断言必须在实现阶段替换。
每阶段记录 `SetCurrentStageJournal`，检查通过后调用 `Complete`。

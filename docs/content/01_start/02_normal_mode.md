
# 用 ToffeeUT 验证自己的电路（single）

这篇教程从一份 RTL 和一份需求出发，用默认的 `ut` 工作流在本地建立验证工程，最后打开交付报告。先[安装 UCAgent 并准备仿真工具](00_installation.md)。想让 Global 代为准备工作区，可以跟着 [Adder 教程](first_verification.md)在对话中提交任务。

**已有验证工程？** 直接[继续原任务](../04_case/toffee_ut/ut.md#resume)。如果还不清楚需要重跑哪些测试，先[盘点工程](../04_case/toffee_ut/adopt.md)。

## 1. 准备 DUT {#21-准备-dut}

把顶层 RTL、辅助源文件、头文件和独立需求放在同一来源目录下。`README.md` 写明接口位宽、时钟和复位、采样时机、合法输入、边界行为以及验收范围。下面以 `Adder/` 为例，可以[复制两个示例文件](first_verification.md#adder-input)，也可以把命令中的 `Adder` 换成自己的模块名。

## 2. 准备单元测试工作区 {#22-准备单元测试工作区}

以下命令中的 `--source` 是原始输入目录，`workspace` 是任务管理根，`Adder` 是 DUT 名称。准备命令会分配任务编号，最后一行输出新建的任务目录。安装依赖后，从项目目录运行：

```bash
ucagent workspace Adder --source Adder --application toffee-ut:ut --prepare-only
```

使用源码仓库自带的示例时，在仓库根目录运行，并将 `--source Adder` 换成 `--source examples/Adder`。例如首次分配任务时，目录结构如下：

```text
workspace/task-1@Adder@toffee-ut@ut/
├── .ucagent/
└── Adder/
    ├── Adder.v
    └── README.md
```

准备命令会保留 RTL、规格和相对 include 路径，新工程默认把 DUT 名当作 RTL 顶层模块名。工作流启动后，先检查输入并初始化工程，再到构建阶段通过 `BuildToffeeDUT` 调用 Picker 和 Verilator。

## 3. 配置模型 {#23-配置模型}

第 4 步沿用[安装时配置的 OpenCode 模型](00_installation.md#3-配置模型后端)。如果要直接调用模型 API，可按 [LangChain 直连](../02_usage/01_direct.md#1-配置模型)配置，再把启动命令里的 `--backend opencode` 换成 `--backend langchain`。

## 4. 启动验证 {#24-启动验证}

将准备命令最后一行输出的完整路径传给启动命令。以下以首次分配的 `workspace/task-1@Adder@toffee-ut@ut` 为例：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --agent-mode single \
  --backend opencode --tui --loop
```

顶层名不同或需要多个源文件时，按[仿真器指南](../02_usage/15_simulators.md)登记构建配方，将 `--config <文件>` 加到上面的 `ucagent toffee-ut` 启动命令。`prepare-workspace` 不接受这个参数。

`--loop` 在 TUI 就绪后开始执行；省略它时，可以在控制台输入 `loop` 或 `loop "补充要求"`。续跑时用相同的工作区、DUT、工作流、配置和输出目录重复启动命令，跳过准备步骤，以保留工作区内的输入修改。源码示例用 `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--tui --loop'`，重新传入[原有 Make 参数](../02_usage/15_workspaces.md)。

## 5. 运行中干预 {#25-运行中干预}

在 [TUI](../02_usage/04_tui.md) 底部输入 `task_status` 查看阶段状态，输入 `current_tips` 查看当前阶段要求。需要介入时按 `Ctrl+C` 请求取消当前前台操作，等它结束后修复文件或环境，再用 `tool_invoke Check` 检查。等检查返回后输入 `loop` 继续。详见[人工介入与阶段审核](../02_usage/02_assit.md)。

## 6. 结果位置 {#26-结果位置}

交付后，从第 4 步的启动目录打开 `workspace/task-1@Adder@toffee-ut@ut/ut_project/docs/Report.md`。按[核对交付报告](06_summary.md)找到 **本轮运行**，确认这一轮测了哪些输入、哪些用例未通过、还有哪些需求没测到。要找规格、测试代码或原始仿真文件，见[认识验证工程](../04_case/toffee_ut/project.md)。

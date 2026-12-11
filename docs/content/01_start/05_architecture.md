
# 理解任务、工作区和工作流

完成一次上手后，可以用四个概念理解 UCAgent：输入资料、工作区、工作流和验收。它们决定 Agent 做什么、文件放在哪里，以及什么时候可以进入下一阶段。

## 输入资料

ToffeeUT 使用 RTL 源码与独立需求资料，通过 Picker 导出的 DUT Python 包进行真实仿真。流程中可用 `BuildToffeeDUT` 构建，也可在配置中登记已有包。仅启动 `ucagent` 不表示已完成编译或验证。

`<workspace>/<DUT>/README.md` 应描述接口、时序、功能和验证目标。需求不完整时，应先补充资料，避免让 Agent 猜测设计行为。自定义文档工作流可以使用其他类型的输入，不一定需要 DUT 包。

## 工作区与输出目录

启动参数 workspace 选择项目根，默认 `./workspace`。single 直接在根目录执行；multi 在其 `output/task-*/workspace/` 中执行各工作流。工作流内路径以实际执行目录为准。ToffeeUT 默认产物目录是 `ut_project`，可用 `--output` 覆盖。下图为 single；multi 和 Web 布局见[项目工作区](../02_usage/15_workspaces.md)。

```text
workspace/                  # single 项目根
├── Adder/                  # DUT 源码和需求
├── guide_doc/              # 运行时指导文档
├── ut_project/             # 当前工作流的工程
│   ├── docs/               # 规格、审阅和交付报告
│   ├── dut/                # 生成的原生 DUT 包
│   ├── tests/              # 验证用例
│   └── results/            # 实际运行产生的报告与回执
├── log/                    # 启用后的文本日志
└── .ucagent/               # 项目身份、配置与任务状态
```

具体产物取决于工作流、启用的阶段和测试结果。波形格式及保存位置由 DUT 和测试配置决定；启动任务本身不保证生成波形或完整报告。结果阅读方法见[结果分析与流程总结](06_summary.md)。

## 工作流与验收

工作流是一组有顺序的阶段。每个阶段规定任务、参考文件、预期输出和 Checker。Agent 使用工具完成任务，再调用 `Check` 查看验收结果；调用 `Complete` 通过最终检查和适用门禁后，才能推进到下一阶段。

## 选择工作流

应用是安装和发现的单位，一个应用可以提供多个工作流。工作流标识为 `应用ID:工作流名`，例如 `toffee-ut:ut`。先查看当前环境的应用与帮助：

```bash
ucagent --list-apps
ucagent toffee-ut --help
ucagent unittest --help
```

当前源码的默认新单任务工作流是 `toffee-ut:ut`，用户配置可以覆盖。为明确本次任务，首次运行建议显式使用 `ucagent toffee-ut ...`；pip 发布版以其实际帮助和可用工作流为准。应用前缀选择该应用的默认工作流；下面两种写法等价，假设已按[普通模式](02_normal_mode.md)准备 `workspace/Adder`：

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

```bash
ucagent workspace/Adder Adder --application toffee-ut:ut --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

显式选择工作流会替换默认工作流；不会先跑默认 UT 再跑所选工作流。`--config <file>` 是项目配置覆盖，可用于调整工作流参数；通常无需复制并修改整份框架配置。

### 首次验证与已有工程

框架 wheel 内置 ToffeeUT 和 UnitTest。两者的输入和产物契约不同，不能把更换工作流当作原任务的无缝续跑。

| 标识 | 适用任务与输入 |
| --- | --- |
| `toffee-ut:ut` | 首次验证优先选它：提供 RTL、设计要求与验证目标；流程覆盖规划、规格与检查点、测试环境和用例、原生构建与仿真、覆盖率复盘和交付 |
| `unittest:unittest` | 使用 UnitTest 的完整 UT 流程，按该应用的要求准备 DUT 包和规格，生成其对应的测试、覆盖率与 Bug 分析产物 |
| `unittest:incremental` | 已有 UnitTest 测试工作区中的增量验证；需要已有测试与相关产物，不是空白 RTL 的首次入口 |
| `unittest:vibe` | 轻量编码或调查任务；不等同于完成一套完整 UT 验收 |

ToffeeUT 在主验证之外提供以下入口；第一次使用不必先执行它们：

| 标识 | 前提与边界 |
| --- | --- |
| `toffee-ut:adopt` | 盘点已有工程中与任务有关的资产，提出范围和复验计划并等待人工确认；不构建或执行测试 |
| `toffee-ut:review` | 已有签名运行与登记的失败 CASE；复跑原用例并记录复核，不修改 RTL |
| `toffee-ut:fix` | 已有验收通过的复现记录，且操作者明确授权试修；在隔离副本中试修与复验，不替代全量回归 |
| `toffee-ut:bug_review` | 从报告准备独立调试工作区；依赖独立插件环境的 `toffee-ut prepare-review`，框架主包的新手路径不提供此辅助命令 |

这些入口的准备与阶段历史处理须按 [ToffeeUT 用户指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)执行。UnitTest 的输入准备见 [UnitTest 使用说明](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md)。新建不同工作流任务时优先使用独立工作区；继续已有任务则保留原工作流、DUT 和输出目录。

### 扩展应用与 Global 选择

Formal（形式化验证）、RTL2Spec（RTL 设计文档）、DesignWithPPA（设计与 PPA 迭代）和 ACT4（RISC-V 测试套件）在源码仓库中提供，不随框架 wheel 分发。安装或配置其发现路径后，还需满足各应用的工具要求。`--list-apps` 能发现应用，不代表已完成 EDA 工具和模型环境准备；扩展安装方式见[应用与插件](../03_develop/09_plugins.md)。

Global 是自然语言任务入口，启动 Global 不会立即执行默认 UT。提交请求时可明确说“用 ToffeeUT 验证……”；新单元验证优先选择可用的 `toffee-ut:ut`，续跑沿用原任务工作流。可用目录与任务选择规则见 [Global Agent](../02_usage/13_global_agent.md)。

## 配置与启动入口

- `ucagent/setting.yaml` 提供后端、工具和启动等全局默认设置。
- 语言配置提供对应语言的工作流和任务提示。
- 用户配置、工作区配置、项目 `--config` 和 CLI 覆盖共同决定本次运行的配置，加载顺序见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)。
- 源码仓库的 `Makefile` 封装工作区准备和 CLI 命令；通过 pip 安装后，可以直接使用 `ucagent` 命令。

TUI、Web 页面是操作入口，后端负责模型交互，工作流定义验证任务。选择界面不会自动改变验收标准。需要扩展框架时，再阅读[架构与工作原理](../03_develop/02_architecture.md)。

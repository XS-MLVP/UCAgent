
# Formal Verification with UCAgent

本目录提供 `formal:formal` 的 DUT 输入示例。Formal 使用华大九天 **FormalMC** 检查 SVA 属性，并根据当前 RTL、属性、时钟复位和环境约束整理覆盖率与反例。结论只适用于本次验证的配置与假设；执行 DUT 单元测试应选 `toffee-ut:ut`。

## 目录

- [快速开始](#快速开始)
- [工作流程](#工作流程)
- [生成产物说明](#生成产物说明)
- [使用示例](#使用示例)
- [参考文档](#参考文档)

## 快速开始

### 准备环境

本地运行按 [Formal 安装说明](../../ucagent/applications/Formal/README.md#安装与依赖)准备同一个 Python 环境，以及可在 `PATH` 上执行的 `FormalMC` 和厂商授权。示例也可在 UCAgent Docker 镜像内运行；镜像包含仓库源码和常用工具，需自行在容器内提供匹配的 FormalMC 及其授权环境。

例如，使用包含当前应用的镜像启动容器：

```bash
docker pull ghcr.io/xs-mlvp/ucagent:latest

docker run -it --rm --name ucagent-server \
  -w /workspace/UCAgent \
  ghcr.io/xs-mlvp/ucagent:latest
```

启动容器后先完成 FormalMC 的工具与授权配置；以下 Make 命令都在 UCAgent 仓库根目录运行。

### 从 TUI 或外部 Code Agent 启动

使用 UCAgent 已配置的后端时，运行 `make formal_Adder` 打开 TUI，输入 `loop` 开始执行。使用外部 Code Agent 时，固定本次 MCP 端口并开启控制面板：

```bash
make formal_Adder ARGS="--no-loop --override runtime_options.agent_model_enabled=False --mcp-server --mcp-server-port 5000 --export-cmd-api"
```

保持 UCAgent 运行。在另一个终端启动已配好模型的 Code Agent，并连接 `http://127.0.0.1:5000/mcp`；形式化检查可能耗时较长，按任务调整客户端超时。在 Docker 中使用 `docker exec -it ucagent-server bash` 进入同一个容器再启动 Code Agent：

```bash
cd workspace/task-N@Adder@formal@formal
```

支持 MCP 的客户端例如：

- [Qwen Code](https://qwenlm.github.io/qwen-code-docs/en/)
- [Claude Code](https://claude.com/product/claude-code)
- [OpenCode](https://opencode.ai/)
- [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/use-copilot-agents/use-copilot-cli)

MCP Server 地址：`http://localhost:5000/mcp`，超时建议设置 300 秒以上。

在上面的工作区中启动 Code Agent，输入如下提示词：
> 请通过工具 `RoleInfo` 获取你的角色信息和基本指导，然后完成任务。请使用工具 `ReadTextFile` 读取文件。你需要在当前工作目录进行文件操作，不要超出该目录。

### WebUI 界面

显式启用 `--export-cmd-api` 时，控制面板默认在 UCAgent 进程所在环境的 `http://127.0.0.1:8765/`，可查看任务进度、执行日志和工作区文件。上面的 Docker 命令没有发布端口，两个回环地址都指容器内部。若要从宿主机浏览器查看面板，创建容器时在镜像名前加 `-p 127.0.0.1:8765:8765`，并在容器内把 Make 参数中的 `--export-cmd-api` 改为 `--export-cmd-api 0.0.0.0:8765`。Code Agent 仍在容器内连接 MCP。下图是界面示意，实际内容取决于本次产物和可用查看器。

![UCAgent WebUI](../../.github/assets/formal_webui.png)

#### 文件查看

在 WORKSPACE 区域点击文件名即可打开文件预览，支持查看验证文档、代码，波形等各种文件。方便快速浏览和检查生成内容。

![文件查看](../../.github/assets/formal_file_preview.png)

![波形查看](../../.github/assets/formal_wave_preview.png)

## 工作流程

`formal:formal` 配有 11 个顶层阶段，其中两个默认跳过。功能规格阶段另分 FG、FC、CK 三个子阶段。

| 阶段 | 名称 | 说明 |
|:---:|------|------|
| 1 | 需求分析与规划 | 理解设计范围，制定验证策略 |
| 2 | DUT 功能理解 | 解析 RTL 接口、时钟域、内部结构 |
| 3 | 功能规格分析 | 分解为功能组 `<FG>`、功能点 `<FC>`、检测点 `<CK>` |
| 4 | SVA 属性实现 | 实现各个 `<CK>` 对应的属性，渲染 checker 与 wrapper |
| 5 | 验证脚本校验 | 渲染环境并运行 FormalMC，检查有效结果和 blackbox |
| 6 | 环境调试 | 分析 `TRIVIALLY_TRUE` 和 `FALSE`，修复约束、连接或属性问题 |
| 7 | 覆盖率分析 | 根据 COI 报告补充属性，核对 Nets COI 阈值 |
| 8 | 反例测试编写（可选） | 为 `RTL_BUG` 编写 Python 引脚级复现脚本；本阶段检查代码结构，不运行仿真 |
| 9 | Bug 分析与报告 | 分析反例，定位根因，记录修复建议 |
| 10 | 静态候选关联（可选） | 关联已有的静态分析条目与经分析确认的形式化缺陷 |
| 11 | 验证总结 | 汇总属性结果、COI 覆盖率、缺陷和未验证范围 |

`CEX_CHECK=false` 才启用反例测试阶段；`IGNORE_STATIC_CHECK=false` 才启用静态关联阶段，该阶段需要已有 `{OUT}/04_{DUT}_static_bug_analysis.md`。单次属性 `FALSE` 是待分析的反例，须排除环境或属性问题后才能记录为 `RTL_BUG`。

## 生成产物说明

使用 Make 示例时，`{OUT}` 位于仓库根目录下的编号任务目录 `workspace/task-N@<DUT>@formal@formal/formal_test/`。以下文件随各阶段生成；`{OUT}/.formal_records.yaml` 保存规划、规格、运行记录和分析数据，派生文档及 SVA/Tcl 由工作流渲染。

停止任务并备份结果后，在仓库根目录按[任务工作区清理规则](../../docs/content/02_usage/15_workspaces.md)删除整个任务。例如，`make clean_task-2@Adder@formal@formal WORKSPACE=workspace_B` 只删除 `workspace_B/task-2@Adder@formal@formal/`，其中包括 `formal_test/` 和本次任务的输入副本。

### 分析文档

```
formal_test/
├── 01_{DUT}_verification_needs_and_plan.md  # 验证需求与规划文档
├── 02_{DUT}_basic_info.md                   # DUT 基础信息（接口定义、时钟域等）
├── 03_{DUT}_functions_and_checks.md         # 功能点与检测点详细描述
├── 04_{DUT}_bug_report.md                   # 有 RTL_BUG 时的缺陷报告
├── 05_{DUT}_formal_summary.md               # 验证总结报告（覆盖率、结果汇总）
└── 07_{DUT}_env_analysis.md                 # 异常属性与环境分析
```

**说明**：
- `01` 文档包含验证范围定义、关键目标和验证策略
- `02` 文档记录 DUT 的端口信号、时钟复位行为和内部结构分析
- `03` 文档采用 `<FG>`（功能组）→ `<FC>`（功能点）→ `<CK>`（检测点）的层次化结构描述
- `04` 文档对确认由 RTL 缺陷导致的失败属性给出反例分析、根因定位和修复建议
- `05` 文档总结验证覆盖度、通过/失败属性统计和遗留问题

### 验证代码与结果

```
formal_test/tests/
├── {DUT}_checker.sv       # SVA 属性文件（Assertion/Assume/Cover）
├── {DUT}_wrapper.sv       # DUT 包装器（实例化 DUT 和 Checker）
├── {DUT}_formal.tcl       # FormalMC 执行脚本
├── avis.log               # 属性结果和工具诊断
└── avis/
    └── fanin.rep          # COI 覆盖率和未覆盖信号
```

**说明**：
- `{DUT}_checker.sv` 包含所有 SVA 断言，按 `A_CK_*`（断言）、`M_CK_*`（假设）、`C_CK_*`（覆盖）命名
- `{DUT}_wrapper.sv` 将 DUT 和 Checker 连接，提供白盒信号访问能力
- `{DUT}_formal.tcl` 配置工具参数（时钟、复位、超时、验证目标等）
- `avis.log` 中 `TRUE` 表示断言在本次模型与约束下成立，`FALSE` 表示断言有反例；Cover 成功表示目标场景存在可达路径。`TRIVIALLY_TRUE` 需排查触发条件、约束和信号连接。

## 使用示例

### 示例 1：验证 Adder（加法器）

```bash
make formal_Adder
```

执行到脚本校验阶段后可查看 FormalMC 结果：

```bash
cat workspace/task-N@Adder@formal@formal/formal_test/tests/avis.log
```

此 DUT 的规格要求 `sum` 保留完整的 `WIDTH` 位，而给定 RTL 的端口少一位。检查完整加法关系与进位边界，保留能够暴露该偏差的属性。示例不规定属性数量。

### 示例 2：添加新的测试任务

```bash
# 1. 准备设计文件
mkdir -p examples/Formal/MyDesign
cp /path/to/MyDesign.v examples/Formal/MyDesign/
cp /path/to/MyDesignREADME.md examples/Formal/MyDesign/README.md

# 2. 运行验证
make formal_MyDesign

# 3. 查看生成的验证环境
ls -la workspace/task-N@MyDesign@formal@formal/formal_test/tests/
```

目录名、`--dut` 和 RTL 顶层模块名须一致；`traffic/` 的规格只描述 `farm_control`，而 RTL 文件内没有 `module traffic`。若要验证农场控制器，另建输入目录，复制 `traffic.v` 并命名为 `farm_control.v`，以 `farm_control` 准备并启动独立任务。原样例保留其固定接口及验证意图；当前自动环境渲染使用 ANSI 端口声明，该样例的旧式端口声明需在另备输入中整理后再使用。

## 参考文档

- [Formal 工作流配置](../../ucagent/applications/Formal/src/formal/workflows/formal.yaml)
- [形式化验证指南源码](../../ucagent/applications/Formal/src/formal/guide_doc/)：选择 `formal:formal` 启动时复制到任务工作区的 `guide_doc/`
- [UCAgent 文档](../../docs/) - 完整框架文档

## 贡献

欢迎提交 Issue 和 Pull Request！

- Bug 报告：https://github.com/XS-MLVP/UCAgent/issues
- 功能建议：https://github.com/XS-MLVP/UCAgent/discussions

---

**UCAgent Formal** - 让形式化验证变得简单

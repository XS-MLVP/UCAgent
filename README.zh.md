
# UCAgent（UnityChip verification Agent）

基于大模型进行自动化 UT 验证 AI 代理

[English Introduction](/README.en.md) | [UCAgent 在线文档](https://ucagent.open-verify.cc)

[![PyPI](https://img.shields.io/pypi/v/ucagent?style=flat-square&logo=pypi&logoColor=white)](https://pypi.org/project/ucagent/)

## 项目简介

UCAgent 是一个基于大语言模型的自动化硬件验证 AI 代理，专注于芯片设计的单元测试(Unit Test)验证工作。通过 AI 技术自动分析硬件设计，生成测试用例，执行验证任务并生成测试报告，从而提高验证效率。

**核心特点：**

- 自动化芯片验证工作流
- 支持功能覆盖率与代码覆盖率分析
- 文档、代码、报告一致性保障
- 支持 MCP 协议与主流 Code Agent（OpenHands、Copilot、Claude Code、Gemini-CLI、Qwen-Code 等）深度协同
- 提供三种智能交互模式（standard、enhanced、advanced）

更多**详细介绍请参考 [UCAgent 在线文档](https://ucagent.open-verify.cc)**

> [!TIP]
> **RISC-V Summit Europe 2026** 上 UCAgent workshop 的幻灯片、代码和环境已经全部开源在官方仓库中：[https://github.com/XS-MLVP/tutorial-records](https://github.com/XS-MLVP/tutorial-records)

---

## 系统要求

- Python 3.11+
- 支持的操作系统: Linux, macOS
- 内存: 建议 4GB 以上
- 网络: 需要访问 AI 模型 API（OpenAI 兼容）
- picker: https://github.com/XS-MLVP/picker

---

## 从 PyPI 安装

在 Python 3.11+ 的虚拟环境中从 [PyPI](https://pypi.org/project/ucagent/) 安装 **UCAgent 2.0**：

```bash
python -m pip install UCAgent
ucagent --version
```

虚拟环境和 RTL 验证依赖的配置见[安装指南](https://ucagent.open-verify.cc/content/01_start/00_installation/)。

## 快速开始

准备好 RTL 构建工具和 OpenCode 后，在包含 RTL 和规格的项目目录打开 Global：

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

项目自动创建在 `./workspace`，源码可以留在启动目录中；更换 workspace 就是另一套独立项目。目录规则见[项目工作区](docs/content/02_usage/15_workspaces.md)。

在对话框里用一句话请求 ToffeeUT 验证，写清 DUT 顶层、RTL 和规格。完整例子见 [Global Agent 上手指南](https://ucagent.open-verify.cc/content/02_usage/13_global_agent/)。

也可以按以下步骤从源码直接运行仓库自带的 Adder 示例。

### 1. 下载源码

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
```

### 2. 安装依赖

```bash
pip3 install -r requirements.txt
```

### 3. 安装 OpenCode

请参考 [https://opencode.ai/](https://opencode.ai/) 安装opencode。
其他 Code Agent 请参考对应文档，例如 [claude code](https://claude.com/product/claude-code), [copilot-cli](https://docs.github.com/en/copilot/how-tos/use-copilot-agents/use-copilot-cli), [kilo-cli](https://kilo.ai/cli), [qwen-code](https://qwenlm.github.io/qwen-code-docs/en/) 等。

### 4. 配置 LLM API

```bash
export OPENAI_MODEL=<model_name>              # 例如 glm-5.3-flash
export OPENAI_API_KEY=<your_key>              # API key
export OPENAI_API_BASE=<base_url>             # 类似 http://my_base_url/v1
export OPENAI_CONTEXT_SIZE=<max_context_size> # 可选，例如 819200 （800k上下文）
export OPENAI_OUTPUT_SIZE=<max_output_size>   # 可选，例如 131072 （128k最大输出）
```

也可以把上述内容写入 `~/.ucagent_env`，然后：
```bash
source ~/.ucagent_env
```

未配置模型连接时，默认后端 OpenCode 使用客户端自身的模型和认证设置。也可以指定 OpenCode 的模型标识：

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="-m opencode/deepseek-v4.1-flash-free"
```

可用免费模型可通过 `opencode models | grep free` 查看。

### 5. 开始验证

准备仓库自带的 Adder 示例，并启动 ToffeeUT：

```bash
python -m ucagent prepare-workspace --application toffee-ut:ut \
  --source examples/Adder --workspace output/toffee_Adder --dut Adder
python -m ucagent toffee-ut output/toffee_Adder Adder --agent-mode single \
  --backend opencode --no-embed-tools --mcp-server --mcp-server-port -1 --tui --loop
```

第一条命令准备工作区，第二条打开 TUI 并使用 OpenCode 执行验证。

已经支持的后端请参考 [ucagent/setting.yaml](/ucagent/setting.yaml) 中的 `common.agent.backend` 部分。

其他启动方式见[使用文档](https://ucagent.open-verify.cc/content/02_usage/01_direct/)。

### 6. 如何提升验证质量(可选)

默认情况下，UCAgent只是启用内部的`Python Checker`进行阶段结果检查，属于启发式。如果需要验证质量提升，可以引入 `LLM 阶段结果检查`，如果需要达到“交付级”质量，还需要进一步引入`人工阶段检查`。

1. [开启LLM阶段结果检查](/examples/LLMCheck/README.md)

2. [开启人工阶段结果检查](https://ucagent.open-verify.cc/content/02_usage/02_assit/)

阶段默认检查顺序：Python Checker -> LLM -> 人工

### 7. 验证交付

如果验证结果需要交付，建议：
- 基于Spec和验证要求，通过Vibe coding生成高质量README.md
- 根据规格和 RTL 源码，判断验证是否需要参考模型或 Mock 组件
- 运行 ToffeeUT，直到不再发现缺陷；若出现误报，核对并修正规格文档
- 跑formal工作流直到不能发现bug（例如 `make formal_mcp_Adder ARGS="--loop --backend=opencode"`）
- 跑覆盖率工作流把RTL覆盖率提升至99%以上

---

## 使用 Multi 多 Agent

沿用上面的 OpenCode 与模型配置，在仓库根目录启动：

```bash
make multi MULTI_BACKEND=opencode

# 另起独立项目
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

启动后输入：“对 examples/Adder 进行 ToffeeUT 验证”。UCAgent 自动创建 workspace，并从原始源码准备任务，无需手动复制 DUT。
默认项目根是 `workspace/`，其中 `.ucagent/` 保存状态，`output/default/` 保存 Global 会话，`output/task-000001/workspace/` 保存任务，`log/` 保存日志。
在 Agent 树选择 Super/Sub 查看执行详情，后续任务继续在 Global 输入。
更多配置见 [Multi 使用说明](docs/content/02_usage/11_multi_agent.md)。

---

## 通过Web界面交互

UCAgent提供了Master模式，基于它可以通过Web界面进行Agent集中管理、创建任务、查看状态、在线终端等操作。

### 本地启动

#### 1. 配置环境变量

环境变量与快速开始的[配置 LLM API](#4-配置-llm-api)一节相同（`OPENAI_MODEL`、`OPENAI_API_KEY`、`OPENAI_API_BASE` 等）。若已持久化到 `~/.ucagent_env`，启动前加载即可：

```bash
source ~/.ucagent_env
```

#### 2. 启动 UCAgent Master

```bash
make as_master_persist
# 或者，如果安装了ucagent，也可以直接运行ucagent启动master模式
ucagent --as-master-persist  --as-master
```

然后在浏览器中访问 `http://localhost:8800`。默认管理目录为 `./workspace`；使用 `ucagent web_management --as-master` 可指定其他管理目录。

### 容器启动

容器启动时通过 `-e` 传入相同的 LLM API 环境变量：

```bash
docker run -it --rm \
  -e OPENAI_API_BASE=<your_openai_api_base> \
  -e OPENAI_API_KEY=<your_openai_api_key> \
  -e OPENAI_MODEL=<your_openai_model> \
  -p 8800:8800 \
  -v "$PWD/web_management:/workspaces" \
  ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master
```

也可以通过 docker 的 `--env-file` 指定环境变量文件，用一份文件替代多个 `-e` 参数：

```bash
docker run -it --rm \
  --env-file ~/.ucagent_docker_env \
  -p 8800:8800 \
  -v "$PWD/web_management:/workspaces" \
  ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master
```

`~/.ucagent_docker_env` 内容示例如下。注意与 `~/.ucagent_env` 不同：这里不写 `export`，且 `#` 注释必须独占一行（写在行内会被当作变量值的一部分）：

```bash
# 模型名称，例如 glm-5.3-flash
OPENAI_MODEL=<model_name>
# API key
OPENAI_API_KEY=<your_key>
# API 基础 URL，例如 http://my_base_url/v1
OPENAI_API_BASE=<base_url>
# 可选：上下文窗口大小（token 数），例如 819200（800k 上下文）
OPENAI_CONTEXT_SIZE=<max_context_size>
# 可选：单次最大输出（token 数），例如 131072（128k 最大输出）
OPENAI_OUTPUT_SIZE=<max_output_size>
```

如果 ghcr.io 无法访问，可以直接替换其为 `ghcr.nju.edu.cn` 等镜像地址。

启动成功后，在浏览器中访问 `http://localhost:8800` 即可。

### 基本操作

1. 在 **Projects** 中创建或打开 workspace，选择 single/multi，再点击 **Start / resume**；已有 CLI 项目也可在此打开。需要上传和编译 RTL 时使用 **Launch**。
2. 在Agent列表中，点击API按钮，连接到具体Agent的控制页面。
3. 在Agent控制页面中，点击web terminal按钮，打开在线终端。
4. 本地启动ucagent 通过 --master 参数连接到已有的Master服务。

### 更多功能

1. Launch 页面：可在浏览器内完成工作区创建、文件导入/上传、模块解析、编译与启动参数预览。
2. Task 页面：支持托管任务筛选、分页、详情与日志查看，以及停止/删除操作。
3. Agent 页面增强：支持阶段多选与批量开关（HM/Skip/LFail/LPass），并支持阶段产物文件内容与 Diff 复盘。
4. 统一代理访问：Master 可统一代理 task/agent 的 cmd、terminal、web-console 路径，减少跨地址跳转。
5. Web Terminal 增强：支持多会话访问（不同 URL）。

> 📖 **详细操作说明：** 查看 [TUI 使用文档](https://ucagent.open-verify.cc/content/02_usage/07_web_master/)
---

## 基本操作

### TUI 快捷键

- `ctrl + 上/下/左/右`：调节界面布局（Console 高度 / Mission 面板宽度）
- `ctrl + h/j/k/l`：Vim 风格调节界面布局（等同于 ctrl+左/下/上/右）
- `ctrl + c`：取消运行中的命令；无命令运行时退出 TUI
- `ctrl + t`：打开主题选择器
- `ctrl + /` 或 `f1`：显示/隐藏快捷键帮助面板
- `shift + 右`：清空控制台输出
- `shift + 左`：清空输入行
- `tab`：命令补全；连续按 Tab 循环浏览候选项
- `pageup / pagedown`：Console 输出区翻页
- `esc`：退出滚动/分页/帮助面板，或清空输入行

### 阶段颜色提示

- `白色`：待执行
- `红色`：正在执行
- `绿色`：执行通过
- `*`：
  - 蓝色表示该阶段启用了LLM Fail检查，当阶段检查Fail次数大于3时，让LLM给出修改建议
  - 绿色表示该阶段启用了LLM Pass检查，阶段任务完成时，让LLM检查是否满足阶段任务要求
  - 红色表示该阶段需要强制人工检查，输入命令 `hmcheck_pass [msg]` 后 AI 才能继续
- `黄色`：跳过该阶段

### 常用交互命令

- `q`：退出 TUI（或退出 UCAgent）
- `tui`：进入 TUI
- `tab`: 命令补全
- `tool_list`：列出所有可用工具
- `help`：查看所有命令帮助
- `loop [prompt]`：继续当前任务

> 📖 **详细操作说明：** 查看 [TUI 使用文档](https://ucagent.open-verify.cc/content/02_usage/04_tui/)

---

## 常见问题 (FAQ)

**Q: 如何配置不同的 AI 模型？**

A: 在 `config.yaml` 中修改 `common.agent.openai.model_name` 字段，支持任何 OpenAI 兼容的 API。详见[配置文档](https://ucagent.open-verify.cc/content/02_usage/01_direct/)。

**Q: 验证过程中出现错误怎么办？**

A: 使用 `Ctrl+C` 进入交互模式，通过 `status` 查看当前状态，使用 `help` 获取调试命令。

**Q: MCP 服务器无法连接？**

A: 检查端口是否被占用，确认防火墙设置，可以通过 `--mcp-server-port` 指定其他端口。

**Q: 为何有上次执行信息残留？**

A: 相同 workspace 用于恢复原项目。single 从执行目录的 `.ucagent/ucagent_info.json` 恢复阶段；multi 恢复项目内的 Global 会话与任务。新项目请更换 workspace；`--no-history` 不是切换项目或清空 multi 历史的方式。详见[项目工作区](docs/content/02_usage/15_workspaces.md)。

**Q: 如何运行长时间验证？**

A: 请参考 CodeAgent 的自定义后端 [examples/CustomBackend/README.md](/examples/CustomBackend/README.md)。

**Q: 可以自定义验证阶段吗？**

A: 可以，详见[自定义文档](https://ucagent.open-verify.cc/content/03_develop/01_customize/)。

**Q: 如何添加自定义工具？**

A: 在 `ucagent/core/tools/` 目录下创建新的工具类，继承 `UCTool` 基类，并通过 `--ex-tools` 参数加载。详见[工具列表文档](https://ucagent.open-verify.cc/content/03_develop/02_tool_list/)。

> 🔍 **更多问题：** 查看完整 [FAQ 文档](https://ucagent.open-verify.cc/content/02_usage/05_faq/)

---

## 文档构建与预览（MkDocs）

Makefile 提供文档相关辅助目标（MkDocs + Material）：

| 目标                | 作用                                         | 使用场景             |
| ------------------- | -------------------------------------------- | -------------------- |
| `make docs-help`    | 显示文档相关目标帮助                         | 查看可用命令         |
| `make docs-install` | 从 `docs/requirements-docs.txt` 安装构建依赖 | 首次使用或依赖更新时 |
| `make docs-serve`   | 本地预览（默认 127.0.0.1:8030）              | 开发和预览文档时     |
| `make docs-build`   | 构建静态站点到 `site`                   | 本地生成生产版本     |
| `make docs-clean`   | 删除 `site` 目录                        | 清理构建产物时       |

### 使用流程

**第一次使用（安装依赖）：**

```bash
make docs-install    # 安装 mkdocs 和 material 主题等依赖
```

**日常开发（预览文档）：**

```bash
make docs-serve      # 启动本地服务器，访问 http://127.0.0.1:8030 查看
# 修改文档后浏览器会自动刷新
```

**本地生成和查看（构建生产版本）：**

```bash
make docs-build      # 生成静态网站到 site 目录
# 在本地浏览器中打开 site/index.html 查看
make docs-clean      # 清理构建产物（可选）
```

### 完整工作流示例

```bash
# 1. 首次设置：安装依赖
make docs-install

# 2. 开发阶段：预览文档（可反复执行）
make docs-serve      # 在浏览器中访问 http://127.0.0.1:8030
# ...编辑文档...
# 按 Ctrl+C 停止服务

# 3. 本地生成：构建生产版本
make docs-build      # 生成 site 目录
# 在本地浏览器中打开 site/index.html 查看

# 4. 清理（可选）
make docs-clean      # 删除 site 目录
```

### 说明

- 端口与地址目前写死于 `docs/Makefile` 中，可自行修改。
- `make docs-serve` 适合开发时使用，支持热重载
- `make docs-build` 生成完整的静态网站文件，输出到 site 目录，可本地预览最终效果（打开 site/index.html）

---

## PDF 手册构建（Pandoc + XeLaTeX）

用于生成较高排版质量开发者 PDF 手册：

| 目标             | 作用                                     |
| ---------------- | ---------------------------------------- |
| `make pdf`       | 从有序 Markdown 源生成 `ucagent-doc.pdf` |
| `make pdf-one`   | 与 `pdf` 等价（方便 CI 调用）            |
| `make pdf-clean` | 清理生成的 PDF 与 LaTeX 临时文件         |

### 示例

```bash
make pdf
make MONO="JetBrains Mono" pdf      # 覆盖等宽字体
make TWOSIDE=1 pdf                   # 双面排版（文件名添加 -twoside）
make pdf-clean
```

### 依赖

- pandoc
- XeLaTeX (TexLive)
- 中文字体 "Noto Serif CJK SC"
- 等宽字体（默认 DejaVu Sans Mono）
- 可选过滤器 `pandoc-crossref`

### 自定义变量

- `MONO` 更换等宽字体
- `TWOSIDE` 非空启用双面模式

### 常见问题

- **字体缺失：** 安装 CJK 字体包（如 `fonts-noto-cjk`）。
- **LaTeX 报错：** 确保安装完整 XeLaTeX 套件（必要时 `texlive-full`）。
- **交叉引用缺失：** 确认 `pandoc-crossref` 在 PATH 中。

输出：`ucagent-doc.pdf` 可随版本发布分发。

---

## 获取更多帮助

- 📚 [UCAgent 在线文档](https://ucagent.open-verify.cc)
- 🚀 [快速开始指南](https://ucagent.open-verify.cc/content/02_usage/01_direct/)
- 🔧 [自定义配置](https://ucagent.open-verify.cc/content/03_develop/01_customize/)
- 🛠️ [工具列表](https://ucagent.open-verify.cc/content/03_develop/02_tool_list/)
- 💬 [GitHub Issues](https://github.com/XS-MLVP/UCAgent/issues)

### 贡献指南

欢迎提交 Issue 和 Pull Request！

<div align="center">
<img src="/.github/group.png"/>
</div>

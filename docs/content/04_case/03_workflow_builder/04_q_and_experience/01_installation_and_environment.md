
# 安装与环境问题

## 找不到 UCAgent 或 Python

**现象**：`make` 报 `ucagent.py` 不存在、Python 不可执行，或导入 `examples.workflow_builder` 失败。

**影响**：工作流无法启动，属于运行前阻断问题。

**确认方法**：在源码检出的 `examples/workflow_builder/` 中运行：

```bash
make configure-check
make configure-show
```

**处理步骤**：如只有 PyPI 安装，请先按[源码安装](../../../01_start/00_installation.md#路径-b源码安装)取得仓库和 Python 3.11+ 环境；母 Makefile 用 `$(PYTHON) $(UCAGENT_HOME)/ucagent.py` 启动并导入仓库中的示例。用 `make configure` 设置源路径 `UCAGENT_HOME`、虚拟环境 `UCAGENT_VENV`、实际解释器 `PYTHON` 和 `WS`。如果只更改 UCAgent 路径，同时检查已保存的 `UCAGENT_VENV`、`PYTHON` 是否仍指向旧环境。

**预防**：迁移机器后先执行 `make configure-check`。这个检查验证本机路径和设置；若仍有导入失败，用显示出的 `PYTHON` 运行源码根的 `ucagent.py --help`，确认依赖安装到了同一环境。

## `ucagent_env` 与 setup.py 是什么关系

母工作流不要求预先定义 `ucagent_env` 或 `proxy_on`。根 `setup.py` 只保存 `.workflow_builder/local.mk`，不安装依赖、不修改 `~/.bashrc`，也不改变父 shell。生成工作流的运行目标会从自己的 `ucagent_setup.sh` 加载这两个函数。

在生成工作流根运行 `make configure` 会调用另一份 `setup.py`，读取 `config/environment.schema.yaml` 并更新本机值及 Makefile、`ucagent_setup.sh` 的标记区块。执行前用 `pwd` 核对当前目录。

## 代理启用后仍连接失败

**可能原因**：地址或凭据不正确、tmux 会话环境与启动 shell 不同，或模型服务、超时和代理链路出现断流。

**确认方法**：在实际启动上下文（包括 tmux 窗格）检查 HTTP/HTTPS 大小写环境变量、`ALL_PROXY` 和 `NO_PROXY`。加载本机配置时，`WORKFLOW_BUILDER_PROXY_ENABLED=1` 导出 HTTP/HTTPS 变量并取消 `ALL_PROXY`/`all_proxy`；关闭则不向 Make 任务传这些代理变量。比较同一环境的短请求与直连结果，分享诊断时隐藏凭据。

生成工作流使用自己的 `WORKFLOW_BUILD_PROXY_ENABLED`。其 `proxy_on` 总是清除 `ALL_PROXY`/`all_proxy`；关闭时保留已经继承的 HTTP/HTTPS 变量。

不要把认证 URL 写入本机配置或截图。使用有认证的代理时，确认运行时的凭据注入方式确实可由实际进程继承；仅在父 shell 导出同名变量可能被 `local.mk` 覆盖。

## 端口或工具依赖缺失

母 `setup.py` 的 `MCP_SERVER_PORT` 和 `EVAL_UI_PORT` 接受 1 到 65535；UCAgent CLI 的 `--mcp-server-port -1` 则表示自动选端口，是否启动服务由 MCP 开关决定。用 `tmux -V` 核对会话与子流程监督依赖。LibreOffice、Verilator 等仅在业务需要时安装，版本和安装要求以生成工作流的 `requirements.txt` 与环境文档为准。

## 虚拟环境与系统 Python 混用

**现象**：根 `make regression` 能运行，直接 `python3` 却因 `typing.NotRequired`、langgraph 或缺包失败。

**确认方法**：比较 `command -v python3`、`make configure-show` 显示的 `PYTHON` 及两者的版本和 `sys.path`。`configure-show` 只显示设置，不向当前 shell 导出变量；根回归传入实际 `PYTHON`，直接运行子 Makefile 则默认用 `python3`。

**处理**：从 Builder 根运行 `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions`，将示例路径替换为实际 `PYTHON`。解释器错误不要求改业务 Checker。

## 本地配置没有生效

使用 `make configure-show` 检查保存值，再以 `make -n WS=/path/to/workspace run` 查看 Make 实际使用的路径。命令行优先于本机配置；`.workflow_builder/local.mk` 的赋值又优先于同名环境变量。若本机配置损坏，用 `make configure` 或 `python3 setup.py --non-interactive --set KEY=VALUE` 修正。

## 代理凭据与业务依赖

Builder 不会把环境中含用户信息的代理 URL 作为配置默认值。即使关闭代理，`make configure` 也拒绝保存含凭据的 URL。若运行时需要认证代理，可用 `make LOCAL_CONFIG=/dev/null` 并显式传入路径，见[环境启动方式](../02_usage/03_build_workflow.md#环境启动方式)。检查 tmux 中的实际进程能否使用所需的运行时设置；共享日志前去除 Token 和认证 URL。业务依赖还要验证版本与实际能力。

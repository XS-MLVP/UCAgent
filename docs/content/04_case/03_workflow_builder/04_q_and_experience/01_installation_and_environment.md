# 安装与环境问题

## 找不到 UCAgent 或 Python

**现象**：`make` 报错提示 `ucagent.py` 不存在、Python 不可执行，或导入 `examples.workflow_builder` 失败。

**影响**：工作流无法启动，属于运行前阻断。

**确认方法**：在源码检出的 `examples/workflow_builder/` 目录下运行：

```bash
make configure-check
make configure-show
```

**处理步骤**：如果目前只装了 PyPI 包，先按[源码安装](../../../01_start/00_installation.md#路径-b源码安装)拉取仓库并配好 Python 3.11+ 环境；母 Makefile 会执行 `$(PYTHON) $(UCAGENT_HOME)/ucagent.py` 并从源码仓导入示例。用 `make configure` 配好 `UCAGENT_HOME`、`UCAGENT_VENV`、`PYTHON` 和 `WS`。如果只更新了 UCAgent 路径，顺手检查已保存的 `UCAGENT_VENV` 和 `PYTHON` 是否还指向旧目录。

**预防**：迁移机器后先跑一遍 `make configure-check` 核对本机路径和设置。如果依然报 import 错误，直接用显示出来的 `PYTHON` 去源码根执行 `ucagent.py --help`，确认依赖确实装在了同一个环境里。

## `ucagent_env` 与 setup.py 是什么关系

母工作流不依赖预先定义的 `ucagent_env` 或 `proxy_on`。根 `setup.py` 只生成 `.workflow_builder/local.mk`，不装依赖、不改 `~/.bashrc`，也不会动父 shell 环境。生成出来的子工作流运行目标则从它自己的 `ucagent_setup.sh` 加载这两个函数。

在生成工作流根目录执行 `make configure` 会调用另一份 `setup.py`，读取 `config/environment.schema.yaml`，更新本机配置以及 Makefile、`ucagent_setup.sh` 的受控区块。动手前用 `pwd` 确认自己正处在哪个根目录。

## 代理启用后仍连接失败

**可能原因**：代理地址或凭据写错、tmux 会话里的环境变量与当前 shell 不一致，或者模型服务、超时与代理链路本身断流。

**确认方法**：在实际启动上下文（含 tmux 窗格）检查大小写 HTTP/HTTPS 变量、`ALL_PROXY` 和 `NO_PROXY`。加载本机配置时，`WORKFLOW_BUILDER_PROXY_ENABLED=1` 会导出 HTTP/HTTPS 变量并取消 `ALL_PROXY`/`all_proxy`；关闭时则取消导出这些代理变量。在同一环境下用短请求和直连做对比，分享日志前记得脱敏凭据。

生成工作流使用自己的 `WORKFLOW_BUILD_PROXY_ENABLED`：其 `proxy_on` 总是清除 `ALL_PROXY`/`all_proxy`，关闭时则保留已经继承的 HTTP/HTTPS 变量。

注意不要把带密码或 Token 的认证 URL 写进本机配置或截图。使用认证代理时，确认运行时凭据能被子进程正确继承——仅在父 shell 导出的同名变量可能会被 `local.mk` 覆盖。

## 端口或工具依赖缺失

母 `setup.py` 的 `MCP_SERVER_PORT` 和 `EVAL_UI_PORT` 接受 1 到 65535；UCAgent CLI 传入 `--mcp-server-port -1` 会自动选可用端口，是否起服务由 MCP 开关决定。用 `tmux -V` 检查会话与子流程监督依赖。LibreOffice、Verilator 等外部工具按具体业务需要再装，版本和安装步骤以生成工作流的 `requirements.txt` 与环境文档为准。

## 虚拟环境与系统 Python 混用

**现象**：在根目录跑 `make regression` 正常，直接执行 `python3` 却报缺少 `typing.NotRequired`、langgraph 或其他包。

**确认方法**：对比 `command -v python3`、`make configure-show` 打印的 `PYTHON`，以及两者的版本号和 `sys.path`。`configure-show` 只展示配置，不会往当前 shell 导出变量；根回归会传入有效的 `PYTHON`，而直接进入子 Makefile 默认会用 `python3`。

**处理**：从 Builder 根执行 `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions`（把示例路径换成实际的 `PYTHON`）。这类解释器错配不需要去改业务 Checker。

## 本地配置没有生效

先用 `make configure-show` 看保存的配置，再运行 `make -n WS=/path/to/workspace run` 检查 Make 实际展开的路径。命令行参数优先级高于本机配置，而 `.workflow_builder/local.mk` 的赋值又高于同名环境变量。如果本机配置写坏了，重新跑 `make configure` 或 `python3 setup.py --non-interactive --set KEY=VALUE` 修正。

## 代理凭据与业务依赖

Builder 在读取环境默认值时会自动跳过包含用户信息的代理 URL；即使关闭了代理，`make configure` 也会拒绝保存带凭据的 URL。运行时确实需要认证代理时，可用 `make LOCAL_CONFIG=/dev/null` 并显式传参，详见[环境启动方式](../02_usage/03_build_workflow.md#环境启动方式)。核对 tmux 里的实际进程是否拿到了所需变量，外发日志前清掉 Token 和认证 URL；业务依赖除了确认存在，也要核对版本号和实际可用能力。

# GenCov 使用示例

## 准备工作区

安装 UCAgent 及其依赖后，在仓库根目录准备输入。API 模式的 Make 目标会自动执行此步骤，直接运行 CLI 时需先执行。

```bash
workspace=examples/Gencov/output
make -C examples/Gencov prepare_IFU
```

Make 检查 `IFU/rtl/`、`IFU/chisel/` 和 `IFU/doc/` 下的 SystemVerilog、Scala 和 Markdown 输入，复制 IFU、覆盖骨架和一致性脚本到 `$workspace/IFU/`。`IFU/spec/` 或 `IFU/hvp/` 中至少要有一份含有效 `CK-` 标签的 HVP。多份计划的内容必须一致。任务中统一读取 `IFU/spec/IFU_verification_plan.hvp`。

每次准备或通过 Make 启动时都会核对来源和已准备的副本。缺失、冲突或内容变化会停止启动并保留已有目录。需要重新准备时，先停止使用该目录的实例，将 `output/IFU/` 移到管理根外备份，再执行 `make -C examples/Gencov prepare_IFU`。直接运行 CLI 前也要先执行该命令。每次 `run` 创建新的编号任务。

## 启动工作流

API 模式：配置 LangChain 的模型连接后运行：

```bash
make -C examples/Gencov gencov_IFU ARGS='--backend langchain'
```

通过外部客户端以 MCP 模式运行时，先完成上面的输入准备，再显式启用包含文件工具的 MCP 服务。

```bash
python -m ucagent run "$workspace"/IFU --root "$workspace" --config examples/Gencov/GenCov/gencov.yaml \
  --no-loop --override runtime_options.agent_model_enabled=False --ui tui --embed-tools off --mcp full --mcp-port -1
```

在 TUI 控制台输入 `mcp_server_status`，等 `state` 为 `ready` 后，用 `endpoint.url` 加 `/mcp` 连接客户端。[Makefile](../Makefile) 的 `gencov_mcp_IFU` 目标使用 `restricted`，缺少本工作流需要的 `EditTextFile`。要通过 MCP 读写文件，请使用上面的 `full` 命令。

## 查看结果

工作流由 [`gencov.yaml`](gencov.yaml) 定义。将下方 `task` 换成启动时显示的实际任务目录。默认产物目录是该任务下的 `coverage/`。若启动时通过 `--output` 改名（Make 入口通过 `ARGS` 传递），同步修改 `cov_dir`。脚本、HVP 和待检查文件均取自同一个任务。

在仓库根目录复查生成的标签：

```bash
task="$workspace/task-1@IFU@ucagent@yaml"
cov_dir="$task/coverage"
python "$task/IFU/gencov/check_tp_consistency.py" \
  --hvp "$task/IFU/spec/IFU_verification_plan.hvp" \
  --cov "$cov_dir/IFU_fcov.sv"
```

脚本比较两边的 `CK-` 标签集合，HVP 无有效标签、缺失或多出标签时返回非零。它不编译 SystemVerilog，也不验证采样逻辑。`IFU` 是目录和产物前缀。生成初稿时将骨架中的 `RTL_TOP` 替换为 [`bosc_Ifu.sv`](../IFU/rtl/bosc_Ifu.sv) 中声明的 `bosc_Ifu`，集成前核对绑定以 `bind bosc_Ifu IFU_fcov u_IFU_fcov (` 开头。

要继续已停止的任务，使用上面选定的目录。以外部 MCP 客户端为例，重启后查询新的服务地址。

```bash
python -m ucagent resume --path "$task" --no-loop --override runtime_options.agent_model_enabled=False \
  --ui tui --embed-tools off --mcp full --mcp-port -1
```

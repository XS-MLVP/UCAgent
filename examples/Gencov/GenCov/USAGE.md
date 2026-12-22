
# GenCov 使用示例

## 准备工作区

安装 UCAgent 及其依赖后，从仓库根目录执行：

```bash
workspace=examples/Gencov/output
make -C examples/Gencov init_IFU
```

`init_IFU` 会重建示例专用的 `examples/Gencov/output/`，再复制 `IFU/`、覆盖骨架和一致性检查脚本。停止任务并备份结果后，可用 `make -C examples/Gencov clean` 删除该目录。初始化和清理都会检查运行锁，仓库根目录的 `output/` 保持不变。

Make 将 `IFU/spec/` 和 `IFU/hvp/` 下找到的第一个 HVP 复制为工作区中的 `IFU/spec/IFU_verification_plan.hvp`。当前示例两份 HVP 内容相同；工作流读取复制后的文件。

## 启动工作流

API 模式：配置 LangChain 的模型连接后运行：

```bash
make -C examples/Gencov gencov_IFU ARGS='--backend langchain'
```

通过外部客户端以 MCP 模式运行时，直接启用包含文件工具的 MCP 服务：

```bash
python -m ucagent "$workspace" IFU --config examples/Gencov/GenCov/gencov.yaml \
  --backend blank --tui --no-embed-tools --mcp-server --mcp-server-port -1
```

在 TUI 控制台输入 `mcp_server_status`，等 `state` 为 `ready` 后，用 `endpoint.url` 加 `/mcp` 连接客户端。[Makefile](../Makefile) 的 `gencov_mcp_IFU` 目标会禁用 MCP 文件工具；当前工作流要求用 `ReadTextFile`/`EditTextFile` 读写文件，因此用上面的命令启动。

## 查看结果

工作流由 [`gencov.yaml`](gencov.yaml) 定义，默认将产物写到 workspace 的 `coverage/`。需要改名时，可传入 `--output <目录>`（Make 入口通过 `ARGS` 传递）。

在仓库根目录复查生成的标签：

```bash
python "$workspace/IFU/gencov/check_tp_consistency.py" \
  --hvp "$workspace/IFU/spec/IFU_verification_plan.hvp" \
  --cov "$workspace/coverage/IFU_fcov.sv"
```

脚本比较两边的 `CK-` 标签集合，缺失或多出标签时返回非零。它不编译 SystemVerilog，也不验证采样逻辑。`IFU` 是目录和产物前缀。生成初稿时将骨架中的 `RTL_TOP` 替换为 [`bosc_Ifu.sv`](../IFU/rtl/bosc_Ifu.sv) 中声明的 `bosc_Ifu`，集成前核对绑定以 `bind bosc_Ifu IFU_fcov u_IFU_fcov (` 开头。

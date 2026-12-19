
# ACT4 架构测试

ACT4 是需要单独安装的应用，用于生成与审查 RISC-V ACT4 测试资产，或准备香山 Kunminghu V3 整核交付包。其他应用见[按任务选择应用](applications.md)。

## 选择工作流

| 工作流 | 适用任务 | 入口 |
| --- | --- | --- |
| `privileged-suite-generation` | 场景型测试：状态序列、异常、特权；需要 trap 的非特权测试也选它。 | `act4-run`，17 阶段 |
| `unprivileged-suite-generation` | 按 ISA 计划生成或补全无 trap 的表驱动指令测试。 | `act4-run`，14 阶段 |
| `xiangshan-v3-handoff` | 为香山模块（如 `Vector`、`LSU`）筛选并适配整核 ACT 资产。 | 直接 `ucagent`，7 阶段 |

前两个工作流根据测试是否需要 trap 或非常规状态序列来选择，而不是按指令扩展名判断。香山入口无需预先知道 ACT suite 名称，它会直接面向整核 SimTop 交付资产（如果要测独立的 CSR、MMU 或 LSU 模块，仍需专门的模块级 testbench）。更多细节见[应用指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/README.md)。

## Sstc 示例

运行前需准备 Python 3.11+、Git、`codex` CLI 及模型授权，以下命令均在 UCAgent 仓库根目录执行。示例 YAML 中的 `workspace: ../../../../output/act4-Sstc` 会按配置文件所在位置解析到仓库根目录下的 `output/act4-Sstc`，输出目录名为 `act4_assets`。

```bash
python3 -m pip install .
python3 -m pip install ./ucagent/applications/ACT4
ucagent --validate-plugin act4
act4-run ucagent/applications/ACT4/examples/generation.yaml --print-command
```

运行后，`--validate-plugin` 会列出 `act4` 及其三个工作流，而 `--print-command` 只做参数预检。在打印出的 JSON `command` 字段里确认 `--application` 后为 `act4:privileged-suite-generation`、`--output` 后为 `act4_assets`，再正式启动：

```bash
act4-run ucagent/applications/ACT4/examples/generation.yaml
```

如果要跑表驱动指令测试，可以复制一份 YAML 并把 `workflow` 改成 `unprivileged-suite-generation`，再从应用指南的 Test Suite 目录里选出准确的 `suite` 名称。接着把 `target_context` 中的 Sstc 目标换成新套件的验证范围与前提假设，并指定一个新工作区。如果移动了 YAML 文件，记得按新位置重新核对里面的相对路径，再用 `--print-command` 预检一次。

## 确认结果与失败恢复

在仓库根目录另开一个终端查看进度：

```bash
act4-status output/act4-Sstc
```

- **看进度**：关注 `completed`、`total` 和 `stage`。默认连续 3 轮无进展时会自动暂停，这时可以根据 `current_blocker` 和阶段日志排查原因。
- **检查交付**：等状态变为 `process: stopped` 且 `all_completed: true` 后，去 `output/act4-Sstc/act4_assets/` 检查 `final.md`、`changes.patch` 和 `Sstc-expert-review.zip`。解压审核包后在包内执行 `sha256sum -c SHA256SUMS` 校验完整性，并按包里的 `README.md` 对照报告与验证记录。
- **恢复执行**：如果预检失败，先核对 `suite` 名称、配置字段、目录冲突和符号链接问题。运行中断后，确认旧进程已经退出，再用原工作区和配置重跑（保留 `.ucagent` 目录，不要加 `--no-history`）。只有在更换测试目标或调整策略时才换新工作区。

详见[生成与审核](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/generation.md)和 [Agent 执行指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/agent-run.md)。

## 香山路线

完成前面提到的安装和授权后，可以直接通过 `ucagent` 启动香山交付流程。下面以 `Vector` 为例（这条路线直接用 `ucagent`，不使用生成任务的 YAML、`act4-run` 或 `act4-status`）：

```bash
ACT4_WORKSPACE="$PWD/output/xiangshan-Vector"
mkdir -p "$ACT4_WORKSPACE"
ucagent "$ACT4_WORKSPACE" Vector \
  --application act4:xiangshan-v3-handoff --output act4_xiangshan \
  --backend codex --mcp-server-no-file-tools --loop --exit-on-completion
```

该路线面向 Kunminghu V3 单 hart SimTop 整核环境，默认从工作区相对目录读取输入。完成后可在 `$ACT4_WORKSPACE/act4_xiangshan/` 核对 `final.md`、`delivery/` 和 `Vector-kunminghu-v3.tar.gz`。如果本地没有匹配的 emu，状态会显示为 `built_not_run`，只代表资产已构建但尚未实际运行，仍需在匹配环境上实测才能确认整核测试通过。资源版本与交付条件见[香山交付指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/xiangshan.md)。

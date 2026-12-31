
# ACT4 架构测试

ACT4 是需要单独安装的应用，用于生成与审查 RISC-V ACT4 测试资产，或准备香山 Kunminghu V3 整核交付包。其他应用见[按任务选择应用](applications.md)。

## 选择工作流

| 工作流 | 适用任务 | 入口 |
| --- | --- | --- |
| `privileged-suite-generation` | 场景型测试：状态序列、异常、特权；需要 trap 的非特权测试也选它。 | `act4-run`，18 阶段 |
| `unprivileged-suite-generation` | 按 ISA 计划生成或补全无 trap 的表驱动指令测试。 | `act4-run`，15 阶段 |
| `xiangshan-v3-handoff` | 为香山模块（如 `Vector`、`LSU`）筛选并适配整核 ACT 资产。 | 直接 `ucagent`，7 阶段 |

前两个工作流根据测试是否需要 trap 或非常规状态序列来选择，而不是按指令扩展名判断。香山入口无需预先知道 ACT suite 名称，它会直接面向整核 SimTop 交付资产（如果要测独立的 CSR、MMU 或 LSU 模块，仍需专门的模块级 testbench）。更多细节见[应用指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/README.md)。

## Sstc 示例

运行前需准备 Python 3.11+、Git、`codex` CLI 及模型授权。以下命令均在 UCAgent 仓库根目录执行。示例 YAML 中的 `workspace: ../../../../output/act4-Sstc` 相对于配置文件解析，指定的运行根目录是仓库下的 `output/act4-Sstc/`。

```bash
python3 -m pip install .
python3 -m pip install ./ucagent/applications/ACT4
ucagent --validate-plugin act4
act4-run ucagent/applications/ACT4/examples/generation.yaml --print-command
```

`--validate-plugin` 会列出 `act4` 及其三个工作流。`--print-command` 只做预检，首次预检时用 `<task-directory>` 占位，不分配任务编号。在 JSON 的 `command` 中确认 `--application` 后为 `act4:privileged-suite-generation`、`--output` 后为 `act4_assets`，再正式启动：

```bash
act4-run ucagent/applications/ACT4/examples/generation.yaml
```

如果要跑表驱动指令测试，可以复制一份 YAML 并把 `workflow` 改成 `unprivileged-suite-generation`，再从应用指南的 Test Suite 目录里选出准确的 `suite` 名称。接着把 `target_context` 中的 Sstc 目标换成新套件的验证范围与前提假设，并指定一个新工作区。如果移动了 YAML 文件，记得按新位置重新核对里面的相对路径，再用 `--print-command` 预检一次。

## 确认结果与失败恢复

首次启动会在运行根目录下创建编号任务。启动时打印的 `configuration.workspace` 是实际任务目录，例如 `output/act4-Sstc/task-1@Sstc@act4@privileged-suite-generation/`。在仓库根目录另开终端，用运行根目录查询即可，返回的 `workspace` 指向同一个任务：

```bash
act4-status output/act4-Sstc
```

- **看进度**：关注 `completed`、`total` 和 `stage`。默认连续 3 轮无进展时会自动暂停，这时可以根据 `current_blocker` 和阶段日志排查原因。
- **检查交付**：等状态变为 `process: stopped` 且 `all_completed: true` 后，打开 `act4-status` 返回的 `workspace` 下的 `act4_assets/`，检查 `final.md`、`changes.patch` 和 `Sstc-expert-review.zip`。解压审核包后在包内执行 `sha256sum -c SHA256SUMS` 校验完整性，并按包里的 `README.md` 对照报告与验证记录。`final.md` 的 **Expert review focus** 按 PR 标出首查文件、ISA 手册依据和 DUT 核查建议。`Mutation testing` 对比原版与每份 PR 在同一故障下的自检结果；`[TO FILL]` 表示专家尚待签审。
- **恢复执行**：如果预检失败，先核对 `suite` 名称、配置字段、目录冲突和符号链接问题。运行中断后，确认旧进程已经退出，再用原工作区和配置重跑（保留 `.ucagent` 目录，不要加 `--no-history`）。只有在更换测试目标或调整策略时才换新工作区。

详见[生成与审核](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/generation.md)和 [Agent 执行指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/agent-run.md)。

## 香山路线

完成安装和授权后，用 `ucagent` 启动香山交付流程。以 `Vector` 为例，将本地补充资产放在 `ACT4_SOURCE` 指定的目录中；没有本地输入时，提供空目录即可。这条路线不用生成任务的 YAML、`act4-run` 或 `act4-status`。

```bash
ACT4_WORKSPACE="$PWD/output/xiangshan-Vector"
ACT4_SOURCE="$PWD/inputs/xiangshan-Vector"
mkdir -p "$ACT4_SOURCE"
ucagent "$ACT4_WORKSPACE" Vector --source "$ACT4_SOURCE" \
  --application act4:xiangshan-v3-handoff --output act4_xiangshan \
  --backend codex --mcp-server-no-file-tools --loop --exit-on-completion
```

首次启动会把输入复制到编号任务目录，例如 `$ACT4_WORKSPACE/task-1@Vector@act4@xiangshan-v3-handoff/`。续跑时把命令中的 `"$ACT4_WORKSPACE"` 换成实际任务目录，去掉 `--source "$ACT4_SOURCE"`。完成后在任务目录的 `act4_xiangshan/` 下核对 `final.md`、`delivery/` 和 `Vector-kunminghu-v3.tar.gz`。

该路线面向 Kunminghu V3 单 hart SimTop 整核环境。如果本地没有匹配的 `emu`，状态会显示为 `built_not_run`，只代表资产已构建但尚未实际运行，仍需在匹配环境上实测才能确认整核测试通过。资源版本与交付条件见[香山交付指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/xiangshan.md)。

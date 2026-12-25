
# 运行排障：未启动、暂停与失败

界面长时间没有新输出，可能是任务正在等待输入、人工审核或资源配额，不一定意味着模型断线。排查时先确认当前角色（single、Global、Super 还是 Sub），再按启动、执行、验收和收尾几个阶段定位问题。

## 先保存最小现场

- 记录版本/提交、完整启动命令（脱敏其中的凭据）、backend、工作流和出错时间。
- single 模式记录工作区路径、`task_status` 中的阶段名与索引、`status` 的运行统计以及当前 Checker 诊断（阶段编号随工作流变化）。
- multi 模式记录 session、`task_id`、`client_id`、`AgentStatus` 的错误和恢复详情；如果是 Sub，一并关联父 Super 和任务 ID。
- 保存最后一次成功操作、首个明确报错以及该次执行（client）的输出路径，而不要只截取最后一句模型回复。
- 保留 `.ucagent` 目录和原始检查点以便定位，不要直接删除或手动改写回执。分享日志或配置前，务必先剔除完整配置、`connection.json`、API key、MCP token 和客户端登录文件等敏感凭据。

Global 的目录和文件含义见[状态与证据索引](13_global_agent.md#状态与证据索引)；single 模式的操作查询和取消见[运行控制](10_runtime_control.md#4-http-查询和控制)。排查配置问题时，可以单独运行 `ucagent config explain --role single` 核对 Agent 设置与来源（不会启动模型或服务）。

## 按失败层次检查

| 现象或证据 | 定位 | 下一步 |
| --- | --- | --- |
| `Directory already has an active controller` | 工作区正被另一个进程占用 | 停止原有的 CLI/Web 进程或换用新 workspace，不要手动删锁文件 |
| 项目模式/DUT 冲突或身份提示 relocated | 启动参数与工作区记录的项目身份不一致 | 使用原路径、原模式和原 DUT 续跑，或新建独立项目 |
| Global 找不到指定源码 | 来源根配置或路径存在歧义 | 用 ListDUTs 查看当前搜索根，提供精确来源路径或配置允许的根，无需手动复制 DUT |
| 服务或交互界面已打开，但没有执行任何操作 | 实例正在等待触发请求 | single 检查是否已输入 `loop` / `continue`；Global 检查用户消息是否已接收及操作状态，避免重复提交 |
| 配置解析、插件发现或工作流准备失败 | 在进入模型执行前就已经失败 | 顺着首个报错检查插件、工作流、输入路径和准备日志，此时先不用更换模型 |
| `Required workflow MCP tools are unavailable` | 业务 MCP 工具集预检失败 | 按 [MCP 接入](../01_start/03_mcp_mode.md) 检查文件工具开关、工具过滤配置和插件注册 |
| `CLI configuration validation failed; no model was started` | CLI 客户端配置探测/校验失败 | 核对所选 backend 的 inspect/validate 配置与本地 CLI 实际配置（属于客户端配置校验失败，有别于 MCP 工具缺失或网络错误） |
| `Configured CLI executable is unavailable` | 外部客户端不可执行或不在当前进程 PATH 中 | 在实际启动 UCAgent 的同一个环境中检查可执行文件路径 |
| `CLI probe requires...`、probe 超时或非 JSON 输出 | 客户端启动前探测失败 | 检查配置的探测命令、返回格式和超时设置，区分开探测命令与正式模型调用 |
| CLI 非零退出，或请求日志明确报告连接/认证错误 | 后端进程执行失败 | 查看对应角色私有会话目录下的 `stderr.log` 和 `stdout.log`，针对连接、鉴权或客户端报错处理 |
| `UT_BUILD_ERROR` | 构建参数、输入或环境检查失败（可能尚未生成日志） | 先看 `error`：提示 `Picker is unavailable` 时在启动环境中检查 `command -v picker` 并按[安装指南](../01_start/00_installation.md)配置；提示缺文件时按[构建配方](15_simulators.md)核对工作区内路径 |
| `DUT_BUILD_FAILED` | 构建未能产出有效的 DUT 包 | 按 `logs` 在工程根（默认 `ut_project/`）下打开 `results/build-*/build.json`，先看 `error`、`source_changed`、`changed_inputs` 和 `interrupted` 排除并发修改、中断或超时，再结合 `stderr.log`、`stdout.log` 的首个错误排查工具、顶层名和依赖；重编译前请先归档残留包 |
| `Path ... is not allowed to write` | 目标路径不在工具的可写范围内 | 用 `list_rw_paths` 查看规则；在授权范围内，向 `add_write_path` 传入已存在的父目录，或用 `del_un_write_path <exact-entry>` 删掉误加的排除项；若仍报文件系统权限错，再用 `protect_files_off <path>` 恢复写权限 |
| `overlaps protected path` | 输出目录包含了受保护子路径 | 用 `list_rw_paths` 核对提示中的子路径，改用其他输出目录或用 `del_un_write_path <exact-entry>` 移除误加规则（放开父目录写权限不会解除子路径保护） |
| Checker 失败但模型仍能正常调用工具 | 阶段验收未通过 | 按 `failure_summary` 修复（无摘要时看原始 Checker 结果）。在 `toffee-ut:ut` 主流程中保留原件，按 `guide_doc/ut_results.md` 用 `UTProject(action="export_case", ...)` 把确认的设施问题记为 `verification`；修好后用 `RunToffee(targets=["<nodeid>"])` 复验再跑全量 |
| 已有 CASE 无法复核或试修 | 原件、复现条件或当前授权不足 | 在 `toffee-ut:review`、`toffee-ut:fix` 或启用的 UT 后续复核阶段，用 `ReviewUTCase(action="list")` 查看状态并按 `guide_doc/ut_bug_review.md` 处理，保留原 CASE 以便复现 |
| `ready` 提交被拒绝 | 批次、子阶段或收尾证据尚未完成 | 继续当前 Sub，按 `CurrentTips.submission` 补齐检查、Skill 或 journal，无需为下一批新建 Sub |
| Super 停在审核、预算或外部条件 | 属于可恢复的暂停 | 按[多 Agent 的暂停与恢复](11_multi_agent.md#分类处理暂停与恢复)中的对应入口操作 |
| 已提交、正在取消或 CLI 已退出，但任务未成功 | 退出收尾、产物校验或上报未完成或失败 | 确认工具和子进程已完全停止后，核对产物摘要、运行回执与 Checker 结果（进程退出码为 0 不代表验收通过） |

需要注意：MCP 服务显示 `ready` 只说明本地端点已启动，CLI 预检通过也只表明配置格式正确，两者都不能保证后续模型请求必然成功；要判断是否出现模型断线，应直接查看请求日志或进程报错。

如果 Adder 构建失败或一直没有测试结果，源码用户可以在同一环境下[用仓库回归脚本单独验证仿真工具](../01_start/adder_lab.md#reproduce-report)。脚本正常跑出 2 PASS、2 FAIL 即说明示例电路可以运行，之后再回到原任务比对构建配方、输入路径和首个报错。

## 追踪同一条执行链

1. 先定角色和层次：Global 调度状态、Super 执行状态、阶段状态和 HTTP operation 状态各自独立。
2. 活着的任务先看实时状态；离线排查时，用同一个 `task_id` / `client_id` 关联快照、日志和回执（文件修改时间只反映最后一次刷新，不能单独证明进程还在运行）。
3. 业务阶段失败时，先看 Checker 的诊断摘要，再对照原始输出。`Check` 推进批次或 Sub 提交结果都不代表阶段已经最终通过。
4. multi 模式下各角色的 CLI 原始输出保存在各自的私有会话目录中，和业务工作目录分开存放（见[外部执行、取消与输出](11_multi_agent.md#外部执行取消与输出)），排查时按每个角色自己的客户端 session ID 关联日志。
5. 存在回执文件时，框架仍会校验身份、client、阶段和文件摘要，请勿通过手动修改 JSON 或复制其他执行的回执来绕过检查。

## 恢复方式的边界

| 方式 | 保留或改变什么 |
| --- | --- |
| 切换 Console/TUI | 保持同一个运行实例继续执行，不新建任务 |
| `ucagent attach` | 连接到本机已有的运行会话或查看保存状态；不会重跑工作流，也不会接管宿主已退出的进程 |
| `MessageWorkflowTask` | 追加补充指导，用于规划边界参考；正式审核、追加预算或恢复仍需使用各自的操作入口 |
| `ContinueWorkflowTask` | 继续存活的 Super 或继续 Single |
| `ResumeWorkflowTask` | 重启已退出的 Super，保留任务、文件、历史和预算。已完成时指定起始阶段 |
| 重启 single | 按工作区持久化的进度恢复阶段工作，但不保证恢复完整模型对话、旧 operation ID 或中断中的调用 |

取消操作依赖协作信号和进程清理：收到“取消请求已接受”后，正在执行写入或仿真的进程可能还需要一点时间退出。请确认旧执行已经完全停止，再对同一个工作区启动新任务。

## 提交问题报告

提报问题时请附上：版本、脱敏后的启动命令、角色与工作流、阶段标题/索引、`task_id`/`client_id`、首个报错、最后成功操作、相关日志片段，以及预期与实际表现；同时说明是否改过配置、做过重试、手动编辑过文件或复用了旧工作区。完整日志请先确认已剔除凭据且接收方安全可靠后再提供。

## 卡顿与内存占用

TUI 的刷新频率和显示缓存范围见 [TUI](04_tui.md)。界面上的省略或截断提示仅限制界面展示，不会删减实际验证证据，也不改变阶段验收和取消规则。

- 已完成操作的元数据和结果会写入当前实例的临时 SQLite 归档：可通过 `GET /api/operations` 分页浏览元数据，再按 ID 查询某条操作的结果（序列化和读取大结果时仍会有瞬时内存开销，且操作历史不跨进程保留）。
- LangChain 后端使用官方 SQLite 检查点组件，将历史快照和未完成写入存到私有临时数据库中以维持当前实例的恢复链（当前对话上下文仍驻留内存）；实例退出后临时数据库会被删除，因此会消耗一定磁盘空间和 I/O，不用于跨进程恢复。
- 单元测试的 `RunToffee` 会为每次运行生成工程相对路径 `results/<run-id>/`，可到该目录下查看 `stdout.log`、`stderr.log` 和 `cases.json`（若已生成）；工程根目录默认为 `ut_project/`，指定 `--output` 时以指定目录为准。原生覆盖工具的报错则以同轮诊断指出的日志路径为准。

如果任务整体运行缓慢，建议同时观测 UCAgent、pytest 和仿真器的 CPU、内存及磁盘 I/O，并结合当前阶段区分是模型等待、编译、仿真、波形分析还是界面渲染耗时。如果某次操作报告 `history_write_failed`，运行时会保留该次结果并停止接收新操作；请先解决磁盘或存储故障，再重启恢复。

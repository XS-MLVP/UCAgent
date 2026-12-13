
# 工具列表

本页按用途列出主要工具。实际可用工具由工作流、插件、技能开关和工具过滤配置决定，名称与参数以本次运行的 schema 为准。控制台用 `tool_list` 查看当前工具；自定义实现见[定制工具](05_customize.md)。

## 阶段与验收

下表为 single 的主要阶段工具。multi 的 Sub 不暴露 `Complete`，Global/Super 也不直接使用这套业务工具；`Check`、`CompleteSubStage`、`SubmitTaskResult` 的角色范围和先后关系见[角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix)。

| 工具 | 用途 |
| --- | --- |
| `RoleInfo` | 获取角色、系统任务和约束 |
| `Status` / `CurrentTips` / `Detail` | 查看阶段状态、当前任务提示和详细信息 |
| `Check` | 检查当前阶段；批量阶段可在通过后切换到下一批 |
| `Complete` | 执行最终检查和适用门禁，成功后推进阶段 |
| `GoToStage` | 切换到已经到达且未跳过的阶段 |
| `KillCheck` / `StdCheck` | 终止 Checker 正在跟踪的检查进程，或查看该进程的标准输出和标准错误 |
| `StageJournal` / `AllStageJournal` / `SetCurrentStageJournal` | 读取或记录阶段日志 |
| `StageWork` | 登记并审阅可独立处理的阶段事项，由 `single.direct.autonomous_stage_work` 启用 |
| `Exit` | 按当前任务规则请求退出 |

`StageDiff` 和 `StageCommit` 提供给启用的检查通过复核 Agent；操作者可在控制台用 `stage_diff` 和 `stage_commit` 查看或记录阶段历史。`HumanHelp` 可由扩展配置提供，普通阶段工具组默认不注册它。

`Check` 和 `Complete` 对当前产物执行验收。用 `stage_args` 传递当前 Checker 支持的附加输入；例如 `{"stage_args": {"full_output": true}}` 请求完整检查结果。批次通过并出现 `progress_summary` 时，按提示继续下一批，当前阶段仍未完成。验收规则见[工作流配置](03_workflow.md)。

## 文件与文本

所有路径都应相对于当前 workspace。写入受 UCAgent 的可写目录和禁止写入配置约束。

| 工具 | 用途与关键参数 |
| --- | --- |
| `ReadTextFile` | 按 `path`、`start`（从 1 开始）、`count` 读取文本。分页按提示或 `structured_output=true` 返回的 `next_start` 继续；用 `include_total_lines=true` 请求精确总行数。调用成功后登记参考文件和技能的读取记录 |
| `ReadBinFile` | 读取二进制文件的字节范围；有工具实现，默认文件工具组不装配 |
| `PathList` | 按深度列出目录结构 |
| `FindFiles` | 按文件名模式查找文件 |
| `SearchText` | 搜索文本或正则，可限制文件、命中数和上下文范围 |
| `EditTextFile` | 创建或覆盖完整文本；可用 `append` 追加，`expected_sha256` 检查并发修改 |
| `ReplaceStringInFile` | 精确替换唯一的非空文本；可限制 `line_blocks`，支持 SHA-256 和 `dry_run` |
| `DeleteTextLines` | 按删除前快照的物理行号删除单行或闭区间，支持 SHA-256 |
| `CopyFile` / `MoveFile` | 复制或移动文件，可指定是否覆盖 |
| `DeleteFile` | 按 `path` 删除文件，可传 `expected_sha256` 校验版本。删除目录须传 `is_dir=true`，非空目录还须传 `recursive=true` |
| `CreateDirectory` | 创建目录 |
| `GetFileInfo` | 查看文件大小、修改时间等信息；用 `include_line_count=true` 请求文本总行数，用 `include_sha256=true` 请求哈希 |

`DeleteTextLines.line_blocks` 示例：`[1, [10, 20]]` 删除第 1 行及第 10–20 行；`[10, 20]` 只删除两个单行。全部范围都引用原文件，任意越界会拒绝整次操作。`ReplaceStringInFile` 的搜索块使用嵌套闭区间，如 `[[10, 20]]`，匹配在全部指定块中必须唯一。

需要并发保护时，用 `ReadTextFile(include_sha256=true)` 读取内容和 SHA-256，再将其传给编辑工具的 `expected_sha256`。并发冲突时重新读取后重做编辑。

## 单元测试、命令和工作区

| 工具 | 用途 |
| --- | --- |
| `UTProject` / `BuildToffeeDUT` | ToffeeUT 的工程盘点与初始化、Picker 原生 DUT 构建入口 |
| `RunToffee` | ToffeeUT 工作流声明的阶段管理工具，获取或复用全量结果，或执行定向 pytest；返回用例状态和报告路径 |
| `CoverageInfo` | 从适用的已验证运行中查询覆盖率和未命中项 |
| `UTBatchWrite` | 预览和批量更新 ToffeeUT 的结构化规格与审阅条目，写入后仍需调用 `Check` |
| `RunBashCommand` | 在工作区执行 Bash 命令；默认被工具过滤配置忽略 |
| `WorkDiff` / `WorkCommit` | 查看 Git 工作区差异，或按支持的扩展名提交改动；两者默认被过滤，`WorkCommit` 实例自身也默认禁用 |

不要把测试基础设施错误登记为 DUT Bug。真实暴露 DUT 缺陷的失败用例应保留断言，并按当前工作流记录证据。

支持的仿真器及其产物见[单元测试：仿真器与运行结果](../02_usage/15_simulators.md)。

## 波形证据

| 工具 | 用途 |
| --- | --- |
| `WaveInfo` | 按精确的 pytest 节点 ID 读取信号目录与有界时间窗 |
| `ReviewUTCase` | 管理已登记 CASE 的复现、证据和获授权的候选试修；用于 `toffee-ut:review`、`toffee-ut:fix` 或已启用 CASE 后续处理的单元测试 |

格式、查询参数与浏览器查看见[波形分析与查看器](10_waveform_analysis.md)。

## 技能、规划与检索

| 工具 | 用途 |
| --- | --- |
| `ListSkill` / `RunSkillScript` / `SetSkillUsage` | 列举技能、执行脚本、登记当前阶段技能证据，见[技能](../02_usage/08_skill.md) |
| `CreateToDo` | 新建或覆盖计划，需要 2–20 步 |
| `CompleteToDoSteps` / `UndoToDoSteps` | 按从 1 开始的索引完成或撤销步骤 |
| `ResetToDo` / `GetToDoSummary` / `ToDoState` | 清空计划、读取摘要或状态 |
| `SemanticSearchInGuideDoc` | 对工作区 `guide_doc/` 中索引的运行指导资料进行语义检索 |
| `MemoryPut` / `MemoryGet` | 按 scope 写入或检索记忆 |

用 `--use-todo-tools` 启用 ToDo 工具供 Agent 使用；single 的标准 MCP 工具集合不包含这组工具。检索和记忆工具依赖嵌入模型，CLI 默认不装配，可用 `--no-embed-tools false` 启用。规划、记忆和技能使用都不能替代 Checker 验收。

## 装配与 MCP 范围

single 中，`--mcp-server-no-file-tools` 省略文件操作工具组，仍保留基础 `ReadTextFile`、阶段工具和已注册的扩展工具；是否允许启动还取决于工作流必需工具，见 [MCP 接入](../01_start/03_mcp_mode.md)。因此，这个选项并非禁止所有文件写入：外部客户端和自定义工具都需要各自遵守工作区权限。multi 端点按角色提供工具，不能套用 single 的工具清单。

默认配置的 `tools.ignore_tools` 包含 `RunBashCommand`、`WorkDiff`、`WorkCommit`。过滤规则由 `tools.ignore_tools` 和 `tools.selected_tools` 共同决定，调整后应以 `tool_list` 及 MCP 工具发现结果确认。CLI 选项见[参数说明](../02_usage/03_option.md)。

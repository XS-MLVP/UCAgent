
# 生成运行配置

两个生成工作流共用一个 YAML 输入：[完整示例](../examples/generation.yaml)。用户只需确定目标、
路线、工作区和按类别的处理意图；具体源文件、验证命令和证据由运行中的 agent 发现并填写，
不是额外要求用户预先编写的配置。香山交付继续使用自己的入口，不受本配置影响。

## 启动和复用

两种套件生成工作流都通过 `act4-run` 绑定编号任务和冻结配置，不在 Web Launch 中新建。续跑预检和实际启动都会拒绝与已绑定任务不一致的配置。

两种[安装方式](quickstart.md)都能在项目目录直接使用 `act4-run run.yaml`。如果已有 UCAgent 源码，也可在仓库根目录使用自带的 `Sstc` 完整示例：

```bash
act4-run ucagent/applications/ACT4/examples/generation.yaml --print-command
```

每次 `act4-run` 首先打印本轮解析后的配置（含九类策略、来源、限制、工作区）和实际启动参数，不打印 UCAgent 全局配置或认证环境。首次预检的 `--print-command` 用 `<task-directory>` 表示待分配的编号目录，不创建工作区、不启动模型。
也可用 `python -m ucagent_act4.run_config <run.yaml> --print-command` 调用同一入口。未安装 ACT4 时，从仓库根目录运行模块命令并设置 `PYTHONPATH=ucagent/applications/ACT4/src`。请核对 `command` 与同一环境中 `ucagent --help` 的参数。

检查 `command` 中的 `--application act4:<工作流名>` 是否对应运行 YAML 的 `workflow`，工作区、套件和输出目录是否正确。预检成功后执行：

```bash
act4-run ucagent/applications/ACT4/examples/generation.yaml
act4-status output/act4-Sstc
```

下图是用[影子栈入门配置](quickstart.md#第一次运行)实际执行预览后的终端输出节选。在 `configuration` 中核对 `suite`、`workflow` 和展开后的 `workspace`；预览通过不代表本地资产已经导入。

![配置预览：Zicfiss、privileged-suite-generation 和解析后的工作区路径](images/config-preview.png)

启动器固定使用 Codex 后端、MCP、自动循环和完成退出；模型认证沿用 UCAgent 的设置，配置文件不放密钥。
两个生成工作流均需通过 MCP 暴露 `ReadTextFile` 和 `EditTextFile`，否则启动检查会报错。首份 ISA 计划写入任务输出目录，无需放宽 Codex 沙箱或更改操作系统权限。
首次启动会在 YAML 指定的运行根目录下创建编号任务目录，例如 `task-1@Sstc@act4@privileged-suite-generation`。启动输出中的 `run_root` 是运行根目录，`configuration.workspace` 是实际任务目录。配置快照 `.ucagent/act4-run.yaml`、进度和输出均在任务目录内。恢复时使用同一配置；修改目标、来源、策略或限制时换新工作区，
不要编辑旧运行的证据来强行续跑。配置中选择分支只代表版本选择策略，实际提交由资源阶段固定并记录；
若要跨运行复现同一版本，请把 `act4_ref`、`manual_ref` 改为记录的提交 SHA。

恢复生成审查时，`act4-inputs/` 中同一文件无论作为资产还是参考资料，都按导入时记录的权限核对；运行时的只读保护不算源码变化。内容或可执行位不符仍会阻塞，不要用 `chmod` 或修改 `baseline.json` 来通过检查。

复审后重新完成补全计划；每版判据及对应的正式审查保存在 `review/finding-revisions/`。仅当提示缺少归档时，停止运行，从工作区 `.ucagent/history` 选择**原计划通过时**的完整 Git 提交 ID，并使用已安装 ACT4 的 Python 在插件源码目录执行 `python scripts/restore_finding_revision.py <工作区> <工作区相对审查目录> <历史提交ID> <冻结计划摘要>`。脚本核对原审查、逐项判据和冻结命令，不改阶段状态或签发验证收据。材料不匹配时不要删除冻结记录；找回匹配备份或另起工作区。

## 网页监看

`act4-run` 默认启动**当前任务的 UCAgent 网页面板**，用于查看阶段列表、当前阶段及执行输出。它不需要 [Master](../../../../docs/content/02_usage/07_web_master.md)，不会自动打开浏览器，也不会切换外层 AI 的对话界面。

在本次启动日志找到包含 `"name": "cmd"` 和 `"state": "ready"` 的记录，用浏览器打开其中的 `endpoint.url`。启动参数 `--export-cmd-api 127.0.0.1:0` 中的 `0` 让系统分配空闲端口；每次启动或恢复都以实际地址为准。关闭网页不会停止任务，任务进程退出后网页也随之关闭。

下图截自一次 `I` 套件的启动日志。用它对照字段位置，实际打开的是**本轮**日志中的地址。

![启动日志：cmd 服务状态为 ready，网页地址在 endpoint.url](images/dashboard-ready.png)

例如服务器日志给出 `http://127.0.0.1:43125`，就在**自己的电脑**运行 `ssh -N -L 127.0.0.1:8765:127.0.0.1:43125 用户@服务器`，然后打开 `http://127.0.0.1:8765/`。把 `43125` 换成实际端口。

面板也是控制接口，不是只读页面；默认没有密码，只绑定回环地址，不要将其公开。若运行主机有不受信任的本地用户，使用 `act4-run <run.yaml> --no-dashboard` 禁用面板，改用下方的只读状态命令。此选项仅影响本次启动，不改变工作区的恢复配置。

## 读取运行进度

将 YAML 指定的运行根目录或实际编号任务目录传给只读命令，例如 `act4-status output/act4-Sstc`。返回的 `workspace` 指向实际任务目录。同一入口也可用 `python -m ucagent_act4.run_status <workspace>` 调用。香山工作区不使用该命令。

下图是对已完成的影子栈工作区执行 `act4-status` 后的终端输出节选。`process: stopped` 和 `all_completed: true` 表示任务正常结束；`17/17` 是阶段进度。测试实际跑了多少、是否通过，要查最终报告及验证记录。

![影子栈状态查询：process 为 stopped，17 个阶段全部完成](images/completed-status.png)

| 想确认什么 | 查看哪些字段 |
| --- | --- |
| 服务在线是否代表模型在干活？ | 不代表。网页及 `activity` 分开显示 `service`、模型操作 `loop`、在途 `check`、最近操作或工具活动时间 `last_activity_at`（Unix 秒）及 `next_action`。检查在途时等待，不重复提交；模型失败且 `reason=rate_limited` 时先确认模型可用，在原实例提交一次 `loop`。缺少活动快照表示未知，不用静默时长判断故障，不自动重启。关闭网页监看不影响命令行状态。 |
| 是否还在运行、到了哪一步？ | `process` 来自启动器锁，`unknown` 表示缺少锁记录。`completed` / `total` 是已完成阶段数和总数，`stage` 是当前阶段。若 `process` 为 `stopped`，用 `all_completed` 区分正常完成和中断。 |
| 服务在线但队列不再推进？ | `attention_reason` 只提示仍在线、未完成且没有在途检查的任务。`loop_failed`、`loop_cancelled` 表示模型操作失败或取消；`loop=succeeded` 仅表示操作已结束，当前阶段未完成时，若本阶段最后一次正式检查失败则为 `validation_failed`，否则为 `loop_incomplete`。核对 `last_validation` 和日志再决定如何恢复。`null` 不代表通过。 |
| 当前检查要求做什么？ | `last_validation` 读取 `.ucagent/last_validation.json` 中最近一次正式 `Check` 或 `Complete`；尚无记录（或所用核心不输出此文件）时为 `null`，不代表通过。`current_blocker` 仅显示与当前阶段匹配的失败诊断；详情查运行日志。 |
| 为什么审查阶段编号一直没变？ | `review_audit` 和 `review_repair` 分批审查。出现 `review_progress` 时，`fresh` 为本阶段新审数，`reused` 为复用数，`remaining` 为待审数。比较相邻两次查询可看出批次进展。 |
| 发现的问题修完了吗？ | `finding_outcome.fixed` 为已修复数量，`local_pending` 和 `external_pending` 列出待办 ID。取得终审记录前 `finding_outcome` 为 `null`。 |
| 哪个配置跑过测试和覆盖率？ | `configs` 按配置记录适用源码数、完整签名链和 runner 摘要。`native_tests_passed` 是经原生构建、运行及日志核实的通过数，缺失表示未知。`native_coverage.status` 为 `measured` 时，`groups_by_database` 给出对应数据库的实测结果。`reported_sail_coverage` 单独记录报告中的声明。 |

## 配置项

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 固定整数 `1` |
| `suite` | [目录](test-suites.md)中的精确 Test Suite 标识 |
| `workflow` | `privileged-suite-generation` 或 `unprivileged-suite-generation`，按是否需要 trap/状态序列选择 |
| `workspace` | 独立运行根目录，相对路径以 YAML 所在目录为基准。重复运行时复用已绑定的编号任务 |
| `output` | 编号任务目录内的结果目录，默认 `act4_assets`，不能覆盖源码或配置目录 |
| `target_context` | 用户的范围、目标及假设；独立 ISA 计划原样保留 |
| `upstream` | `act4_root` / `manual_root`、`act4_ref` / `manual_ref`、`cache_root`；非默认的来源或缓存相对路径以 YAML 所在目录为基准 |
| `defaults` | suite 资产默认 `mode: improve`、`source: upstream`、`on_missing: generate`；不覆盖共享输入保护 |
| `assets` | 九类资产的覆盖配置，未写类别继承默认值 |
| `limits` | `stalled_rounds`：连续无进展轮数（默认 3，范围 1–100）；`experiments`：本轮实验次数（默认 6，范围 1–50）；`experiment_seconds`：本轮实验累计秒数（默认 1800，范围 1–3600） |
| `accepted_partial_findings` | 默认 `[]`。只在操作方有意按指定 F-ID 部分交付时填写（如 `[F8]`），不豁免证据要求、不把缺项计为修复；不要把跨运行的同编号当作同一问题。 |
| `runtime` | `use_skill` 为布尔值（默认 `false`）；`mcp_port: -1` 自动选择端口（默认），也可指定 1–65535 |

填写 `assets` 时，从[九类资产对照表](generation.md#5-九类资产的按需补全)选择配置键。只需写出要覆盖的类别和字段。
未知键、无效目标和含糊策略会报错，不悄悄忽略。显式来源目录必须和工作区分离，不允许软链接路径。
`upstream` 指定的是干净的固定源码仓库；要使用上次未提交的修改，使用该类别的 `source: local`。

## 按类别选择

把完整配置的 `assets: {}` 替换为例如：

```yaml
assets:
  testplan:
    mode: regenerate
  coverpoints:
    mode: improve
    source: local
    path: /absolute/previous-run
  tests:
    mode: improve
    source: local
    path: /absolute/another-run/act4_assets
    on_missing: generate
```

- `repair_only`：Norm Rules、UDB/Params、RVVI、RVMODEL Macros、Sail 五类共享输入始终使用此策略。默认不改；仅允许对明确缺陷做可复现的修复。上游找不到默认 `on_missing: report`，显式本地来源默认 `error`，也可显式选择 `report`。不能用全局 regenerate 或缺项回退为其生成新内容。suite 自身的规则/参数映射不等于修改规则或参数定义。
- `improve`：对于 testplan、CTP、coverpoints、tests，在选定来源上检查、补缺或修复；原内容正确时可以完全不改，最终补丁可以为空。
- `regenerate`：从 ISA 重新设计这一类别，不读取该类别既有测试设计；不填写 `source/path/on_missing`。
  ISA、公共框架 API 和其他类别不是应被忘掉的内容，必须继续核对依赖及一致性。
- `source: local`：`path` 指向已存在的目录，相对路径以 YAML 所在目录为基准。agent 在该目录内定位对应 suite 和类别的原生源码。
  默认找不到即报错；只有显式 `on_missing: generate` 才转为新生成，不能静默改成上游来源。
- 本地目录可包含源码或补丁。只有 patch 时必须有确切基线，且与选定上游提交一致；在隔离副本
  验证应用补丁后，只导入所选类别的源文件。原目录不改；ELF/bin 不能替代可编辑源资产。
- 同一公共文件可以属于多类，但必须选择相同来源、兼容策略；两个类别要求冲突时先解决，不以覆盖顺序决定语义。

输出的策略表记录用户**要求怎样处理**，九类 checklist 记录**实际怎样处理**及验证状态。
二者不可混同：请求 improve 不等于一定修复，重生成也不能被报告为复用。

## 执行和验收边界

先只读 ISA 形成独立计划，再定位、冻结和导入已有资产；随后执行基线审查、增量/重新生成和复验。
保留独立计划与既有资产的差异、缺陷及处理理由，而不要求所有缺口都被描述成“已有资产有 bug”。
商业工具可选；未验证、未完成或证据不足必须保留具体原因和下一步，不能宣称九类资产全部正确。
阶段中的审查可记录部分成果，但最终成功仍要求所有适用的必需生成和验证门禁通过。

源文件归属和规范语义仍需 AI 的有来源判断；checker 保证选择、哈希、引用、前后验证和补丁一致，
不能自动证明 ISA 语义绝对正确。本插件不提供操作系统沙箱，也无法抹除模型先验知识；
外层 agent 和 shell 同样必须遵守来源边界。

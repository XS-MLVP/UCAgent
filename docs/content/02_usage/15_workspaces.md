
# 任务工作区

用 `ucagent run SOURCE` 创建 Single 或 Multi 任务，用 `ucagent resume TASK` 重启已停止的任务。两者均可用 `--root` 指定管理根。管理根还可容纳 Global 会话。命令行相对路径按启动目录解析。

Single 和 Super 任务统一由 Master 管理。自定义 YAML 可以声明 `applications: []` 并直接定义阶段。运行 `ucagent run ./Calculator --config mini.yaml --root output`，首次创建的任务把输入放入 `output/task-1@Calculator@ucagent@yaml/Calculator/`。按项目根目录组织输入的工作流可用 `--prepare '{"project_layout":true}'` 将来源目录内容放在任务根目录。每次 run 新建任务，使用 `ucagent resume task-1 --root output` 保留任务编号并启动新执行。

```text
workspace/
  .ucagent/master_db/
  global/.ucagent/
  task-1@Adder@toffee-ut@ut/
    .ucagent/
    Adder/
    ut_project/
  task-2@AAA@toffee-ut@ut@CCC/
    .ucagent/
    ut_project/
```

每个任务独立持有执行锁，分别保存输入、检查点和工作流产物。Global 在 `global/.ucagent/global.json` 保存身份，会话也在该目录。Single 和 Super 在各自的 `.ucagent/workspace.json` 保存身份。同根仅一个 Master 写库。CLI 和 `attach` 识别已有身份的 `global/` 时会使用它所属的管理根。仅凭目录名不会切换项目。先提交任务或打开 Global，再在同根运行 `make as_master`，会为已有 Master 开放 Web 入口。关闭 Global 后任务和 Web 入口仍可使用。

工作区身份文件记录目录用途。编排目录使用 `kind=global`，来源根保存在 `launch.workspace_roots`。任务目录使用 `kind=workflow`，并记录 `agent_mode=single` 或 `multi`。

Single 和 Super 共用管理根下的任务编号序列。默认从 `task-1` 开始，不补零，之后依次为 `task-2`、`task-20`、`task-1020` 等。目录格式为 `task-<序号>@<DUT>@<应用ID>@<工作流>[@<任务名>]`，`@` 分隔字段，因此 `toffee-ut` 等名称中的连字符保持原样。Web、TUI 和文件系统均显示同一个完整目录名，API 和 Global 命令使用 `task-N`。

用 `WORKSPACE` 指定管理根。每次 `make test_Adder` 都会新建一个任务，自动准备输入并启动。用 Make 续跑时，把 `CWD` 指向已有任务的完整目录。

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace TASK_NAME=Adder
```

仓库中有多个 Adder，上例通过 `SRC` 选择 `examples/Adder`。Global 默认使用 `./Adder`。即使只有一个同名模块，嵌套目录也要指定路径。可使用 `make global GLOBAL_DUT=Adder GLOBAL_SOURCE=examples/Adder GLOBAL_TASK_WORKFLOW=toffee-ut:ut GLOBAL_TASK_NAME=Adder` 或 `ucagent run examples/Adder --multi --app toffee-ut:ut --name Adder --ui tui`。任务名允许 1–80 个英文字母、数字、下划线或连字符，不能是纯数字或带 `task-` 前缀。`--output` 只选择工作流产物目录。

同根任务都进入 Master 队列。直接提交不创建 Global 会话，也不消耗 Global 的请求预算。

续跑示例为 `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--ui tui --loop'`。按实际输出替换完整任务路径。省略模式、应用和配置文件时按任务记录解析。作为输入复制的 `config.yaml` 仍是数据。用 `--config` 显式指定的相对路径按启动目录解析。只有主动指定 `CFG` 或 `APPLICATION` 才会通过 Make 传入相应选择。Single 按需重传后端、输出选项、交互界面、循环、服务和临时覆盖。Super 继承上次有效运行设置，按需指定本次界面和可调参数。已完成的 Super 须在 `ARGS` 中指定起始阶段，例如 `--from-stage 0`。回退指令只对本次执行生效。

指南目录由 `guide_doc.path` 指定，必须是任务内且位于 `.ucagent` 之外的相对目录，不能包含 `..`。启用嵌入工具时，指南检索使用同一目录。关闭 `guide_doc.enable` 后不复制或索引指南。启动前请移走缓存内的符号链接和硬链接，避免影响其他文件。

刷新复制的指南和技能前，先停止任务，把 `CWD` 设为编号任务目录，再运行 `make refresh_Adder CWD="$CWD"`，将 Adder 换成实际 DUT 名。刷新会校验任务身份、独占访问和 `.ucagent/copied_assets.json` 中记录的文件摘要。已修改或未登记的文件会阻止刷新，请先将它们备份到缓存目录外。命令自动使用记录的指南目录，显式传入的 `GUIDE_DOC_CACHE` 必须与记录一致。续跑任务时会重新安装资源。

新建前运行 `ucagent plan examples/Adder --app toffee-ut:ut --multi`，检查后端、输出目录、Skill 开关、来源摘要、准备参数和配额。续跑前运行 `ucagent plan --path workspace/task-1@Adder@toffee-ut@ut --dut Adder --ui tui --no-loop`，核对任务、模式和本次选项。预览不分配编号、不启动服务。`ucagent config explain` 只显示配置和来源。提交时会检查启动条件，派发前会复核输入与配置。

新建任务时，位置参数 `SOURCE` 指定 DUT 来源。也可用 `resume --path TASK_DIR` 直接打开已有任务目录，启动时会校验任务身份。

```bash
ucagent run examples/Adder --app toffee-ut:ut --name smoke --ui tui --mcp full
ucagent run examples/Adder --app toffee-ut:ut --multi --ui tui
ucagent resume --path workspace/task-1@Adder@toffee-ut@ut@smoke --dut Adder --app toffee-ut:ut --ui tui --mcp full
```

Master 分配任务编号，调用工作流的准备钩子。准备成功后，任务以同一个执行编号自动排队运行。CLI、Web 和 Global 可查询同一记录。重试准备和续跑都保留任务编号，分配新的执行编号。Super 管理 Sub 的工作目录。

## 配置、输入与日志

在框架、工作流和个人设置之上，Single 和 Super 依次应用受管默认值、选定的任务文件、任务目录的 `.ucagent/setting.yaml`、配置档显式字段和本次请求。在工作区 `.ucagent/setting.yaml` 中，`plugin.search_paths` 的相对路径从该文件所在的 `.ucagent/` 目录解析。默认工作区在配置发现前确定，因此不再意外读取启动目录中另一个工作区的 `.ucagent/setting.yaml`。工作流中的 `{WORKSPACE}` 始终指向实际执行目录，`{OUT}` 指向该工作流的产物目录。

通过 Global 提交时，执行 `make global GLOBAL_BACKEND=opencode`，再输入“对 examples/Adder 进行 ToffeeUT 验证”；管理根自动创建，StartWorkflowTask 自动从源码准备每个任务，无需手动复制 DUT。默认搜索管理根和首次启动目录，非空 `management.workspace_roots` 可替换额外来源根。相对源码路径在这些根下查找，有多个匹配时需指定绝对路径。Global 重新打开时会复用已保存的来源根。同根 Master 先启动时，未设置额外来源根的 Global 沿用它的配置。Global 可显式缩小范围。Web 文件浏览器新增的目录不会扩大已配置的 Global 来源范围。需要扩大范围时，在管理根的 `.ucagent/setting.yaml` 配置 `management.workspace_roots` 并重启 Master。先检查该配置是否覆盖 `make test_multi_Adder` 使用的 `SRC/Adder`。

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` 将 JSON 对象传入首个 Super 的准备流程。请使用所选工作流支持的键和值。直接使用 CLI 时可传 `--prepare`。

自动发现跳过其他任务工作区。准备输入时默认排除工作区日志和受管输出树，但显式选择已有业务工作区作为来源时，会保留该来源中的业务产物。例如已有 Toffee 工程中的 `results/` 和 `dut/` 会一起复制。要从头验证，请选择原始 DUT 目录或不含旧运行与编译包的输入副本。

`--log`、`--log-file` 或 `--msg-file` 启用文本日志。Single 默认写入任务目录下的 `log/ucagent-log.log` 和 `log/ucagent-msg.log`。Global 和 Web Master 分别使用管理根下的 `log/global/` 和 `log/master/`。显式指定的相对日志路径按启动工作区解析，绝对路径按原值使用。

## 从 Web 创建、打开和恢复

同一系统用户可用 `make as_master WORKSPACE=workspace` 为已有管理根打开 Web。首次启动时会按需创建后台 Master。通过 **Launch** 选择来源并新建任务，详见 [Web Master](07_web_master.md)。

在 **Tasks** 查看或连接已有执行。恢复时保留目录和编号（`workspace_id` 与 `task_id` 相同），每次执行使用独立的 `client_id`。关闭浏览器不影响任务。重启 Master 后可查看之前的进度和历史，支持续跑的工作流可从详情进入 **Launch → Resume Task** 确认续跑。本地 CLI 和 Web Single 的连接信息、阶段快照、事件及留存文件保存在当前用户的 `~/.ucagent/executions/`。

CLI 恢复时默认继承原工作流。Single UT 任务可显式选择 `toffee-ut:adopt`、`toffee-ut:review` 或 `toffee-ut:fix`，原工作流保持不变。准备失败时，在 Launch 中选择该任务并点击 **Retry preparation**。无任务编号的纯框架工作区仍从原 CLI 入口启动。Global 会话从终端打开。

不同管理根独立编号。继续使用当前任务时，请用原管理根重启 Master。

## 从命令行管理任务

`ucagent tasks --root workspace` 按任务显示编号、当前执行编号、状态、DUT、工作流和可用操作。将 `workspace` 换成实际管理根，先核对任务编号。查询和操作都连接该根的 Master，必要时会启动本地管理服务。

| 操作 | 命令 | 结果 |
| --- | --- | --- |
| 暂停 | `ucagent pause task-1 --root workspace` | 请求在安全边界暂停，进程继续存在。 |
| 继续 | `ucagent continue task-1 --root workspace` | 在当前执行中运行模型循环。 |
| 重启任务 | `ucagent resume task-1 --root workspace` | 在原工作区重启已退出的 Single 或 Super 任务。已完成 Super 须[指定阶段](00_lifecycle.md#super-resume)。 |
| 停止 | `ucagent stop task-1 --root workspace` | 结束本次执行，保留工作区、历史和进度。 |
| 撤销排队 | `ucagent cancel task-1 --root workspace` | 仅撤销仍在等待的提交。撤销续跑会恢复前一次执行。 |
| 永久删除 | `ucagent delete task-1 --root workspace` | 核对执行编号和目录后输入 `y` 确认。脚本须显式加 `--yes`。 |

## 清理工作区与开发缓存

在源码仓库根目录运行 Make 命令，默认管理根为 `workspace/`。默认解释器为 `python3`，可以用 `PYTHON` 指定。请先激活安装了运行依赖的环境，以便删除受管任务。整根清理和开发缓存清理只需 GNU Make 和 Python 3.11+（Linux 或 WSL）。可用 `make -n clean WORKSPACE=workspace_B` 预览命令和目标路径。

| 命令 | 删除范围 |
| --- | --- |
| `make clean` | 删除整个 `workspace/`，然后清理仓库开发缓存和构建产物。 |
| `make clean WORKSPACE=workspace_B` | 删除 `workspace_B/`，然后清理仓库开发缓存和构建产物。 |
| `make clean_task-2` | 永久删除编号为 `task-2` 的 Single 或 Super 任务、目录和执行历史。 |
| `make clean_task-2@AAA@toffee-ut@ut@CCC` | 仅在完整目录名匹配时删除。 |
| `make clean_cache` | 仅清理仓库开发缓存和构建产物。 |
| `ucagent clean-workspace PATH` | 删除指定的已停止工作区，必须提供路径。 |

`make clean` 无需确认，会删除管理根内的 Master 数据、Global、全部任务、输入和日志。请先停止所有控制器。工作区被占用时默认拒绝清理。在 Make 命令行显式传入 `FORCE=1` 会跳过整根清理的锁检查，可能导致运行中任务丢失数据。工作区删除失败时不会清理缓存。

单任务清理只接受编号或完整任务目录名。比如 `make clean_task-2 WORKSPACE=workspace_B` 只查找 `workspace_B/` 直属的 `task-2@…`，不会匹配 `task-20@…`。要同时核对 DUT 和工作流，可用 `make clean_task-2@Adder@formal@formal WORKSPACE=workspace_B`。如果任务带有自定义名称，完整目录名还要包含最后的 `@任务名`。

**单任务清理无需二次确认。** `make clean_task-1` 与 `ucagent delete task-1 --root workspace --yes` 对受管任务执行相同操作。Master 删除该任务的工作区、结果、所有执行记录、历史副本、日志及关联注册。任务编号不会复用。同级任务、独立的 Global 记录和外部 DUT 原件保留。没有管理数据库的独立目录只做目录清理。

同号目录不唯一、目录身份不符、任务仍在运行或有其他任务依赖其文件时会拒绝删除。`FORCE=1` 不能绕过单任务的运行锁。清理中断时按提示修复后重试同一命令。

`ucagent clean-workspace` 选中受管任务时也会请求确认并交给 Master 删除。其他工作区按目录检查运行锁和身份，非空目标须有真实的 `.ucagent/` 目录。嵌套的独立 Single 或 Multi 工作区需先单独清理，所属的 Super 任务可以随管理根删除。此命令保留开发缓存。

直接清理目录时，目标已不存在则正常返回。受管任务需有可核对的任务记录。命令拒绝文件系统根、用户主目录、仓库根和包含符号链接的目标路径。目标内部的符号链接随目录删除，链接指向的外部位置不受影响。

Make 和 `clean-workspace` 删除工作区前会检查目录权限。若提示目录受保护，请确认任务已退出，恢复提示路径原有的权限后重试。`FORCE=1` 不会跳过这项检查。

`make clean_cache` 和 `make clean` 的缓存清理步骤会列出删除路径及总数。

| 范围 | 清理内容 |
| --- | --- |
| 仓库根目录，以及 `ucagent/`、`tests/`、`examples/` 下各级目录 | `__pycache__/`、`.pytest_cache/`、`.mypy_cache/`、`.ruff_cache/`、`*.pyc`、`*.pyo` |
| 仓库根目录和 `ucagent/applications/` 下含 `ucagent-plugin.toml` 的应用根目录 | `build/`、`dist/`、`*.egg-info/`、`htmlcov/`、`.coverage`、`.coverage.*`、`coverage.xml` |
| 仓库根目录 | `site/` |
| 上述应用的 `src/` | `*.egg-info/` |

缓存扫描跳过工作区、虚拟环境、嵌套 Git 仓库、符号链接以及 `output/`、`log/`。构建目录中含工作区、虚拟环境或 Git 仓库时，整个目录保留。版本文件 `ucagent/_version.py` 会保留。

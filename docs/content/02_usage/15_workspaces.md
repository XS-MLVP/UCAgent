
# 任务工作区

Master 和 Global 使用同一管理根。创建 Single 时传管理根和 `--source`，恢复时传具体的任务目录。Super 在 Master 分配的任务目录执行。相对路径默认按启动目录解析。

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

每个任务独立持有执行锁，分别保存输入、检查点和工作流产物。Global 在 `global/.ucagent/global.json` 保存身份，会话也在该目录。Single 和 Super 在各自的 `.ucagent/workspace.json` 保存身份。同根仅一个 Master 写库。先启动 Master，Global 退出后仍可使用 Web。先启动 Global 时按需创建本地 Master，随后执行 `make as_master` 会显示已有服务地址。请使用新工作区开始运行。

Single 和 Super 共用管理根下的任务编号序列。默认从 `task-1` 开始，不补零，之后依次为 `task-2`、`task-20`、`task-1020` 等。目录格式为 `task-<序号>@<DUT>@<应用ID>@<工作流>[@<任务名>]`，`@` 分隔字段，因此 `toffee-ut` 等名称中的连字符保持原样。Web、TUI 和文件系统均显示同一个完整目录名，API 和 Global 命令使用 `task-N`。

Make 各入口统一用 `WORKSPACE` 指定管理根。`init_Adder` 分配任务编号并准备输入，`test_Adder` 一次完成准备和启动。每次 `test_Adder` 都会新建任务。恢复时把 `CWD` 指向现有的完整任务目录，并重新提供需要的启动选项。

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace TASK_NAME=Adder
```

仓库中有多个 Adder，上例通过 `SRC` 选择 `examples/Adder`。当源码唯一时，也可使用 `make multi MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut MULTI_TASK_NAME=Adder` 或 `ucagent workspace Adder --agent-mode multi --application toffee-ut:ut --task-name Adder --tui`。任务名允许 1–80 个英文字母、数字、下划线或连字符，不能是纯数字或带 `task-` 前缀。`--output` 只选择工作流产物目录。

Master 自动发现管理根直接子目录中独立启动的 Single。Global 可以查看它们，并按用户明确指令进行控制。它们保持独立，不参与 Super 调度与验收。

恢复 Single 时运行 `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--tui --loop'`，并按需传入原先的 `DUT`、`APPLICATION`、`CFG`、`OUTPUT` 和 `BACKEND`。该命令使用当前 Make 变量，不读取 Web 启动记录。`init_Adder` 只准备一个新编号任务，不会覆盖其他任务的输入。

新建 Single 时，位置参数指定管理根，`--source` 指定 DUT 来源；若管理根下已有与 DUT 同名的目录，可省略 `--source` 并直接使用该目录。恢复时，位置参数指定已有任务目录，不再提供来源。Make 的 `test_*` 和 `init_*` 分别调用同一 CLI 的启动与 `--prepare-only` 路径。

```bash
ucagent workspace Adder --source examples/Adder --application toffee-ut:ut --task-name smoke --tui --mcp-server
ucagent workspace Adder --source examples/Adder --application toffee-ut:ut --prepare-only
ucagent workspace Adder --source examples/Adder --application toffee-ut:ut --agent-mode multi --tui
ucagent workspace/task-1@Adder@toffee-ut@ut@smoke Adder --application toffee-ut:ut --tui --mcp-server
```

编号与目录名由共享分配器生成。Single 与 Super 都使用运行层的任务准备服务声明身份并执行工作流准备钩子。CLI 同步等待准备完成，Web 和 Global 把准备交给 Master 队列。Sub 的共享或独立执行目录仍由所属 Super 管理，不占管理根的顶层任务编号。

## 配置、输入与日志

Single 和 Super 先读取管理根的 `.ucagent/setting.yaml`，再依次应用任务目录的 `.ucagent/setting.yaml`、显式 `--config` 和 CLI 覆盖。工作区设置中的相对 `plugin.search_paths` 以声明它的管理根或任务目录为基准。默认工作区在配置发现前确定，因此不再意外读取启动目录中另一个工作区的 `.ucagent/setting.yaml`。工作流中的 `{WORKSPACE}` 始终指向实际执行目录，`{OUT}` 指向该工作流的产物目录。

single 使用已准备的输入。multi 将原始源码与工作区存储分开：执行 `make multi MULTI_BACKEND=opencode`，再输入“对 examples/Adder 进行 ToffeeUT 验证”；管理根自动创建，StartSuper 自动从源码准备每个任务，无需手动复制 DUT。默认搜索管理根和首次启动目录，非空 `multi.global.policy.workspace_roots` 可替换额外来源根。相对源码路径在这些根下查找，有多个匹配时需指定绝对路径。解析后的来源根会保存，供 CLI/Web 再次打开使用。同根 Master 先启动时，未设置额外来源根的 Global 沿用它的配置。Global 可显式缩小范围。需要扩大范围时，在管理根的 `.ucagent/setting.yaml` 配置 `multi.global.policy.workspace_roots` 并重启 Master。先检查该配置是否覆盖 `make test_multi_Adder` 使用的 `SRC/Adder`。

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` 将 JSON 对象传入首个 Super 的准备流程。请使用所选工作流支持的键和值。直接使用 CLI 时可传 `--prepare-options`。

自动发现跳过其他任务工作区。准备输入时默认排除工作区日志和受管输出树，但显式选择已有业务工作区作为来源时，会保留该来源中的业务产物。例如已有 Toffee 工程中的 `results/` 和 `dut/` 会一起复制。要从头验证，请选择原始 DUT 目录或不含旧运行与编译包的输入副本。

`--log`、`--log-file` 或 `--msg-file` 启用文本日志。Single 默认写入任务目录下的 `log/ucagent-log.log` 和 `log/ucagent-msg.log`。Global 和 Web Master 分别使用管理根下的 `log/global/` 和 `log/master/`。显式指定的相对日志路径按启动工作区解析，绝对路径按原值使用。

## 从 Web 创建、打开和恢复

用同一系统用户从同一管理根启动 Master 和任务。未指定路径时，`make as_master` 默认使用启动目录下的 `workspace/`。Master 自动发现直接子目录中已执行的编号 Single。Global 创建的 Super 由同一 Master 管理。**Launch** 选择的是输入来源，提交后分配新的任务目录。详见 [Web Master](07_web_master.md)。

在 **Tasks** 查看或连接已有执行。恢复时保留目录和编号（`workspace_id` 与 `task_id` 相同），每次执行使用独立的 `client_id`。关闭浏览器不影响任务。重启 Master 后可查看之前的进度和历史，支持续跑的工作流可从详情恢复。本地 CLI 和 Web Single 的连接信息、阶段快照、事件及留存文件保存在当前用户的 `~/.ucagent/executions/`。

CLI 恢复时默认继承原工作流。Single UT 任务可显式选择 `toffee-ut:adopt`、`toffee-ut:review` 或 `toffee-ut:fix`，原工作流保持不变。缺少准备成功标记时需重新准备。无任务编号的纯框架工作区仍从原 CLI 入口启动。Global 控制器使用 CLI 或 TUI。

不同管理根独立编号。继续使用当前任务时，请用原管理根重启 Master。

## 从旧版项目工作区升级 {#workspace-migration}

升级前请备份整个旧管理根。Master 不导入旧的 JSON 管理记录，也不会自动迁移 **Projects** 中登记的项目。要继续旧任务，请用原版本打开原工作区。要在新版重新验证，请选择新的管理根，用 `--source` 指定原始 DUT 目录。

| 原来的用法 | 现在怎么做 |
| --- | --- |
| `make as_master_persist PATH_PERSISTENT=…` | `make as_master WORKSPACE=workspace_B`。CLI 的 `--as-master-persist` 仍可指定管理根。 |
| `make multi MULTI_WORKSPACE=…` | `make multi WORKSPACE=workspace_B`。要在同一 Master 中查看任务，两条命令使用同一个根目录。 |
| 重跑 `make test_Adder` 继续原任务 | `test_Adder` 每次都新建任务。续跑用 `make continue_Adder CWD='workspace_B/task-1@Adder@toffee-ut@ut' ARGS='--tui --loop'`，换成实际任务目录。 |
| `make clean_Adder` 或 `make clean_formal` | 按编号清理单个已停止的任务，例如 `make clean_task-2 WORKSPACE=workspace_B`。先核对目录名，同一 DUT 可以有多个任务。 |
| `ucagent clean-project --workspace …` | `ucagent clean-workspace --workspace <目录>`。删除范围和限制见下节。 |

使用脚本管理任务时，参见 [Master HTTP 接口迁移对照](07_web_master.md#master-api-migration)。

## 清理工作区与开发缓存

在源码仓库根目录运行 Make 命令，默认管理根为 `workspace/`。清理只需要 GNU Make 和 Python 3.11+（Linux 或 WSL），无需安装 UCAgent 的运行依赖。默认使用 `python3`，可用 `PYTHON` 指定解释器。用 `make -n clean WORKSPACE=workspace_B` 可预览命令和目标路径。

| 命令 | 删除范围 |
| --- | --- |
| `make clean` | 删除整个 `workspace/`，然后清理仓库开发缓存和构建产物。 |
| `make clean WORKSPACE=workspace_B` | 删除 `workspace_B/`，然后清理仓库开发缓存和构建产物。 |
| `make clean_task-2` | 删除编号为 `task-2` 的 Single 或 Super 任务目录。 |
| `make clean_task-2@AAA@toffee-ut@ut@CCC` | 仅在完整目录名匹配时删除。 |
| `make clean_cache` | 仅清理仓库开发缓存和构建产物。 |
| `ucagent clean-workspace --workspace <目录>` | 仅删除指定的已停止工作区。可在仓库外运行，默认目标为当前目录下的 `workspace/`。 |

`make clean` 无需确认，会删除管理根内的 Master 数据、Global、全部任务、输入和日志。请先停止所有控制器。工作区被占用时默认拒绝清理。在 Make 命令行显式传入 `FORCE=1` 会跳过整根清理的锁检查，可能导致运行中任务丢失数据。工作区删除失败时不会清理缓存。

单任务清理只接受编号或完整任务目录名。比如 `make clean_task-2 WORKSPACE=workspace_B` 只查找 `workspace_B/` 直属的 `task-2@…`，不会匹配 `task-20@…`。要同时核对 DUT 和工作流，可用 `make clean_task-2@Adder@formal@formal WORKSPACE=workspace_B`。如果任务带有自定义名称，完整目录名还要包含最后的 `@任务名`。

同一编号对应多个目录、目录名不规范、已有工作区身份与目录不符或任务被占用时，单任务清理会失败。即使传入 `FORCE=1` 也会检查运行锁。请用 `WORKSPACE` 选择管理根，显式传入 `MULTI_WORKSPACE`、`CWD` 或 `FORMAL_CWD` 会报错。同级目录和外部历史副本保留，历史中引用的目录内文件将不可用。

`ucagent clean-workspace` 校验运行锁和已有的工作区身份。非空目标必须有真实的 `.ucagent/` 目录。嵌套的独立 Single 或 Multi 工作区需先单独清理，所属的 Super 任务可以随管理根删除。此命令不清理仓库缓存。

工作区清理会删除目标目录本身，目标不存在时正常返回。命令拒绝文件系统根、用户主目录、仓库根以及包含符号链接的目标路径。目标内部的符号链接随目录删除，其指向的位置不受影响。工作区外的 DUT 源码（例如 `examples/Adder`）会保留。

Make 和 `clean-workspace` 删除工作区前会检查目录权限。若提示目录受保护，请确认任务已退出，恢复提示路径原有的权限后重试。`FORCE=1` 不会跳过这项检查。

`make clean_cache` 和 `make clean` 的缓存清理步骤会列出删除路径及总数。

| 范围 | 清理内容 |
| --- | --- |
| 仓库根目录，以及 `ucagent/`、`tests/`、`examples/` 下各级目录 | `__pycache__/`、`.pytest_cache/`、`.mypy_cache/`、`.ruff_cache/`、`*.pyc`、`*.pyo` |
| 仓库根目录和 `ucagent/applications/` 下含 `ucagent-plugin.toml` 的应用根目录 | `build/`、`dist/`、`*.egg-info/`、`htmlcov/`、`.coverage`、`.coverage.*`、`coverage.xml` |
| 仓库根目录 | `site/` |
| 上述应用的 `src/` | `*.egg-info/` |

缓存扫描跳过工作区、虚拟环境、嵌套 Git 仓库、符号链接以及 `output/`、`log/`。构建目录中含工作区、虚拟环境或 Git 仓库时，整个目录保留。版本文件 `ucagent/_version.py` 会保留。


# 项目工作区

同一管理根同时保存 Global、Single 和 Multi 任务。Master 和 Global 的 workspace 参数指向管理根，Single 与 Super 的 workspace 参数指向各自任务目录。相对路径默认按启动目录解析。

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

每个任务独立持有执行锁，分别保存输入、检查点和工作流产物。Global 在 `global/.ucagent/global.json` 保存身份，会话也在该目录。Single 和 Super 在各自的 `.ucagent/project.json` 保存身份。同根仅一个 Master 写库。先启动 Master，Global 退出后仍可使用 Web。先启动 Global 时按需创建本地 Master，随后执行 `make as_master` 会显示已有服务地址。请使用新工作区开始运行。

Single 和 Super 共用管理根下的任务编号序列。默认从 `task-1` 开始，不补零，之后依次为 `task-2`、`task-20`、`task-1020` 等。目录格式为 `task-<序号>@<DUT>@<应用ID>@<工作流>[@<任务名>]`，`@` 分隔字段，因此 `toffee-ut` 等名称中的连字符保持原样。Web、TUI 和文件系统均显示同一个完整目录名，API 和 Global 命令使用 `task-N`。

Make 各入口统一用 `WORKSPACE` 指定管理根。`init_Adder` 分配任务编号并准备输入，`test_Adder` 一次完成准备和启动。每次 `test_Adder` 都会新建任务。恢复时把 `CWD` 指向现有的完整任务目录，并重新提供需要的启动选项。

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace TASK_NAME=Adder
```

仓库中有多个 Adder，上例通过 `SRC` 选择 `examples/Adder`。当源码唯一时，也可使用 `make multi MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut MULTI_TASK_NAME=Adder` 或 `ucagent workspace Adder --agent-mode multi --application toffee-ut:ut --task-name Adder --tui`。任务名允许 1–80 个英文字母、数字、下划线或连字符，不能是纯数字或带 `task-` 前缀。`--output` 只选择工作流产物目录。

Master 自动发现管理根直接子目录中独立启动的 Single。Global 可以查看它们，并按用户明确指令进行控制。它们保持独立，不参与 Super 调度与验收。

Single 与 Super 的任务编号由管理根中的同一序列分配，因此不会因模式切换重复。Web 和 TUI 的任务标题直接采用任务目录名。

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

Single 和 Super 先读取管理根的 `.ucagent/setting.yaml`，再依次应用任务目录的 `.ucagent/setting.yaml`、显式 `--config` 和 CLI 覆盖。工作区设置中的相对 `plugin.search_paths` 以声明它的管理根或任务目录为基准。默认工作区在配置发现前确定，因此不再意外读取启动目录中另一个项目的 `.ucagent/setting.yaml`。工作流中的 `{WORKSPACE}` 始终指向实际执行目录，`{OUT}` 指向该工作流的产物目录。

single 使用已准备的输入。multi 将原始源码与项目存储分开：执行 `make multi MULTI_BACKEND=opencode`，再输入“对 examples/Adder 进行 ToffeeUT 验证”；项目自动创建，StartSuper 自动从源码准备每个任务，无需手动复制 DUT。默认搜索项目根和首次启动目录，非空 `multi.global.policy.workspace_roots` 可替换额外来源根。相对源码路径在这些根下查找，有多个匹配时需指定绝对路径。解析后的来源根会保存，供 CLI/Web 再次打开使用。同根 Master 先启动时，未设置额外来源根的 Global 沿用它的配置。Global 可显式缩小范围。需要扩大范围时，在管理根的 `.ucagent/setting.yaml` 配置 `multi.global.policy.workspace_roots` 并重启 Master。先检查该配置是否覆盖 `make test_multi_Adder` 使用的 `SRC/Adder`。

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` 将 JSON 对象传入首个 Super 的准备流程。请使用所选工作流支持的键和值。直接使用 CLI 时可传 `--prepare-options`。

自动发现跳过其他已声明项目。准备输入时默认排除项目日志和已登记的受管输出树，但显式选择已有业务工作区作为来源时，会保留该来源中的业务产物。例如已有 Toffee 工程中的 `results/` 和 `dut/` 会一起复制。要从头验证，请选择原始 DUT 目录或不含旧运行与编译包的输入副本。

日志开关不变：`--log`、`--log-file` 或 `--msg-file` 启用文本日志。single 默认使用项目 `log/ucagent-log.log` 和 `log/ucagent-msg.log`；Global 使用 `log/global/`，Web Master 控制进程使用 `log/master/`。显式相对日志路径按项目根解析，绝对路径按原值使用。启用日志不会在启动命令所在目录另建日志树。

## 从 Web 创建、打开和恢复

在 Master 的 Launch 页面上传本机 DUT 目录或选择外部目录，配置 Single/Multi 和应用工作流后提交。每次提交创建一个新任务，Single 与 Super 共用管理根下的编号序列。详细参数见 [Web Master 使用指南](07_web_master.md)。

Projects 可登记并恢复准备成功的任务。CLI 恢复时默认继承任务声明的工作流。Single UT 任务可显式选择 `toffee-ut:adopt`、`toffee-ut:review` 或 `toffee-ut:fix`，原工作流保持不变。缺少准备成功标记时需重新从来源准备任务。Global 使用管理根。重新启动已有任务保留目录与 `task_id`，仅更新执行的 `client_id`。前端关闭不影响后台任务。查看任务页可访问阶段进度、Message/Console、文件系统及 Xpra 工具结果。

Projects 只列出已声明的任务、Global 和保留的项目历史。没有任务编号的纯框架工作区（例如 MiniWorkflow 的 `output/`）请从原 CLI 入口运行。

在 Projects 中显式更换配置文件后，Single 和 Global 使用该次执行选定的进度文件。不同进度文件相互独立。若多份配置共用同一个进度文件，Web 以配置的完整路径区分备份，切回原路径可恢复对应进度。同名但位于不同目录的配置分别保存进度。

## 清理项目与开发缓存

在仓库根目录运行，下列命令默认使用 `workspace/`。可传入 `WORKSPACE` 选择其他管理根。

| 命令 | 删除范围 |
| --- | --- |
| `make clean` | 删除整个 `workspace/`，然后清理仓库开发缓存和构建产物。 |
| `make clean WORKSPACE=workspace_B` | 删除 `workspace_B/`，然后清理仓库开发缓存和构建产物。 |
| `make clean_task-2` | 删除编号为 `task-2` 的 Single 或 Super 任务目录。 |
| `make clean_task-2@AAA@toffee-ut@ut@CCC` | 仅在完整目录名匹配时删除。 |
| `make clean_cache` | 仅清理仓库开发缓存和构建产物。 |

这些 Make 目标在 Linux 或 WSL 下直接运行 Bash 命令，无需 Python。请确保系统提供 GNU Make、GNU Coreutils、GNU find 和 `flock`。单独清理带有 `.ucagent/project.json` 的任务还需要 `jq` 校验任务身份。可以用 `make -n clean` 或 `make -n clean_task-2` 预览命令。

`make clean` 无需确认，会删除管理根内的 Master 数据、Global、全部任务、输入和日志。请先停止所有控制器。工作区被占用时默认拒绝清理。在 Make 命令行显式传入 `FORCE=1` 会跳过整根清理的锁检查，可能导致运行中任务丢失数据。工作区删除失败时不会清理缓存。

`make clean_task-2` 按完整编号匹配，同号目录有多个时拒绝清理。一旦提供 `@`，必须填写完整目录名。其他 `make clean_<目录名>` 目标按一级目录名精确匹配。用 `WORKSPACE` 选择管理根，显式传入 `MULTI_WORKSPACE`、`CWD` 或 `FORMAL_CWD` 会报错。单独删除子目录即使传入 `FORCE=1` 也会检查运行锁。同级目录和外部历史副本保留，历史中引用的目录内文件将不可用。

两种工作区删除都把目录本身一并移除，目标不存在时正常返回。命令拒绝文件系统根、用户主目录、仓库根以及包含符号链接的目标路径。目标内部的符号链接随目录删除，其指向的位置不受影响。工作区外的 DUT 源码（例如 `examples/Adder`）会保留。

缓存清理涵盖仓库根的 `.pytest_cache`、`__pycache__`、`UCAgent.egg-info`、`build`、`dist`、`site`，以及 `ucagent/`、`tests/` 源码树内的 Python 缓存。其中的项目和虚拟环境会跳过。仓库根的 `output/` 和 `log/` 会保留。

如果任务通过 `CWD` 或 `FORMAL_CWD` 放在管理根之外，用 `ucagent clean-project --workspace <目录>` 清理。该 CLI 路径相对当前目录解析，并保留运行锁、项目身份和嵌套独立项目检查。

Make 和 `clean-project` 删除文件前会检查目录权限。若提示目录受保护，请确认任务已退出，恢复提示路径原有的权限后重试。`FORCE=1` 不会跳过这项检查。

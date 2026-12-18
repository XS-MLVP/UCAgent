
# 项目工作区

同一管理根可以同时存放独立 Single 项目与 Multi 任务。Master 和 Global 的 workspace 参数指向管理根，Single 的 workspace 参数指向具体任务目录。相对路径默认按启动目录解析。

```text
workspace/
  .ucagent/master_db/
  global/.ucagent/
  Adder/
    .ucagent/
    Adder/
    ut_project/
  FIFO/
  task-000001/
    .ucagent/
    ut_project/
  task-Adder/
    .ucagent/
    ut_project/
```

每个任务独立持有执行锁，分别保存输入、检查点和工作流产物。Global 在 `global/.ucagent/global.json` 保存身份，会话也在该目录。Single 和 Super 在各自的 `.ucagent/project.json` 保存身份。同根仅一个 Master 写库。先启动 Master，Global 退出后仍可使用 Web。先启动 Global 时按需创建本地 Master，随后执行 `make as_master` 会显示已有服务地址。请使用新工作区开始运行。

Make 各入口统一用 `WORKSPACE` 指定管理根。单任务和 Formal 也可用 `CWD`、`FORMAL_CWD` 指定具体目录。下例中 `Adder/` 和 `task-Adder/` 独立保存进度。在不同终端运行各服务。

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace MULTI_TASK_NAME=Adder
```

仓库中有多个 Adder，上例通过 `SRC` 选择 `examples/Adder`。当源码唯一时，也可使用 `make multi MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut MULTI_TASK_NAME=Adder` 或 `ucagent workspace Adder --agent-mode multi --application toffee-ut:ut --task-name Adder --tui`。名称允许 1–80 个英文字母、数字、下划线或连字符，不能是纯数字或带 `task-` 前缀。省略名称时新任务自动编号。即使命名了目录，控制任务仍使用任务 ID。`--output` 只选择工作流产物目录。

Master 自动发现管理根直接子目录中独立启动的 Single。Global 可以查看它们，并按用户明确指令进行控制。它们保持独立，不参与 Super 调度与验收。

续跑单任务用 `make continue_Adder ARGS='--tui --loop'`。重新传入原先指定的 `CWD`、`DUT`、`APPLICATION`、`CFG`、`OUTPUT` 和 `BACKEND`；需要 `-s`、`-hm`、`--mcp-server` 等参数时也写入 `ARGS`。`continue_Adder` 使用当前 Make 变量，不读取 Web 启动记录。`make test_Adder` 每次先执行 `init_Adder`，从 `SRC/Adder` 重新复制输入，并把被替换的内容移到工作区的 `.ucagent/preparation-backups/`。重新准备输入不会重置阶段进度。

## 配置、输入与日志

项目级配置从 `<workspace>/.ucagent/setting.yaml` 加载，显式 `--config` 和 CLI 覆盖保持既有优先级。默认工作区在配置发现前确定，因此不再意外读取启动目录中另一个项目的 `.ucagent/setting.yaml`。工作流中的 `{WORKSPACE}` 始终指向实际执行目录，`{OUT}` 指向该工作流的产物目录。

single 使用已准备的输入。multi 将原始源码与项目存储分开：执行 `make multi MULTI_BACKEND=opencode`，再输入“对 examples/Adder 进行 ToffeeUT 验证”；项目自动创建，StartSuper 自动从源码准备每个任务，无需手动复制 DUT。默认搜索项目根和首次启动目录，非空 `multi.global.policy.workspace_roots` 可替换额外来源根。相对源码路径在这些根下查找，有多个匹配时需指定绝对路径。解析后的来源根会保存，供 CLI/Web 再次打开使用。同根 Master 先启动时，未设置额外来源根的 Global 沿用它的配置。Global 可显式缩小范围。需要扩大范围时，在管理根的 `.ucagent/setting.yaml` 配置 `multi.global.policy.workspace_roots` 并重启 Master。先检查该配置是否覆盖 `make test_multi_Adder` 使用的 `SRC/Adder`。

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` 将 JSON 对象传入首个 Super 的准备流程。请使用所选工作流支持的键和值。直接使用 CLI 时可传 `--prepare-options`。

自动发现跳过其他已声明项目。准备输入时默认排除项目日志和已登记的受管输出树，但显式选择已有业务工作区作为来源时，会保留该来源中的业务产物。例如已有 Toffee 工程中的 `results/` 和 `dut/` 会一起复制。要从头验证，请选择原始 DUT 目录或不含旧运行与编译包的输入副本。

日志开关不变：`--log`、`--log-file` 或 `--msg-file` 启用文本日志。single 默认使用项目 `log/ucagent-log.log` 和 `log/ucagent-msg.log`；Global 使用 `log/global/`，Web Master 控制进程使用 `log/master/`。显式相对日志路径按项目根解析，绝对路径按原值使用。启用日志不会在启动命令所在目录另建日志树。

## 从 Web 创建、打开和恢复

启动管理服务后，打开首页 **Projects**：

```bash
ucagent workspace --as-master --log
```

Web Master 默认也是持久工作区；管理数据库位于其 `.ucagent/master_db/`，控制进程自己的执行状态在 `.ucagent/master/`。管理根用于保存项目登记和服务状态，不强制改变各业务项目的目录布局。

Projects 自动发现当前用户在管理根或允许的启动目录内登记的项目。已有执行点 **Attach** 直接连接，不再获取执行锁。需要启动时才点 **Start / resume**。用 **History** 选择只读历史。single 正常退出时在 64 MiB 总量内保存最近最多 100 个输出文件的副本。私有登记目录和其中的副本位于工作区外，清理工作区后，Projects 仍可打开保留的只读历史。存放在工作区内部的证据会随工作区删除。

1. 输入项目 workspace。同根 Global 填 `.`，Single 子目录可填 `Adder`。相对路径按 Web 管理根解析；绝对路径必须在管理根或 `launch.file_browser_roots` 声明的有效目录内。浏览根设置见 [Web Master](07_web_master.md)。
2. 新项目选择 single 或 multi；已有项目选择 **Read existing project** 读取身份。
3. single 填写 DUT。可指定应用/工作流、后端、配置文件和初始指令。
4. 点击 **Create / open project** 登记项目，再点击 **Start / resume** 启动或恢复。启动参数读取当前表单，恢复时未填写的参数沿用已保存的启动请求。
5. 使用 **Open console** 操作、**Execution and logs** 查看状态，或 **Stop project** 停止该项目。关闭页面不会停止执行。

Web 项目入口使用本地进程，在项目原目录执行，不下载、复制或包装成另一个任务工作区。Web 可以打开 CLI 创建的项目，CLI 也可以在 Web 停止执行后继续使用同一路径。已经运行的 Web 项目返回已有执行；CLI 正占用项目时，Web 拒绝再启动一个写入者，应先停止原执行。

API 对应 `GET /api/projects`、`POST /api/projects`（`workspace`、新项目的 `mode`、可选 `dut`）和 `POST /api/projects/{project_id}/start`。项目进程复用已有任务查询、Console 代理和停止接口。不同项目的默认服务端口自动分配；显式固定端口仍须避免冲突。

原上传/编译任务页继续用于编译与启动准备好的 DUT；创建上述项目布局请使用 Projects 页面。项目输入准备方式与 Web 的编译任务流程是不同操作，不会隐式重编译已有项目。

## 清理项目与开发缓存

在仓库根目录使用以下命令；清理与启动使用相同的 `WORKSPACE` 参数：

```bash
make clean
make clean WORKSPACE=workspace_B
make clean_cache
```

- `make clean` 完整删除默认 `workspace/`，然后清理开发缓存及构建产物。
- 指定 `WORKSPACE` 时只删除该项目，不会同时删除默认 workspace 或其他项目。
- `make clean_cache` 保留项目，仅删除仓库根的 `.pytest_cache`、`__pycache__`、`UCAgent.egg-info`、`build`、`dist`、`site`，以及 `ucagent/`、`tests/` 源码树内的 Python 缓存；跳过其中的项目和虚拟环境。

完整删除包含 `.ucagent/`、数据库与历史、输出、日志，以及项目内的输入和手工文件。项目外的 `examples/Adder` 等 DUT 源码不受影响。清理不再递归查找并删除整个仓库的 `output`、`.dat`、`.vcd` 或 `.fst`；仓库根的旧 `output/`、`log/` 也不会自动删除。

CLI 的工作区参数和 `clean-project --workspace` 相对当前目录解析，`--output` 相对工作区解析。Web Projects 的工作区字段相对管理根解析，配置文件相对项目解析。管理根是上例的 `workspace/`，省略工作区时默认为 `workspace/`。先核对 Projects 中的绝对路径，再从启动目录清理上例中的项目：

```bash
ucagent clean-project --workspace workspace/workspace_B
```

只选择完整项目根，勿单独删除 Global 会话或任务子目录。先停止项目及其子任务；关闭 Web 页面不等于停止项目。清理会检查目标目录树内的运行锁。路径不存在时正常返回；非空目录必须具有真实的 `.ucagent/` 目录，已有项目身份必须匹配路径。空目录、已准备但未启动的工作区和停止后的 Master 管理目录也可清理。文件系统根、用户主目录、仓库根、符号链接工作区及身份不匹配的项目会被拒绝。若目录内还有独立项目，必须先分别清理这些项目。

`make clean_Adder` 完整删除 `CWD` 指定的 DUT 工作区（默认 `workspace/Adder`），不清理开发缓存；然后可用 `make init_Adder` 从源码重新准备输入。两条命令应使用相同的 `CWD`。`reset_Adder` 和 `clean_test_Adder` 不支持局部删除并会返回错误，避免仅删除产物而保留已完成的任务状态。Formal 使用 `make clean_formal FORMAL_CWD=workspace/formal_Adder` 明确选择一个工作区。

若 `workspace/` 下存在已启动过的独立 single/Formal 项目，`make clean` 会拒绝递归删除；先停止并分别用 `make clean_Adder`、`make clean_formal FORMAL_CWD=workspace/formal_Adder` 清理对应项目。只运行过单任务、尚未启动 Global 时，外层 `workspace/` 可能不是受管项目，同样应按 DUT 单独清理。

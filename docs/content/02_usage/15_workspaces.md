
# 项目工作区

工作区（workspace）是保存项目进度、文件和日志的目录。继续上次的任务，用原工作区；要独立开展另一项工作，换一个目录。命令行和 Web 的 **Projects** 可以打开同一个项目。

启动时省略 workspace，默认使用启动目录下的 `workspace/`。显式指定的路径直接作为项目根，不再追加一层 `workspace`。

## single 与 multi

single 在项目根直接执行和续跑，不额外生成 task 目录。工作流仍决定产物目录名称，例如 ToffeeUT 使用 `ut_project/`。multi 在项目内部保存 Global 会话和 Super 任务。

```text
workspace_A/                         # single
  .ucagent/                          # 配置、项目身份、检查点
  DUT_A/                             # 输入
  ut_project/                        # 示例工作流产物
  log/                               # 启用后的系统和消息日志
workspace_B/                         # multi
  .ucagent/
    project.json                     # 项目模式和身份
    master_db/                       # 本项目 Master、任务和历史
  output/
    default/global/                  # Global 执行目录
    task-000001/workspace/            # Super 执行目录及其工作流产物
  log/global/                        # Global 日志及按执行区分的子级日志
```

项目身份信息保存在 `.ucagent/project.json` 中，用来记录模式、配置文件路径、后端名称、应用选择、显式输出路径以及（对 single 模式）DUT 名称。其中不保存密钥或完整配置，因此额外的 CLI 覆盖仍需写入项目配置或在重启时重新传入。

使用项目目录时需遵循以下边界：

- 打开已有 single 项目时，如果指定了不同的模式或不同的 DUT，启动会失败；需要切换模式或 DUT 时请使用新工作区。
- 同一个项目同一时间只允许一个 direct 模式的 single 或 Global 控制进程运行（更换 multi 的输出目录无法绕过项目锁，锁会在进程退出后释放）。
- multi 内部的 Super 只管理自身任务状态，不会被当作新的顶层项目。

```bash

# 已准备输入的 single 项目
ucagent workspace_A DUT_A --agent-mode single --backend opencode --tui --log

# multi 项目，默认已使用项目内 output，无需额外设置输出 root
ucagent workspace_B --agent-mode multi --backend opencode --log

# Make 也使用同一默认 workspace；这里只负责传参
make multi MULTI_BACKEND=opencode
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

`multi.global.policy.root` 可用来将 multi 的输出改存到项目内的其他子目录，但这不会改变 Master 数据库的归属，也不会创建第二个独立项目。`--output` 始终指代工作流产物目录，而非项目根或 multi 的任务存储根。

Make 的默认工作区位于仓库根目录的 `workspace/` 下：`make multi` 使用 `workspace/`，`make test_Adder` 使用 `workspace/Adder/`，`make formal_Adder` 使用 `workspace/formal_Adder/`。后两者属于独立项目（分别由 `CWD` 和 `FORMAL_CWD` 覆盖路径），不受 `MULTI_WORKSPACE` 影响。

如果需要重开单任务先检查进度，可执行 `make continue_Adder ARGS='--tui'`；要直接续跑则加上 `--loop`（`make continue_Adder ARGS='--tui --loop'`）。注意 `continue_Adder` 读取的是当前 Make 变量，而不是 Web 启动记录，因此需把原本的 `CWD`、`DUT`、`APPLICATION`、`CFG`、`OUTPUT`、`BACKEND` 以及 `-s`、`-hm`、`--mcp-server` 等参数一并重新传入。

每次运行 `make test_Adder` 都会先执行 `init_Adder`：重新从 `SRC/Adder` 复制输入，并将被替换的旧文件移到工作区的 `.ucagent/preparation-backups/`。重新准备输入不会重置阶段进度。

## 配置、输入与日志

项目级配置从 `<workspace>/.ucagent/setting.yaml` 加载，显式 `--config` 和 CLI 覆盖保持既有优先级。系统会在配置发现之前先确定默认工作区路径，避免误读启动目录下其他项目的 `.ucagent/setting.yaml`。在工作流内部，`{WORKSPACE}` 始终指向实际执行目录，`{OUT}` 指向工作流产物目录。

single 模式直接使用工作区中准备好的输入；multi 模式则把原始源码与项目存储分开：运行 `make multi MULTI_BACKEND=opencode` 后输入“对 examples/Adder 进行 ToffeeUT 验证”，系统会自动创建项目并由 StartSuper 从源码准备每个任务，无需手动复制 DUT。源码搜索默认覆盖项目根和首次启动目录（可通过非空 `multi.global.policy.workspace_roots` 替换额外来源根）；相对源码路径会在这些根下查找，存在多个匹配时需指定绝对路径。解析后的来源根会被保存，供后续 CLI 或 Web 再次打开使用。

自动发现过程会跳过其他已声明的项目，准备输入时默认排除项目日志和已登记的受管输出树。不过，如果你显式选择了某个已有业务工作区作为来源，其中原有的业务产物（如已有 Toffee 工程中的 `results/` 和 `dut/`）会一并保留并复制；想要全新验证时，请指向原始 DUT 目录或不含旧运行结果的输入副本。

文本日志开关为 `--log`、`--log-file` 或 `--msg-file`：single 默认写入项目的 `log/ucagent-log.log` 和 `log/ucagent-msg.log`，Global 写入 `log/global/`，Web Master 控制进程写入 `log/master/`。显式传入的相对日志路径按项目根解析，绝对路径则原样保留，不会在启动命令的当前目录另建日志树。

## 从 Web 创建、打开和恢复

启动管理服务后，打开首页 **Projects**：

```bash
ucagent web_management --as-master --log
```

Web Master 默认也是持久工作区：管理数据库位于 `.ucagent/master_db/`，控制进程自身的执行状态在 `.ucagent/master/`。管理根仅保存项目登记和服务状态，不改变各业务项目的目录布局。

1. 输入项目 workspace。相对路径按 Web 管理根解析；绝对路径须位于管理根或 `launch.file_browser_roots` 声明的目录内（详见 [Web Master](07_web_master.md)）。
2. 新项目选择 single 或 multi；已有项目选择 **Read existing project** 读取已有身份。
3. single 项目填写 DUT，并按需指定应用/工作流、后端、配置文件和初始指令。
4. 点击 **Create / open project** 登记项目，再点击 **Start / resume** 启动或恢复。启动参数读取当前表单；恢复时留空的参数沿用已保存的启动请求。
5. 通过 **Open console** 操作项目，或点击 **Stop project** 停止项目（关闭网页不会停止后台执行）。点击 **Execution and logs** 后如果只显示了任务列表，可从地址栏复制 `?task_id=` 后的 ID 定位对应行，或者将 URL 中的 `?task_id=` 替换为 `#task-` 并保留完整 ID 直接打开详情。

Web 项目入口会在原项目目录直接启动本地进程，而不是把项目下载、复制或打包成另一套任务工作区。因此 CLI 创建的项目可以在 Web 中打开，Web 停止后也可以用 CLI 继续同一目录。如果项目已在 Web 中运行，再次启动会直接返回已有执行；如果 CLI 正在占用该项目，Web 会拒绝重复启动，需先停止原进程。

对应的 HTTP 接口包括 `GET /api/projects`、`POST /api/projects`（传 `workspace`、新项目的 `mode` 和可选 `dut`）以及 `POST /api/projects/{project_id}/start`，运行后复用原有的任务查询、Console 代理和停止接口。各项目的默认服务端口会自动分配，使用显式固定端口时需自行避开冲突。

原有的上传/编译任务页仍用于编译和启动准备好的 DUT；需要创建上述持久化项目布局时请使用 **Projects** 页面（打开项目不会隐式重编译已有代码）。

## 清理项目与开发缓存

在仓库根目录执行清理命令时，请使用与启动时一致的 `MULTI_WORKSPACE` 参数：

```bash
make clean
make clean MULTI_WORKSPACE=workspace_B
make clean_cache
```

- `make clean`：完整删除默认 `workspace/`，随后清理开发缓存及构建产物。
- 指定 `MULTI_WORKSPACE`：仅删除该指定项目，保留默认 workspace 和其他项目。
- `make clean_cache`：保留所有项目，仅删除仓库根的 `.pytest_cache`、`__pycache__`、`UCAgent.egg-info`、`build`、`dist`、`site`，以及 `ucagent/`、`tests/` 源码树中的 Python 缓存（跳过其中的项目和虚拟环境）。

完整删除会移除项目内的 `.ucagent/`、数据库与历史、输出、日志以及手工文件，不会影响项目外部的 `examples/Adder` 等 DUT 源码。清理不再全仓库递归删除 `output`、`.dat`、`.vcd` 或 `.fst`，仓库根目录原有的 `output/` 和 `log/` 也会保留。

CLI 的工作区参数和 `clean-project --workspace` 按当前目录解析，`--output` 按工作区解析；Web Projects 的工作区字段按管理根解析，配置文件按项目解析。上例的管理根为 `web_management/`（省略工作区时默认为 `workspace/`）。建议先在 Projects 页面核对绝对路径，再从启动目录清理：

```bash
ucagent clean-project --workspace web_management/workspace_B
```

清理工作区时需遵循以下规则：

- **以完整项目根为单位**：只清理整个项目根，不要单独删除 Global 会话或任务子目录；清理前先停止项目及子任务（关闭 Web 页面不会停止进程），命令会自动检查目录树内的运行锁。
- **目标校验**：路径不存在时直接正常返回；非空目录必须包含真实的 `.ucagent/` 且项目身份与路径匹配。空目录、已准备但未启动的工作区以及停止后的 Master 管理目录均可清理；文件系统根、用户主目录、仓库根、符号链接工作区、身份不匹配的项目，以及内部仍嵌套了未清理独立项目的目录都会被拒绝。
- **单 DUT 工作区**：`make clean_Adder` 会完整删除 `CWD` 指定的 DUT 工作区（默认 `workspace/Adder`）而不清理开发缓存，随后可用同一 `CWD` 执行 `make init_Adder` 重新准备输入。`reset_Adder` 和 `clean_test_Adder` 不支持局部删除，会直接报错以避免清空产物后残留已完成状态。Formal 使用 `make clean_formal FORMAL_CWD=workspace/formal_Adder` 指定清理目标。
- **嵌套项目处理**：如果 `workspace/` 下存在已启动过的独立 single 或 Formal 项目，`make clean` 会拒绝递归删除；请先停止并用 `make clean_Adder` 或 `make clean_formal FORMAL_CWD=workspace/formal_Adder` 分别清理。只跑过单任务、从未启动过 Global 的外层 `workspace/` 同样按 DUT 逐个清理。

## 已有运行目录

启动命令不会自动移动或删除已有的 `.ucagent`、产物或日志。如果原项目就在当前启动目录，可显式传入 `.` 继续使用该根目录；Global 的会话输出位置同样需要沿用原来的项目内目录。由于数据库和检查点中保存了路径引用，请勿通过直接搬移目录来迁移项目——移动后的项目会在身份校验时报错拒绝启动。

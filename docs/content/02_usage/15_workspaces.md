
# 项目工作区

workspace 是项目的存储边界。CLI、TUI 和 Web 项目入口使用相同的 single/multi 目录规则；更换 workspace 就切换独立项目。省略 workspace 时，默认使用启动目录下的 `workspace/`，与 UCAgent 安装位置无关。显式路径直接作为项目根，不再追加一层 `workspace`。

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

项目身份记录在 `.ucagent/project.json`。single 项目同时记录 DUT；启动时还保存配置文件位置、后端名称、应用选择和显式输出路径，供 Web 打开时复用，不保存密钥或完整配置。额外 CLI 配置覆盖仍应由项目配置文件提供或在再次启动时显式传入。用不同模式或不同 DUT 打开已有 single 项目会失败，应使用原身份或另选 workspace。同一项目只允许一个直接执行的 single/Global 控制进程；锁随进程退出释放，不能通过更换 multi 输出目录绕过。内部 Super 保持自己的任务状态，不把它的目录当成新的顶层项目。

```bash

# 已准备输入的 single 项目
ucagent workspace_A DUT_A --agent-mode single --backend opencode --tui --log

# multi 项目，默认已使用项目内 output，无需额外设置输出 root
ucagent workspace_B --agent-mode multi --backend opencode --log

# Make 也使用同一默认 workspace；这里只负责传参
make multi MULTI_BACKEND=opencode
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

`multi.global.policy.root` 可显式选择项目内其他输出子目录，但不会改变 Master 数据库归属，也不会创建第二个独立项目。`--output` 仍表示工作流产物目录，不是项目根或 multi 的任务存储根。

Make 的默认工作区统一放在仓库根的 `workspace/` 下：`make multi` 使用 `workspace/`，`make test_Adder` 使用 `workspace/Adder/`，`make formal_Adder` 使用 `workspace/formal_Adder/`。后两者是独立项目，不是 Global 创建的任务；分别用 `CWD`、`FORMAL_CWD` 覆盖路径。修改 `MULTI_WORKSPACE` 只影响 Global 入口。

续跑单任务用 `make continue_Adder ARGS='--tui --loop'`。重新传入原先指定的 `CWD`、`DUT`、`APPLICATION`、`CFG`、`OUTPUT` 和 `BACKEND`；需要 `-s`、`-hm`、`--mcp-server` 等参数时也写入 `ARGS`。`continue_Adder` 使用当前 Make 变量，不读取 Web 启动记录。`make test_Adder` 每次先执行 `init_Adder`，从 `SRC/Adder` 重新复制输入，并把被替换的内容移到工作区的 `.ucagent/preparation-backups/`。重新准备输入不会重置阶段进度。

## 配置、输入与日志

项目级配置从 `<workspace>/.ucagent/setting.yaml` 加载，显式 `--config` 和 CLI 覆盖保持既有优先级。默认工作区在配置发现前确定，因此不再意外读取启动目录中另一个项目的 `.ucagent/setting.yaml`。工作流中的 `{WORKSPACE}` 始终指向实际执行目录，`{OUT}` 指向该工作流的产物目录。

single 使用已准备的输入。multi 将原始源码与项目存储分开：执行 `make multi MULTI_BACKEND=opencode`，再输入“对 examples/Adder 进行 ToffeeUT 验证”；项目自动创建，StartSuper 自动从源码准备每个任务，无需手动复制 DUT。默认搜索项目根和首次启动目录，非空 `multi.global.policy.workspace_roots` 可替换额外来源根。相对源码路径在这些根下查找，有多个匹配时需指定绝对路径。解析后的来源根会保存，供 CLI/Web 再次打开使用。

自动发现跳过其他已声明项目。准备输入时默认排除项目日志和已登记的受管输出树，但显式选择已有业务工作区作为来源时，会保留该来源中的业务产物。例如已有 Toffee 工程中的 `results/` 和 `dut/` 会一起复制。要从头验证，请选择原始 DUT 目录或不含旧运行与编译包的输入副本。

日志开关不变：`--log`、`--log-file` 或 `--msg-file` 启用文本日志。single 默认使用项目 `log/ucagent-log.log` 和 `log/ucagent-msg.log`；Global 使用 `log/global/`，Web Master 控制进程使用 `log/master/`。显式相对日志路径按项目根解析，绝对路径按原值使用。启用日志不会在启动命令所在目录另建日志树。

## 从 Web 创建、打开和恢复

启动管理服务后，打开首页 **Projects**：

```bash
ucagent web_management --as-master --log
```

Web Master 默认也是持久工作区；管理数据库位于其 `.ucagent/master_db/`，控制进程自己的执行状态在 `.ucagent/master/`。管理根用于保存项目登记和服务状态，不强制改变各业务项目的目录布局。

1. 输入项目 workspace。相对路径按 Web 管理根解析；绝对路径必须在管理根或 `launch.file_browser_roots` 声明的有效目录内。浏览根设置见 [Web Master](07_web_master.md)。
2. 新项目选择 single 或 multi；已有项目选择 **Read existing project** 读取身份。
3. single 填写 DUT。可指定应用/工作流、后端、配置文件和初始指令。
4. 点击 **Create / open project** 登记项目，再点击 **Start / resume** 启动或恢复。启动参数读取当前表单，恢复时未填写的参数沿用已保存的启动请求。
5. 使用 **Open console** 操作、**Execution and logs** 查看状态，或 **Stop project** 停止该项目。关闭页面不会停止执行。

Web 项目入口使用本地进程，在项目原目录执行，不下载、复制或包装成另一个任务工作区。Web 可以打开 CLI 创建的项目，CLI 也可以在 Web 停止执行后继续使用同一路径。已经运行的 Web 项目返回已有执行；CLI 正占用项目时，Web 拒绝再启动一个写入者，应先停止原执行。

API 对应 `GET /api/projects`、`POST /api/projects`（`workspace`、新项目的 `mode`、可选 `dut`）和 `POST /api/projects/{project_id}/start`。项目进程复用已有任务查询、Console 代理和停止接口。不同项目的默认服务端口自动分配；显式固定端口仍须避免冲突。

原上传/编译任务页继续用于编译与启动准备好的 DUT；创建上述项目布局请使用 Projects 页面。项目输入准备方式与 Web 的编译任务流程是不同操作，不会隐式重编译已有项目。

## 清理项目与开发缓存

在仓库根目录使用以下命令；清理与启动使用相同的 `MULTI_WORKSPACE` 参数：

```bash
make clean
make clean MULTI_WORKSPACE=workspace_B
make clean_cache
```

- `make clean` 完整删除默认 `workspace/`，然后清理开发缓存及构建产物。
- 指定 `MULTI_WORKSPACE` 时只删除该项目，不会同时删除默认 workspace 或其他项目。
- `make clean_cache` 保留项目，仅删除仓库根的 `.pytest_cache`、`__pycache__`、`UCAgent.egg-info`、`build`、`dist`、`site`，以及 `ucagent/`、`tests/` 源码树内的 Python 缓存；跳过其中的项目和虚拟环境。

完整删除包含 `.ucagent/`、数据库与历史、输出、日志，以及项目内的输入和手工文件。项目外的 `examples/Adder` 等 DUT 源码不受影响。清理不再递归查找并删除整个仓库的 `output`、`.dat`、`.vcd` 或 `.fst`；仓库根的旧 `output/`、`log/` 也不会自动删除。

CLI 的工作区参数和 `clean-project --workspace` 相对当前目录解析，`--output` 相对工作区解析。Web Projects 的工作区字段相对管理根解析，配置文件相对项目解析。管理根是上例的 `web_management/`，省略工作区时默认为 `workspace/`。先核对 Projects 中的绝对路径，再从启动目录清理上例中的项目：

```bash
ucagent clean-project --workspace web_management/workspace_B
```

只选择完整项目根，勿单独删除 Global 会话或任务子目录。先停止项目及其子任务；关闭 Web 页面不等于停止项目。清理会检查目标目录树内的运行锁。路径不存在时正常返回；非空目录必须具有真实的 `.ucagent/` 目录，已有项目身份必须匹配路径。空目录、已准备但未启动的工作区和停止后的 Master 管理目录也可清理。文件系统根、用户主目录、仓库根、符号链接工作区及身份不匹配的项目会被拒绝。若目录内还有独立项目，必须先分别清理这些项目。

`make clean_Adder` 完整删除 `CWD` 指定的 DUT 工作区（默认 `workspace/Adder`），不清理开发缓存；然后可用 `make init_Adder` 从源码重新准备输入。两条命令应使用相同的 `CWD`。`reset_Adder` 和 `clean_test_Adder` 不支持局部删除并会返回错误，避免仅删除产物而保留已完成的任务状态。Formal 使用 `make clean_formal FORMAL_CWD=workspace/formal_Adder` 明确选择一个工作区。

若 `workspace/` 下存在已启动过的独立 single/Formal 项目，`make clean` 会拒绝递归删除；先停止并分别用 `make clean_Adder`、`make clean_formal FORMAL_CWD=workspace/formal_Adder` 清理对应项目。只运行过单任务、尚未启动 Global 时，外层 `workspace/` 可能不是受管项目，同样应按 DUT 单独清理。

## 已有运行目录

不会自动移动或删除已有 `.ucagent`、产物或日志。若原项目位于启动目录，可显式指定 `.` 继续使用该项目根；Global 的会话输出位置也必须明确选择原来使用的项目内目录。数据库、检查点中包含路径引用，不应直接搬动目录来迁移项目。已声明项目若被移动，身份检查会明确拒绝启动。

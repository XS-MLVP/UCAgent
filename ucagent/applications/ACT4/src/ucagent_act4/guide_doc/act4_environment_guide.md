
# ACT4 工作流环境准备指南

先按 `guide_doc/act4_resources_guide.md` 完成 `prepare_resources`，固定 ACT4、规范和目标源码版本。
在 `prepare_environment` 读取所选版本的依赖清单与 CI 安装说明：生成流程使用已导入的 `riscv-arch-test/`，香山交付可通过 `ACT4Resources` 读取已选来源。接着探测、安装缺项并复验。环境准备不是测试验证，
不得把“工具已安装”写成“资产已通过构建/运行”。

## 1. 操作顺序

1. 调用 `Check(stage_args={"action":"probe"})`，读取 `host.json` 和探测日志。提示需要计划是预期结果；先核对版本和能力再决定复用或安装。
2. 只阅读所选输入的依赖清单和安装说明；已有 CTP、coverpoints、testgen 和用例的审查留在 `review_audit`。
3. 创建下面完整 schema 的 `plan.yaml`，为每项写明版本依据、实测探测和复验规则。
4. 对缺失的公开软件提供安装命令，再调用 `Check(stage_args={"action":"prepare"})` 执行计划；无公开安装介质、许可证或平台支持时写明原因。
5. 检查 `receipt.json`、日志和摘要；安装后探测不匹配时不得标为可用。
6. 核对结果后调用 `Complete()`；运行后续需要这些工具的 shell 命令前，先 source 本工作流输出中的 `activate.sh`。

## 2. 安装计划格式

文件路径：`{OUT}/intermediate/{DUT}/environment/plan.yaml`。`tools` 必须列出 python、bash、git、curl、make、uv、compiler、reference、lint；可添加由所选 workflow CI 或依赖文档要求的公开工具。`bin_dirs` 相对 `{PREFIX}`。命令使用 argv 数组，不使用 shell 字符串。`{PREFIX}` 是独立版本安装目录，`{PYTHON}` 是当前 UCAgent 所用 Python。

`version` 是实际探测输出必须包含的**字面子串**，不是正则或版本范围；正则只写入
`expected_output`。例如探测输出 `Python 3.11.9` 时可用 version `3.11.9`，而不是 `>=3.11`。
probe 使用 `[PATH命令, 一个版本/帮助参数]` 或 `["{PYTHON}", "--version"]`；使用原生版本子命令的 UDB 写 `[udb, version]`。
不能用 env、shell 或 `mise exec` 包装。安装配方只支持前缀内的 curl、tar、git clone、
pip install --prefix、cp、mkdir、chmod；不支持在这里运行 mise/Ruby 项目依赖命令。
原生锁文件依赖在独立 ACT 工作副本中同步，不能将尚未同步的 Bundler/UDB/CTP 记为就绪；
后续原生验证仍必须实际执行。若探测命令成功但匹配失败，先检查字面版本与正则，不要直接重装。
生成流程应按冻结的 `docs/ctp/Makefile` 核对渲染依赖；能运行 `asciidoctor-pdf --version` 不代表 Ruby 能加载该构建所要求的扩展（如 `asciidoctor-lists`）。

两条生成路线必填 `native_smoke`，选一个已有的小 suite 和一个 `config/sail/<目标>/test_config.yaml`，不必使用待开发的扩展。
如需生成套件 PR，准备可运行目标配置的 Spike、同版本扩展头文件和 C++17 编译器 `c++`，供 `validate_pr_mutations` 使用。
不要在 `tools` 固定宿主机的 Verilator 版本。准备阶段会在 PATH 和用户工具目录 `~/.local/share/ucagent/act4/tools/verilator-*/bin` 中寻找同目录、同版本的 `verilator` 和 `verilator_coverage`，试用编译和分层读回参数，再执行冒烟测试。缺失时请操作者提供兼容的独立安装后重试，不修改系统默认版本。
在导入基线的临时副本中实际编译并运行非空 ELF 集，再从独立工作目录收集并读回有 bin 的 Verilator 数据库。
分别查看 `summary.md`、`smoke-*.log` 和 `receipt.json`。覆盖不可用不抵销成功的模型运行，也不是 0% 命中；
准备阶段可以带此限制继续，本轮目标仍须做自己的原生验证。香山交付不要求该项。

下面是结构完整的格式示例。版本、正则和安装 argv 是示意输入，不是可照抄的依赖结论；必须根据本轮冻结的 ACT4、香山源码或本地资产依赖说明替换。已匹配的 host 工具可以 `install: []`；无法获得的可选 lane 使用 `unavailable_reason`。

```yaml
schema_version: 1
native_smoke: {suite: Zifencei, config: config/sail/sail-rv64-max/test_config.yaml}
tools:
  - id: python
    version: "Python 3."
    basis: "Current UCAgent runtime; Python is reused, not replaced"
    probe: ["{PYTHON}", --version]
    expected_output: "Python 3\\."
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: bash
    version: "采用的最低或精确版本及来源"
    basis: "当前输入的依赖文档/CI 文件及版本行"
    probe: [bash, --version]
    expected_output: "GNU bash"
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: git
    version: "采用版本及来源"
    basis: "当前输入的版本要求"
    probe: [git, --version]
    expected_output: "git version"
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: curl
    version: "采用版本及来源"
    basis: "当前输入的版本要求"
    probe: [curl, --version]
    expected_output: "curl"
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: make
    version: "GNU Make 版本及来源"
    basis: "当前输入的版本要求"
    probe: [make, --version]
    expected_output: "GNU Make"
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: uv
    version: "ACT4 锁文件/CI 采用版本"
    basis: "当前输入的 uv 管理配置"
    probe: [uv, --version]
    expected_output: "uv [0-9]"
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: compiler
    version: "当前 test_config 所需 RISC-V GCC 版本"
    basis: "当前输入的 test_config 与 CI 编译步骤"
    probe: [riscv64-unknown-elf-gcc, --version]
    expected_output: "riscv64-unknown-elf-gcc"
    install: []
    bin_dirs: [bin]
    storage: persistent
  - id: reference
    version: "当前 test_config 选用参考模型的版本"
    basis: "当前输入的 test_config 及模型安装说明"
    probe: [sail_riscv_sim, --help]
    expected_output: "用该版本真实输出编写的匹配正则"
    install: []
    bin_dirs: [bin]
    storage: persistent
    unavailable_reason: "填写没有安装介质/权限/平台支持的具体原因与替代验证路径"
  - id: lint
    version: "当前工作流使用的 lint 版本"
    basis: "当前输入的 CI lint 步骤"
    probe: [ruff, --version]
    expected_output: "ruff [0-9]"
    install:
      - ["{PYTHON}", -m, pip, install, --prefix, "{PREFIX}", "ruff==<CI pin>"]
    bin_dirs: [bin]
    storage: persistent
```

安装命令必须来自选定版本的官方依赖说明/CI，尊重 `{PREFIX}`，不得调用 sudo、全局 pip，
不得升级系统 Python、覆盖系统编译器、修改 shell 启动文件或运行无范围系统升级。
软件不兼容另一 workflow 时，使用 `storage: temporary` 隔离；配方变更会生成新的版本目录，
不覆盖旧工具。路径型 `bin_dirs` 只允许前缀内相对目录。不要安装 Questa/VCS/Xcelium；
它们以及香山 emu 是独立的可选能力。

## 3. 验收和恢复

准备期间使用 `StdCheck` 查看真实安装日志，必要时 `KillCheck` 中断当前进程组。取消、网络故障、
权限拒绝和超时都留下日志；修正计划后重新运行 `Check(stage_args={"action":"prepare"})`。
共享目录安装由锁串行化；若另一任务正在安装，等待后重试。只复用可执行文件仍存在且校验值一致、
版本探测匹配的安装。

成功的 `Check` 返回 `prepared` 或 `prepared_with_limitations`。只要计划明确记录缺失能力和影响，
环境阶段可继续；后续依赖该工具的 build/run 必须保留其自身失败或未验证结果。只给出安装失败日志
而未说明影响不构成最终报告。将 `{OUT}/intermediate/{DUT}/environment/summary.md` 纳入最终报告。

`activate.sh` 仅为后续 shell 命令提供 PATH，不改 UCAgent 主进程环境。插件内部 review 和 handoff
命令从验证后的收据加载同一 PATH；Python 项目依赖仍在隔离工作副本通过锁文件准备。

若计划字段不符合契约，按 `guide_doc/act4_environment_guide.md section 2` 修正 `plan.yaml` 后重新准备。

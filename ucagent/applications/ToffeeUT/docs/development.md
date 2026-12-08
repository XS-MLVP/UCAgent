
# ToffeeUT 开发和运行契约

## 安装边界

应用与 UnitTest 同级，独立包名 `ucagent-toffee-ut`，导入 `toffee_ut`。日常工作流是
`toffee-ut:ut`、`toffee-ut:review`、`toffee-ut:fix`；`adopt` 和 `bug_review` 分别供交接和独立调试。
使用 `ucagent toffee-ut` 启动主工作流。UCAgent 主发行包以包数据附带 ToffeeUT 的工作流与运行资源。

运行 `scripts/setup_env.py` 可创建单独的插件虚拟环境。脚本从仓库和插件的
requirements 文件安装 Toffee 2 依赖，并通过 `.pth` 引用所选 UCAgent 源码。
工具和 pytest 都使用启动时的 `sys.executable`。

使用 `uc-toffee[runner]>=2.4,<3`，由发布包提供 `toffee.project.check_project` 和 `init_project`。
独立复核使用同一虚拟环境的 `python -I`。把 Toffee、xcomm 和工程依赖安装到该环境，
再验证隔离进程的导入。只通过 `PYTHONPATH` 接入 Toffee 源码会在独立复核时丢失。

```bash
python -I -c 'import toffee, xspcomm; from importlib.metadata import version; from toffee.project import check_project, init_project; print(version("uc-toffee"), version("uc-xcomm"), toffee.__file__, xspcomm.__file__)'
python -m toffee check /abs/workspace/ut_project
python -m ucagent --validate-plugin ./ucagent/applications/ToffeeUT
```

同一解释器要能导入选定 UCAgent、ToffeeUT 和 Toffee；重编还需核对 Picker 路径。用户级安装的工具回归
若用临时 HOME 隔离配置，应保留原解释器的 PYTHONUSERBASE，避免子进程误换安装根。

需要编译实际 DUT 时，外部工具链为 Picker、Verilator、C/C++ 构建工具及
verilator_coverage。已有 DUT 包的 ABI 须与当前 Python 和 xcomm 绑定匹配。
非重叠 transition 使用 `strategy="auto"` 时，Toffee 会在 xcomm 缺少 `KmpNext` 时改用 Python 采样。
若工程指定 `strategy="native"`，用实际 DUT 绑定验证其提供 `KmpNext`，并用同一刺激核对命中。

## 从 Toffee 2.3 升级已有工程

- Toffee 2.4 的原生计数保存在各构建的 `native/<build-id>/coverage.dat`。行覆盖从 DAT 的行和分支源码段
  投影，和 `coverage.html` 的源码行口径一致。分支、翻转保留原生点身份，块、表达式和 FSM 可在 Toffee
  网页查看。`CoverageInfo` 和阶段验收使用签名 DAT，额外生成的摘要只供排查。
- 旧 `coverage.info` 与当前 DAT 投影的行分母和计数可能不同。已有运行的签名和源码绑定仍有效时，可用同一
  口径重读原 DAT。复核 `line_coverage.uncovered` 中受影响的条目，并用当前计数更新汇总。升级后需要新的完整
  执行基线时，直接调用 `RunToffee()`；无需先取得可比定向或完成覆盖审阅。
- IOMMU 的 `iommu_wrap` 和 `iommu_acd_translate_unit` 自检曾读取 `toffee._coverage_capture` 的
  `live_groups`、`suspended` 或 `_suspended`。新版辅助组使用 `instantiate(..., capture=False)`，用公开
  `report()` 验证本地采样，再从同次回归的 `functional-coverage.json` 验证导出边界。用实际导出的
  功能组和命中作正对照。共享受管组在 `selftest` 期间暂停，功能用例恢复采样。

需要脱机源码详情时，从签名 manifest 选定实际 DAT，在新的输出位置生成 Toffee 的报告站点。

```bash
toffee-coverage-report --verilator-dat DUT=/abs/run/native/build-id/coverage.dat \
  --coverview-source-root /abs/workspace --site /abs/review/coverage-site
```

## Global/Master 输入准备与编译时机

`toffee-ut:ut` 注册 `prepare_workspace`，由 Master 的准备队列调用。原始 DUT 来源目录复制到新工作区的 `<DUT>/`，保留 RTL、Scala、include 和文档之间的相对位置；例如 `IntegerDivider/IntegerDivider.v` 与 `IntegerDivider/README.md`。已有 `<DUT>/`、`<DUT>_RTL/` 或已登记的 Toffee 工程保持原目录结构，不重新归档。运行状态和其他受管输出使用通用复制规则排除。

默认输入盘点读取 `<DUT>/README.md`、`<DUT>/Doc/`、`<DUT>_Doc/` 等资料，以及 `<DUT>/`、`<DUT>_RTL/` 等源码。已有平铺工作区中存在 `<DUT>.v/.sv` 时，也识别根目录 README、Doc 和源码文件；不要求搬动历史任务。显式 `ut_documents/ut_rtl_dirs` 仍优先，空列表表示不自动补入文件。新原始来源嵌入 `<DUT>/` 后，显式路径和构建配方应使用新工作区的相对路径。

准备阶段只整理输入，不预先生成旧 UnitTest 的模拟器接口。工作流通过 `UTProject(inspect/scaffold)` 建立输入清单和验证工程，再由原生 DUT 构建阶段调用 `BuildToffeeDUT`。该工具执行 Picker/Verilator，将原生包放在 `{OUT}/dut/<DUT>/`，构建命令、日志及输入/输出摘要保存在 `{OUT}/results/build-*/`。已配置 `ut_native_build_recipe` 时使用该配方；未配置时需要明确的源码及编译参数，不能伪造编译成功。目录准备完成也不意味着工程初始化、原生构建或 UT 已通过。

## 自己的 opencode + MCP

若 UT 使用手动交互，可先用 `--mcp-server --mcp-server-port 5000 -hm` 启动 UCAgent，不加 `--loop`。
在任务工作区的 OpenCode V2 配置中合并以下
MCP 条目。不要覆盖其他配置或填入模型密钥；只监听本机回环地址。

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "ut": {
        "type": "remote",
        "url": "http://127.0.0.1:5000/mcp",
        "oauth": false,
        "timeout": { "execution": 3700000 }
      }
    }
  }
}
```

这里的本地 UCAgent 服务不使用 OAuth；不要把这个示例用于需要身份认证的外网服务。
启动 `opencode /abs/workspace`，用 `/models` 选择当前项目可用的模型，并让它：

```text
请通过 UCAgent 的 RoleInfo 和 CurrentTips 获取当前任务，使用其 ReadTextFile 阅读
阶段 reference_files，然后按 toffee-ut 工作流执行。所有修改限于当前任务允许目录。
资料盘点、骨架、编译、测试和汇总使用 UTProject、BuildToffeeDUT、RunToffee。
```

不用自动 loop、不由 UCAgent 发起另一个 opencode，就可以保留自己的交互终端和模型
选择。若明确希望 UCAgent 自动调用现有 opencode 后端，可增加
`--backend=opencode --loop`；模型用其已支持的 CLI 追加参数传入：

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="--model <provider/model>"
```

这只影响自动调用模式，不影响你自己的交互会话。独立复核、试修用 UCA 管理的
OpenCode 或 LangChain；未限制本机写权限的手动客户端不具备候选编辑边界。
OpenCode V2 的依据为官方
[MCP](https://opencode.ai/v2/docs/mcp-servers)、
[模型](https://opencode.ai/v2/docs/models)和 [CLI](https://opencode.ai/v2/docs/cli)说明。

## 确定性接口

| 入口 | 职责 |
|---|---|
| `UTProject(inspect)` | 真实输入发现、hash、schema2 DUT 映射与资料分流 |
| `UTProject(scaffold)` | 新布局来自 Toffee 的 `init_project`；`check_project` 核对平铺或已有分组工程。插件只添 UT 文档、登记和 pytest 设置，不生成 Python 样板。 |
| `BuildToffeeDUT` | 结构化 timing/rtl_defines/include_dirs 编译用户 RTL，复核输入字节与配方；拒绝覆盖已有包，失败保留日志 |
| `RunToffee` | 同一选定解释器运行实际选择，串行/xdist、取消/超时、逐例阶段和构建证据 |
| `WaveInfo` | 从指定运行的用例波形中读取信号目录或事件窗口；查询只读 |
| `CoverageInfo` | 分页读取当前 DUT 的实际原生行/分支/toggle 计数及未覆盖点 |
| `UTProject(audit)` / Checker | 相同的阶段验收，不自动启动测试或改变资料 |
| `UTProject(summary)` | 从当前运行更新 docs/README.md 的人读总览和证据入口，保留生成区块外的人工说明 |

`UTProject(action="export_case", report="docs/bugs/open/<CASE>/report.md", markdown=...)` 核验完整提交并原地发布。省略 `markdown` 只读核验已有交付，不另建副本。`ReviewUTCase` 在同一目录追加复核与试修验收。

离线 CLI 复用同一实现。例如：

```bash
toffee-ut inspect /abs/workspace MyDUT --rtl-dir inputs/rtl --document inputs/spec.md
toffee-ut scaffold /abs/workspace MyDUT --native-package MyDUT
toffee-ut audit /abs/workspace MyDUT --phase plan
toffee-ut run /abs/workspace MyDUT --workers 1
toffee-ut summary /abs/workspace MyDUT
toffee-ut export-case /abs/workspace MyDUT \
  --report docs/bugs/open/BUG-001-CASE-001-输出不符/report.md --markdown-file /abs/case-draft.md
```

CLI 不经过 UCAgent 的文件写策略，使用者负责只对授权工作区运行；所有路径仍受工作
区边界检查。UTProject/编译/运行工具同时检查词法路径和链接实际目标的写权限。
`ut_timeout` 与单次 RunToffee 的 timeout 单位为秒，上限均为 3600；默认 1200。
`ut_run_seed` 接受 1 到 2147483647 的整数，与单次 RunToffee 的 `seed` 范围一致；
填整数时固定使用该值。设为 `null` 时可由单次调用指定；调用也未指定时使用任务的默认种子。
构建参数和输入闭包限制见 `guide_doc/ut_project.md`；纯替身构建回归不提供原生构建
或硬件通过信用，实际工具链必须在授权 DUT 上执行。

阶段按 `guide_doc/ut_stages.md` 使用 ToffeeUT 的工程布局、阶段工件和检查器。
分组容器不单独执行，带跳过条件的阶段按本轮配置决定是否执行。

`ut_reference_model` 和 `ut_mock_components` 默认 false，分别控制参考模型与 Mock。
`ut_line_coverage` 默认 true，控制独立原生覆盖复盘；缺采集不会自动跳过。
`ut_native_coverage_thresholds` 默认 `default`（行 90%、分支 90%、翻转 90%）；在原生覆盖启用时
也可设置 `line`、`branch`、`toggle` 到 0–100 数值的映射，或设为 `null` 使用逐项验收。阈值和
缺口分类见 `guide_doc/ut_coverage.md`。
随机场景阶段排在原生覆盖之前，两者可合批发布新的全量。重新打开已有工程时，以当前流程的稳定阶段名
确认恢复位置；阶段序号对应当前配置。
`ut_human_env_spec_review` 和 `ut_human_env_review` 默认 false，分别启用
人工复核及 HumanChecker。仅启用真实适用的可选阶段；其他设计、场景、环境、测试、
静态候选和归因阶段不随资料情况被跳过。功能规格分析的来源追溯与复核包含逐行映射和
规格复核两个步骤；无可映射输入文档时只跳过逐行映射，规格复核仍检查功能点与检查点。
这些开关必须使用布尔值；例如字符串 `"false"` 会在启动前被拒绝。

验证文档继续维护既有 `kind: design`/`verification`：行为组、检查点、场景结果矩阵
在同一规格内；逐行物理映射在 `docs/spec/verification/` 下。静态审阅与阶段人工解释
在 `docs/reviews/` 下，以免后写分析文字使已有签名测试源码身份过期。
`RunToffee` 的阶段角色标记只说明对应节点真实执行，不自动证明判据独立。
`rtl` 根因分类逐节点核对当前 run/nodeid、原始波形上的信号取值、独立要求和事件级分析，
不再无条件拒绝。缺观察仍保留真实 FAIL 并报告未达成，不通过改标签或跳过复核解决。

## 按任务接入与选择阶段

### 独立复核和试修

`plugin.py` 在加载工作流时把 CASE 选择绑定到在册报告字节、原签名和精确 nodeid。
`review.yaml` 和 `fix.yaml` 各声明自己的工作和验收；不能通过角色名、跳阶段或工具参数补授试修。
`fix` 要求 `ut_authorize_fix: true`、每个选择已有同一首错的 RTL 复现、以及能核对的同配方构建；不要求尚未生成的候选输出。
两个入口都没有通用写文件、shell、测试启动或构建工具。受管 OpenCode 只暴露 UCA 工具；`ReviewUTCase` 仍按操作校验精确 CASE、候选 RTL 及发布路径。

`case_history.py` 读取明确的 `results/<run-id>/receipt.json`，与 `latest` 无关。`review_intake.py` 在执行前核对原件和当前可比输入；工具在 `.ucagent/toffee-ut-reviews/` 开隔离副本。`review_execution.py` 用原包和完整 nodeid 复跑；试修时核对完整输入闭包、实编 diff、输出指纹、种子和实际判定。移动引起的绝对路径失效只保留查阅信用；不能改旧回执来恢复运行资格。

`case_pack.py` 发布四项题录、七行摘要、十三节的 `report.md`、本例 `original.log` 和已有的原波形。`ReviewUTCase` 仅复现时加 `reproduce.md`、`reproduce.log`；试修实际重编复验后才加 `fix.md`、`fix.log`、`candidate.diff`。`results/case-reviews/<CASE>/` 签名绑定原运行、报告和各步交付字节，不随目录打包。总报告直接链接在册 `report.md`，机器摘要独立。
保留签名凭据、原始运行/构建、CASE 目录及对应签名 key。验收后可清理 `.ucagent/toffee-ut-reviews/`，单独打开或继续试修不需要它。旧平铺报告及旧 `docs/case-packs/` 可查阅，已有签名验收仍可核对；工具不往旧路径发布、不搬迁或补签。若同一原运行/节点已经在旧档登记，先请操作者决定如何处理，不并存两份正式材料。

单独 `review` / `fix` 按入口和 CASE 选择分开保存阶段进度，不读写 UT 的 `.ucagent/ucagent_info.json`。长期工程直接启动；Global 当前默认把输入送到新执行工作区，不是本接口的原地续做入口。未用 Global 收取结果时，不把单 Agent 或 Super→Sub 的结果称为 Global 验收。

### 在同一个多 Agent 任务里处理失败用例

`toffee-ut:ut` 可以在交付缺陷报告后继续复核。给 UT 任务设置以下配置，不需要另启 CLI 命令或第二个 Mission：

```yaml
runtime_options:
  ut_case_followup: fix   # none（默认，只做 UT）/ reproduce（仅复现）/ fix（复现后尝试修 RTL）
  ut_followup_cases: null # 默认处理本轮有报告的功能 FAIL；也可填完整 pytest nodeid 列表
```

在 UCAgent `multi` 中，Super 派发 UT 阶段和后续复核阶段。复核 Sub 调用 `ReviewUTCase`：列表、复跑、提交本例记录；获准且确定是 RTL 问题时修改候选 RTL、重新编译并重跑。工具负责隔离副本，不接受模型指定的新工作区路径。最终把检查过的 `reproduce.md`、`fix.md` 追加到本轮现有 CASE 目录，不改写 `report.md` 或原失败。旧的 `prepare-review` 仍可用于独立复核和调试，不在此链路里。

这个阶段以当前有效的全量签名运行为前提；若只想接手已有结果，可以用 `ut_task_stages: [follow_up_failed_cases]` 并填写 `ut_task`。本轮无功能失败时不创建任务副本。没有可重建的原 DUT 配方、构建失败或证据不全时留诊断，不当作修复完成。原版和候选执行目前按 CASE 隔离；同组用例尚不复用候选构建。UCAgent 的 `multi` 当前不与 Master 联用。

### 只接手已有工程的一部分

`toffee-ut:adopt` 包含“任务与边界、相关成果与依赖、阶段安排与人工确认”三个阶段。
它不依赖 schema2 或现成完整运行，`--output` 指向通过 Toffee 检查的已有目录；不调用主流程的
准备函数、不生成骨架、不刷新 input_inventory，也不使既有运行因盘点而失效。
业务文件唯一允许写入的位置是 `<OUT>/docs/reviews/<DUT>-adoption.md`，构建、执行、
通用 shell 和 UTProject 均不在该流程的可用工具面。最终使用真实 HumanChecker 批准，
文本 `Check` 只验证结构与本地引用，不认证语义、执行或主流程进度。

主流程新增两个运行选项：

| 选项 | 默认值 | 作用 |
|---|---|---|
| `ut_task` | 空字符串 | 用户本次任务说明；显式选择阶段时必须非空 |
| `ut_task_stages` | null | null 保持完整配置；非空、无重复的稳定阶段名列表只选择这些工作 |

阶段名来自实际 `ut.yaml`，没有硬编码的安全跳过名单。显式父阶段选择包含其已启用
后代；只选子阶段时，未被选择的祖先保留为容器，不运行父汇总门禁或无关兄弟阶段。
节点名称、原顺序和所选节点的检查不变。禁用或不适用节点不能被选择自动开启，
必须先确认其原有可选配置。局部任务完成不表示全 DUT 通过；缺必要合同或证据时仍
报告依赖，由用户决定扩展任务或停止，不通过局部选择来放松所选检查。

例如当前任务只修 monitor：

```yaml
runtime_options:
  ut_task: 修复 monitor 同拍多通道漏采，并验证受影响路径
  ut_task_stages:
    - env_fixture_implementation
    - evaluate_env_fixture
```

将已确认配置另存为 `task.yaml`。两个入口分别启动，沿用同一个插件 venv 和用户自己的
OpenCode/MCP 会话，不自动启动另一模型 Agent：

```bash
python -m ucagent /abs/workspace MyDUT --output existing_project \
  --plugin ./ucagent/applications/ToffeeUT --workflow toffee-ut:adopt \
  --config /abs/task.yaml --no-history --mcp-server-no-file-tools -hm --tui
```

接入批准并停止旧实例后再启动：

```bash
python -m ucagent /abs/workspace MyDUT --output existing_project \
  --plugin ./ucagent/applications/ToffeeUT --workflow toffee-ut:ut \
  --config /abs/task.yaml --no-history --mcp-server-no-file-tools -hm --tui
```

**历史边界：**此处的 `adopt` 与原 UT 流程仍按工作区保存阶段索引，不自动隔离阶段选择。
切换前操作者应另存需要的 `.ucagent/ucagent_info.json`，再使用 `--no-history`；
该参数只禁止加载，后续仍保存本次进度，不能宣称旧记录已被隔离或自动合并。
同一入口、同一任务选择中断续做时才沿用原进度；不要为接入删除运行产物或历史目录。
接入的完整工件格式和任务执行边界以 `guide_doc/ut_adoption.md` 为准。

## 方法集合与启用范围

10 个问题方法各自保留适用输入、操作步骤、产出、验收和源案例依据：需求边界、观察精度、
行为等价类、实现追溯、退出残余、包分层、合法激励、独立 oracle、checker/运行时、归因证据。
设计导航、执行/复核导航、ucv4xs 项目入口也分别保留，合计 13 个可发现 Skill；阶段给当前
推荐，通用列表允许按问题跨阶段取用，不要求每轮全读。运行时选择入口为
`guide_doc/ut_methods.md`，方法不带生成、执行或计数脚本。

P01–P12 速查卡随执行导航复制；依赖升级、fixture 集中、框架选型、迁移边界四篇 pending
随项目入口作为参考复制，不注册为 Skill、不列入阶段推荐，也不提升为强制验收标准。
读取本身不授权改变锁、环境、工程、发布或删除。禁用 Skill、缺少技能目录时，仍按同一
阶段任务、guide_doc、工具、模板和验收执行；不依赖 Skill 使用记录推进。

这批内容适配自 ucv4xs 实际工作树，含未提交修订；文件指纹、来源路径和适配边界见
[来源记录](../src/toffee_ut/skills/ucv4xs-workflow/references/sources.md)。方法正文、速查卡和
待审参考保留 MPL-2.0 及许可全文，插件代码和工作流为 Apache-2.0；发行元数据声明两者。
wheel/sdist 与工作区复制均包含这些参考，不依赖读取原来的本机 ucv4xs 目录。
案例保留经验和原路径，不打包原工程运行产物，不把历史结果说成本轮复现。

Skill 在初始化时复制，已有运行实例不会自动读取源文件修改；需要重启实例重新复制。
对旧开发资源不添加别名或自动迁移路径；使用新工作区或由操作者移走旧 Skill 资源后重新
初始化，不自行删除现有工作区内容。

## 运行与证据

- RunToffee 使用 Toffee 的原生 managed pytest backend 和不存在的新输出目录；
  串行/xdist 均由同一个 backend 收集和合并，不另造覆盖运行器。直接加载 backend
  保留解析后的 Python import roots，不让 CLI 把旧安装插件放到当前源码前。
  pytest 的缓存和临时文件放在本次运行目录。`results/<DUT>-runs.json` 记录 `full`、每个
  nodeid 完成的 `delta` 和最近未完成的尝试。全量发布后清理已被替代的运行，并保留仍在用的
  定向、覆盖对比基线及 CASE 或审阅引用。清理限于签名属于该 DUT 的运行目录。
  Toffee 每个 worker 分批合并原生 DAT。成功时每个构建发布一份 DAT。进程组超时或取消后，
  RunToffee 清除该轮未提交的 worker 临时产物，保留日志和尝试状态。
- pytest adapter 使用 Toffee 的 phase_record/case_status，不从 JUnit 反推判定。
  记录精确 nodeid、全部阶段、场景、自检类别、实际 fixture 所有的 DUT 来源和请求 seed。
- 阶段可选 `captured_diagnostics` 只提取名称精确匹配 `Captured stdout/stderr/log <when>`
  的标准文本 sections，保留原序及重复，不用 capstdout 等累计视图，不添加日志 handler、
  流重定向或任意属性协议。按 Unicode 码点计数、头部保留，每段 6000 字符，每阶段总共
  12000 字符及 12 段（含空段）；各段保存 name/text、original_chars、retained_chars、
  truncated，字段内含 unit/retention/limits，完全省略段另累计 omitted_sections/omitted_chars。
  cases 文件继续受现有收据 hash/签名保护，不改 verdict 或门禁，不追补历史。
  renderer 将其独立展示为 runtime captured diagnostics, not independent proof；没有字段、
  无输出或关闭 capture 不产生语义结论；日志中 expected/observed、完成及种子声明都不升级
  为独立判据或运行时结构化检查证明。完整字段例子见 `guide_doc/ut_results.md`。
- selftest/shared 的设施自检暂停受管功能组采样。辅助组声明 `capture=False`，可保持局部采样和断言。
  Runner 每个组只汇总一次，检查共享组的累计命中时用同轮功能覆盖产物。
- 禁止环境 PYTEST_ADDOPTS/PYTEST_PLUGINS 或 pytest.ini addopts 暗中改变工具选择。
  conftest 声明的插件仍正常加载，配置项如 asyncio_mode 保留。Toffee 核对实际 worker 数。每次全量先用
  collect-only 取得精确节点，再与实际执行集合对账；收集错误、空集、重复、deselection 或集合变化不发布 full。
- 原生覆盖关联核对 actual fixture class/source 和 manifest 的构建文件，避免只跑
  Python 自检却借用别的 DUT 覆盖。要求引用的构建原件仍在工作区范围内。
- 全量按整工程输入校验。定向结果允许复用未受影响的测试文件。变更限定在实际测试文件
  时，按模块名和路径引用扩展影响范围。共享文件变化或发现无法解析的常见动态加载时，旧
  结果失效。RunToffee 的同一 DUT 全量请求使用非阻塞互斥锁；已有证据须匹配请求 seed、运行环境、
  输入和构建，并具备请求的采集工件才可复用。有更新的同 seed 定向或未完成尝试时执行新全量。
  证据缺失或不适用可以重新采集；签名错误或工件篡改明确报错。纯审阅无需仿真。
  可选 coverage_batch 始终校验显式声明，但剩余缺口、全局阈值和基线审阅状态只提供反馈；
  完整 PASS/FAIL 定向都可证明实际计数。最终 Check/Complete 仍独立检查全部验收条件。
- `receipt.json` 和 DUT 运行索引使用工作区私有 key 作 HMAC。构建和运行在进程内按设备、
  inode、大小、mtime 和 ctime 复用输入摘要。运行收据记录 `cases.json`、`manifest.json`
  的摘要及覆盖和波形的文件版本。覆盖版本变化时核对 Toffee manifest 已有摘要。波形在查询
  或验收引用时才核对对应文件，导出 CASE 时对实际交付副本计算摘要。总日志、JUnit 和覆盖网页
  可直接用于排查。若内容变化未反映到文件版本，基于版本的复用可能漏检。
- manifest 的 committed/coverage_complete 与硬件 PASS 分开。UNCERTAIN、覆盖未达目标、
  推断要求、跳过和排除范围不能计入 PASS。真实设计失败允许以 FAIL 交付；验证设施
  错误必须修复。结构验收不证明激励合法、oracle 独立或行为全集完整，仍需语义复核。
  新运行的回执记录启动解释器、Toffee 版本和导入位置，以及环境中的 `uc-xcomm` 发行版本。
- api_tests/random 在原角色、场景、native 和 seed 条件下接受 PASS 或已核验的 call
  阶段 RTL FAIL。FAIL 路径复用交付的当前问题归因及逐节点的原始波形复核，
  要求场景对应 confirmed 要求、当前 open rtl 问题和本 DUT 匹配的 native manifest
  身份；已知设施错误、未确认或缺证据的失败不豁免，设施自检仍须 PASS。定向阶段不
  附加完整回归、覆盖或无关残余关闭要求，不改写 raw FAIL，也不放宽最终交付门禁。
  该路径同时复用已知 failure-only 检查，仅检查当前失败节点的函数身份（含参数化/类），
  不因有效issue放过空模板，也不扫描未选中的模板来扩大定向实现范围。
- 实现门禁及场景批次排除已知 failure-only 空体（仅立即 pytest.fail、assert False 或
  raise AssertionError，可带文档说明），不依据错误消息关键字或问题分类判断；模板创建
  阶段仍允许失败占位。实际 API/比较后保留的 FAIL 不受此规则豁免或降级。这里只拒绝
  能明确识别的空体，不推断任意 Python 调用/fixture 已完成合法刺激和检查。
- 报告投影只消费已校验的 current run 和维护合同；纯渲染器不运行测试、不读测试实现、
  不修改 cases/receipt，也不按异常文本猜实现状态或合并根因。raw、非 selftest 功能候选、
  selftest 分开计数；每个 case 保留全部阶段、角色、声明种子、原生登记、构建身份和原件
  链接。当前失败用例逐例关联独立的 open CASE 报告，同一疑似机制使用共同 BUG 编号；未归因失败仍列出。失败数、文档数、疑似 BUG 组数分别记账，均不能代替已确认根因数。
- 人读场景到 case 表保留所有维护场景、要求/basis、范围理由、call 候选 nodeid 和原始
  case 结果，未执行和排除项不因没有详细 case 而消失。它不改变结构化证据或计数，
  多标签/多节点只作多对多追溯，不自动产生实现、原生执行、比较或完成信用。
- scenario 的 stimulus/expected/oracle/completion 与 requirement 来源/basis 是计划合同，
  不是实际比较、逐 UID 完成或 oracle 独立性的运行证明；缺少的实际字段明确披露，不能从
  PASS、标签、错误字符串或覆盖计数补造。requested/declared seed 都不证明 native 生效。
  runtime 只显示收据已有字段；源码 hash 表和完整 build 原件链接到 receipt/manifest，
  源码映射使用排序、紧凑 JSON 的 SHA-256 标识，避免复制完整 hash 表。没有收据字段的
  工具提交、构建选项及跨版本同刺激结论不作证明。
- summary 管理生成区块，链接从 docs/README.md 出发（results 用 `../results/`）；
  保留机器证据原义与区块外的人工说明，final 依据当前证据核对生成内容。问题正文示例见
  `guide_doc/ut_results.md`。设计侧逐例复核的[本机案例研究与两份 HPM 报告](examples/case-reports/README.md)说明如何保留修复假设和反证；交付渲染回归见 `tests/reports/test_reports.py`。

## 当前限制与测试范围

目录职责参考 ucv4xs MainBTB、RAS、uBTB 的单模块工程和 `docs/tutorials/bpu-first-ut.md`：区分设计依据、环境、事务、判据和用例，从入口文档找到运行方式。实际工程布局与组件引用由 Toffee 检查。插件不复制 ucv4xs 的多 DUT 容器和构建脚本，也不导入其运行代码；
采用已有工程时，该工程自身的运行依赖（例如 ucv 包）仍需安装到同一个 venv。

本实现不迁移 schema1、旧 UnitTest、标记覆盖或旧 WaveInfo 协议。ToffeeUT 的独立
WaveInfo 使用 pywellen 读取 FST/VCD；默认原生捕获在登记 DUT 时设置运行内的唯一
waveform 路径，不调用 Step、reset 或 immediatewrite，仍由原 fixture Finish。
运行收据绑定波形文件版本、nodeid 与原生实例身份。多个用例共用一个实例时，该波形不作为单例证据。需要确认 RTL 时，检查器打开本轮该节点的原件，在报告指定的时刻逐信号核对观察值。保留被 open 报告引用的原件，缺失时不能靠摘录通过验收。迁移既有问题时，在原签名运行上重新取值，保留历史交付，不把旧轮观察写成当前观察。
根因解释仍需对照独立规格审查。

历史依据：`git show -s 5b23ce67` 记录了逐测试波形要求的目的——避免用静态标签或虚构的失败确认动态 Bug。ToffeeUT 随 `0f955c74` 接入该证据约定。此前在原波形被清理后仍要核验观察，因此保存了签名窗口；现在以报告引用的原件为准。

Native seed 必须由实际 fixture 接入，
记录请求值不等于已经证明原生种子生效。共享 origin 的 first/last 不提供完整逐例
覆盖归因，场景标签也不证明相应比较已经发生。

插件回归使用临时工作区，验证契约、配置、模板和真实 Toffee/pytest adapter；构建
调用使用受控替身校验 argv、输出和取消，不编译额外示例 DUT。真实 RTL 全流程须在
用户选择的实际 DUT 上运行，不能用插件回归结果声称硬件验证已跑通。


# RTL2Spec 工作流与工具参考

安装和运行命令见 [README](../README.md)，实现结构、测试与打包方法见[开发与验证](development.md)。

<a id="dvspec"></a>

## DVSpec 与 RTL2Spec

DVSpec 定义标准，也提供公共库。RTL2Spec 直接使用它的 YAML 草稿、解析与校验、设计模板、验证计划和索引渲染器，以及通用知识库。[手册、模板与示例](../README.md#查看生成结果)可独立阅读。关闭 `ReadDVSpec` 只影响任务中的查阅操作，不会关闭模型校验。

RTL2Spec 根据实际赋值和协议条件筛选候选，核对源码、端口和采证范围，并在 DVSpec 生成的计划和索引末尾追加 `rtl2spec-view` 标记。导出时，RTL2Spec 从 YAML 重新生成计划和索引，逐字节核对正文和标记。这个标记只用于 RTL2Spec 交付，不是 DVSpec 对其他工具的要求。

## 工作流与验收

通用 RTL 和香山任务都必须先建立 DVSpec 模型，无需另选建模工作流。填写方法见[模块记录指南](../src/rtl2spec/guide_doc/verification_model.md)。

主流程分五步：采集 RTL 证据 → 建模并生成验证计划和索引 → 编写图文设计与质量报告 → 独立复核源码 → 最终验收。XiangShan 工作流的实现结论来自 Chisel/Scala 源码与同 commit、同配置的 RTL；通用工作流的结论来自 `inputs/{DUT}/` 中已捕获的 Verilog/SystemVerilog 源码。可选需求说明用于核对设计意图，无法确认的内容保留为 `OPEN-*`。

[设计文档](../README.md#查看生成结果)从一个具体问题讲起，再解释中英文术语，功能说明先串起主通路，再[逐组件](../src/rtl2spec/guide_doc/design_document_guide.md#按组件说明功能)写“功能和特性描述”和“接口和数据流”。接线、时钟与复位单独成章，按需加寄存器、软件配置、边界、性能及模块专题。通过正文链接查附录中的行为依据、接口分组、端口和寄存器明细；香山设计的背景资料与图源按[资料版本](../src/rtl2spec/guide_doc/xiangshan_input_guide.md#先辨认微架构和资料版本)核对，不取代当前 RTL。设计附录集中列出适用性、开放项、范围与证据索引。验证计划和双向索引只从模型生成；修订判据或分档时改 YAML 后重新生成，不直接改 Markdown。

同一次运行中可继续修订草稿、同步 metadata 和验收。设计图源保留在设计文档中。启动新一轮生成前选择空的输出目录，或由用户自行归档并清理旧产物，插件不会自动打包、删除或覆盖旧文件。

各工作流都使用 UCAgent 的 `--output` 目录（工作流中为 `{OUT}`）。模型、双向索引、设计文档、验证计划、质量报告和各类复核验收记录位于目录根部，RTL、端口清单和 `manifest.json` 位于 `evidence/`。调用及阶段耗时记录在 `logs/`。完整布局见 [README](../README.md#查看生成结果)。

建模阶段即检查采证、引用、范围和生成结果；草稿阶段进一步核对图文与模型。完整字段、状态与引用规则见[设计文档写法](../src/rtl2spec/guide_doc/design_document_guide.md#从系统到功能再到接线)和[验证计划核对方法](../src/rtl2spec/guide_doc/verification_plan_guide.md#核对交付)。规则允许多对多追溯、共享接口、有理由的不适用项及额外说明表；检查通过不代表实现语义或硬件功能正确。

软件寄存器映射的适用性、偏移/位段/复位值的校验范围及复杂译码处理见[生成指南：软件寄存器映射](../src/rtl2spec/guide_doc/design_document_guide.md#内置寄存器与字段)。[宽计数器完整示例](../src/rtl2spec/guide_doc/counter_example.md)展示同址读写不同义、跨字节快照和提交到到期的周期计算。

香山模块的输出应先在概览中说明其在整核中的位置，再用功能章节解释派发、提交、冲刷等主路径。时序图应区分队列就绪与受阻等关键场景；图下只保留面向读者的说明，证据索引和图源统一放在附录，并在验证计划中按图 ID 定位激励与采样点。完整文档由任务工作区生成，不随仓库保存示例产物。

## 启动配置

`rtl2spec --config rtl2spec.yaml` 读取 YAML 中的 `rtl2spec` 区块选择工作区、模块和工作流，其余区块按 UCAgent 的配置层级加载。用 `rtl2spec --init` 选择 `generic`、`xiangshan` 或 `xiangshan-fmagent-analysis` 模板。`--config` 同时指定导出目标，已有文件会保留。配置文件缺失、YAML 格式错误或启动字段无效时，命令会报错并以非零状态退出。

| 字段 | 用途 |
| --- | --- |
| `rtl2spec.workspace` | 必填。工作区路径；相对路径以 YAML 所在目录为基准，支持绝对路径和 `~` |
| `rtl2spec.module` | 必填。精确顶层模块名 |
| `rtl2spec.workflow` | 必填。`generic-design-document`、`xiangshan-design-document` 或 `xiangshan-fmagent-analysis` |
| `rtl2spec.output` | 默认 `outputs`。工作区内的空目录或尚不存在的目录 |
| `rtl2spec.mode` | 默认 `run`；`reuse` 跳过整个上游生成，须提供 `rtl2spec.source`，并至少开启 `rtl2spec.export_docs` 或 `toffee_ut.enabled` |
| `rtl2spec.export_docs` | 严格布尔值，默认 `true`；额外平铺导出到固定 `<workspace>/<DUT>_Doc/` |
| `rtl2spec.source` | `reuse` 的文档输出目录，相对 YAML 文件解析，也支持绝对路径和 `~`；硬件从当前工作区获取 |
| `toffee_ut.enabled` | 严格布尔值，默认 `false`；接续独立的 `toffee-ut:ut` 单元测试 |
| `toffee_ut.workspace` | 默认 `verification`，相对上游 workspace 解析，也支持绝对路径和 `~` |
| `common.agent.backend.key_name` | UCAgent 后端；三个模板均使用 `codex` |
| `skill.use_skill` | 在启动 YAML 顶层写 `skill: {use_skill: false}` 可关闭可选分析方法；采证、起草、复核及最终验收照常执行 |
| `template_overwrite.GENERIC_CONFIG` | 通用 RTL 的文档配置标签；实际编译选项仍来自输入目录中的 `rtl2spec.json` |
| `template_overwrite.XS_CONFIG` | 香山生成时使用的配置类名 |

启动配置中直接写明的配置标签覆盖工作流的环境变量默认值，不需要额外 export。可在同一 YAML 中增加 UCAgent 支持的配置区块；`rtl2spec` 和 `toffee_ut` 区块只接受上表中的对应启动字段。选择不同模块或不同参数时分别保存配置，并使用独立的工作区或输出目录。

`rtl2spec --init generic` 和 `rtl2spec --init xiangshan` 生成的配置默认启用 `fmagent.enabled`。启动器据此为通用 RTL 或香山自动选择对应的 `-fmagent` 工作流；裸选 `rtl2spec` 应用时默认使用香山 FM-Agent 工作流。若要跳过 FM-Agent，在启动 YAML 中设置 `fmagent.enabled: false`，启动器会选择 RTL-only 工作流。配置文件放在输入目录之外，避免被作为 DUT 源码捕获；它与工作区可以分别存放。

直接调用 UCAgent 可单独运行文档工作流；`rtl2spec` / `toffee_ut` 启动字段中的 `workspace`、`output`、`mode`、导出及接续开关由 `rtl2spec --config` 入口处理。直接运行时用命令行指定工作区、模块和输出目录，并显式选择相应的 `-fmagent` 工作流或 `rtl2spec:xiangshan-fmagent-analysis`；选择不带后缀的设计文档工作流会使用 RTL-only 流程。

## 可选接口定义

生成前可在工作区放置 `inputs/<DUT>.interfaces.json`，无需在 YAML 中开启。每个接口可用 `purpose` 说明整组端口的用途，附录“接口分组”保留原文。端口可选填有效电平、采样或驱动时钟、边界寄存、存在条件和电源域。端口明细将同组端口相邻列出，逐项保留用户声明及核对结果，RTL 独立观察的属性另标来源。参见[字段、完整 JSON 示例和核验规则](../src/rtl2spec/guide_doc/interface_definition.md)。生成时绑定输入原文摘要，专家评审 ZIP 包含原始 JSON，发送前请确认可共享。轻量文档复用不重新核验输入。

## 专家评审包

通用 RTL 和香山工作流（含 FM-Agent 变体）在最终验收时自动生成 `{OUT}/{DUT}_ExpertReview.zip`，无需开启 `export_docs`。最终阶段通过后即可发送 ZIP；接收方从包内 `README.md` 开始阅读，可运行 `sha256sum -c SHA256SUMS` 核对文件。包内包含原始验收记录、正式文档、RTL、端口及相关源码，不代表仿真或形式化验证已通过。`reuse` 的轻量文档导出不重新验收，也不生成评审包。

正式文档只有两份：`{OUT}/{DUT}_design_document_zh.md` 说明模块如何工作和接入系统，`{OUT}/{DUT}_verification_plan_zh.md` 说明如何验证。两份文档与工作区的验收原件逐字节一致。模型、双向索引、质量报告、复核记录、源码和图册属于评审附件。

### 离线图册

设计文档直接引用同目录 `diagrams/` 中的 SVG，图源可在“查看图源”中展开。此功能默认生效，不要求阅读端安装图形插件。生成端优先用 Graphviz `dot` 布局框图；未安装时按连接逐行绘制箭头。时序图、草图和[香山定位图](../src/rtl2spec/guide_doc/xiangshan_input_guide.md#标出模块在核中的位置)只用 Python 标准库。香山定位图使用当前源码中已核对版式的昆明湖原图；原图或许可版本不匹配时，按核实的连接重绘。图片缺失、与图源不符或生成环境改变时，核对图源并重新执行 `metadata` / `generic_metadata`，再复核和验收。

`runtime_options.rtl2spec_export_figures: true` 额外在专家包中提供按图号索引的正式图册和独立图源。有框图时该图册要求生成端 `PATH` 中有 `dot`；默认 `false` 不生成正式图册，但保留正文插图及待核草图附件。全程离线，不向在线服务提交 RTL 或图源。

解压专家包，从首页进 `figures/README.md` 看 SVG 和对应源文件；接收方无需绘图工具。图册只收录本次验收设计的图，不收工作区任意图片；无图时说明原因而不造图。格式、支持的 Mermaid/WaveDrom 子集和条件化时序示例见[设计文档指南](../src/rtl2spec/guide_doc/design_document_guide.md#画一张能复核的图)。

需要专家提供额外连线或实测记录的图，在设计文档的附录“补图需求”查“待专家补图”。每行都有一张可展开图源的参考草图，区分有依据的观察点与待核关系，并注明未关闭的开放项、缺失资料和补齐条件。专家包将草图及可编辑图源单列在 `figures/sketches/`，不占正式图号，详见[图表位置与补图示例](../src/rtl2spec/guide_doc/design_document_guide.md#读者在哪里需要图或表)。

## 轻量文档包导出

`export_docs` 默认开启，固定导出到 `<workspace>/<DUT>_Doc/`，原 outputs 不变。run 在本次生成完成后导出；reuse 从相对 YAML 解析的 source 导出。纯 reuse 只需启动字段和源文档，workspace 可新建、workflow 仍必填；无需工程、agent 配置、旧 mission、硬件或模型环境，不重新运行采证和源码复核。导出前核对模型、设计行为、计划和索引；有 `validation.json` 时还会核对交付文件摘要。

导出规则：

- 所有流程均需 `<DUT>_model.yaml`、`<DUT>_design_document_zh.md`、`<DUT>_verification_plan_zh.md` 和 `<DUT>_trace.md`。除 `xiangshan-fmagent-analysis` 外还递归选取 `specs/**/*_spec.md`，零 spec 和空 spec 允许。Markdown 按原文件名和原字节平铺，正文引用的 SVG 保留在 `diagrams/`，不复制无关图片。
- 来源同名即失败；目标同名同内容则保留，不同内容或类型冲突则失败。全部预检后复制，不覆盖冲突、不清理其他文件、不自动重试或回滚。
- 导出目录不得与 source、outputs 或 verification 双向重叠。成功打印来源和目标，纯导出返回 0。

导出与单元测试接续独立：都开启时先导出，再准备并启动验证；导出失败阻断接续，后续失败保留文档包。都关闭时 `run` 仅生成文档，`reuse` 报配置错误。

## 单元测试接续

`rtl2spec.mode: run` 下，导出与接续均关闭时直接启动文档工作流；任一开启时，上游以 `--loop --exit-on-completion` 在子进程中运行。只有上游退出状态为 0 或 1，并且本次更新的 `.ucagent/ucagent_info.json` 为同一 DUT、含阶段记录且 `all_completed: true`，才进入导出或接续。接续会在验证工作区以 `--application toffee-ut:ut --mcp-server --loop --exit-on-completion` 运行下游任务。`rtl2spec.mode: reuse` 则直接使用源文档，跳过上游工作流及完成记录检查。

下游使用独立的 `toffee-ut:ut`。共享配置为 `common.agent`、`single.agent`、显式配置的 `single.direct` 和 `single.launch`、`multi.global.agent`、`multi.super.agent`、`multi.sub.agent`、`lang` 和 `runtime_options`。共享配置存放于验证目录 `.rtl2spec-toffee-ut/config.yaml`，权限为仅当前用户可读写，可能含服务凭据。RTL2Spec 启动器继承进程环境，不为接续读取 `.env`。

硬件输入来自当前工程。香山 fresh 直接读取 `.cache/generation-{DUT}.json` 的 RTL 路径及同目录 `filelist.f`，不再次调用生成脚本、不猜测缓存。整体 reuse 只在当前结果缺少可用 RTL/filelist 时调用一次既有入口。参数、模块或工作区不匹配时停止诊断。Generic 保留 `rtl2spec.json` 中的顺序、include、宏和参数；picker 的 slang 解析和仿真使用同一编译集合。

Generic 参数由 Picker 的 `--rtl-param NAME=VALUE` 同时应用于前端解析和生成的 DUT 包。`runtime_options.ut_simulator` 可选 `verilator`（默认）、`vcs` 和 `uvs`，`picker` 与所选仿真器必须位于 `PATH`。接续只接受 SystemVerilog 编译输入；FIRRTL/GSim 直接使用 `toffee-ut:ut`。后端配置见[仿真器指南](../../../../docs/content/02_usage/15_simulators.md)。

接续在新工作区执行完整验证。启动器在上游运行或文档导出前检查以下 `runtime_options`：

- `ut_documents` 默认登记 `{DUT}_Doc` 和 `{DUT}/README.md`，也可只登记 `{DUT}_Doc`；`ut_document_mode` 允许 `auto` 或 `provided`，交接时固定为 `provided`。`ut_rtl_dirs` 仅登记 `{DUT}_RTL`。不要用空列表或其他目录替换这些输入。
- 留空 `ut_task`，不要指定 `ut_task_stages`、`ut_dut_package` 或 `ut_native_build_recipe`。如需限定任务或阶段，请单独启动 ToffeeUT。参考模型、Mock、种子、并行度等兼容配置会传给下游。
- UVS 不支持 `ut_line_coverage: true`；关闭行覆盖时不能指定非空的 `ut_native_coverage_thresholds` 百分比表。开启 `ut_case_followup` 需选择 `langchain`、`blank` 或 `opencode` 后端。模块名不能是 `shared`（忽略大小写）、`ut_project` 或 `guide_doc`。

验证目录包含 `{DUT}/`（Python DUT 包）、`{DUT}_RTL/`（保持相对结构的分析源码）、`{DUT}_Doc/`（文档及插图）及独立 `.ucagent/`。启动器在交接前静态核对 Picker 包中的 `DUT{DUT}` 类、`SIMULATOR` 声明和同名 `libUT{DUT}.so` 的 ELF 标识。下游通过 `RunToffee` 执行用例，结果在 `ut_project/results/<run-id>/`。完整编译集合通过 filelist 传给 Picker；Generic 的静态分析集合是配置列出的源文件，香山则使用目标 RTL 及上游 evidence manifest 登记的相关源码。工具探测会在 PATH 前加入当前 Python 可执行文件所在目录，Picker 与所选仿真器都按这份子进程 PATH 检查。包生成后，独立 Python 子进程会导入实际 wrapper 并动态加载原生库；商业仿真运行时未就绪时会保留导入日志并停止接续。

`{DUT}/README.md` 提供目标、配置和文档路径，保留原有说明和 Generic 输入 README。RTL2Spec 在接续前检查模型中的模块名和配置，在调用 Picker 前比对顶层 RTL 文件与模型中的 `rtl_sha256`。任一检查失败都会停止接续。顶层文件的摘要不能证明所有依赖和编译参数都没变，复用文档时仍需核对这些输入。

工作区导出与验证目录使用同一份已校验的文档快照。ToffeeUT 使用交付的 Markdown 文档和 DUT 包，执行和结果按其自身规则验收。随文档交付 YAML 不代表下游已逐项执行验证计划；从 RTL 推导的材料也不能作为独立规格确认需求。已有 DUT 包、准备记录或运行状态时请选择新验证工作区；构建失败保留 `.rtl2spec-preparation/` 日志和部分产物。

## FM-Agent 管理

通过以下命令分别管理源码、依赖和本地路径。fetch 和 install 会显示操作提醒并请求确认；使用 `-y` 或 `--yes` 可跳过询问。非交互运行需提供该选项。一键脚本同样接受并传递该选项。

| 命令 | 参数与行为 |
| --- | --- |
| `rtl2spec fmagent fetch` | `--fmagent-root`、`--repo`、`--branch`。默认获取 `https://github.com/fmagent-project/FM-Agent` 的 `main@6544919f9cbcbcc6aba75cc56edc05a6d0901b4f`，已有有效 checkout 继续复用 |
| `rtl2spec fmagent install` | `--fmagent-root`；要求已有源码，调用其 `bash install.sh` 准备 `root/.venv`，可显式透传 `--with-dsh`、`--with-erlang`、`--with-chisel` |
| `rtl2spec fmagent bind` | `--fmagent-root`、`--fmagent-python`；仅保存路径，可绑定尚未准备依赖的源码并提醒；缺源码报错 |
| `rtl2spec fmagent status` | `--fmagent-root`、`--fmagent-python`；显示路径及来源，本地短时检查源码、解释器、Python 导入和原生配置 |

`status` 检查 FM-Agent 自己的 Python 3.12+、依赖导入及原生配置，不验证模型凭据或外部工具是否可执行。就绪返回 0，环境未就绪返回 1，参数/本地 TOML 错误返回 2。fetch 的来源/提交/分支差异只作本地提醒：默认目录按默认值或显式值比较，自定义目录仅比较显式值；不修改 remote、切换已有 checkout 的分支或清理用户改动。新建 checkout 使用默认官方来源时固定上述提交；显式 `--branch` 或其他 `--repo` 使用所选分支（未指定分支时为 `main`），不应用默认提交，不登记 submodule。

管理命令（独立 `bind` 除外）共用路径选择：**显式参数 > 进程环境 > 插件本地 TOML > 默认值**。环境变量为 `RTL2SPEC_FMAGENT_ROOT`、`RTL2SPEC_FMAGENT_PYTHON`；不读取任何 `.env` 来选择这些路径。路径支持 `~` 和相对路径并转为绝对路径，空字符串按未提供处理。Python 默认选定 root 下的 `.venv/bin/python`，只能由 root 同层或更高层的 Python 覆盖；例如环境 root 不继承 TOML Python，显式 root 不继承环境 Python。

`status` 显示实际使用的路径。默认源码位置是管理目录下的 `third_party/FM-Agent/`，绑定文件是同一管理目录下的 `rtl2spec.local.toml`，与执行命令的目录无关：

- pip 从 wheel、包索引或远程 Git 安装时，管理目录为 `~/.ucagent/rtl2spec/`，同一用户的这些安装共用绑定，不写入 `site-packages`。
- 从保留的本地目录安装（含 `-e`）时，管理目录为该应用源码根目录 `ucagent/applications/RTL2Spec/`。普通安装的来源目录不再存在时使用用户目录。

绑定文件示例：

```toml
[fmagent]
root = "/absolute/path/to/FM-Agent"
python = "/absolute/path/to/FM-Agent/.venv/bin/python"
```

独立 `bind` 按 **显式参数 > 本地 TOML > 默认值** 选择保存目标，不读取临时 `RTL2SPEC_FMAGENT_*`；root/python 仍按同层配对。它只更新两个路径字段，保留其他表、字段和注释，不修改 shell 配置或任务 YAML；进程环境仍可临时覆盖保存值并显示提醒。损坏 TOML 需要修正，或在路径选择时同时显式指定 root/python 绕过；bind 不能覆盖无法解析的文件。

源码用户也可在 UCAgent 仓库根目录执行 `bash ucagent/applications/RTL2Spec/scripts/install.sh --python python`。脚本用指定的 Python（默认 `python3`，需含 pip）普通安装应用，再用同一环境顺序执行 fetch/install/bind。可用 `--skip-fetch`、`--skip-install`、`--skip-bind` 跳过对应动作；三个全跳过时只装插件。脚本支持 `--fmagent-root`、`--fmagent-python`、`--repo`、`--branch`，其中 `--fmagent-python` 要求 `--skip-install`，用于绑定已有解释器。跳过 fetch 时，install/bind 要求已有源码。脚本显示本次选定的路径，安装成功后保存 root 和其 `.venv/bin/python`；跳过安装时保存选定的已有解释器。使用 `--skip-bind` 可保持原绑定。失败时保留已完成步骤。原生安装的网络及用户工具/配置影响按 FM-Agent 文档处理。

`--init` 仅导出任务模板。FM-Agent 路径由管理子命令处理。

### 可选自动规格准备

`rtl2spec --config` 默认在证据阶段前准备 FM-Agent 规格；显式设 `fmagent.enabled: false` 时运行五阶段，不检查 FM-Agent 环境。配置项为 `mode`（`run` 或 `reuse`）、`resume`、`isolate` 和项目内相对路径 `submodule`。`run` 调用原生 `chip --only-spec`，需已有 FM-Agent 环境；`reuse` 使用输入项目已有的 `fm_agent/`，不启动生成，也不需要 FM-Agent 环境。`reuse` 不接受 `resume` 或 `isolate`。`--init` 仅导出模板，不检查或写入 FM-Agent 路径。

Generic 输入位于 `inputs/{DUT}/`，包含 RTL 和 `rtl2spec.json`；XiangShan 输入位于 `third_party/XiangShan/`，`submodule` 指向分析范围。CLI 按 `enabled` 选流程。直接使用 UCAgent 时，裸 `rtl2spec` 默认选 `xiangshan-design-document-fmagent`；显式选带 `-fmagent` 后缀的流程默认开启，不带后缀则默认关闭。若另有 `enabled` 配置，必须与这次选择一致。

启用后阶段顺序为准备、证据、建模、草稿、源码复核和验收。准备结束时，项目中的 `fm_agent/` 与存在的 `.codegraph/` 永久迁至 `{OUT}-fmagent/`，不自动搬回。`{OUT}` 和 `{OUT}-fmagent` 必须为空或不存在，并位于输入项目及 Git 仓库之外。下一次 reuse 前，操作者手动将旧 `fm_agent/` 复制回输入项目，并使用新的空输出目录。

准备完成后，五个下游阶段分别将实际发现的 spec 和 info 列为须读取的参考文件。info 可缺省；已有文件仍需按阶段读取。进入建模阶段时，系统把所有 `*_spec.md` 按原层级和字节复制到 `{OUT}/specs/`；info 留在完整运行副本中。没有 spec 时仍创建空目录并继续，不检查正文质量或模块覆盖，也不修订规格内容。

输入、配置、权限、进程、迁移或复制失败会阻止后续阶段并保留已有数据，不自动回迁、删除或重试。Generic 的 `inputs/` 父目录保持只读；fresh 运行若需在该目录下创建 FM-Agent 原生归档，可能因权限失败。按运行日志处理输入布局后再启动；不自动放宽权限或切换 reuse。

### 香山 FM-Agent 分析

用 `rtl2spec --init xiangshan-fmagent-analysis` 创建模板，准备 `third_party/XiangShan` 后以 `rtl2spec --config` 启动。阶段顺序为层次化采证、FM-Agent 分析、建模、草稿、源码复核、最终验收。分析卡和约束保留在 `{OUT}-fmagent/`；本流程不生成 `{OUT}/specs/`。最终验收生成专家包，包含两份正文、模型、索引、质量报告、根及子模块 RTL、预处理视图、端口清单和 FM-Agent 交接资料。

| `fmagent.analysis` 字段 | 默认值与用途 |
| --- | --- |
| `max_depth` | `2`。DUT 为第 0 层，记录超出范围的实例 |
| `max_modules` | `24`。捕获模块上限，超过时停止 |
| `scala_map` | `{}`。按 RTL 模块名指定 `path` 和 `class`，路径相对工作区且位于香山 Scala 源码目录 |
| `review_states` | `true`。检查“编码、状态与复位”中公开状态的复位记录 |
| `review_reset_port` | `reset`。精确匹配的 RTL 复位输入名，缺少该输入时记录跳过原因 |

`fmagent.mode: run` 需要已绑定的 `chip >= V0.2`。`fmagent.mode: reuse` 使用工程中与当前证据匹配的原生 `fm_agent/`，检查保存的交接快照，无需加载 FM-Agent 环境。将生成目录和已有 `.codegraph/` 加入工程本地 Git 排除规则，保持工程源码工作树干净。`rtl2spec.mode: reuse` 则只从 `source` 取已有双正文，跳过全部生成阶段，适用于独立导出或接续验证。

默认获取的 `6544919f` 含 `chip V0.2`。香山与 Generic 规格流程仍执行 `chip --only-spec` 规格分支，原生目录新增模式记录，S1 按 `phases.json` 续跑，依赖标题优先精确匹配，跨模式续跑会报错。已有显式来源和绑定继续生效。

升级到新的编译回执后，所有香山流程（包括普通香山）会因旧回执失效重编一次。之后，保持源码、配置和 RTL 编译结果一致时，跨模式切换只重捕获各自的证据。分析运行应从证据阶段开始。输入或分析快照不匹配时，保留失败目录与日志，修正来源后选择空输出目录重新开始。文档问题按行号修订并重跑 `review`、`lint` 和 `finalize`。映射格式和状态记录示例见[分析指南](../src/rtl2spec/guide_doc/fmagent_analysis_guide.md)。

## 后端配置

在启动 YAML 中修改 `common.agent.backend.key_name` 并添加该后端所需的 UCAgent 配置。使用其他后端时，先配置并验证同等权限限制；后端权限验证方法见[开发与验证](development.md#开发与验证)。

## 插件工具

UCAgent 在工作流中调用 `RTL2SpecCommand`，并通过 `Check`、`Complete` 验收阶段：

| 香山 action | 通用 action | 用途 |
| --- | --- | --- |
| `preflight` | `generic_preflight` | 单独诊断输入、配置和所需环境；证据操作已包含预检，无需重复执行 |
| `evidence` | `generic_evidence` | 生成或捕获 RTL、端口和源码摘要；通用输入同时记录预处理配置与源码映射 |
| `related_sources` | `generic_related_sources` | 登记确实参考的相关 Scala 模块或输入文件 |
| `ports` | `generic_ports` | 根据当前证据生成端口明细辅助骨架 `evidence/ports.md`，补充逻辑分组、说明和时钟域后用于写作 |
| `model_init` | `generic_model_init` | 根据顶层赋值提示写入、优先级、握手、计数或状态候选，只在模块 YAML 缺失时初始化骨架。见[机器记录指南](../src/rtl2spec/guide_doc/verification_model.md) |
| `model_render` | `generic_model_render` | 复核模型并生成验证计划和双向索引；不写设计正文，不覆盖手改视图 |
| `scaffold` | `generic_scaffold` | 校验本次证据后，从模板创建设计文档和质量报告草稿并返回新建和保留的路径；重试只补缺失文件，不覆盖已有编辑 |
| `metadata` | `generic_metadata` | 更新设计导航、事实字段和证据摘要，生成设计文档的本地 SVG 并折叠图源 |
| `validate` | `generic_validate` | 草稿诊断：字段与表格、端口、追溯、源码位置、签核声明、图源与插图的一致性、短图注和附录图示依据 |
| `review` | `generic_review` | 为当前文档生成 `semantic_review.json` 问题；模型变化时重新复核全部行为，仅改局部设计时按 BEH-* 依赖指纹保留未受影响的答案 |
| `lint` | `generic_lint` | 复核诊断：包含草稿检查，并验证每个行为的复核项、源码位置和当前摘要 |
| `finalize` | `generic_finalize` | 检查全部最终内容与生成限制，更新报告，发布 `validation.json` 和专家评审 ZIP |

正常路径为 evidence → related_sources（需要时）→ ports → model_init → 填写模型 → model_render → scaffold → 填写草稿 → metadata → 源码复核/review → finalize；各阶段记录日志后 Complete。validate/lint 用于需要诊断时，正常收尾不要求连续重复 validate、lint 和 Check。Check/Complete 始终核验当前内容；final 阶段还要求当前有效的验收记录。

端口验收直接核对实际 RTL、ports.csv 和端口明细，不要求辅助骨架逐字保持原样。partial 生成在 finalize 时就必须保留 Open/Deferred 的 `OPEN-GENERATION-PARTIAL`，并在质量报告说明受限范围；不要求说明使用固定的英文关键词。检查依据与取舍见[Checker 设计](architecture.md#checker-设计)。

复核记录格式与完整例子见 [源码复核指南](../src/rtl2spec/guide_doc/source_review_guide.md)。记录证明引用和复核项完整，不证明行为已通过动态或形式化验证。finalize 后不再手工回填验收结果；若修改设计或证据，先重新 metadata/review，再 finalize。

每个 BEH-* 的七类复核证据都须与设计附录对应的 E-* 和模型实现 SRC-* 的共同源码范围相交，`no_deterministic_fact` 也遵守此规则，并额外引用仍为 Open/Deferred 的 OPEN-* 解释缺口。赋值事实只对比支持范围内的赋值、条件与事件；端口和行为事实的检查边界见[插件原理与设计](architecture.md#源码复核与最终验收)。

质量报告使用[质量复核模板](../src/rtl2spec/templates/document_quality_review.md)的唯一一级标题和六个有序二级区块，每块填写具体发现或限制，不能只留下表头、全空行或子标题。报告里的统计数字和自然语言结论仍需对照当前复核记录审阅。

调用时传入 `module` 和 `config`。需要把相关源码纳入证据时，先读取相关模块，再传入 `related_modules`：

```python
RTL2SpecCommand(action="evidence", module="Sbuffer", config="DefaultConfig")
RTL2SpecCommand(action="related_sources", module="Sbuffer", config="DefaultConfig", related_modules=["Helper"])
RTL2SpecCommand(action="generic_evidence", module="GenericBlock", config="Generic")
RTL2SpecCommand(action="generic_related_sources", module="GenericBlock", config="Generic", related_files=["helper.sv"])
```

将 `Helper` 替换为本次确实读取的 XiangShan Scala class 名；若它支撑文档结论，就在附录“行为依据”引用对应的 `E-REL-*` 并在设计附录的证据索引定义，若只用于上下文核对，则只进入质量报告，不在设计文档列为行为依据。

通用工作流的 `related_files` 必须是 `inputs/GenericBlock/` 下的相对 POSIX 路径；工具会拒绝绝对路径、路径穿越、重复路径和顶层 RTL。输入目录发生变化后，旧 evidence 会失效，必须选择空的输出目录并重新开始一轮生成。

单次工具调用默认上限为 3660 秒。将 `--application rtl2spec` 与另一个显式 `应用ID:工作流名` 组合可复用公共工具和 Checker；选择 `--application rtl2spec:generic-design-document` 可运行文档工作流。修改插件资源后必须重新启动工作流，重新加载工作流 YAML 并更新工作区中的 guide_doc。

## 常见问题

- **找不到插件或同名冲突**：确认 pip 与 ucagent 使用同一 Python 环境；源码调试使用 `--application rtl2spec --override 'plugin.search_paths=["/绝对路径/UCAgent/ucagent/applications/RTL2Spec"]'。
- **环境检查失败**：XiangShan 工作流按诊断补齐工具或子模块，确认模块及配置 class 名正确；通用工作流检查 `inputs/{DUT}/rtl2spec.json` 指定的文件顺序、include、宏和参数；未提供配置时需要唯一顶层源文件。完整输入例见[通用输入指南](../src/rtl2spec/guide_doc/generic_generation_guide.md)。选择 XiangShan 工作流时要求 Bash、Git、Curl、Make 的 `--version` 能正常执行，通用工作流不依赖这组 XiangShan 工具链。
- **工具不可见**：检查 `tools.selected_tools` 与 `tools.ignore_tools`，勿屏蔽工作流所需工具。
- **验收失败**：按 `Check` 指出的文件和位置修复；按诊断选择草稿修订、metadata、review 或 finalize。修复损坏的 manifest 或越界软链接后，可以直接重新 Check，不需要靠重启清除失败状态。`stale review` 表示文档/源码已变化，须重新复核；`stale acceptance` 表示交付物已变化，须重新验收。输入配置变化后应选择空输出目录重新捕获证据。
- **相关模块证据缺失**：XiangShan 工作流先读取实际支撑结论的 Scala 模块，再执行 `related_sources`；通用工作流先读取 `inputs/{DUT}/` 下的源码，再执行 `generic_related_sources`。在附录“行为依据”引用生成的 `E-REL-*`，并把它加入设计附录的证据索引。不要仅因为文件存在就把它列为参考文件。
- **修改插件资源后仍使用旧内容**：重新启动工作流并重新生成工作区的运行资源。

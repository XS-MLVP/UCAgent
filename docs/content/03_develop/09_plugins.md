
# 应用与插件的开发和发布

UCAgent 按扩展提供的能力区分两种项目。

- **Application（应用）** 声明至少一个 `Plugin.workflows`，为完整任务提供工作流入口，例如 `toffee-ut` 和 `formal`。可以用 `ucagent run SOURCE --app <app-id>` 启动。
- **Plugin（插件）** 的 `Plugin.workflows` 为空，通过 `--plugin <id-or-path>` 接入任务，提供 Tool、Checker、Skill、guide_doc、命令或 hook 等能力。应用也可以贡献这些能力。

两类项目共用 `Plugin` 描述符、`ucagent.plugins` entry point 和本地 `ucagent-plugin.toml` 清单。安装后通过 entry point 发现，源码开发时也可以配置搜索路径。Global 从发现的扩展声明建立工作流目录，实际任务激活所选的扩展及其工作流所属应用。

按 ID 选择应用或插件时，加载器先查已安装发行包和配置的搜索路径，两个来源同时匹配会报歧义。两者均无匹配时，才查找框架安装目录或源码树中的 `ucagent/applications/` 集合。

`ucagent/applications/RTL2Spec/` 提供了文档生成应用，`ucagent/applications/DesignWithPPA/` 则展示了自定义 Tool、Checker、模板、Skill 与工作流的组合方式。

应用可以用 `Plugin(default_workflow="review", ...)` 指定默认工作流，值必须是该应用在 `workflows` 中声明的工作流名。启动应用时 优先使用选择器中的显式工作流名，其次使用声明的默认工作流，再依次选择与应用 ID 同名的工作流和首个声明的工作流。`plugin validate` 的 `default_workflow` 字段显示实际生效的默认工作流名。

## 应用选择与组合 { #application-selection }

`--app` 可重复，值为应用 ID 或 `应用ID:工作流名`。一个裸应用使用其默认工作流；多个应用必须且只能有一个值显式指定工作流，其他应用只提供公共能力。参数顺序不决定工作流归属。重复应用、空工作流名和多个工作流入口均报错。

```bash
ucagent run Adder --root ./workspace --app toffee-ut
ucagent run Adder --root ./workspace --app toffee-ut:ut --app formal
```

第二条命令还加载 Formal 的应用级能力，需要先安装 Formal 或配置其搜索目录。`--plugin` 只加载没有工作流的普通插件。

配置使用同一种选择器列表：

```yaml
applications:
  - formal
  - toffee-ut:ut
plugin:
  selectors: []
  search_paths: []
```

`plugin.search_paths` 提供本地应用与插件项目或集合目录；发现不等于激活。应用选择器使用清单中的 ID，本地源码通过搜索路径定位。CLI 提供的 application 列表整体替换配置中的 `applications`；CLI 插件列表同样替换 `plugin.selectors`。`ucagent/setting.yaml` 声明默认列表 `[toffee-ut]`。个人偏好、项目和工作区配置均可替换该列表。纯框架工作区使用 `applications: []`。

应用任务默认启用内置插件 `dvspec`。运行 `ucagent --plugin-help dvspec` 可查看设计和验证规范的位置，任务中可用 `ReadDVSpec` 查阅规范。上例的 `plugin.selectors: []` 会禁用默认插件；若要与其他插件一起使用，请在列表里保留 `dvspec`。未选择应用时不会自动启用它。

附加应用只贡献应用级能力，如 Tool、Checker、公共 guide_doc、Skill、命令和 hook；它的工作流 YAML、阶段、模板、专属资源及依赖不跟随激活。公共能力必须满足自己的配置和依赖要求；工具仍受当前任务的工具筛选规则约束。贡献的名称须与内置能力和其他已启用扩展区分。

内部 `workflow_ref` 是解析后的完整身份（例如 `toffee-ut:ut`），用于恢复校验和 Global 任务结果校验，不是额外的用户配置。`workflow_config_file` 是独立文件基线接口，不能与不同的应用工作流同时选择。`management.catalog.application_selectors` 用于目录来源，不是应用执行列表；只有具体任务选择才适用唯一工作流规则。

## Python 导入与公共接口

框架内部代码可直接从所属模块导入；插件则应使用下面明确公开的接口，插件内部各模块之间可使用相对导入。内部单元测试可以直接导入被测实现，而公开接口测试则围绕这些入口进行验证。

根包公开以下接口：

`AgentBackendBase`, `Argument`, `BaseReadWrite`, `BatchTask`, `Checker`, `CommandRequirement`, `CommandSpec`, `Config`, `EmptyArgs`, `ExecutionRequest`, `ExecutionResult`, `LocalExecutor`, `ManagerTool`, `OperationCancelled`, `OperationFailure`, `PLUGIN_API_VERSION`, `Plugin`, `PluginContext`, `PluginError`, `PluginLaunchContext`, `PluginLaunchHooks`, `PluginWorkflow`, `PreparationOptions`, `ProcessDispatcher`, `ProcessExecutor`, `UCTool`, `VerifyAgent`, `WorkspacePreparation`, `load_runtime_config`, `prepare_new_task`, `read_workspace_identity`, `runtime_progress_path`, `stop_task_execution`, `task_directory`, `resolve_agent_config`, `explain_agent_config`, `to_mcp_tool`。

应用专用启动器可调用一次 `prepare_new_task(workspace_root=..., source=..., dut=..., workflow_ref=..., workflow=...)` 准备编号 Single，保存返回的任务路径。续跑时用 `task_directory(root, task_id, dut_name, workflow, task_name=None)` 定位已创建的任务，通过 `read_workspace_identity(path)` 核对模式、DUT、工作流和准备状态。应用可用 `atomic_json(path, value)` 保存自己的绑定记录，用完 `DirectoryLease(lock_path)` 后须调用 `close()`。

监督器用 `runtime_progress_path(path)` 定位任务进度，核对本次观察标识后，向 `stop_task_execution(root, task_id, client_id)` 传入同一份进度中的任务和执行编号。Master 确认对应进程结束后调用才会成功。执行已更换时，重新核对任务，勿沿用旧进度。

版本和包信息保留 `__version__`、`__author__`、`__email__`、`__description__`、`banner` 和 `SOURCE_TREE_RUNTIME`。需要定位运行中的安装时，可以读取 `ucagent.__file__`；框架内部从 `ucagent.version` 导入版本信息。

```python
from ucagent import Checker, UCTool, Plugin, PluginWorkflow
from ucagent import OperationCancelled, OperationFailure
from ucagent.util.file_policy import is_file_writeable
from ucagent.util.log import info, warning
```

插件命令使用 `OperationCancelled` 和 `OperationFailure` 表达运行时取消与失败，这与运行时内部处理的异常类型完全一致。根包按需加载接口，导入基础扩展类型不会提前初始化应用入口、界面或模型提供方。

下列专用模块仅支持表中列出的名称，未列出的属性不属于插件公共接口。已在根包导出的类型仍建议从根包导入；`ucagent.core.checkers` 可作为短类名解析的命名空间传给解析函数，已有配置中的完整类路径继续有效。

| 模块 | 支持的名字 |
| :--- | :--- |
| `ucagent.core.checkers` | `BashScriptChecker`, `BatchTask`, `Checker` |
| `ucagent.core.checkers.base` | `format_stage_args_examples` |
| `ucagent.core.plugins` | `load_plugin`（加载依赖应用的 Python 能力，不激活其工作流） |
| `ucagent.core.workspace.preparation` | `rtl_source`、`picker_export_command`、`PICKER_SIMULATORS`、`simulator_rw_mode` |
| `ucagent.util.config` | `get_config` |
| `ucagent.util.persistence` | `atomic_json`, `DirectoryLease` |
| `ucagent.util.diff_ops` | `append_ignore_file`, `get_current_branch`, `get_dirty_files`, `get_untracked_files`, `git_add_and_commit`, `has_untracked_files`, `init_git_repo`, `is_dirty`, `new_branch` |
| `ucagent.util.file_policy` | `deepest_matching_write_entry`, `is_file_writeable`, `normalize_relative_path`, `resolve_workspace_path`, `wildcard_entry_overlaps`, `write_entry_has_wildcards` |
| `ucagent.util.functions` | `dump_as_json`, `find_files_by_glob`, `find_files_by_pattern`, `fmt_time_stamp`, `import_class_from_str`, `load_json_file`, `load_ucagent_info`, `make_llm_tool_ret`, `match_pattern_list`, `rm_workspace_prefix`, `save_json_file` |
| `ucagent.util.log` | `debug`, `echo`, `echo_g`, `echo_r`, `echo_y`, `error`, `info`, `log_msg`, `str_error`, `str_info`, `warning` |
| `ucagent.util.markdown` | `ensure_markdown_file_heading_spacing`, `ensure_markdown_heading_spacing` |
| `ucagent.util.test_tools` | `ucagent_lib_path` |
| `ucagent.util.waveform_viewer` | `WAVEFORM_METADATA_LOCK`, `WAVEFORM_VIEWER_MARKER`, `WaveformViewerProtocolError`, `build_waveform_metadata`, `build_waveform_viewer_markdown_link`, `build_waveform_viewer_url`, `load_waveform_metadata`, `normalize_waveform_viewer_payload`, `parse_waveform_viewer_markdown_link`, `resolve_workspace_path`, `serialize_waveform_metadata`, `validate_waveform_metadata`, `waveform_viewer_semantics`, `write_waveform_metadata` |

对于只接受相对路径的插件，先用 `ucagent.util.file_policy.normalize_relative_path` 拒绝绝对路径和越界路径，再用同模块的 `resolve_workspace_path` 检查符号链接是否指向工作区外。后者单独使用时将开头的 `/` 视为工作区根目录。路径检查不替代读写权限检查。

例如，读取内置应用的描述符：

```python
from ucagent.core.plugins import load_plugin

loaded = load_plugin("toffee-ut")
print(loaded.plugin.name, [flow.name for flow in loaded.plugin.workflows])
```

通过 `load_plugin` 返回值的 `.plugin` 访问描述符。用 ID 查找本地项目时，可传 `search_paths=["./my-apps"]`。默认会检查插件依赖；如果只想查看声明而不验证运行环境，可传 `check_dependencies=False`（跳过检查不代表工作流可直接执行）。

波形接口中的 `WAVEFORM_METADATA_LOCK` 是框架和插件共享的同一把锁，插件不能复制该锁或在导入时另建替代锁。`functions`、`diff_ops` 等模块可以通过模块别名调用表中列出的函数，但允许导入模块并不意味着其中的所有属性都是公开接口。

例如，日志函数使用 `from ucagent.util.log import info`，波形路径函数使用 `ucagent.util.waveform_viewer.resolve_workspace_path`。`RuntimeHost`、`Console` 和私有界面组件属于框架内部实现，插件应始终通过公开的扩展接口接入。

插件模板、Skill 源脚本和生成 Python 的代码字符串都遵守同一套导入约定。`tests/test_plugin_import_boundaries.py` 负责校验插件源码和支持名单，`tests/test_public_api.py` 负责校验公共对象身份、异常传播和冷启动导入。


## 同仓维护的内置与可选插件

`ucagent/core/plugins.py` 从 `ucagent/applications/` 加载应用和无工作流的 DVSpec 插件，从 `ucagent/plugins/` 加载 Lemmas 等能力插件。框架 wheel 内置 ToffeeUT、DVSpec 和 Lemmas。ToffeeUT 和 Lemmas 的独立包要求 `UCAgent>=2.8.0,<4.0.0`。插件各自管理依赖、入口、配置、资源、测试和维护命令，不向核心的依赖清单、默认配置或 Tool/Checker 导出表写入插件专有内容。

| 内容 | 维护位置 |
| :--- | :--- |
| 插件 API、加载机制、许可证、版权声明、通用贡献流程和漏洞报告渠道 | UCAgent 核心及仓库根目录 |
| 清单、打包配置、依赖、实现、工作流、资源和测试 | 各插件目录 |
| 插件专用忽略规则、编辑规范、文件属性、使用与维护说明 | 各插件目录，可继承仓库通用规则 |
| 核心和仓库公共 CI | 根目录 `.github/workflows/` |
| 插件安装、验证、打包和安装态测试命令 | 插件目录中的脚本或 Makefile |

子目录的 `.gitignore`、`.editorconfig` 和 `.gitattributes` 只是局部维护辅助文件，并非运行插件所必需；按实际需要保留即可，避免把插件专有规则扩散到整个仓库。插件维护者在本地基于同一提交的 UCAgent 运行验证，新增插件无需修改根目录的 CI workflow；只有当公共插件接口或仓库级基础设施发生变化时，才需要同步更新对应核心文件。

当前同仓应用如下。各应用的运行依赖、案例及维护命令见对应 README：

| 项目 | 应用选择器 | 主要用途 |
| :--- | :--- | :--- |
| [ToffeeUT](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/README.md) | `toffee-ut:ut` / `toffee-ut:adopt` / `toffee-ut:review` / `toffee-ut:fix` / `toffee-ut:bug_review` | DUT 单元测试、接手现有工程、逐例复核和试修、独立调试 |
| [Formal](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/README.md) | `formal:formal` | 基于 SystemVerilog Assertions 的形式化验证 |
| [DesignWithPPA](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/README.md) | `design-with-ppa:unit-design-tdd` / `design-with-ppa:repo-module-tdd` | 测试驱动 RTL 设计与 PPA 优化 |
| [RTL2Spec](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) | `rtl2spec:xiangshan-design-document` / `rtl2spec:generic-design-document` 及各自的 `-fmagent` 变体 / `rtl2spec:xiangshan-fmagent-analysis` | 根据通用 RTL 或香山源码生成中文设计文档和独立的验证计划 |
| [UniUVM](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/README.md) | `uniuvm:verify` | 使用 SystemVerilog 和 UVM 进行验证规划、环境搭建、仿真回归与覆盖率补测 |
| [ACT4](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/README.md) | `act4:privileged-suite-generation` / `act4:unprivileged-suite-generation` / `act4:xiangshan-v3-handoff` | RISC-V ACT4 测试资产生成、验收与交接 |

[UniUVM](../04_case/uniuvm.md) 的发行包名为 `ucagent-uniuvm`，要求 `UCAgent>=2.10.0,<4.0.0`。安装兼容的正式版框架后，在仓库根目录一并安装生成器和应用。

```bash
app=ucagent/applications/UniUVM
python -m pip install "./$app/packages/ucuvmgen" "./$app"
ucagent plugin validate uniuvm
```

框架 wheel 内置 ToffeeUT 工作流。为 `toffee-ut:bug_review` 准备独立工作区的 `toffee-ut prepare-review` 命令由独立包 `ucagent-toffee-ut` 提供。开发版请按[同源码配套安装](../01_start/00_installation.md#local-wheels)。以下以 RTL2Spec 为例，要求 `UCAgent>=2.6.0,<4.0.0`。

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent plugin validate rtl2spec
```

运行时使用 `--app rtl2spec:xiangshan-design-document`。源码开发可配置 `plugin.search_paths` 指向 `ucagent/applications/RTL2Spec`。工作区独立于应用实现，所选工作流自动定位并复制随包资源。

### 仓库政策与插件专属说明

同仓插件使用根目录的 `LICENSE`、`NOTICE.md`、`CONTRIBUTING.md`、`SECURITY.md` 和
`CODE_OF_CONDUCT.md`。通用贡献流程、行为准则及漏洞报告渠道只在根目录维护，插件用链接
引用，不要求每个插件各放一套同名文件；CLA、CCLA 同样沿用仓库约定。第三方代码或资产
随附的许可证与归属声明仍需保留。

按读者要完成的任务安排文档。`README.md` 给首次使用者：怎样启动、怎样找到结果。操作者的续跑、配置与排障放在应用的 `docs/`；维护者查入口、改规则、运行测试和打包时读 `docs/development.md`。可参考 [Diátaxis](https://diataxis.fr/) 区分教程、操作、参考和解释，不必为小插件凑齐四份文件。

`guide_doc/`、阶段提示和工具诊断面向正在执行任务的 Agent，应写清输入、动作、产物、验收条件、缺失证据时的下一步，并附上可直接参照的完整工件示例。开发历程、旧协议对照、未实现的提案和机器安装记录不应写进运行指南；同一份规范只在一处维护，其他文档直接放链接即可。

### 发行包中的许可证

发行包的许可 metadata 必须与所包含的代码和资产一致。以沿用根目录 Apache-2.0 许可的 RTL2Spec 和 DesignWithPPA 为例，`setup.py` 在 setuptools 构建期间复制根目录 `LICENSE`、`NOTICE.md`，构建结束后清理临时副本。sdist 包含这两个文件和构建脚本，从解压的 sdist 构建 wheel 时可直接使用随包副本。wheel 将副本存放在 `.dist-info/licenses/` 中。随包分发采用其他许可证的文件时，还须保留其许可和归属信息。

在插件的 `pyproject.toml` 中声明：

```toml
[project]
license = "Apache-2.0"
license-files = ["LICENSE", "NOTICE.md"]
```

`license-files` 的路径以插件项目目录为基准，不能写成 `../../LICENSE`。构建入口必须在
setuptools 读取项目配置前准备文件，同时支持普通安装、可编辑安装和源码包重建。发布前
核对 sdist 与 wheel 中的文本和根目录文件逐字一致；不要通过手工复制维护第二份许可证。

## 名称约定

一个插件通常有四种名称，分别服务于目录、Python 打包、插件选择和代码导入：

同仓插件的项目目录建议使用 PascalCase（大驼峰），如 `DesignWithPPA`、`RTL2Spec`。
这是目录风格约定，加载器不依赖目录名的大小写。

| 层级 | DesignWithPPA 示例 | RTL2Spec 示例 | 用途 |
| :--- | :--- | :--- | :--- |
| 项目目录 | `DesignWithPPA` | `RTL2Spec` | 文件系统路径 |
| 发行包名 | `ucagent-design-with-ppa` | `ucagent-rtl2spec` | pip 安装和发行包 metadata |
| 插件 ID | `design-with-ppa` | `rtl2spec` | entry point、清单、CLI 选择器 |
| Python 包名 | `design_with_ppa` | `rtl2spec` | Python `import` 路径 |

插件 ID 必须匹配 `^[a-z0-9]+(?:[._-][a-z0-9]+)*$`：仅可使用小写字母和数字，分隔符 `-`、`_`、`.` 只能出现在非空片段之间。同一 Python 环境和同一次 UCAgent 运行中 ID 必须唯一；不要为废弃名称保留兼容入口，以免插件发现和配置解析产生歧义。

必须保持完全一致的是清单 `name`、`ucagent.plugins` entry point 的键以及 provider 返回的 `Plugin.name`；清单 `entry` 与 entry point 的值也应指向同一个 provider。项目目录和 Python 包名无需与插件 ID 字面一致，示例里的大小写及 `ucagent-` 前缀也不是强制加载规则。`--plugin` 只接受插件 ID 或项目路径，不能用发行包名或 Python 包名代替插件 ID。工作流名遵守同样的 ID 字符规则，在所属插件内唯一，按 `<插件 ID>:<工作流名>` 选用。

## 标准项目结构

```text
DesignWithPPA/
├── ucagent-plugin.toml
├── pyproject.toml
├── README.md
├── Makefile
├── cases/
├── scripts/
├── src/
│   └── design_with_ppa/
│       ├── __init__.py
│       ├── plugin.py
│       ├── ppa.py
│       ├── assets/
│       ├── checkers/
│       ├── workflows/
│       ├── guide_doc/
│       ├── templates/
│       └── skills/
└── tests/
```

只创建实际发布的资源目录。纯 Tool、纯 Checker、纯 Skill 或纯 guide_doc 项目属于插件；声明工作流的项目属于应用。后续可以在同一发行包中增加其他贡献，无需修改 UCAgent 核心包。
运行时脚本可放在包内的 `scripts/`；测试和维护配置放在插件项目根目录。
同仓插件遵守相同结构，项目根位于 `ucagent/applications/<项目目录>/`。加载器按清单定位项目，
不依赖父目录名称。标准结构不要求保留空目录。

### 按变更原因划分模块

[ISO/IEC 25010 的模块性](https://www.iso.org/standard/78176.html)关注一处改动会波及多少其他组件。设计模块边界时可用下面三个问题自检（前文的目录树仅作参考，并非加载器强制要求）：

| 设计问题 | 在扩展里的做法 |
|---|---|
| 哪两件事会因不同原因而改变？（[Parnas：信息隐藏](https://doi.org/10.1145/361598.361623)） | 阶段顺序和提示归工作流，验收判据归业务规则，解析文件或取得执行证据归相应的业务模块。改变报告的读取方式，不应迫使每个 Checker 改写判据。 |
| 调用者为回答一个业务问题，需要知道多少细节？（[Ousterhout：深模块](https://web.stanford.edu/~ouster/cgi-bin/cs190-winter18/lecture.php?topic=modularDesign)） | 给出能直接回答问题的接口，如“此条执行属于哪个构建”。让读取方处理路径、版本和来源校验。只有一项简单判断时直接写在规则里，无需再包一层类。 |
| 同一个决定要手工同步几次？（[DRY：同一项知识只维护一份](https://media.pragprog.com/titles/tpp20/dry.pdf)） | 阶段 Checker、工具和离线命令若要作同一判断，应调用同一条规则。两个工作流都读同一份报告，不代表它们有同样的写权限或通过条件。 |

复用框架已有的阶段管理、批次处理和工具接口。另一个应用碰巧处理同一种文件时，先核对它认定成功的条件；只共用适用的证据读取方法，不必连同它的整套工作流和权限一起搬过来。

入口尽量用命令名或业务对象命名。如果应用包含多个工作流，可以把各自的启动代码放在同名 YAML 旁边，由 `plugin.py` 显式登记；纯工具插件不需要工作流目录。可以用两个小测试检验项目是否好维护：让新接手的同事只凭工作流名或工具名找到对应实现，再举一个“表面看似通过、实际必须拦截”的反例检查规则是否清晰。详见[如何写一条可核对的 Checker 规则](07_checkers.md#从阶段目标写到验收规则)。

## 本地引导清单

源码态项目根目录必须包含 `ucagent-plugin.toml`：

```toml
schema_version = 1
name = "design-with-ppa"
entry = "design_with_ppa.plugin:get_plugin"
python_path = "src"
```

清单只允许这四个字段：

- `schema_version`：当前必须为 `1`；
- `name`：稳定插件 ID，必须和 provider 返回的 `Plugin.name` 完全一致；
- `entry`：`module.path:provider` 形式的 provider；
- `python_path`：Python 导入根，接受一个非空路径或非空路径列表。第一项必须在当前项目根内，供 provider 导入；后续项可指向依赖项目（如 `../OtherApplication/src`）。相对路径以当前项目根为基准。

清单和 `python_path` 仅用于本地源码加载。安装后的 wheel 使用发行包 entry point，
不依赖本地清单，但 wheel 中可以保留同一份项目清单用于源码开发和审查。

## 安装态自动发现

以下是 DesignWithPPA 当前 `pyproject.toml` 的 metadata 摘录，用于展示 `ucagent.plugins` entry point。开发自己的插件时，应替换为该项目的发行包名称、版本号和依赖范围：

```toml
[project]
name = "ucagent-design-with-ppa"
version = "0.4.7"
requires-python = ">=3.11"
dependencies = [
  "UCAgent>=2.6.0,<4.0.0",
  "uc-toffee[runner]>=2.4,<3",
  "vcdvcd>=2.3.5,<3.0.0",
  "pylibfst>=0.2.1,<0.3.0",
]

[project.entry-points."ucagent.plugins"]
design-with-ppa = "design_with_ppa.plugin:get_plugin"
```

核心和插件必须安装到同一 Python 环境。先按 UCAgent 安装说明安装核心，再安装插件的
本地目录、wheel 或已经发布的发行包；不能假定示例包已在 PyPI 发布。`requires_ucagent`
和发行包的 UCAgent 依赖范围应一致，下限使用实际验证过的版本。

安装后，Python 的 distribution metadata 会提供发现信息。以下命令从仓库根目录运行，要求已安装满足上述版本范围的 UCAgent。若当前检出的核心版本较低，请按 `ucagent/applications/DesignWithPPA/README.md` 的配套源码步骤验证：

```bash
python3 -m pip install ./ucagent/applications/DesignWithPPA
ucagent plugins
ucagent plugin validate design-with-ppa
```

启动设计任务前，按上表中 DesignWithPPA 的 README 准备工作区及对应流程的外部工具。

`plugins` 列出可发现的应用和插件，每行用 Tab 分隔 ID、类型（`application` 或 `plugin`）和简介。简介来自 `Plugin.description`，折叠为单行并限制在 80 个字符内。截断处显示 `...`。
`apps` 使用同样的格式，只列出应用。两个命令都会加载 provider 读取描述符，跳过依赖可用性检查。provider 的标准输出和加载失败诊断会写入 stderr。
`plugin validate <id-or-path>` 校验扩展 API、资源、管理工具声明、扩展级 Python 依赖和外部命令。源码运行跳过 `requires_ucagent` 版本检查；发布前还应在安装框架 wheel 的环境中、从源码树外验证。JSON 返回 `kind`、`launch_hooks` 和 `workflows`，其中列出的工作流专属依赖不在本命令中检查。

## 源码态配置搜索

使用源码项目时，在用户设置、工作区设置或 `--config` 等启动配置中设置 `plugin.search_paths`；应用工作流基线只有选定应用后才加载：

```yaml
plugin:
  search_paths:
    - "/opt/ucagent-plugins"
    - "{WORKSPACE}/local-plugins"
```

该字段必须是字符串列表，经过正常配置分层与 `{WORKSPACE}` 模板解析。每个路径可以：

- 直接指向包含 `ucagent-plugin.toml` 的插件项目；
- 指向包含多个插件项目的集合目录，UCAgent 只检查非符号链接的一级子目录。

路径必须存在；不会递归扫描整个目录树。发现时只读取严格清单，按 `name` 精确匹配后才
导入 provider。若安装态 entry point 和搜索路径存在同 ID，启动会列出安装 distribution
和本地清单路径并报歧义；不得依赖来源优先级静默选择。

`plugin.search_paths` 中的相对路径以声明它的 YAML 文件所在目录为基准。用 `--override` 传入的相对路径以调用目录为基准。需要引用工作区时使用 `{WORKSPACE}`。

Master/Global 启动子任务时会传递已解析的应用来源，本地来源固定为绝对清单路径。子任务沿用该来源，不会因工作目录改变或已安装的同名应用而重新选择。仅作为配置引用来源的应用不会因此激活工作流或运行时扩展。

从仓库根目录使用源码应用。以下将 DesignWithPPA 的默认案例准备到 `./workspace`；按 ID 启动前，先消除该 ID 的安装态与源码搜索路径冲突。

```bash
ucagent plugin validate ./ucagent/applications/DesignWithPPA
make -C ucagent/applications/DesignWithPPA prepare-verilog-case VERILOG_WORKSPACE="$PWD/workspace"
ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --app design-with-ppa --override 'plugin.search_paths=["./ucagent/applications/DesignWithPPA"]'
```

如果 `./config.yaml` 的 `plugin.search_paths` 已包含 `./ucagent/applications/DesignWithPPA`，也可用该配置查找并启动：

```bash
ucagent plugins --config ./config.yaml
ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --config ./config.yaml \
  --app design-with-ppa
```

配置列表按 UCAgent 的整体替换语义处理。工作区配置覆盖用户配置时，应写出完整的预期
搜索路径列表。

## Provider 与运行时上下文

Provider 返回根包公开的 `Plugin` 描述符。例如，下面展示了 DesignWithPPA 工厂创建 `AnalyzePPA` 的调用；实际 provider 通过 `tool_factories=(create_tools,)` 注册工厂，并在同一描述符中注册工作流和其他能力。

```python
from ucagent import PluginContext

from .ppa import AnalyzePPA, resolve_ppa_config


def create_tools(context: PluginContext) -> list[AnalyzePPA]:
    """Bind the area, timing, and power tool to this task."""
    return [
        AnalyzePPA(
            workspace=str(context.workspace),
            output_dir=context.output_dir,
            write_dirs=list(context.write_dirs),
            un_write_dirs=list(context.un_write_dirs),
            analysis_config=resolve_ppa_config(context.cfg),
        )
    ]
```

描述符的必填身份字段为 `name`、`version`、`description` 和 `root`。可选的兼容与依赖声明如下；`assets` 中的每个路径必须位于 `Plugin.root` 内，`plugin validate` 会检查这些路径和扩展级依赖：

| 字段 | 含义 |
| :--- | :--- |
| `requires_ucagent` | 此扩展兼容的 UCAgent 版本范围 |
| `python_requirements` | 激活此插件前检查的 Python 依赖 |
| `command_requirements` | 激活此插件前检查的外部命令及可选版本/子命令 |
| `assets` | 必须随扩展存在的路径，限制在 `root` 内 |

`Plugin` 的能力字段均默认为空：

| 字段 | 独立贡献合同 |
| :--- | :--- |
| `tool_factories` | 创建一个或多个 `UCTool`；不依赖工作流 |
| `checkers` | 注册一个或多个 `Checker` 子类；不依赖 Tool 或工作流 |
| `guide_doc_paths` | 插件激活时合入 runtime `guide_doc` 的文件或目录 |
| `skill_paths` | 插件激活且 Skill 功能开启时复制的 Skill 集合目录 |
| `skill_entry_point_groups` | `Plugin` 或 `PluginWorkflow` 可声明技能入口组元组，如 `("ucagent.skill_packages",)`。提供者返回包含多个技能子目录的根路径，各子目录带 `SKILL.md`。同一插件内目标名不能冲突。 |
| `workflows` | 可选择的完整配置入口及该工作流专属资源 |
| `manager_tools` | 注册可无参实例化的 `ManagerTool` 子类，由框架调用 `bind(manager)` 绑定当前任务 |
| `runtime_hooks` | 注册[运行期 hook](#runtime-hooks) 工厂，扩展快照、阶段入口和工作交接 |
| `command_factories` | 向实例共享注册表贡献 Console/TUI/HTTP 命令 |
| `launch_hooks` | 通过 `PluginLaunchHooks` 提供自定义帮助和启动前回调 |

所有能力字段都允许先留空，方便分阶段发布并验证插件的 metadata、依赖和资源清单；正式发布时至少应提供一项可用能力或资源。

阶段管理工具仅在工作流 YAML 的 `manager_tools` 列表按工具名声明后启用，例如 `toffee-ut:ut` 的 `manager_tools: [RunToffee]`。`plugin validate` 检查管理工具能否无参实例化、类型和名称。多个插件注册同一个 `ManagerTool` 类时只保留一次；不同类不能同名。工作流 YAML 中不能重复列出同一名称，也不能与任务装配的其他工具重名。通过 `tool_list` 确认工具可用，并验证实际调用结果。

`PluginContext` 在配置解析完成后传给工具工厂，包含：

| 字段 | 合同 |
| :--- | :--- |
| `workspace` | 当前 workspace 的绝对 `Path` |
| `dut_name` | 当前任务的 DUT 名 |
| `output_dir` | 相对 workspace 的输出目录 |
| `write_dirs` | 最终解析的可写目录元组 |
| `un_write_dirs` | 最终解析的禁止写目录元组 |
| `cfg` | 最终解析、已冻结的 UCAgent 配置；不得整体写入日志或报告 |
| `plugin_root` | 当前插件 provider 包目录的绝对 `Path` |
| `processes` | Agent 持有的 `ProcessDispatcher`，子 Agent 获准使用的插件工具共享此调度器 |

工具必须继承 `UCTool`，使用 Pydantic `BaseModel` 作为 `args_schema`，并遵守 workspace 路径和读写策略。一个工厂可以返回单个工具、列表或元组；UCAgent 会拒绝非 `UCTool` 实例，以及与核心、外部或其他插件重名的工具。插件工具与普通工具走同一套过滤流程，因此 `tools.ignore_tools` 和 `tools.selected_tools` 同样适用。

工具可以通过 `UCTool.managed_artifacts` 声明由专用发布或修复工具托管的文件或目录，例如 `{"out/published": "Use PublishResult to publish or repair this artifact."}`。键必须是规范的工作区相对路径（不支持通配符），值说明对应的修复动作。框架在装配阶段统一收集这些声明——即便某个 Sub 自身没有该工具，对应路径也会受到保护：

- **保护范围**：通用文件工具禁止写入、移动、清空或删除受管路径及其祖先目录；读取、对外复制、编辑无关草稿和创建祖先目录仍正常放行。拆分出的文件任务也不能把这些路径作为普通输出直接发布。
- **权限边界**：`managed_artifacts` 只约束通用文件工具，既不会额外授予写权限，也无法限制任意 shell、Skill 或外部后端的原生写入；托管工具自身仍须遵守用户读写策略并校验内容。当阶段将受管文件列为输入时，只要在用户写策略允许范围内，托管工具的合法更新仍可正常验收。
- **适用对象**：只声明必须通过专用工具维护的产物，不要把需要模型直接编辑的草稿路径纳入其中，也不要借此机制自动删除已有损坏文件。

### 在插件工具中执行进程

工具工厂可以保存 `context.processes`，即使禁用了 `RunBashCommand` 也能直接调用它。插件为每次调用选择逻辑 profile，Python 宿主通过 `VerifyAgent(processes=...)` 将 profile 映射到执行器。执行位置由宿主决定，无需向模型暴露相关参数。

```python
from ucagent import ExecutionRequest

request = ExecutionRequest(("iverilog", "-V"), cwd=str(context.workspace), timeout_s=10)
result = context.processes.run(request, profile="compile")
```

- `LocalExecutor` 按原样传递 `argv`，不会自动启动 shell。要在工作区内执行，须显式设置 `cwd`。省略时沿用宿主进程的当前目录。每次调用都会复制宿主环境，`env_overrides` 只对本次调用生效。
- 即使命令以非零状态退出，`ProcessExecutor` 也会返回包含 `returncode`、`stdout` 和 `stderr` 的 `ExecutionResult`。工具负责判断验证证据是否有效。启动失败（`OSError`）和超时（`subprocess.TimeoutExpired`）会向调用方抛出异常。
- 省略 `profile` 时使用 `default`。`ProcessDispatcher()` 只将 `default` 映射到本地执行器。显式传入的映射会替换默认映射。未注册的 profile 会在启动进程前触发 `ValueError`。执行失败时，调度器不会自动转到本地重试。

确保 `PATH` 中有 `iverilog` 和 `vvp`，在仓库根目录运行以下示例。`examples/ProcessPlugin/src/process_demo.py` 中的工具会检查本次编译是否生成了非空文件，确认后才启动仿真并检查输出是否为 `PASS`。两个本地执行器共享工作区、插件文件和临时目录。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from ucagent import LocalExecutor, ProcessDispatcher, VerifyAgent

processes = ProcessDispatcher({"compile": LocalExecutor(), "simulation": LocalExecutor()})
with TemporaryDirectory() as workspace:
    Path(workspace, "Adder").mkdir()
    Path(workspace, "out").mkdir()
    agent = VerifyAgent(
        workspace, "Adder", "out", processes=processes, no_embed_tools=True, no_history=True,
        cfg_override={
            "applications": [],
            "plugin.selectors": [str(Path("examples/ProcessPlugin").resolve())],
            "common.agent.backend.key_name": "langchain",
            "common.agent.langfuse.enable": False,
            "skill.enabled": False,
            "tools.ignore_tools": ["RunBashCommand"],
            "stage": [{"name": "smoke", "desc": "Smoke test", "task": ["Check the adder"], "checker": []}],
        },
    )
    print(agent.get_tool_by_name("RunIcarusSmoke").invoke({}))
```

## 运行期 hook {#runtime-hooks}

把无参工厂放入 `Plugin.runtime_hooks`。按插件和工厂声明顺序调用工厂；同一 hook 类只保留首个实例，不同类同名会报错。工厂可能重复调用，避免在构造时执行任务动作。以下方法均可选：

| 方法 | 调用时机与约定 |
| :--- | :--- |
| `snapshot_sections(cfg)` | 从已解析配置返回 `dict`，用非空字符串作唯一顶层键。值须可安全序列化为 JSON，不含密钥；保留键或重复键会阻断启动。 |
| `validate_runtime_snapshot(data)` | 汇总所有分区并通过框架校验后、写入 `.ucagent/runtime_config.json` 前检查整个快照；无效时抛出 `ValueError`。单独调用 `load_runtime_config` 不会重放插件校验。 |
| `on_stage_start(workspace)` | 首次到达阶段时，在阶段前置命令之前调用。恢复已到达阶段不重复调用。 |
| `stage_work_handoff_blocker(manager)` | 仅在未完成阶段由 StageWork 暂停等待外部输入前，只读核对交接证据。返回 `None` 继续检查，或返回非空的后续操作指令推迟交接。首个阻断生效；异常或无效返回也会阻断。不能代替验收或人工批准。 |

保留键：`schema_version`、`DUT`、`OUT`、`ucagent_python_path`、`plugin_python_paths`、`runtime_options`、`plugin_options`、`launch_context`。下例用 `config_sections` 声明任务 YAML 的 `audit` 配置域，用 `runtime_hooks` 将 `audit.enabled` 导出为快照中的 `example_audit.enabled`：

```python
from pathlib import Path

from ucagent import Plugin


class AuditHook:
    """Expose the resolved audit setting to workspace scripts."""

    def snapshot_sections(self, cfg):
        """Export only the audit flag."""
        return {"example_audit": {"enabled": cfg.get_value("audit.enabled", False)}}

    def validate_runtime_snapshot(self, data):
        """Reject a non-boolean setting before publishing the snapshot."""
        if not isinstance(data["example_audit"]["enabled"], bool):
            raise ValueError("audit.enabled must be a boolean")


def get_plugin() -> Plugin:
    """Register the task configuration section and its snapshot hook together."""
    return Plugin(
        name="example-audit",
        version="1.0.0",
        description="Publish a validated audit flag.",
        root=Path(__file__).resolve().parent,
        config_sections=("audit",),
        runtime_hooks=(AuditHook,),
    )
```

## 启动 hook 与自定义帮助

应用和插件都可以设置 `Plugin.launch_hooks`。`PluginLaunchHooks` 的两个回调默认为 `None`。

| 回调 | 调用时机和返回值 |
| :--- | :--- |
| `cli_help()` | 查看 `ucagent run --app <app-id> --help` 时，将返回的字符串追加到通用帮助。`ucagent plugin show <id-or-path>` 会显示扩展描述和这段帮助，适用于两种项目。 |
| `before_launch(context)` | 启动器准备 workspace、完成配置解析与启动计划校验后调用，早于 Agent 和运行服务的构建。返回 `None` 继续默认启动。返回 `0` 到 `255` 的整数结束本次启动，作为 CLI 退出码。 |

`PluginLaunchContext` 提供 `cfg`、绝对路径 `workspace` 和 `plugin_root`、`dut_name`、已解析的 `output_dir` 设置，以及 `workflow`（`app-id:workflow-name` 或 `None`）。通过 `context.cfg.get_value(...)` 读取已经合并 YAML 层、环境变量、模板和 CLI 覆盖的配置。请将配置视为只读，只读取回调需要的字段。

启动回调按扩展激活顺序同步执行。任一回调返回退出码或抛出异常后，启动器停止调用后续回调并清理临时 workspace 等启动资源。启动回调仅用于启动器的真实任务启动，包括 Global 为所选工作流启动的 Super 进程。托管 Super 的回调须返回 `None`，使框架能完成验证并交付结果。`runtime_hooks` 负责配置快照和阶段开始等已进入运行期的扩展点。

下例是无工作流的 `inventory` 插件。用 `--plugin` 激活后，启动 hook 读取 YAML 中声明的 `inventory` 配置域并列出 DUT 目录内容。`inventory.only` 为 `true` 时，CLI 打印后退出。

```python
from pathlib import Path

from ucagent import Plugin, PluginLaunchContext, PluginLaunchHooks


def cli_help() -> str:
    """Describe the optional inventory-only mode."""
    return "Set inventory.only in YAML to list the DUT directory and exit."


def before_launch(context: PluginLaunchContext) -> int | None:
    """Print the DUT files when inventory is configured."""
    options = context.cfg.get_value("inventory")
    if options is None:
        return None
    for path in sorted((context.workspace / context.dut_name).iterdir()):
        print(path.name)
    return 0 if options.get_value("only", False) else None


def get_plugin() -> Plugin:
    return Plugin(
        name="inventory",
        version="1.0.0",
        description="List DUT workspace contents before launching a task.",
        root=Path(__file__).resolve().parent,
        config_sections=("inventory",),
        launch_hooks=PluginLaunchHooks(cli_help=cli_help, before_launch=before_launch),
    )
```

```yaml
inventory:
  only: true
```

## 运行控制命令

插件可通过 `Plugin.command_factories` 注册交互命令，无需修改 Console、TUI 或 HTTP 的实现。工厂接收当前实例的 `Controller`，返回 `CommandSpec` 序列；`RuntimeHost` 组装注册表时调用它，拒绝命令名或别名与核心、其他插件冲突。

以下只读命令复用已有阶段查询，不创建任务或线程：

```python
from ucagent import Argument, CommandSpec


def create_commands(controller):
    return (
        CommandSpec(
            name="project_stage",
            summary="Inspect a stage in this instance.",
            owner="project",
            arguments=(Argument("index", "int", None),),
            handler=controller.task_detail,
            completion="stages",
        ),
    )
```

在插件已有的 `Plugin(...)` 声明中加入 `command_factories=(create_commands,)`。插件激活后，用户可以执行 `help project_stage`、`project_stage 2`，HTTP `/api/cmd` 也使用同一声明。

传入 `handler` 时直接调用它。省略时，运行层按 `owner` 查找执行器，再调用 `execute(spec.name, arguments, session)`。此时 `owner` 不能是空字符串、`control` 或 `registry`；未注入对应执行器时调用会返回 `unavailable`。

耗时且不占模型槽位的普通处理可声明 `blocking=True`，由注册表提交到共享执行器。需要模型互斥、进度和取消上下文的命令，应显式向共享执行器提交操作，使用 `context.checkpoint()` 等取消边界，并返回可序列化结果；不要自行管理线程或操作 TUI 对象。`CommandSpec.model=True` 是调度元数据，不会单独完成模型槽位预留；实现还需在提交操作时指定 `model=True`。

命令贡献不会自动成为 MCP Tool。需要通过 MCP 暴露时，请另用 `tool_factories` 或阶段管理工具接口；两种入口可以调用同一套业务逻辑，但都不能绕过 Check/Complete 门禁。运行层归属见[架构与工作原理](02_architecture.md)，调用方式见[运行控制](../02_usage/10_runtime_control.md)。

## Checker

`checkers` 中的每一项必须是根包公开的 `Checker` 的子类。激活提供方后，阶段可以用短类名引用它，即使运行的工作流属于另一个应用。以下使用 DesignWithPPA 注册的 Checker：

```yaml
stage:
  - name: check_report
    desc: Check the Markdown report
    task: ["Generate the Markdown report with real line breaks and blank lines around headings"]
    output_files: ["{OUT}/report.md"]
    checker:
      - name: report_format
        clss: DesignMarkdownFileFormatChecker
        args:
          markdown_file_list: "{OUT}/report.md"
          no_line_break: true
```

UCAgent 会把插件的 Checker 注册表显式传给阶段解析器，而不会将类写入全局 `ucagent.core.checkers` 模块。Checker 类名在所有已激活插件间必须唯一，也不能与核心 Checker 重名。完整 dotted path 仍可用于普通可导入类，而通过 `checkers` 显式声明可以提供启动期类型校验、短名引用、冲突检测和插件摘要展示。

### 隔离执行生成代码

Checker 严禁在 UCAgent 主进程中直接导入或执行 workspace 生成的 Python 模块。需要验证 Python DUT、覆盖定义或测试配置时，ToffeeUT 应使用 `RunToffee`；若必须通过执行来检查结构，则应启动带超时、输出上限和副作用隔离的子进程。

使用 `python -I` 启动隔离子进程时，不能依赖 `PYTHONPATH`，因为 isolated mode 会忽略该环境变量。父进程必须显式传入并在子进程中加入 `sys.path` 的路径至少包括：

- 从当前已加载 `ucagent` 包位置推导出的精确 UCAgent import root；
- 当前运行已激活的源码插件 import root；
- 目标生成模块目录和 workspace（必须排在上述受信任运行时路径之后）。

导入顺序是隔离安全的前提：当前 UCAgent 根必须排在 workspace 之前，避免生成目录里的同名 `ucagent` 包遮蔽正在运行的实现。不要根据当前目录名、仓库名、环境变量或其他已安装 distribution 去猜测 UCAgent 路径；无论源码运行、editable install 还是 wheel 安装，都应解析到同一份正在运行的包。

此类 Checker 的测试应同时验证：源码插件能够在隔离子进程中导入当前 UCAgent；目标模块不会进入父进程的 `sys.modules`；子进程对环境变量、模块全局状态和 bytecode 的修改不会污染主进程或 workspace；导入失败、超时和超量输出都会返回有界诊断。

## 独立 guide_doc 与 Skill

`guide_doc_paths` 和 `skill_paths` 属于插件级贡献，选中插件后即可生效，无需指定 `--app`。`guide_doc` 可以声明单个文件或目录；Skill 路径则必须是包含至少一个有效 `SKILL.md` 的集合目录。Skill 的 YAML frontmatter 中，`name` 必须与目录名相同（不超过 64 个字符，匹配 `[a-z0-9]+(?:-[a-z0-9]+)*`，例如 `spec-review` 有效而 `spec_review` 会校验失败），`description` 须非空且不超过 1024 个字符。

`guide_doc` 贡献要求最终配置中的 `guide_doc.enable` 为 `true`；如果当前运行模式禁用了运行时 `guide_doc`，加载带有文档贡献的插件会直接报错，避免把文件复制到不会被读取的位置。插件 Skill 会被复制到：

```text
<workspace>/.ucagent/skills/ext/<plugin-id>/
```

Skill 始终是可选增强能力。最终配置中设置 `skill.enabled: false` 或传入 CLI `--no-skills` 会跳过所有插件 Skill 的复制、工具注册与使用证据门禁，但不会影响同一插件的 Tool、Checker、`guide_doc` 或工作流。阶段配置通过 `ext/<plugin-id>/<skill-relative-path>` 引用已复制的插件 Skill。

### guide_doc 复制策略 { #guide-doc-copy-policies }

框架不随语言配置附带基础 `guide_doc`。如通过 `--guide-doc-path` 提供了基础文档，应用和插件可在配置 YAML 中使用 `guide_doc.core_copy_policy` 将它们与扩展文档组合。下面假定基础文档包含 `common.md`、`interface.md` 和 `obsolete.md`，扩展提供替换用的 `interface.md`：

```yaml
guide_doc:
  core_copy_policy:
    default_action: ignore
    retain:
      - common.md
    override:
      - interface.md
    ignore:
      - obsolete.md
```

四个字段必须同时存在，含义如下：

| 字段 | 行为 |
| :--- | :--- |
| `default_action` | 未在列表中出现的基础文档执行 `retain` 或 `ignore` |
| `retain` | 目标不存在时复制基础文档；插件保留的同路径文件若内容不同，启动失败 |
| `override` | 使用插件文档替换基础文档；插件须提供并保留同路径文件 |
| `ignore` | 不复制基础文档，并移除工作区中同路径的旧副本；插件不得保留同路径文档 |

列表项是相对于 `guide_doc` 根目录的精确 POSIX 文件路径。路径必须使用规范
形式，不能是绝对路径，不能含 `..`、反斜杠、前后空白或重复项；三个动作列表也不能
相交。显式列出的路径必须出现在所选基础文档集合中。插件文档若没有同路径的基础文档，则仅由下述插件文档策略选择。

该配置跟随普通配置分层规则：插件工作流 YAML 可以声明默认组合，workspace 配置、显式
`--config` 和 CLI `--override` 可以继续覆盖它。列表采用完整替换语义，因此覆盖某个动作
列表时应给出该层需要的完整列表。默认保留所有基础文档。

插件自身贡献的文档可通过 `guide_doc.plugin_copy_policy` 选择。该策略适合按最终配置只公开
当前工作流需要的语言或目标文档；模板变量会在策略解析前完成替换：

```yaml
guide_doc:
  plugin_copy_policy:
    default_action: ignore
    retain:
      - "{RTL_CODING_GUIDE_FILE}"
      - design_ut_contract.md
    ignore: []
```

示例中的文件名来自 DesignWithPPA。三个字段必须同时存在。`default_action` 及显式动作只能是 `retain` 或 `ignore`；路径规则与基础文档策略相同，显式路径必须由已激活扩展实际提供。若没有同路径的基础文档，`ignore` 还会移除工作区中该路径的旧插件文档。两者同路径时，保留的插件文档须符合 `guide_doc.core_copy_policy`。

## 工作流及其专属资源

应用通过 `Plugin.workflows` 声明一个或多个 `PluginWorkflow`。同一应用的工作流共享应用级 Checker 和资产，但每次仅加载所选工作流的 YAML 及专属资源。下例摘自 DesignWithPPA 的工作流声明；对应的 `unit_design_tdd.yaml` 设置 `template: unit_design`：

```python
from pathlib import Path

from ucagent import CommandRequirement, PluginWorkflow

from .rtl import build_rtl_template_context

root = Path(__file__).resolve().parent
workflow = PluginWorkflow(
    name="unit-design-tdd",
    config_file=root / "workflows" / "unit_design_tdd.yaml",
    guide_doc_paths=(root / "guide_doc",),
    template_dir=root / "templates" / "unit_design",
    template_target="{OUT}",
    template_context_factory=build_rtl_template_context,
    skill_paths=(root / "skills",),
    command_requirements=(
        CommandRequirement("Picker", ("picker",), version_args=("--version",), required_subcommands=("export",)),
    ),
    runtime_config_keys=("design_with_ppa.max_optimization_iterations",),
)
```

用前面准备的案例和项目配置启动，通过 `--app` 同时激活应用和选择工作流：

```bash
ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --app design-with-ppa:unit-design-tdd \
  --config ./config.yaml
```

`--app` 和 `--config` 可以同时使用。工作流配置为独立基线层；优先级为框架默认与语言、工作流基线、个人偏好、受管默认、选中的项目文件、任务工作区设置、启动预设与本次请求。所选工作流整体替换默认流程。运行快照的 `launch_context` 保存 `config_file`、`applications`、普通 `plugin_selectors`、`workflow_ref` 和 `workflow_config_file`；插件声明的非秘密标量单独写入 `plugin_options`。

插件通过 `Plugin(config_sections=("design_with_ppa",), ...)` 声明顶层业务配置域。名称必须为不重复的小写字母、数字、下划线标识符，首字符为字母；未声明的顶层配置字段在启动时拒绝。此字段属于 `Plugin`，仅声明配置归属，不自动导出到 runtime snapshot。配置数据提供方也可声明这些域，不需要激活运行扩展。

`PluginWorkflow` 必须有 `name` 和 `config_file`；其他资源和依赖字段按需声明：

| 字段 | 启用工作流后的行为说明 |
| :--- | :--- |
| `config_file` | 独立工作流配置层；必须是插件根内的 YAML 文件 |
| `purpose` | 在 Global 工作流目录中说明适用任务，默认空字符串 |
| `inputs` | 交接文件路径到说明的映射，如 `{"inputs/spec.md": "已验收规格"}`。路径必须在 `inputs/` 下，Global 提交的交接键须与声明完全一致 |
| `outputs` | 可供交接的工作区相对文件路径到说明的映射，如 `{"output/review.md": "复核报告"}` |
| `in_place_for` | 同一应用内的工作流名元组。对应的已准备 Single 任务可以显式运行当前工作流并保留原工作流声明。 |
| `prepare_workspace` / `preparation_schema` | 准备新工作区的回调及其选项类型；指定选项类型时必须同时提供回调并继承 `PreparationOptions` |
| `manual_launch` | 默认为 `True`。只能打开已有工程的工作流可设为 `False`。Web Launch 会隐藏该工作流，并拒绝直接预览或提交。此字段只控制通过 Web Launch 新建任务。 |
| `source_categories` / `source_suffixes` | 角色 ID 到显示名的映射，以及角色到扩展名元组的映射。浏览器按声明顺序匹配文件后缀，区分大小写。`config` 和 `misc` 由 Web 提供。 |
| `required_source_categories` | 不重复的已声明角色元组。每个必填角色必须恰好对应一个文件。默认 `()`。 |
| `validate_launch_settings` | 预览和提交时对解析后的子任务配置调用只读函数 `validate_launch_settings(cfg)`。配置不合法时抛出 `ValueError`。 |
| `resume_blocker` | 工作流只允许新任务时，填写禁止原地恢复的原因和下一步。默认为空。 |
| `validate_launch_source` / `launch_source_help` | Web 预览和提交在检查必选标签后，以关键字参数 `source`、`dut_name`、`categories`（相对路径到文件类别的映射）、`output` 和 `cfg`（已解析的子任务配置）调用可选的只读校验函数。输入无效时抛出 `ValueError`。帮助文字只用于展示。 |
| `guide_doc_paths` | 追加该工作流专属 runtime guide_doc |
| `template_dir` | 指向具体模板目录，例如 `root / "templates" / "unit_design"`。渲染时在其父目录下按工作流 YAML 的 `template: unit_design` 查找 |
| `template_target` | workspace 相对目标模板，例如 `{OUT}`；不得解析为 workspace 根、逃逸路径或与只读目录重叠 |
| `template_context_factory` | 可选受信任函数；根据最终配置与核心模板上下文返回额外模板变量，不能覆盖 `DUT`、`OUT`、`WORKSPACE` 等核心值 |
| `preview_context_factory` | 可选的只读预检函数。接收 `cfg, context` 与关键字参数 `source, files, categories`，按选中文件推导准备后的布局，不写入任务目录。 |
| `skill_paths` | Skill 启用时追加的可选工作流 Skill 集合 |
| `skill_packages` | 从声明的 Python 依赖加载原生 Skill，格式为发行包名到顶层包名的映射，如 `{"uc-toffee": "toffee"}`。只在所选工作流启用 Skill 时读取该包的 `skills/`，与本地 Skill 使用相同的插件命名空间和冲突检查。 |
| `python_requirements` | 工作流专属的 Python 依赖 |
| `command_requirements` | 工作流专属的外部命令能力 |
| `runtime_config_keys` | 明确允许写入 runtime snapshot `plugin_options` 的非秘密标量路径 |

接入 Global 时，`inputs` 和 `outputs` 都要使用规范的相对文件路径，例如 `inputs/spec.md`。使用 `/` 分隔，不能写绝对路径、反斜杠、`./`、`..`、重复斜杠、隐藏路径分量或顶层 `guide_doc/`。`plugin validate` 通过后，还要在 Global 中查看 `ListWorkflows`：路径不合法会使目录中的工作流不可用。

单任务启动时，插件级依赖在插件激活时检查，工作流依赖在工作流选择后检查。因此仅使用
`AnalyzePPA` 不要求 Picker，而单任务选择 `unit-design-tdd` 后才检查 `picker` console command。
Global 发现目录时会预先检查每个已发现工作流的依赖，缺少依赖的条目会显示为不可用，
即使当前请求还没有选择该工作流。
不要为未验证的工具声明推测的 PyPI 版本；应校验真实 console command、版本输出和工作流
所需子命令。

工作流的 `guide_doc_paths` 和 `skill_paths` 只在选中该工作流时才追加到插件级资源中（重复路径会自动去重）；`template_dir` 则是工作流独占资源，以保证模板渲染与该次运行的完整配置入口一致。不同 Skill 根不能包含会复制到同一插件相对路径的 Skill，遇到目标路径冲突时会在启动阶段直接报错，而不会静默覆盖。

资源与路径还需遵守以下边界：

- **路径范围与文档冲突**：所有声明的工作流配置、`guide_doc`、模板、Skill 和资产必须存在且位于 `Plugin.root` 内部（符号链接也不能越界）。插件自身的多个 `guide_doc` 来源若向同一路径提供不同内容会启动失败；与核心文档同名时按 `guide_doc.core_copy_policy` 处理，未显式允许 `override` 时不会静默覆盖（内容完全相同的保留文件可幂等复用）。
- **Skill 可选性**：插件 Skill 仅作为可选加速路径——传入 `--no-skills` 时不会复制 Skill，但工作流提示、工具和 Checker 仍须提供完整的非 Skill 路径，并保持一致的验收标准。
- **模板目标重叠校验**：指定 `template_target` 时，渲染器只写入模板提供的文件，并在写入前检查目标是否与 `un_write_dirs` 中的只读目录或通配模式重叠。初始化时允许在目标内渲染单独标为只读且带扩展名的文件，随后交由写入策略保护；无扩展名路径则按目录检查重叠。渲染与覆盖选项见[模板文件](04_template.md)。

`template_context_factory(cfg, base_context)` 在最终配置层合并后、阶段与模板渲染前调用。
它适合由已解析的语言、目标平台等配置同时选择提示变量、模板文件名和模板内容。返回值
必须是有限 JSON mapping，键必须是非空字符串；工厂不能覆盖核心上下文。动态值的优先级
高于工作流 YAML 的静态 `template_overwrite`，显式 `--template-values` 仍可覆盖最终
文件渲染值。

在 `pyproject.toml` 的 package data 中显式包含非 Python 资源，例如：

```toml
[tool.setuptools.package-data]
design_with_ppa = [
  "assets/*.lib",
  "assets/*.md",
  "assets/*.json",
  "assets/*.txt",
  "workflows/*.yaml",
  "guide_doc/*.md",
  "templates/**/*",
  "skills/**/*",
]
```

sdist 还应通过 `MANIFEST.in` 递归包含同一资源集合以及本地 `ucagent-plugin.toml` 和测试；
不能只依赖源码树中恰好存在的文件。

## 校验、构建、安装与发布

先准备插件声明的外部工具。以下命令从 UCAgent 仓库根目录验证同一份核心和插件源码：

```bash
python3 -m pip install -e .
python3 -m pip install build pytest
python3 -m pip install 'vcdvcd>=2.3.5,<3'
python3 -m py_compile ucagent/applications/DesignWithPPA/src/design_with_ppa/*.py
PYTHONPATH=ucagent/applications/DesignWithPPA/src python3 -m pytest -q ucagent/applications/DesignWithPPA/tests
python3 -m ucagent plugin validate ./ucagent/applications/DesignWithPPA
python3 -m build ./ucagent/applications/DesignWithPPA
```

本例额外依赖 `vcdvcd`。验证其他插件时，按其 `pyproject.toml` 安装依赖并替换项目路径。`python3 -m build` 的默认流程先构建 sdist、再由
sdist 构建 wheel，可以隔离源码树中既有的 `build/` 缓存，避免陈旧文件进入发布包。
也可以使用等价的 `uv build` 默认流程。不要只对可能含旧缓存的源码树运行
`python3 -m build --wheel`。

还要在源码树外验证 wheel。将 `UCAGENT_WHEEL` 设为待验框架 wheel 的绝对路径，版本须满足 DesignWithPPA 的 `pyproject.toml` 中声明的范围。开发联调可在独立环境中使用[同源码配套安装](../01_start/00_installation.md#local-wheels)。正式发行包仍需用声明范围内的框架单独验证。

```bash
python3 -m venv /tmp/design-with-ppa-verify
/tmp/design-with-ppa-verify/bin/python -m pip install "$UCAGENT_WHEEL" ucagent/applications/DesignWithPPA/dist/ucagent_design_with_ppa-*.whl
cd /tmp/design-with-ppa-verify
/tmp/design-with-ppa-verify/bin/ucagent plugins
/tmp/design-with-ppa-verify/bin/ucagent plugin validate design-with-ppa
mkdir -p workspace
cp -R share/ucagent-design-with-ppa/cases/LowPrecisionMatMul2x2 workspace/
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power \
/tmp/design-with-ppa-verify/bin/ucagent run ./workspace/LowPrecisionMatMul2x2 --root ./workspace \
  --app design-with-ppa:unit-design-tdd --output design --backend opencode --mcp restricted --ui tui --loop
```

发布检查清单：

1. 清单 `name`、entry point 名称和 `Plugin.name` 完全一致；
2. `Plugin.version` 与发行包版本一致，`requires_ucagent` 覆盖实际测试版本；
3. Python 依赖同时出现在发行包 metadata 和 `Plugin.python_requirements` 校验声明中；
4. 外部命令提供准确名称和可接受的可执行文件替代项；
5. wheel 中包含所有配置、文档、模板、Skill、脚本、资产及根目录许可证和版权声明的副本；
6. sdist 中包含 `ucagent-plugin.toml`、测试、许可证与版权声明副本及独立构建 wheel 所需的全部文件；
7. 本地路径、配置搜索路径和安装 entry point 三种发现方式经过测试；
8. 每个 Tool 通过直接调用、失败边界、MCP schema 转换和工具过滤测试；
9. 每个 Checker 通过类型校验、短名解析、生命周期及名称冲突测试；
10. 独立 guide_doc、Skill 和工作流分别在不提供其他能力时经过激活测试；
11. 每个工作流在 Skill 启用时可完成，显式禁用且工作区 `.ucagent/skills/` 不存在时仍可完成；
12. 安装态测试从 wheel 运行，不依赖仓库内的 `src` 路径；
13. 发布新版本后，用 `python3 -m pip install --upgrade <发行包或 wheel 路径>` 更新，
    再运行 `ucagent plugin validate <插件 ID>`。

## 常见失败

- `UCAgent plugin was not found`：检查扩展 ID、安装环境和最终的 `plugin.search_paths`；错误中的 `available` 列出已发现的 ID；
- `manifest name ... does not match`：本地清单 ID 与 provider 的 `Plugin.name` 不一致；
- `requires Python package`：当前 UCAgent Python 环境缺少插件依赖或版本不满足；
- `requires command`：外部分析工具不在当前进程的 `PATH`；
- `must remain inside plugin root`：provider 声明了包外路径或逃逸符号链接；
- `selector is ambiguous`：多个 entry point、本地插件或工作流使用了冲突名称；错误会列出
  候选 distribution 或清单路径，应卸载、移除搜索路径或显式使用唯一源码项目路径；
- `Duplicate plugin Checker name`：两个已激活插件声明了同名 Checker；
- `conflicts with a core Checker`：插件 Checker 类名占用了核心 Checker 短名；
- 工具不在 Agent/MCP：确认提供方已通过 `--plugin` 或 `--app` 激活；阶段管理工具还须由工作流声明。再检查 `tools.ignore_tools` 和 `tools.selected_tools`。

## 运行工作流的开放契约

资源准备、后端权限和清理边界适用于插件开发。行映射、功能覆盖、缺陷文档等属于各业务工作流。通用批次引擎是 `BatchTask`，见[自定义 Checker](07_checkers.md)；复用领域实现时应声明插件依赖。

插件工作流必须把当前阶段需要遵守的规范列入 `reference_files`。例如检查输入规格行映射时，应同时提供格式指南和当前映射依据。

UCAgent 启动时解析阶段配置和模板上下文、检查依赖并准备工作区资源。修改插件 YAML、guide_doc 或模板后须重启。重启时按实际需要更新模板产物；保留已有工程时，应核对当前配置及其证据的来源、哈希和语言选择是否一致。

命令行 backend 可能自带 shell、文件浏览和外部目录读取能力，单靠系统提示无法保证模型遵守 workspace 边界。如果工作流要求测试、转换或分析只能通过受信任的 Tool/Checker 执行，backend 配置必须同时禁用原生 shell 并拒绝 workspace 之外的路径。工作区文件通过受限工具按任务权限读写，需要登记阅读记录时使用 `ReadTextFile`，测试与外部命令则走公开 MCP Tool——并且应当通过真实 backend 会话验证被禁能力确实会被拒绝，而不只是检查配置文件里写了对应字段。

以 DesignWithPPA 的 `unit-design-tdd` 为例，精化时应在完整文档上检查 FG/FC/CK ID 的唯一性、父子路径和行映射引用。`stage_args.refined` 使用规范的完整 CK 路径；`CurrentTips` 列出优先处理的批次。具体格式见该工作流的 `guide_doc/design_ut_contract.md`。

覆盖模型声明 CK 和测试函数关联 CK 是两种证据。测试模板阶段核对真实关联及占位断言；`Check` 验证当前批次，也核验并保留提前完成的有效模板。源文档或测试关联变化时，从当前文件和测试报告重新同步进度。

覆盖模型结构阶段为功能 CK 声明显式的 `lambda _env: False` 占位。predicate 实现阶段优先完成当前批，已实现且合规的其他批次 predicate 可计入进度。Checker 区分占位、有效实现和恒真条件；占位没有实现信用，恒真条件无效。predicate 的可达性仍靠后续 pytest 的实际覆盖命中验证。

复用 Toffee 的运行结果时，各工作流仍按自己的规则验收：ToffeeUT 单元测试保留经证据确认的 DUT FAIL；DesignWithPPA 的 Python 参考模型和 RTL 回归分别要求全量通过。批次门禁应核对精确节点的状态、关联和命中证据；未验证的工作不能计为完成，重建 Checker 后仍应保留未完成项。

在 DesignWithPPA 中批量实现 Python 测试时，应原位修改已有模板函数，不要在文件前后追加同名 `def`。每次写入后应对整个测试文件做 AST 级顶层函数名唯一性检查，并确认 `mark_function` 引用的正是该唯一函数；否则后定义会覆盖模块属性，导致 pytest 收集、覆盖关联和 LLM 看到的实现指向不同函数，甚至让真实实现被旧占位断言掩盖。

规范文档中的 fenced YAML 必须用真实 YAML 解析器预检。包含冒号、哈希、花括号模板或其他 YAML 语法字符的自然语言值应显式加引号（例如 `packing: "element k occupies bits [8*k+7:8*k+0]"`），避免冒号被误解析成新的 mapping。`Check` 失败时应直接修复具体字段并重新解析整个 fenced block，不要把外观像 YAML 的 Markdown 文本当作有效配置。

外部工具依赖应声明真实的 console command、版本参数和所需子命令，并在缺失、版本不符或子命令不可用时返回明确的下一步提示。仅使用 Tool 时不应强行加载工作流专属依赖，只有选择了对应工作流才检查其能力。测试、转换和分析产生的临时文件应由受信任的 Check/Complete 子进程管理，阶段 LLM 只接触公开源码语言、Python 测试和结果摘要。

插件提供的清理入口只是开发辅助工具，不能依赖 Git 状态来决定删除范围。清理目标必须限定为插件根目录内明确列举的输出、构建和缓存目录，并拒绝通过可覆盖的 workspace 或 output 参数扩大范围，确保已跟踪源文件和本地修改保持不变。发布前应在临时目录验证三项边界：目标缓存被删除、无关文件保留、插件根目录外的路径不被触碰。

## 工作流工作区准备

处理勾选文件时，布局探测应使用 `ctx.includes(path)`。`ctx.source_categories` 将来源相对路径映射到文件分类。请用 `ctx.copy(source, destination)` 复制，以便准备流程定位配置副本并核验已选的非 `misc` 文件内容。

`PluginWorkflow.prepare_workspace` 可选声明一个接收 `WorkspacePreparation` 的准备函数。若配置 `preparation_schema`，它须继承 `PreparationOptions`（严格 Pydantic 校验）且同时声明准备函数。Global 通过 `ListWorkflows` 暴露参数结构；Global 准备任务且未声明钩子时，运行时安全复制指定源工作区。

上下文提供 `source`、全新 `workspace`、`dut_name`、校验后的 `options`、`progress(text)`、`check_cancelled()` 和 `run_command(argv, cwd=...)`。使用上下文的 `copy(source, destination)` 进行可取消复制；只写目标目录，在循环中检查取消，通过提供的 runner 执行命令。失败时抛出异常。准备只生成工作区；验证仍由原有 Check/Complete 把关。

CLI、Web 和 Global 提交新任务后，Master 在派发执行前调用工作流声明的 `PluginWorkflow.prepare_workspace` 钩子。实现示例见 ToffeeUT 的 `prepare_toffee_workspace` 和 Formal 的 `prepare_formal`。测试需覆盖成功、非法参数、来源边界、失败、取消和重试。运行行为见 [Global 指南](../02_usage/13_global_agent.md)。

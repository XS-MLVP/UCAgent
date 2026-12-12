
# 应用与插件的开发和发布

UCAgent 按扩展提供的能力区分两种项目。

- **Application（应用）** 声明至少一个 `Plugin.workflows`，为完整任务提供工作流入口，例如 `unittest` 和 `formal`。可以用 `ucagent <app-id>` 启动。
- **Plugin（插件）** 的 `Plugin.workflows` 为空，通过 `--plugin <id-or-path>` 接入任务，提供 Tool、Checker、Skill、guide_doc、命令或 hook 等能力。应用也可以贡献这些能力。

两类项目共用 `Plugin` 描述符、`ucagent.plugins` entry point 和本地 `ucagent-plugin.toml` 清单。安装后通过 entry point 发现，源码开发时也可以配置搜索路径。Global 从发现的扩展声明建立工作流目录，实际任务激活所选的扩展及其工作流所属应用。

显式 `--plugin <ID>` 优先解析已安装发行包与配置的搜索路径；两者均无匹配时，
才按清单在框架随附的 `ucagent/applications/` 集合中查找，不依赖当前工作目录。

`ucagent/applications/RTL2Spec/` 提供文档生成应用，`ucagent/applications/DesignWithPPA/` 展示自定义
Tool、Checker、模板、Skill 与工作流的组合。

应用可以用 `Plugin(default_workflow="review", ...)` 指定默认工作流，值必须是该应用在 `workflows` 中声明的工作流名。启动应用和 `prepare-workspace --application` 优先使用选择器中的显式工作流名，其次使用声明的默认工作流，再依次选择与应用 ID 同名的工作流和首个声明的工作流。运行 `prepare-workspace` 时，所选工作流须声明 `PluginWorkflow.prepare_workspace`。`--validate-plugin` 的 `default_workflow` 字段显示实际生效的默认工作流名。

## 应用选择与组合

`--application` 可重复，值为应用 ID 或 `应用ID:工作流名`。一个裸应用使用其默认工作流；多个应用必须且只能有一个值显式指定工作流，其他应用只提供公共能力。参数顺序不决定工作流归属。重复应用、空工作流名和多个工作流入口均报错。

```bash
ucagent ./workspace Adder --application toffee-ut
ucagent ./workspace Adder --application toffee-ut:ut --application unittest
ucagent toffee-ut:ut ./workspace Adder --application unittest
```

最后两条等价：应用前缀转换为一个 `--application`，没有额外优先权。因此 `ucagent toffee-ut ./workspace Adder --application unittest` 缺少唯一的显式工作流，会报错。`--plugin` 只加载没有工作流的普通插件，应用应通过 `--application` 加载。

配置使用同一种选择器列表：

```yaml
applications:
  - unittest
  - toffee-ut:ut
plugin:
  selectors: []
  search_paths: []
```

`plugin.search_paths` 提供本地应用与插件项目或集合目录；发现不等于激活。应用选择器使用清单中的 ID，本地源码通过搜索路径定位。CLI 提供的 application 列表整体替换配置中的 `applications`；CLI 插件列表同样替换 `plugin.selectors`。`applications: []` 表示不加载业务工作流，框架默认列表为 `[toffee-ut]`。

附加应用只贡献应用级 Tool、Checker、公共 guide_doc、Skill 和 hook，不加载它的工作流 YAML、阶段、模板和流程专属资源或依赖。公共能力必须满足自己的配置和依赖要求；工具仍受当前任务工具筛选规则约束。冲突应报错，不按列表顺序覆盖。

内部 `workflow_ref` 是解析后的完整身份（例如 `toffee-ut:ut`），用于恢复校验与跨应用交接，不是额外的用户配置。`workflow_config_file` 是独立文件基线接口，不能与不同的应用工作流同时选择。Global 的 `multi.global.policy.application_selectors` 用于目录来源，不是应用执行列表；只有具体任务选择才适用唯一工作流规则。

## Python 导入与公共接口

框架实现直接从所属模块导入。插件通过下面明确公开的入口使用框架；
是否属于公共 API 由接口约定决定，不由路径长度决定。插件自己的模块之间
可以使用相对导入。内部单元测试可以直接导入被测实现，公共接口测试应使用
这里列出的入口。

根包公开以下接口：

`AgentBackendBase`, `Argument`, `BaseReadWrite`, `BatchTask`, `BlankBackend`, `Checker`, `CommandRequirement`, `CommandSpec`, `Config`, `EmptyArgs`, `ManagerTool`, `OperationCancelled`, `OperationFailure`, `PLUGIN_API_VERSION`, `Plugin`, `PluginContext`, `PluginError`, `PluginLaunchContext`, `PluginLaunchHooks`, `PluginWorkflow`, `PreparationOptions`, `UCTool`, `VerifyAgent`, `WorkspacePreparation`, `load_runtime_config`, `resolve_agent_config`, `explain_agent_config`, `to_mcp_tool`。

版本和包信息保留 `__version__`、`__author__`、`__email__`、`__description__`、
`banner` 和 `SOURCE_TREE_RUNTIME`。需要定位运行中的安装时，可以读取
`ucagent.__file__`；框架内部从 `ucagent.version` 导入版本信息。

```python
from ucagent import Checker, UCTool, Plugin, PluginWorkflow
from ucagent import OperationCancelled, OperationFailure
from ucagent.util.file_policy import is_file_writeable
from ucagent.util.log import info, warning
```

`BlankBackend` 是公开的空后端类型。插件命令使用 `OperationCancelled` 和
`OperationFailure` 表达运行时取消与失败；这些对象与运行时处理的类型完全相同。
根包按需加载接口，导入基础扩展类型不应初始化应用入口、界面或模型提供方。

下列专业模块仅支持表中列出的名字；未列出的属性不属于插件公共接口。
根包已经提供的类型仍使用根包入口。`ucagent.core.checkers` 可以作为短类名解析的
命名空间传给解析函数，已有配置中的完整类路径保持有效。

| 模块 | 支持的名字 |
| :--- | :--- |
| `ucagent.core.checkers` | `BashScriptChecker`, `BatchTask`, `Checker` |
| `ucagent.core.checkers.base` | `format_stage_args_examples` |
| `ucagent.core.workspace.preparation` | `rtl_source`、`picker_export_command` |
| `ucagent.util.config` | `get_config` |
| `ucagent.util.diff_ops` | `append_ignore_file`, `get_current_branch`, `get_dirty_files`, `get_untracked_files`, `git_add_and_commit`, `has_untracked_files`, `init_git_repo`, `is_dirty`, `new_branch` |
| `ucagent.util.file_policy` | `deepest_matching_write_entry`, `is_file_writeable`, `wildcard_entry_overlaps`, `write_entry_has_wildcards` |
| `ucagent.util.functions` | `dump_as_json`, `find_files_by_glob`, `find_files_by_pattern`, `fmt_time_stamp`, `import_class_from_str`, `load_json_file`, `load_ucagent_info`, `make_llm_tool_ret`, `match_pattern_list`, `rm_workspace_prefix`, `save_json_file` |
| `ucagent.util.log` | `debug`, `echo`, `echo_g`, `echo_r`, `echo_y`, `error`, `info`, `log_msg`, `str_error`, `str_info`, `warning` |
| `ucagent.util.markdown` | `ensure_markdown_file_heading_spacing`, `ensure_markdown_heading_spacing` |
| `ucagent.util.test_tools` | `ucagent_lib_path` |
| `ucagent.util.waveform_viewer` | `WAVEFORM_METADATA_LOCK`, `WAVEFORM_VIEWER_MARKER`, `WaveformViewerProtocolError`, `build_waveform_metadata`, `build_waveform_viewer_markdown_link`, `build_waveform_viewer_url`, `normalize_waveform_viewer_payload`, `parse_waveform_viewer_markdown_link`, `resolve_workspace_path`, `validate_waveform_metadata`, `waveform_viewer_semantics`, `write_waveform_metadata` |

波形接口中的 `WAVEFORM_METADATA_LOCK` 是框架和插件共享的同一个锁对象；
插件不得复制锁或在导入时创建替代锁。`functions`、`diff_ops` 等模块可以通过
模块别名调用表中函数，但模块导入不代表其全部属性都受支持。

依赖内部根包转发的代码需要迁移：例如 `from ucagent import info` 改为
`from ucagent.util.log import info`，波形路径函数使用
`ucagent.util.waveform_viewer.resolve_workspace_path` 的原始名字。
`RuntimeHost`、`Console` 和私有界面组件不再从根包导出；框架实现与内部测试
应从所属模块导入，插件应使用公开的扩展协议。不会保留猜测子模块的导入回退。

插件模板、Skill 源脚本和生成 Python 的字符串遵守同一约定。
`tests/test_plugin_import_boundaries.py` 检查实际插件源码和支持名单，
`tests/test_public_api.py` 检查公共对象身份、异常传播和冷启动导入。


## 同仓维护的内置与可选插件

同仓插件维护在 `ucagent/applications/` 下（插件加载器即 `ucagent/core/plugins.py`）。
发行口径分两类：框架 wheel 把 ToffeeUT 和 UnitTest（含共享库 `common`）作为 package data 一并
打入（由 `pyproject.toml` 的 `ucagent.applications` package-data 键、`packages.find`
exclude 与 `MANIFEST.in` prune 共同圈定范围）。
UnitTest 和 ToffeeUT 随框架安装并使用 Toffee 2。其余插件不随核心安装，作为独立发行包按需发布。无论哪种口径，插件的
日常开发都应限定在自己的目录中：依赖、入口、配置、资源、测试和维护命令均由插件
管理，不向核心的依赖清单、默认配置或 Tool/Checker 导出表添加插件内容。

| 内容 | 维护位置 |
| :--- | :--- |
| 插件 API、加载机制、许可证、版权声明、通用贡献流程和漏洞报告渠道 | UCAgent 核心及仓库根目录 |
| 清单、打包配置、依赖、实现、工作流、资源和测试 | 各插件目录 |
| 插件专用忽略规则、编辑规范、文件属性、使用与维护说明 | 各插件目录，可继承仓库通用规则 |
| 核心和仓库公共 CI | 根目录 `.github/workflows/` |
| 插件安装、验证、打包和安装态测试命令 | 插件目录中的脚本或 Makefile |

子目录的 `.gitignore`、`.editorconfig` 和 `.gitattributes` 不代表独立仓库，也不是插件
运行的必需文件；按实际维护需求保留，避免将插件专用规则扩散到整个仓库。插件维护者
使用同一提交的 UCAgent 在本地执行插件验证；新增插件无需添加根目录 CI workflow。
只有公共插件接口或仓库级基础设施发生变化时，才需要同步修改对应核心文件。

当前同仓插件如下。各插件的运行依赖、案例及维护命令见对应 README：

| 项目 | 插件 ID / 工作流 | 主要用途 |
| :--- | :--- | :--- |
| [unittest](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md) | `unittest:unittest` / `unittest:incremental` / `unittest:vibe` | UnitTest 工程的全量验证、增量验证和 Vibe 协作 |
| [formal](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/README.md) | `formal:formal` | SystemVerilog Assertions 形式化验证（规划/SVA/环境/覆盖率/反例/报告） |
| [DesignWithPPA](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/README.md) | `design-with-ppa:unit-design-tdd` | 测试驱动 RTL 设计与 PPA 优化 |
| [RTL2Spec](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) | `rtl2spec:xiangshan-design-document` | 基于 XiangShan 源码和生成 RTL 的证据，交付中文设计与功能检测点文档 |

UnitTest 及其共享库 `common` 已随核心包内置，无需单独安装。其余插件先安装核心，
再从 UCAgent 仓库根目录按需安装，例如：

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

运行时使用 `--application rtl2spec:xiangshan-design-document`。源码开发可配置 `plugin.search_paths` 指向 `ucagent/applications/RTL2Spec`。工作区独立于应用实现，所选工作流自动定位并复制随包资源。

### 仓库政策与插件专属说明

同仓插件使用根目录的 `LICENSE`、`NOTICE.md`、`CONTRIBUTING.md`、`SECURITY.md` 和
`CODE_OF_CONDUCT.md`。通用贡献流程、行为准则及漏洞报告渠道只在根目录维护，插件用链接
引用，不要求每个插件各放一套同名文件；CLA、CCLA 同样沿用仓库约定。第三方代码或资产
随附的许可证与归属声明仍需保留。

插件专属内容留在插件目录：`README.md` 只介绍安装和使用；实现结构、测试与打包命令
写入 `docs/development.md`，工作流细节、工具接口和问题排查等内容按需放在 `docs/`。
插件专属技术说明不写入根目录的通用政策文件。

### 发行包中的许可证

同仓插件采用根目录 `LICENSE` 的 Apache-2.0 许可，发行包 metadata 必须与之保持一致。
源码仓库只维护根目录的许可证和版权声明；插件的 `setup.py` 在 setuptools 构建期间复制
根目录 `LICENSE`、`NOTICE.md`，构建结束后清理临时副本。sdist 包含这两个文件及构建脚本；
从解压的 sdist 构建 wheel 时使用随包副本，无需访问 UCAgent 仓库。wheel 将副本存放在
`.dist-info/licenses/` 中。RTL2Spec 和 DesignWithPPA 的 `setup.py` 提供了实际示例。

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

插件 ID 必须匹配 `^[a-z0-9]+(?:[._-][a-z0-9]+)*$`：使用小写字母、数字，分隔符
`-`、`_`、`.` 只能出现在非空片段之间。ID 在同一 Python 环境和同一次 UCAgent 运行中
保持唯一。插件不应保留已废弃名称的兼容入口，否则发现结果和
配置容易产生歧义。

必须完全一致的是清单 `name`、`ucagent.plugins` entry point 的键和 provider 返回的
`Plugin.name`；清单 `entry` 与 entry point 的值也应指向同一个 provider。项目目录和
Python 包名不必与插件 ID 字面一致，文档示例的大小写及 `ucagent-` 前缀不是额外的加载
规则。`--plugin` 使用插件 ID 或项目路径，不能用发行包名或 Python 包名代替插件 ID。
工作流名遵守同样的 ID 字符规则，在所属插件内唯一，以 `<插件 ID>:<工作流名>` 选择。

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
- `python_path`：相对项目根目录的 Python 导入根。

清单和 `python_path` 仅用于本地源码加载。安装后的 wheel 使用发行包 entry point，
不依赖本地清单，但 wheel 中可以保留同一份项目清单用于源码开发和审查。

## 安装态自动发现

插件的 `pyproject.toml` 必须注册 `ucagent.plugins` entry point：

```toml
[project]
name = "ucagent-design-with-ppa"
version = "0.2.0"
requires-python = ">=3.11"
dependencies = [
  "UCAgent>=2.0.0,<3.0.0",
  "vcdvcd>=2.3.5,<3.0.0",
]

[project.entry-points."ucagent.plugins"]
design-with-ppa = "design_with_ppa.plugin:get_plugin"
```

核心和插件必须安装到同一 Python 环境。先按 UCAgent 安装说明安装核心，再安装插件的
本地目录、wheel 或已经发布的发行包；不能假定示例包已在 PyPI 发布。`requires_ucagent`
和发行包的 UCAgent 依赖范围应一致，下限使用实际验证过的版本。

安装后，Python 的 distribution metadata 会提供发现信息，例如从 UCAgent 根目录运行：

```bash
python3 -m pip install ./ucagent/applications/DesignWithPPA
ucagent --list-plugins
ucagent --validate-plugin design-with-ppa
ucagent <workspace> <dut> --application design-with-ppa
```

`--list-plugins` 列出可发现的应用和插件，每行用 Tab 分隔 ID、类型（`application` 或 `plugin`）和简介。简介来自 `Plugin.description`，折叠为单行并限制在 80 个字符内。截断处显示 `...`。
`--list-apps` 使用同样的格式，只列出应用。两个命令都会加载 provider 读取描述符，跳过依赖可用性检查。provider 的标准输出和加载失败诊断会写入 stderr。
`--validate-plugin <id-or-path>` 校验所选扩展的 API、UCAgent 版本、Python 依赖、外部命令和资源，JSON 输出包含 `kind` 和已声明的 `launch_hooks`。

## 源码态配置搜索

不安装插件时，在任一正常配置层增加 `plugin.search_paths`：

```yaml
plugin:
  search_paths:
    - "/opt/ucagent-plugins"
    - "{WORKSPACE}/local-plugins"
```

该字段必须是字符串列表，经过正常配置分层与 `{WORKSPACE}` 模板解析。每个路径可以：

- 直接指向包含 `ucagent-plugin.toml` 的插件项目；
- 指向包含多个插件项目的集合目录，UCAgent 只检查其一级子目录。

路径必须存在；不会递归扫描整个目录树。发现时只读取严格清单，按 `name` 精确匹配后才
导入 provider。若安装态 entry point 和搜索路径存在同 ID，启动会列出安装 distribution
和本地清单路径并报歧义；不得依赖来源优先级静默选择。

相对搜索路径以启动 UCAgent 时的当前工作目录为基准。用户级或 workspace 配置需要跨
目录稳定运行时，应使用绝对路径或 `{WORKSPACE}` 模板。

Master/Global 启动子任务时会传递已解析的应用来源，本地来源固定为绝对清单路径。子任务沿用该来源，不会因工作目录改变或已安装的同名应用而重新选择。仅作为配置引用来源的应用不会因此激活工作流或运行时扩展。

通过搜索路径加载源码应用；如果同 ID 也已安装，需要先消除来源冲突：

```bash
ucagent --validate-plugin /opt/ucagent-ucagent/ucagent/applications/DesignWithPPA
ucagent <workspace> <dut> \
  --application design-with-ppa --override 'plugin.search_paths=["/opt/ucagent-ucagent/ucagent/applications/DesignWithPPA"]'
```

使用稳定 ID 的配置示例：

```bash
ucagent --config config.yaml --list-plugins
ucagent <workspace> <dut> \
  --config config.yaml \
  --application design-with-ppa
```

配置列表按 UCAgent 的整体替换语义处理。工作区配置覆盖用户配置时，应写出完整的预期
搜索路径列表。

## Provider 与运行时上下文

Provider 返回 `ucagent.core.plugins.Plugin`：

```python
from pathlib import Path

from ucagent import CommandRequirement, Plugin, PluginContext

from .checkers import TimingBudgetChecker
from .my_tool import MyTool


def create_tools(context: PluginContext):
    return [
        MyTool(
            workspace=str(context.workspace),
            output_dir=context.output_dir,
            write_dirs=list(context.write_dirs),
            un_write_dirs=list(context.un_write_dirs),
        )
    ]


def get_plugin():
    root = Path(__file__).resolve().parent
    return Plugin(
        name="design-with-ppa",
        version="0.2.0",
        description="Pre-layout PPA analysis and design workflows.",
        root=root,
        tool_factories=(create_tools,),
        checkers=(TimingBudgetChecker,),
        guide_doc_paths=(root / "guide_doc",),
        skill_paths=(root / "skills",),
        requires_ucagent=">=2.0.0,<3.0.0",
        python_requirements=("vcdvcd>=2.3.5,<3.0.0",),
        command_requirements=(
            CommandRequirement("Yosys", ("yosys",)),
            CommandRequirement("OpenSTA", ("sta", "opensta")),
        ),
        assets=(root / "assets" / "reference.lib",),
    )
```

`Plugin` 的能力字段均默认为空：

| 字段 | 独立贡献合同 |
| :--- | :--- |
| `tool_factories` | 创建一个或多个 `UCTool`；不依赖工作流 |
| `checkers` | 注册一个或多个 `Checker` 子类；不依赖 Tool 或工作流 |
| `guide_doc_paths` | 插件激活时合入 runtime `guide_doc` 的文件或目录 |
| `skill_paths` | 插件激活且 Skill 功能开启时复制的 Skill 集合目录 |
| `workflows` | 可选择的完整配置入口及该工作流专属资源 |
| `manager_tools` | 扩展可由工作流选择的阶段管理工具 |
| `runtime_hooks` | 提供配置快照、阶段开始或只读运行活动观察。可选 `runtime_activity_sink(cfg, workspace)` 返回回调或 `None`；回调只接收发生变化的服务、模型和检查活动摘要，不能用作验收证据。 |
| `command_factories` | 向实例共享注册表贡献 Console/TUI/HTTP 命令 |
| `launch_hooks` | 通过 `PluginLaunchHooks` 提供自定义帮助和启动前回调 |

允许所有能力字段为空，便于先发布和验证插件的 metadata、依赖及资产合同，再逐步增加
能力。实际发行版本应至少提供一种对用户有用的能力或资产。

`PluginContext` 在配置解析完成后传给工具工厂，包含：

| 字段 | 合同 |
| :--- | :--- |
| `workspace` | 当前 workspace 的绝对 `Path` |
| `output_dir` | 相对 workspace 的输出目录 |
| `write_dirs` | 最终解析的可写目录元组 |
| `un_write_dirs` | 最终解析的禁止写目录元组 |
| `cfg` | 最终解析、已冻结的 UCAgent 配置；不得整体写入日志或报告 |
| `plugin_root` | 当前插件 provider 包目录的绝对 `Path` |

工具必须继承 `UCTool`，使用 Pydantic `BaseModel` 作为 `args_schema`，并遵守 workspace
路径和读写策略。一个工厂可以返回一个工具或工具列表。UCAgent 会拒绝非 `UCTool`、
插件间同名工具以及和核心/外部工具同名的工具。插件工具进入 Agent 与 MCP 的同一标准
过滤流程，因此 `tools.ignore_tools` 和 `tools.selected_tools` 都会生效。

工具可以通过 `UCTool.managed_artifacts` 声明由专用发布/修复操作管理的文件或目录，例如
`{"out/published": "Use PublishResult to publish or repair this artifact."}`。键必须是规范工作区相对路径，不能使用通配符；值给出实际可调用的修复动作。框架在装配时收集声明，即使某个 Sub 没有所属工具，也会保护该路径。
通用文件工具禁止写入、移动、清空和删除这些路径，以及删除其祖先目录；读取、复制出副本和无关草稿不受影响。创建祖先目录仍可用于搭建工作区。独立文件任务不能把这些路径作为普通输出发布。
所属工具仍须遵守用户读写策略并验证内容；此声明不会赋予权限，也不约束任意 shell、Skill 或外部后端原生写入。
阶段任务将受管文件列为输入时，所属工具在用户写策略允许范围内的合法更新仍可验收；普通文件写入限制不等于该输入不可更新。
不要声明需要模型直接编写的草稿路径，也不要用此机制自动删除已有损坏材料。

## 启动 hook 与自定义帮助

应用和插件都可以设置 `Plugin.launch_hooks`。`PluginLaunchHooks` 的两个回调默认为 `None`。

| 回调 | 调用时机和返回值 |
| :--- | :--- |
| `cli_help()` | 查看 `ucagent <app-id> --help` 时，将返回的字符串追加到通用帮助。`ucagent --plugin-help <id-or-path>` 会显示扩展描述和这段帮助，适用于两种项目。 |
| `before_launch(context)` | 启动器准备 workspace、完成配置解析与启动计划校验后调用，早于 Agent 和运行服务的构建。返回 `None` 继续默认启动。返回 `0` 到 `255` 的整数结束本次启动，作为 CLI 退出码。 |

`PluginLaunchContext` 提供 `cfg`、绝对路径 `workspace` 和 `plugin_root`、`dut_name`、已解析的 `output_dir` 设置，以及 `workflow`（`app-id:workflow-name` 或 `None`）。通过 `context.cfg.get_value(...)` 读取已经合并 YAML 层、环境变量、模板和 CLI 覆盖的配置。请将配置视为只读，只读取回调需要的字段。

启动回调按扩展激活顺序同步执行。任一回调返回退出码或抛出异常后，启动器停止调用后续回调并清理临时 workspace 等启动资源。启动回调仅用于启动器的真实任务启动，包括 Global 为所选工作流启动的 Super 进程。托管 Super 的回调须返回 `None`，使框架能完成验证并交付结果。`runtime_hooks` 负责配置快照和阶段开始等已进入运行期的扩展点。

下例展示在启动前读取自定义 YAML 配置并列出 DUT 目录内容。`inventory.only` 为 `true` 时，CLI 打印后退出。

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

在插件已有的 `Plugin(...)` 声明中加入 `command_factories=(create_commands,)`。插件激活后，用户可以执行 `help project_stage`、`project_stage 2`，HTTP `/api/cmd` 也使用同一声明。传入 `handler` 时，`owner` 标记职责；省略 `handler` 则要求运行层已经注入同名执行器，不会自动创建执行器。

耗时且不占模型槽位的普通处理可声明 `blocking=True`，由注册表提交到共享执行器。需要模型互斥、进度和取消上下文的命令，应显式向共享执行器提交操作，使用 `context.checkpoint()` 等取消边界，并返回可序列化结果；不要自行管理线程或操作 TUI 对象。`CommandSpec.model=True` 是调度元数据，不会单独完成模型槽位预留；实现还需在提交操作时指定 `model=True`。当前参考实现是 UnitTest 的 `operations/waveform_replay.py` 中的 `waveform_commands`。

命令贡献不会自动成为 MCP Tool。需要 MCP 暴露时另用 `tool_factories` / 阶段管理工具契约；两种入口可以调用同一业务实现，不能绕过 Check/Complete 门禁。运行层归属见[架构与工作原理](02_architecture.md)，调用方式见[运行控制](../02_usage/10_runtime_control.md)。

## Checker

`checkers` 中的每一项必须是 `ucagent.core.checkers.base.Checker` 的子类。激活插件后，任意
正常配置文件都可以通过类的短名引用它，不要求配置属于该插件的工作流：

```yaml
stage:
  - name: timing_budget
    desc: Check the timing budget
    task: []
    checker:
      - name: timing_budget_check
        clss: TimingBudgetChecker
        args: {}
```

UCAgent 会显式地把插件 Checker 注册表传给阶段解析器，不会把类写入全局
`ucagent.core.checkers` 模块。Checker 类名在所有已激活插件之间必须唯一，也不能与核心
Checker 同名。完整 dotted path 仍可用于普通可导入类，但正式的 `checkers` 声明提供
启动时类型校验、短名引用、冲突检测和插件摘要。

### 隔离执行生成代码

Checker 不得在 UCAgent 主进程中导入或执行 workspace 生成的 Python 模块。需要验证
Python DUT、coverage definition、测试配置或其他生成代码时，应使用 `RunTestCases`；
若必须检查仅能通过执行获得的结构，则使用有超时、输出上限和副作用隔离的子进程。

使用 `python -I` 启动隔离子进程时，不能依赖 `PYTHONPATH`：isolated mode 会忽略该
环境变量。父进程必须显式传入并由子进程加入 `sys.path` 的受信任导入根至少包括：

- 从当前已加载 `ucagent` 包位置推导出的精确 UCAgent import root；
- 当前运行已激活的源码插件 import root；
- 目标生成模块目录和 workspace，仅在上述受信任运行时路径之后加入。

导入顺序是安全合同的一部分。当前 UCAgent 根必须先于 workspace，避免生成目录中的
同名 `ucagent` 包遮蔽正在运行的实现。不要从当前目录名、仓库名、环境变量或另一个已
安装 distribution 猜测 UCAgent 路径；源码运行、editable install 和 wheel 安装都必须
解析到同一份正在运行的包。

此类 Checker 的测试应同时证明：源码插件能够在隔离子进程中导入当前 UCAgent；目标
模块不会出现在父进程的 `sys.modules`；子进程对环境变量、模块全局状态和 bytecode 的
修改不会污染主进程或 workspace；导入失败、超时和超量输出会返回有界诊断。

## 独立 guide_doc 与 Skill

`guide_doc_paths` 和 `skill_paths` 是插件级贡献，选中插件后即可生效，不要求选择
`--application`。guide_doc 可以声明单个文件或目录；Skill 路径必须是包含至少一个
有效 `SKILL.md` 的集合目录。每个 Skill 的 YAML frontmatter 必须包含规范的 `name` 和
非空 `description`，且 `name` 必须与目录名一致。guide_doc 贡献要求最终配置的
`guide_doc.enable` 为 `true`；禁用 runtime guide_doc 的特殊运行模式会明确拒绝 Doc
插件，而不会把文件复制到一个不会被使用的位置。插件 Skill 被复制到：

```text
<workspace>/.ucagent/skills/ext/<plugin-id>/
```

Skill 始终是可选能力。最终配置 `skill.use_skill: false` 或 CLI `--no-use-skill` 会跳过
所有插件 Skill 的复制、工具和使用证据门禁，但不会禁用同一插件的 Tool、Checker、
guide_doc 或工作流。插件级 guide_doc 仍会正常加载。阶段配置通过
`ext/<plugin-id>/<skill-relative-path>` 引用已复制的插件 Skill。

### 组合核心 guide_doc

插件或插件工作流可以在自己的配置 YAML 中通过 `guide_doc.core_copy_policy` 精确选择如何
复用当前语言默认配置提供的 `guide_doc` 文件：

```yaml
guide_doc:
  core_copy_policy:
    default_action: ignore
    retain:
      - dut_fixture.md
      - dut_test_case.md
    override:
      - dut_api_instruction.md
    ignore:
      - dut_bug_analysis.md
```

四个字段必须同时存在，含义如下：

| 字段 | 行为 |
| :--- | :--- |
| `default_action` | 未在列表中出现的核心文档默认执行 `retain` 或 `ignore` |
| `retain` | 复制并保留核心文档；插件提供内容不同的同路径文件时启动失败 |
| `override` | 不复制该核心文档，改为复制插件提供的同路径文件；插件未提供时启动失败 |
| `ignore` | 不复制该核心文档；插件也不得提供同路径文件 |

列表项是相对于当前语言默认 `guide_doc` 根目录的精确 POSIX 文件路径。路径必须使用规范
形式，不能是绝对路径，不能含 `..`、反斜杠、前后空白或重复项；三个动作列表也不能
相交。显式列出的路径必须确实存在于当前语言默认文档中。插件新增且不与核心重名的文档
无需列入策略，会照常复制。

该配置跟随普通配置分层规则：插件工作流 YAML 可以声明默认组合，workspace 配置、显式
`--config` 和 CLI `--override` 可以继续覆盖它。列表采用完整替换语义，因此覆盖某个动作
列表时应给出该层需要的完整列表。未声明策略时，核心默认值等价于全部 `retain`，保持普通
工作流的原有行为。

插件自身贡献的文档可通过 `guide_doc.plugin_copy_policy` 选择。该策略适合按最终配置只公开
当前工作流需要的语言或目标文档；模板变量会在策略解析前完成替换：

```yaml
guide_doc:
  plugin_copy_policy:
    default_action: ignore
    retain:
      - "{RTL_CODING_GUIDE_FILE}"
      - shared_test_contract.md
    ignore: []
```

三个字段必须同时存在。`default_action` 及显式动作只能是 `retain` 或 `ignore`；路径规则与
核心策略相同，并且显式路径必须由当前已激活插件实际提供。`ignore` 还会删除 workspace 中
同路径的旧插件文档，防止切换配置后继续读取过期资源。插件与核心同路径文档是否替换仍由
`guide_doc.core_copy_policy` 的 `retain/override/ignore` 决定。

## 工作流及其专属资源

插件可以声明一个或多个 `PluginWorkflow`，把工作流和发行包绑定。同一插件内的多条工作流
共享插件的检查器与资产（如 `ucagent/applications/UnitTest` 提供 `unittest`、`incremental`、`vibe`
三条工作流）；兄弟工作流之间同样是整体替换关系，因此每条工作流都要自带完整的工具、
运行时和 Skill 声明（自足基线）：

```python
from ucagent import CommandRequirement, PluginWorkflow

workflow = PluginWorkflow(
    name="unit-design-tdd",
    config_file=root / "workflows" / "unit_design_tdd.yaml",
    guide_doc_paths=(root / "guide_doc",),
    template_dir=root / "templates" / "unit_design",
    template_target="{OUT}",
    template_context_factory=build_template_context,
    skill_paths=(root / "skills",),
    command_requirements=(CommandRequirement("Picker", ("picker",)),),
    runtime_config_keys=("design_with_ppa.max_optimization_iterations",),
)
```

调用时先激活插件，再选择工作流：

```bash
ucagent <workspace> <dut> \
  --application design-with-ppa:unit-design-tdd \
  --config config.yaml
```

`--application` 和 `--config` 可以同时使用。工作流配置为独立基线层；优先级为核心全局、用户全局、语言默认、所选工作流、workspace 设置、显式配置及 CLI 覆盖。所选工作流整体替换默认流程。运行快照的 `launch_context` 保存 `config_file`、`applications`、普通 `plugin_selectors`、`workflow_ref` 和 `workflow_config_file`；插件声明的非秘密标量单独写入 `plugin_options`。

插件通过 `Plugin(config_sections=("design_with_ppa",), ...)` 声明顶层业务配置域。名称必须为不重复的小写字母、数字、下划线标识符，首字符为字母；未声明的顶层配置字段在启动时拒绝。此字段属于 `Plugin`，仅声明配置归属，不自动导出到 runtime snapshot。配置数据提供方也可声明这些域，不需要激活运行扩展。

`PluginWorkflow` 的资源和依赖字段都可选：

| 字段 | 工作流选择后的合同 |
| :--- | :--- |
| `config_file` | 独立工作流配置层；必须是插件根内的 YAML 文件 |
| `guide_doc_paths` | 追加该工作流专属 runtime guide_doc |
| `template_dir` | 该工作流模板源目录 |
| `template_target` | workspace 相对目标模板，例如 `{OUT}`；不得解析为 workspace 根、逃逸路径或与只读路径重叠 |
| `template_context_factory` | 可选受信任函数；根据最终配置与核心模板上下文返回额外模板变量，不能覆盖 `DUT`、`OUT`、`WORKSPACE` 等核心值 |
| `skill_paths` | Skill 启用时追加的可选工作流 Skill 集合 |
| `python_requirements` | 仅选择该工作流时检查的 Python 依赖 |
| `command_requirements` | 仅选择该工作流时检查的外部命令能力 |
| `runtime_config_keys` | 明确允许写入 runtime snapshot `plugin_options` 的非秘密标量路径 |

插件级依赖在插件激活时检查；工作流依赖只在工作流被选择后检查。因此仅使用
`AnalyzePPA` 不要求 Picker，而选择 `unit-design-tdd` 后才要求 `picker` console command。
不要为未验证的工具声明推测的 PyPI 版本；应校验真实 console command、版本输出和工作流
所需子命令。

工作流的 `guide_doc_paths` 和 `skill_paths` 只在选择该工作流时，追加到插件级资源；重复
声明的同一路径会去重。`template_dir` 仍是工作流专属资源，因为模板渲染必须和该次运行
的完整配置入口保持一致。不同 Skill 根不能包含会复制到同一插件相对路径的 Skill；该类
目标冲突会在启动时失败，而不是静默覆盖。

所有声明的工作流配置、guide_doc、模板、Skill 和资产必须存在并位于 `Plugin.root`
内部；符号链接也不能逃逸。插件自身的多个 guide_doc 来源若向同一路径提供不同内容会
启动失败。插件与核心文档同名时按照 `guide_doc.core_copy_policy` 处理；未显式允许
`override` 时不会静默覆盖。完全相同的保留文件允许幂等复用。插件 Skill 是可选加速路径：
`--no-use-skill` 下不复制 Skill，工作流提示、工具和 Checker 仍必须提供完整的非 Skill
路径并保持同一验收标准。指定 `template_target` 时，渲染器只合入并渲染该模板源拥有的
文件，不会遍历或重写目标目录中的其他既有产物，也会在写入前拒绝目标与 `{DUT}` 等
最终 `un_write_dirs` 中的具体只读路径重叠。

`template_context_factory(cfg, base_context)` 在最终配置层合并后、阶段与模板渲染前调用。
它适合由已解析的语言、目标平台等配置同时选择提示变量、模板文件名和模板内容。返回值
必须是有限 JSON mapping，键必须是非空字符串；工厂不能覆盖核心上下文。动态值的优先级
高于工作流 YAML 的静态 `template_overwrite`，显式 `--template-cfg-override` 仍可覆盖最终
文件渲染值。

在 `pyproject.toml` 的 package data 中显式包含非 Python 资源，例如：

```toml
[tool.setuptools.package-data]
design_with_ppa = [
  "assets/*.lib",
  "assets/*.md",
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
python3 -m pip install -e ./ucagent/applications/DesignWithPPA
python3 -m py_compile ucagent/applications/DesignWithPPA/src/design_with_ppa/*.py
python3 -m pytest -q ucagent/applications/DesignWithPPA/tests
ucagent --validate-plugin ./ucagent/applications/DesignWithPPA
python3 -m build ./ucagent/applications/DesignWithPPA
```

其他插件将上述插件路径替换为自己的项目目录。`python3 -m build` 的默认流程先构建 sdist、再由
sdist 构建 wheel，可以隔离源码树中既有的 `build/` 缓存，避免陈旧文件进入发布包。
也可以使用等价的 `uv build` 默认流程。不要只对可能含旧缓存的源码树运行
`python3 -m build --wheel`。

对生成的 wheel 还必须做安装态验证，不能只从源码目录导入：

```bash
python3 -m venv /tmp/design-with-ppa-verify
/tmp/design-with-ppa-verify/bin/python -m pip install .
/tmp/design-with-ppa-verify/bin/python -m pip install ucagent/applications/DesignWithPPA/dist/ucagent_design_with_ppa-*.whl
/tmp/design-with-ppa-verify/bin/ucagent --list-plugins
/tmp/design-with-ppa-verify/bin/ucagent --validate-plugin design-with-ppa
/tmp/design-with-ppa-verify/bin/ucagent <workspace> <dut> \
  --application design-with-ppa:unit-design-tdd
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
11. 每个工作流在 Skill 启用、显式禁用及 Skill 目录不存在时都能完成；
12. 安装态测试从 wheel 运行，不依赖仓库内的 `src` 路径；
13. 发布新版本后，用 `python3 -m pip install --upgrade <发行包或 wheel 路径>` 更新，
    再运行 `ucagent --validate-plugin <插件 ID>`。

## 常见失败

- `available=[]`：插件未安装，且最终配置的 `plugin.search_paths` 未包含项目或父目录；
- `manifest name ... does not match`：本地清单 ID 与 provider 的 `Plugin.name` 不一致；
- `requires Python package`：当前 UCAgent Python 环境缺少插件依赖或版本不满足；
- `requires command`：外部分析工具不在当前进程的 `PATH`；
- `resource must remain inside plugin root`：provider 声明了包外路径或逃逸符号链接；
- `selector is ambiguous`：多个 entry point、本地插件或工作流使用了冲突名称；错误会列出
  候选 distribution 或清单路径，应卸载、移除搜索路径或显式使用唯一源码项目路径；
- `Duplicate plugin Checker name`：两个已激活插件声明了同名 Checker；
- `conflicts with a core Checker`：插件 Checker 类名占用了核心 Checker 短名；
- 工具不在 Agent/MCP：确认已传 `--plugin`，再检查最终的 `tools.ignore_tools` 与
  `tools.selected_tools`。

## 运行工作流的开放契约

以下要求分为通用原则和 UnitTest 领域示例。资源准备、后端权限及清理边界适用于插件开发；FG/FC/CK、行映射、coverage predicate、Bug 文档和 toffee 报告规则属于 UnitTest 及显式复用它的工作流，不是所有插件的必选协议。通用批次引擎是 `BatchTask`，见 [自定义 Checker](07_checkers.md)；复用领域实现时应声明插件依赖，而不是从核心包寻找这些类。

插件工作流必须把 LLM 实际需要遵守的规范文件列入当前阶段的 `reference_files`，不能
只依赖失败后的错误提示。例如使用行映射 Checker 时，阶段必须同时提供
`guide_doc/dut_line_func_map.md` 和当前生成的功能合同；任务提示还应明确单行物理范围也
使用完整的 `start-end`，例如 `10-10`，不能写成单个数字 `10`。规范文件缺失会让能力较弱
的模型反复试错，也会把本可避免的格式错误计入阶段失败。

阶段配置、模板上下文和能力依赖在 UCAgent 启动阶段一次性解析并复制到运行 workspace。
修改插件 YAML、guide_doc 或模板后，必须重新启动工作流并重新生成 workspace；运行中的
Agent 不会热加载这些文件。恢复或重试时要检查生成文件与当前解析配置的来源、哈希和
语言选择是否一致，不能把旧 workspace 的产物当作新配置的证据。

命令行 backend 可能自带 shell、文件浏览和外部目录读取能力，不能只靠系统提示要求模型
遵守 workspace 边界。工作流若要求测试、转换或分析只能由受信任 Tool/Checker 执行，
backend 配置必须同时禁用原生 shell 并拒绝 workspace 外路径；读写当前 workspace 仍使用
backend 的受限文件工具，测试与外部命令使用公开 MCP Tool。应通过真实 backend 会话验证
被禁用能力确实返回拒绝，而不是仅验证配置文件包含对应字段。

批处理 Checker 的阶段文档会被模型反复编辑。每次精化或补充说明后，必须在完整文档上
检查 FG/FC/CK ID 全局唯一、父子路径和行映射引用闭合；不能把同一个 CK 的新描述追加到
另一个 FC 下，也不能只检查当前 batch 而忽略已完成批次。提交 `refined` 进度时只允许
使用当前 `CurrentTips` 给出的完整 CK 路径，完成后重新获取下一批。

批处理模板还必须区分“覆盖模型已声明 CK”和“测试函数已关联 CK”两类证据。覆盖组通常在
模板阶段之前一次性声明全部 CK，但这不代表全部模板已经生成。当前 Check 只要求历史已完成
项和 `CurrentTips` 当前批次存在真实测试关联；未来批次可以暂未关联，也不得提前关联并跳过
批次。源文档或测试关联变化时，应从当前文件和测试报告重新同步进度，而不能把覆盖声明或
旧 checkpoint 当成完成证据。

coverage predicate 本身也是独立证据，不能用 bin 名称存在来代替“条件已实现”。需要分批
实现 predicate 的工作流应在结构阶段为完整 CK 集写入唯一的显式 false 占位；实现阶段通过
AST 或等价源码证据区分占位与非恒定 predicate，只允许替换 `CurrentTips` 当前批次。恒真
callable、提前实现未来批次、已完成项回退为占位都必须拒绝。源码门禁只能证明条件已编写；
predicate 是否可达以及是否与真实刺激匹配，仍要由随后隔离执行的 pytest coverage hit 证明。

复用 UnitTest 插件的批处理 Checker 时，先确认它的“报告通过”语义是否与插件工作流一致。验证工作流
可以保留由正确测试暴露的 DUT Bug，而设计生成工作流通常要求当前测试全部 Pass；两者不能
共用同一个最终报告判定。需要不同语义时，应继承
`UnityChipCheckerBatchTestsImplementation`，通过 `_validate_current_batch_report(report)`
只替换当前批次的报告门禁，并继续复用它的源码重同步、精确节点执行、checkpoint 和批次推进
状态机。若工作流不使用 Bug 文档，还应让 `_cached_document_preflight(target_tests)` 返回
`None`，不能让无关的 Bug 文档预检阻塞测试批次。报告门禁必须只检查本次精确节点的状态、
CK 关联和命中证据；完整覆盖模型中未由本批次执行的其他 CK 是局部报告中的正常未命中，
不能据此拒绝当前批次。门禁失败时不得调用批次完成或持久化进度，并应覆盖“拒绝后重建
Checker 仍从同一批开始”的回归测试。

批量实现 Python 测试时必须原位修改 `CurrentTips` 指定的已有模板函数，不能在文件前后追加
同名 `def`。每次写入后应对整个测试文件做 AST 级顶层函数名唯一性检查，并确认
`mark_function` 引用的正是该唯一函数；否则后定义会覆盖模块属性，pytest 收集、覆盖关联和
LLM 看到的实现可能指向不同函数，真实实现也可能被旧占位断言隐藏。

规范文档中的 fenced YAML 必须用真实 YAML 解析器预检。包含冒号、哈希、花括号模板或
其他 YAML 语法字符的自然语言值应显式使用引号；例如
`packing: "element k occupies bits [8*k+7:8*k+0]"`，不能让冒号被解析成新的 mapping。
不要把“看起来像 YAML”的 Markdown 文本当作有效证据；Check 失败时应修复具体字段并
重新解析整个 fenced block。

外部工具依赖应声明真实的 console command、版本参数和所需子命令，并在缺失、版本不符或
子命令不可用时返回明确的下一步。只使用 Tool 时不应加载工作流专属依赖；只有选择对应
工作流才检查其能力。测试、转换和分析产生的临时文件应由受信任的 Check/Complete 子进程
管理，阶段 LLM 只接触公开源码语言、Python 测试和结果摘要。

插件提供的清理入口属于开发便利功能，不能依赖 Git 状态来决定删除范围。清理目标必须是
插件根目录内列举的输出、构建和缓存目录，并拒绝通过可覆盖的 workspace 或 output 参数
扩大范围；已跟踪源文件和用户对源文件的修改必须保持不变。发布前应在临时目录验证“目标
缓存被删除、无关文件保留、插件根外路径不会被触碰”这三个边界。

## 工作流工作区准备

`PluginWorkflow.prepare_workspace` 可选声明一个接收 `WorkspacePreparation` 的准备函数。`preparation_schema` 必须继承 `PreparationOptions`（严格 Pydantic 校验）；Global 通过 `ListWorkflows` 暴露该参数结构。未声明钩子时，运行时安全复制指定源工作区。

上下文提供 `source`、全新 `workspace`、`dut_name`、校验后的 `options`、`progress(text)`、`check_cancelled()` 和 `run_command(argv, cwd=...)`。使用 `copy(source, destination)` 进行可取消复制；只写目标目录、保留原始来源，在循环中检查取消，子命令统一通过提供的 runner 执行。失败直接抛出异常；准备函数不能创建 Agent 或标记验证阶段完成。准备成功只允许启动 Super，验证仍由原有 Check/Complete 把关。

Global 在 Super profile 的超时和资源配额下异步执行准备；Make 准备入口复用同一钩子。UnitTest、Formal 各自的 `preparation.py` 是实现示例，框架不按插件名称分支。测试需覆盖成功、非法参数、来源边界、失败、取消和重试。运行行为见 [Global 指南](../02_usage/13_global_agent.md)。

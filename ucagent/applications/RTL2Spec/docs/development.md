
# RTL2Spec 开发与验证

安装和使用见 [README](../README.md)，实现原理、工作流与 checker 设计见[插件原理与设计](architecture.md)。本文介绍代码组织、开发验证和打包方法。通用贡献流程遵循 [UCAgent 贡献指南](https://github.com/XS-MLVP/UCAgent/blob/main/CONTRIBUTING.md)，插件接口与发布约定见 [UCAgent 插件开发文档](https://github.com/XS-MLVP/UCAgent/blob/main/docs/content/03_develop/09_plugins.md)。

## 项目结构

| 层级 | 当前名称 |
| --- | --- |
| 项目目录 | `RTL2Spec` |
| Python 发行包 | `ucagent-rtl2spec` |
| 插件 ID | `rtl2spec` |
| Python 导入包 | `rtl2spec` |
| 工作流 ID | `xiangshan-design-document`、`generic-design-document`、两者的 `-fmagent` 变体，以及 `xiangshan-fmagent-analysis` |

```text
UCAgent/ucagent/applications/RTL2Spec/
├── ucagent-plugin.toml          # 源码入口，python_path = "src"
├── pyproject.toml               # 依赖、安装入口和 wheel 资源
├── setup.py                     # 构建时复制根目录 LICENSE、NOTICE.md
├── MANIFEST.in                  # sdist 范围
├── Makefile                     # 维护命令
├── scripts/install.sh           # 本地插件安装及独立 FM-Agent 动作编排
├── docs/                        # 原理与设计、开发验证、工具参考
├── src/rtl2spec/
│   ├── *.py                     # 插件实现，职责见下表
│   ├── scripts/                 # 环境准备与 RTL 编译脚本
│   ├── workflows/               # 工作流 YAML
│   ├── launch_configs/          # 用户启动配置模板
│   ├── guide_doc/               # 阶段指南、必需规则与完整成品示例
│   ├── templates/               # RTL2Spec 质量报告骨架
│   ├── assets/                  # 工具使用的字段与验收文本
│   └── skills/                  # 供选定工作流使用的可选分析方法
├── examples/GenericBlock/       # 可直接捕获的参数化 RTL 示例
└── tests/                       # 回归测试及 fixtures/
```

下表路径相对于 `src/rtl2spec/`：

| 模块 | 职责 |
| --- | --- |
| `__init__.py`、`plugin.py` | 插件版本、能力和依赖声明，启动前检查输出目录 |
| `tools.py` | 工具参数、工作区权限、子进程和超时管理 |
| `launch.py` | 提供 CLI 和同步调用入口 `generate_documents()`，按 YAML 生成或复用文档，核对完成状态并返回交付目录 |
| `specifications.py` | 选择并快照可选的初始资料，插入独立盘点阶段，核对 SRC、固定盘点结果并复查摘要 |
| `fmagent_config.py`、`fmagent.py` | 保留来源定位、分层路径与 TOML 更新；独立 fetch/install/bind/status，运行阶段仅复用路径解析、环境隔离及本地就绪检查 |
| `fmagent_workflow.py`、`fmagent_checker.py` | resolved cfg 严格任务选项，自动 run/reuse、进程组停止、不覆盖永久迁出、一次发现和集中 references；草稿初始化一次性原字节 spec 导出，不设置内容门禁 |
| `checkers.py` | 阶段验收入口，调用 `validation.py` |
| `runtime.py` | 调度证据生成、元数据同步和检查 |
| `evidence.py` | 源码状态、RTL、端口、相关模块源码及工具凭据 |
| `generic_evidence.py` | 捕获通用 Verilog/SystemVerilog 输入、端口和源文件哈希 |
| `verilog.py` | 显式输入配置、有限预处理及原始行号映射；不声称完成 HDL 编译 |
| `sv_frontend.py` | 通过 pyslang 解析/展开端口类型，从语法树提取受限赋值、条件与事件并比较 HDL token |
| `review.py` | 逐行为复核契约、当前工件验收记录和失效检查 |
| `documents.py` | Markdown 解析、Mermaid 围栏、模板结构和事实元数据 |
| `_standard.py`、`delivery.py` | 定位 DVSpec 公共库，校验并导出同一份文档快照及其附件 |
| `revision_task.py` | [高层修订入口](integration.md#revise)：创建独立任务，固定提案和证据，按已有工作流重新验收，支持当场或延后批准 |
| `revisions.py` | [分步修订接口](integration.md#manual-revision)：准备草稿、复核验收结果和影响范围、发布到新目录 |
| `model_workflow.py`、`knowledge_mapping.py` | 将采证结果填入模型，按实际驱动和端口实例化候选，发布前回查证据 |
| `contracts.py` | 规范字段、跨表追溯、源位置与签核声明的确定性检查 |
| `validation.py` | 组合产物检查并返回诊断 |
| `repository.py` | 仓库文档链接、模板资源及打包声明检查 |

## 修改约定

- 发行包依赖与 `requires_ucagent` 均声明 `UCAgent>=2.6.0,<4.0.0`。测试工作流时须核对 `multi.sub` 的配置结构和工具授权；`--validate-plugin` 通过只说明插件能被加载，不代表工作流可启动。
- 格式或行为变化时，同步工作流、guide_doc、模板、Checker 和相关测试；阶段所需规范文件列入 `reference_files`。修改资源后用新工作区验证。
- [设计和计划模板](../README.md#查看生成结果)在 DVSpec 中维护。[写作指南](../src/rtl2spec/guide_doc/design_document_guide.md)说明如何用实际证据填写设计正文。验证计划和索引从 [DVSpec 模型](../src/rtl2spec/guide_doc/verification_model.md)生成，不直接编辑。
- `tests/fixtures/Sbuffer_design_document_zh.md` 用于检查图文结构，测试从捕获的 RTL 构建模型并生成配套计划。[DVSpec 示例](reference.md#dvspec)展示离线模型预览；仅在独立工作区用 `python -m rtl2spec.model_workflow render <workspace> generic GenericBlock Generic --preview` 额外输出简版设计，主流程保留 AI 编写的设计正文。
- 提交维护源码、文档和测试；输入、产物和工具缓存放在独立工作区，不修改 XiangShan 源码来迁就工具。

### 核对 DVSpec 实现

字段、类型、知识库配对和跨对象引用由 `dvspec.verification_model.parse_model()` 检查；实际源码、端口、覆盖范围和候选由[发布校验](../src/rtl2spec/model_workflow.py)检查。修改标准时，在仓库根目录运行 `python -m pytest -q ucagent/applications/DVSpec/tests ucagent/applications/RTL2Spec/tests/test_verification_model.py`，同时核对字段表、Schema、示例、运行指南与发布结果。

## 开发与验证

从 UCAgent 仓库根目录执行，使核心和插件都使用当前源码：

```bash
python -m pip install -e . 'pyslang>=9.1,<10' 'tomlkit>=0.13,<1' 'pytest>=8' 'build>=1'
cd ucagent/applications/RTL2Spec
make repo-lint
make plugin-check
make test
make template-check
git diff --check
```

`make` 使用 `python3`，请从装有核心和开发依赖的环境调用。它显式从插件目录的 `src` 加载代码。测试使用临时源码夹具，无需下载 XiangShan；`template-check` 检查设计模板版本，并解析设计和质量报告模板，不需要 Node.js、浏览器或网络。影响生成行为时，还需选一个真实模块在干净工作区验证。端口展开与赋值事实测试调用真实 pyslang，不用正则或模拟解析器代替。

按改动风险选择测试，提交前运行完整插件测试：

| 关注点 | 测试文件与主要边界 |
| --- | --- |
| 端口、编译输入与事实提取 | `test_sv_frontend.py`、`test_compilation_inputs.py`：类型、参数、宏/include、非 ANSI 声明位置、条件/事件匹配及不支持的语法范围 |
| 文档和质量报告 | `test_document_contracts.py`、`test_document_structure.py`、`test_deterministic_contract.py`：完整样例、端口映射、表格追溯、唯一报告标题、空区块拒绝 |
| 复核与验收 | `test_review_acceptance.py`、`test_incremental_review.py`：两种事实状态的引用关联、七类 checks、依赖失效、答案保留、并发修改与工件变更检测 |
| 阶段和工作区 | `test_runtime.py`、`test_generic_workflow.py`、`test_output_lifecycle.py`、`test_ucagent_plugin.py`：两套工作流、Skill 开关、独立输出、损坏 manifest/越界软链接的诊断及修复后重试 |
| 文件配置启动 | `test_launch.py`：两套模板、真实 CLI 和配置加载、相对路径、无覆盖导出、默认配置启动及非法输入拒绝 |
| 初始规格 | `test_initial_specifications.py`：任意格式文本、空白与不可提取输入、阶段顺序、来源锁定、冲突引用、专家包和修订 |
| FM-Agent 管理 | `test_fmagent_config.py`、`test_fmagent.py`、`test_install_script.py`、`test_launch_fmagent.py`：分层配对、TOML 保留、本地 Git、原生调用桩、skip 编排、init隔离和exec选路 |
| 自动规格准备 | `test_fmagent_workflow.py`、`test_fmagent_checker.py`：原生CLI桩、真实进程组取消、永久迁出、路径/权限/部分失败、不调用模型的真实 VerifyAgent 阶段与ReadTextFile gate、证据后导出和零/空spec |
| 文档交付 | `test_delivery.py`：`run` / `reuse` 分支、调用方读取模型、完成与验收记录、插图及导出冲突 |

修改后端权限或升级 UCAgent/OpenCode 时，在 UCAgent 仓库根目录运行框架的实机测试：

```bash
UCAGENT_TEST_OPENCODE=1 python -m pytest -q tests/test_opencode_backend_permissions.py
```

该测试用本地服务提供预设工具调用，无需模型密钥；真实 OpenCode 会话验证 Shell、工作区外读写被拒绝，工作区内读写成功。默认测试跳过此项。

## 打包验证

在 UCAgent 仓库的 `ucagent/applications/RTL2Spec/` 目录执行。使用已安装开发依赖的临时 Python 环境，`dist/` 只保留本次构建的包：

```bash
python -m build
python -m pip install --force-reinstall --no-deps dist/ucagent_rtl2spec-*.whl
ucagent --validate-plugin rtl2spec
rtl2spec --help
python -I -m pytest -q --import-mode=append -o pythonpath=''
```

默认构建先生成 sdist，再从 sdist 构建 wheel。wheel 包含代码、脚本、工作流、启动配置模板及 guide_doc，并注册 `rtl2spec` 命令；sdist 还包含清单、`docs/`、示例和测试。构建 sdist 时从同仓 DVSpec 插件复制标准到 `standards/DVSpec/`，便于离线查阅和测试。只在 DVSpec 插件中维护规范原文。恢复源码开发时重新执行可编辑安装。

DVSpec 由核心 wheel 提供，应用 wheel 不重复打包。验证独立安装时，请安装同一提交构建的两个 wheel。在仓库外清除 `PYTHONPATH`，先运行 `ucagent --validate-plugin dvspec`，再运行 `ucagent --validate-plugin rtl2spec`、`rtl2spec --init generic` 和 `rtl2spec fmagent status`。未安装 FM-Agent 时，`status` 返回 1 是预期结果。

检查应用 wheel 中的 `sv_frontend.py`、`assets/artifact_templates.json`、质量报告模板、Skill、运行指南和工作流均可加载。普通本地目录安装通过 `direct_url.json` 定位源码；独立安装的配置位置见 [FM-Agent 管理](reference.md#fm-agent-管理)。

插件沿用 UCAgent 根目录的 [Apache-2.0 许可证](https://github.com/XS-MLVP/UCAgent/blob/main/LICENSE)；发行包包含构建时复制的许可证和版权声明。打包规则见 [UCAgent 插件开发文档](https://github.com/XS-MLVP/UCAgent/blob/main/docs/content/03_develop/09_plugins.md#发行包中的许可证)。

## 方法来源

Coverage 方法参考 Verification Academy《Coverage Cookbook》（2013-08-21 快照），适用原则见[验证计划核对指南](../src/rtl2spec/guide_doc/verification_plan_guide.md#从行为确定验证目标)。引入外部材料时记录来源与用途，并确认许可和再分发条件。

设计文档字段参考了 [XS-MLVP/spec_generator 的 chip-design-document 模板](https://github.com/XS-MLVP/spec_generator/blob/feat/chip-dv-spec-workflow/templates/chip-design-document/chip_design_document_template_zh.md)，仅吸收职责边界、事务模型、验证架构、形式化执行条件和场景字段；证据、相关模块源码记录、图解和固定附录契约按 DVSpec 设计模板和本应用采证要求核对。

绘图 Skill 选型时核对了 [softaworks/agent-toolkit 的 mermaid-diagrams](https://github.com/softaworks/agent-toolkit/tree/3027f20f3181758385a1bb8c022d4041dfb4de84/skills/mermaid-diagrams)（MIT）。它适合从读者问题选软件图形，但不约束 RTL 采样、电平、证据追溯或专家包。这里采用本应用自己的 `evidence-figures`，未复制上游内容或安装第三方 Skill。`figures.py` 只接受有限的声明式图源，不调用浏览器或在线服务。

[Open Logic 的 olo-wavedrom](https://github.com/open-logic/open-logic/blob/5136eedce163fb23fecb647d7a00fc6861e4d6d0/.claude/skills/olo-wavedrom/SKILL.md)更接近硬件手册：保留严格 JSON、各信号对齐、检查实际渲染图。它的交付约定是在指定文档目录用 Python wavedrom 和无头 Chrome 生成 PNG。本应用采用等宽采样列和图源随包交付的做法，直接输出 SVG，另用事件图表达只有先后关系的场景。

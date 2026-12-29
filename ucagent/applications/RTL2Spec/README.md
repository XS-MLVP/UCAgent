
# RTL2Spec

RTL2Spec 是芯片验证流程的文档生成环节。它从通用 Verilog/SystemVerilog 或香山源码提取证据，生成 DVSpec 模型、中文设计文档、验证计划和追溯索引。可以单独运行，也可以由验证应用先调用 RTL2Spec，再根据文档和模型生成测试用例。RTL2Spec 不启动验证任务。

**开发者入口**：[接口总览](docs/api.md) · [生成与修订示例](docs/integration.md) · [工作流](docs/api.md#workflows) · [工具 `RTL2SpecCommand`](docs/api.md#command) · [阶段 Checker](docs/api.md#checkers) · [可选 Skill](docs/api.md#skills)

## 安装

需要 Linux/macOS、Python 3.11+（含 pip）和 Git。RTL2Spec 是独立应用，**只安装 `UCAgent` 不会得到 `rtl2spec` 命令**。以下两种方式二选一；新终端中先重新激活对应的虚拟环境。

### 从 pip 安装与使用

此方式要求核心发行包已提供 `dvspec` 插件，或环境中已安装可按该名称发现的兼容插件。**本仓库当前的核心 wheel 未内置 DVSpec，应用 wheel 也不包含它。** 如果手上只有这两个包，请使用[源码安装](#从源码安装与使用)。具备上述条件时，将配套的[核心和应用 wheel](docs/development.md#打包验证) 放在当前目录，各保留一份：

```bash
python3 -m venv ~/.venvs/rtl2spec
source ~/.venvs/rtl2spec/bin/activate
python -m pip install ./ucagent-*.whl ./ucagent_rtl2spec-*.whl
```

没有 wheel 时，可将最后一条替换为以下命令。两处 `@REF` 使用同一版本，仍需确认安装后的环境能发现 `dvspec`，不能仅根据源码中有该目录判断。

```bash
python -m pip install 'UCAgent @ git+https://github.com/XS-MLVP/UCAgent.git@REF' 'ucagent-rtl2spec @ git+https://github.com/XS-MLVP/UCAgent.git@REF#subdirectory=ucagent/applications/RTL2Spec'
```

只有包索引同时提供含 DVSpec 公共库的兼容核心与应用时，才可直接执行 `python -m pip install ucagent-rtl2spec`。

### 从源码安装与使用

适合修改应用、调试工作流或直接使用仓库示例。已有仓库时直接进入根目录。将核心与应用一起可编辑安装，修改 Python 源码后重启命令即可生效：

```bash
git clone https://github.com/XS-MLVP/UCAgent.git
cd UCAgent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . -e ./ucagent/applications/RTL2Spec
```

### 检查安装并选择任务

两种方式安装后都可在仓库外执行，无需模型或 FM-Agent 即可检查安装：

```bash
ucagent --validate-plugin dvspec
ucagent --validate-plugin rtl2spec
rtl2spec --help
```

确认能看到 `rtl2spec` 的工作流和命令帮助。已有 RTL 按 [GenericBlock 示例](#示例一通用-rtlexample-genericblock)准备输入；从香山源码生成 RTL 则按 [Sbuffer 示例](#示例二香山example-sbuffer)操作。两者都用 `rtl2spec --config rtl2spec.yaml` 启动。模板使用 `codex` 后端，生成前请先配置可用的 [UCAgent 后端](https://github.com/XS-MLVP/UCAgent/blob/main/README.zh.md)。

### 安装或复用 FM-Agent

`generic` 和 `xiangshan` 模板默认启用 FM-Agent。只从 RTL 生成文档时，可跳过本节，导出 YAML 后将 `fmagent` 下的 `enabled` 改为 `false`。

默认的 `fmagent.mode: run` 需要独立的 Python 3.12+ 环境。两种安装方式均可执行以下命令。原生安装器可能联网并更新用户工具及配置；认证与模型配置见 [FM-Agent 文档](https://github.com/fmagent-project/FM-Agent)。

```bash
rtl2spec fmagent fetch
rtl2spec fmagent install
rtl2spec fmagent bind
rtl2spec fmagent status
```

已有 FM-Agent 环境时，不必重新安装，直接绑定实际路径：

```bash
rtl2spec fmagent bind --fmagent-root /path/to/FM-Agent --fmagent-python /path/to/env/bin/python
rtl2spec fmagent status
```

`status: ready` 表示本地环境检查通过，不代表模型凭据有效。默认存放位置、路径覆盖与源码一键安装脚本见 [FM-Agent 管理参考](docs/reference.md#fm-agent-管理)。

## 目录约定

安装完成后，在独立的任务目录准备输入并启动，不必留在 UCAgent 仓库中。下面两个示例分别使用 `~/rtl2spec-runs/generic/` 和 `~/rtl2spec-runs/xiangshan/`：

| 位置 | 用途 |
| --- | --- |
| UCAgent 仓库根目录（仅源码安装） | 执行源码安装命令，提供应用源码和示例 RTL |
| 任务目录 | 存放 `rtl2spec.yaml`，执行模板导出和启动命令 |
| YAML 的 `rtl2spec.workspace` | 存放输入与生成结果；相对路径以 YAML 所在目录为基准 |
| YAML 的 `rtl2spec.output` | 工作区内的输出目录，必须为空或尚不存在 |
| 工作区的 `specs/`（目录名自定） | 可选。用 [`rtl2spec.specifications`](docs/reference.md#initial-specifications) 指定手写规格、标准或笔记。无需先整理成模板，先读设计意图，再对照 RTL。 |
| 工作区的 `inputs/<DUT>.interfaces.json` | 可选。按组声明接口类型、用途和行为规则，按端口补充有效电平、时钟或寄存等集成信息。见[接口定义填写指南](src/rtl2spec/guide_doc/interface_definition.md)。 |

任务目录可以自行更换，后续 `cd` 路径保持一致。`rtl2spec --init` 在当前目录导出任务配置，不覆盖已有文件，也不检查 FM-Agent 环境或保存 root/python。下面的 YAML 示例展示任务字段。`guide_doc/`、`.ucagent/` 和输出由运行时生成，无需手工创建。

## FM-Agent 模块规格

新任务默认通过 FM-Agent 准备预期规格，需要先完成安装和环境准备。不使用 FM-Agent 时，在任务 YAML 中显式设 `fmagent.enabled: false`。已有原生规格时可选择 `fmagent.mode: reuse`；操作和输出目录约束见[参考手册](docs/reference.md#可选自动规格准备)。

五个文档阶段均读取实际发现的 spec/info。进入建模阶段时自动向 `{OUT}/specs/` 原样导出全部发现的 `*_spec.md`，保持原层级、文件名和字节；info 若存在则只留在原生副本中。没有 spec 时创建空目录；不要求正文非空、格式或模块覆盖，不生成占位 spec，也不修订其正文。specs 不纳入中文文档质量签核；不同目录里的同名 spec 可保留在分层输出中，但会阻止后续平铺导出。完整配置、直接 UCAgent 入口和失败处理见[参考手册](docs/reference.md)。

## 香山 FM-Agent 分析

按[香山示例](#示例二香山example-sbuffer)准备工作区和工程，使用以下模板启动分析流程。生成模式需要已绑定的 FM-Agent `chip V0.2` 或更新版本。

```bash
rtl2spec --init xiangshan-fmagent-analysis --config analysis.yaml
rtl2spec --config analysis.yaml
```

启动前按需编辑模块、构建配置和 `fmagent.analysis`。采证后先准备模块分析卡和约束，再建模、生成验证计划和索引、编写设计文档并打包评审材料。复用分析资料、导出已有模型与配套文档以及失败恢复见[香山 FM-Agent 分析参考](docs/reference.md#香山-fm-agent-分析)。

## 轻量文档包导出

默认将模型、设计文档、验证计划、追溯索引和正文插图导出到 `<workspace>/<DUT>_Doc/`，规格流程也会带入已有 specs。`rtl2spec.export_docs: false` 关闭这处导出，不影响工作区中的原件和专家评审包。

只需导出已有文档时，设置 `rtl2spec.mode: reuse`、`rtl2spec.source: ../previous-workspace/outputs`，保留 `export_docs: true`。无需工程、硬件工具或模型环境。路径与冲突规则见[参考手册](docs/reference.md#轻量文档包导出)。

## 从验证应用调用

在验证应用的启动流程中，用独立配置同步生成文档。以下示例需要已安装 `rtl2spec`；直接在源码环境中调用时，见[插件加载与接入指南](docs/integration.md)。

```python
from rtl2spec import generate_documents

documents = generate_documents("rtl2spec.yaml")
```

`documents` 是文档目录的绝对路径。调用失败时应停止，不能改用上次的输出。根据任务选择下一步：

- **读取和检查**：用 [DVSpec 接口](../DVSpec/docs/api.md) 查询模型、遍历验证关联或检查两版交付物；[检查完整采证工作区](docs/integration.md#checks)则使用 RTL2Spec。
- **反馈和修订**：无须先跑测试。用 [`revise_documents()`](docs/integration.md#revise) 提交 DVSpec 请求，RTL2Spec 在独立任务中重新采证、修订和验收。可以在调用中确认发布，也可以稍后用 [`publish_revision()`](docs/api.md#publish) 发布。只有 `delivery.status=published` 才切换到新包。

## 示例一：通用 RTL（Example: GenericBlock）

### 准备配置和输入

先用 `mkdir -p` 创建保存本次配置的任务目录，再用 `cd` 进入它。`--init generic` 将[通用 RTL 配置模板](src/rtl2spec/launch_configs/generic.yaml)导出为当前目录的 `rtl2spec.yaml`，供下一步编辑：

```bash
mkdir -p ~/rtl2spec-runs/generic
cd ~/rtl2spec-runs/generic
rtl2spec --init generic
```

应用按 `inputs/模块名/` 查找通用 RTL。以下两种方法任选一种，准备示例源码和参数配置。

**pip 安装**：只下载两个示例文件，不需要本地仓库：

```bash
example=https://raw.githubusercontent.com/XS-MLVP/UCAgent/main/ucagent/applications/RTL2Spec/examples/GenericBlock
target=generic-spec-workspace/inputs/GenericBlock
mkdir -p "$target"
curl -fsSL "$example/GenericBlock.sv" -o "$target/GenericBlock.sv"
curl -fsSL "$example/rtl2spec.json" -o "$target/rtl2spec.json"
```

**源码安装**：从本地仓库复制这两个文件。不要复制整个示例目录，额外的演示文件会改变输入基线。

```bash
example="[UCAgent仓库绝对路径]/ucagent/applications/RTL2Spec/examples/GenericBlock"
target=generic-spec-workspace/inputs/GenericBlock
mkdir -p "$target"
cp "$example/GenericBlock.sv" "$example/rtl2spec.json" "$target/"
```

编辑当前目录的 `rtl2spec.yaml`。模板内容如下，注释仅用于标出替换位置：

```yaml
rtl2spec:
  workspace: ./generic-spec-workspace  # [工作区路径]
  module: GenericBlock                # [RTL 顶层模块名]
  workflow: generic-design-document
  output: outputs                     # [本次输出目录]
  mode: run
  export_docs: true

runtime_options:
  rtl2spec_export_figures: false       # 设为 true 可在专家包中附离线图册

common:
  agent:
    backend:
      key_name: codex                      # [已配置的后端]

template_overwrite:
  GENERIC_CONFIG: Generic              # [文档配置标签]

fmagent:
  enabled: true
  mode: run
  resume: false
  isolate: false
  submodule: .
```

若只想从 RTL 跑通教程，设 `fmagent.enabled: false` 即可。保留默认的 FM-Agent 生成模式时，输入项目需要有 Git 提交，输出目录必须在该仓库外。对于上面新建的示例，在 `inputs/` 初始化仓库，**不要在整个工作区初始化**：

```bash
git -C generic-spec-workspace/inputs init
git -C generic-spec-workspace/inputs add GenericBlock/GenericBlock.sv GenericBlock/rtl2spec.json
git -C generic-spec-workspace/inputs commit -m "Add GenericBlock example inputs"
```

准备后的目录为：

```text
~/rtl2spec-runs/generic/
├── rtl2spec.yaml
└── generic-spec-workspace/
    └── inputs/
        ├── GenericBlock.interfaces.json  （可选，按需创建）
        └── GenericBlock/
            ├── GenericBlock.sv
            └── rtl2spec.json
```

`GenericBlock.sv` 是带同步复位和使能的寄存器示例。输入目录中的 `rtl2spec.json` 将 `WIDTH` 设为 32；它配置 HDL 文件顺序、include、宏和参数，与任务目录中的启动 YAML 用途不同。简单输入可以省略 `rtl2spec.json`，支持范围见[通用输入指南](src/rtl2spec/guide_doc/generic_generation_guide.md)。

运行完成后，可在输出目录对照设计文档、验证计划和离线图册。GenericBlock 适合用四个时钟沿理解整字写入、保持与复位；香山模块则可用派发路径和异常冲刷场景理解复杂控制逻辑。具体输入和配置以本节命令为准。

若希望生成的文档逐条核对你提供的接口约定，启动前把示例 JSON 保存为 `generic-spec-workspace/inputs/GenericBlock.interfaces.json`，无需修改 YAML。见[可直接使用的 GenericBlock 示例](src/rtl2spec/guide_doc/interface_definition.md#genericblock-示例)。

### 替换成自己的模块

例如改为 `Uart` 时，修改以下位置；不要只改 RTL 文件名：

| 位置 | 如何修改 |
| --- | --- |
| `rtl2spec.yaml` 的 `rtl2spec.module` | 将 `GenericBlock` 改为 `Uart`，与源码中的 `module Uart` 完全一致 |
| 工作区的 `inputs/GenericBlock/` | 换为 `inputs/Uart/`，放入自己的顶层 RTL、依赖文件及 include 文件 |
| `inputs/Uart/rtl2spec.json` | `files` 改为实际源文件列表，按需设置 `include_dirs`、`defines` 和 `parameters`；路径相对 `inputs/Uart/`。删除或替换示例的 `WIDTH` 参数，不能覆盖目标模块未声明的参数 |
| `rtl2spec.yaml` 的 `template_overwrite.GENERIC_CONFIG` | 按需修改文档标签，例如 `Uart32`；这个标签不会设置 HDL 参数 |
| `rtl2spec.yaml` 的 `workspace` / `output` | 按需换工作区；已有生成结果时，为新任务选择新的空输出目录 |

RTL 文件名可以与模块名不同，只需 `files` 指向实际文件。`workflow` 保持 `generic-design-document`。

完成配置和输入准备后，继续[启动文档生成](#启动文档生成)，选择通用 RTL 的任务目录。

## 示例二：香山（Example: Sbuffer）

### 准备配置和源码

需要 Bash、Git、Curl、Make 和 C 编译器；插件按需准备 JDK 17 和 Mill。先创建并进入独立的香山任务目录，再用 `--init xiangshan` 将[香山配置模板](src/rtl2spec/launch_configs/xiangshan.yaml)导出为该目录的 `rtl2spec.yaml`：

```bash
mkdir -p ~/rtl2spec-runs/xiangshan
cd ~/rtl2spec-runs/xiangshan
rtl2spec --init xiangshan
```

接着为生成 RTL 准备完整源码：`mkdir -p` 创建源码父目录，`git clone` 下载香山仓库，`checkout` 固定本次使用的源码版本，`submodule update` 获取与该版本配套的依赖仓库。`git -C` 指定要操作的仓库，因此这些命令都可以在香山任务目录执行：

```bash
mkdir -p xiangshan-spec-workspace/third_party
git clone https://github.com/OpenXiangShan/XiangShan.git xiangshan-spec-workspace/third_party/XiangShan
git -C xiangshan-spec-workspace/third_party/XiangShan checkout --detach aee742c92250058644c3166fae54c489161347cc # [可改：目标源码提交]
git -C xiangshan-spec-workspace/third_party/XiangShan submodule update --init --recursive
```

当前目录的 `rtl2spec.yaml` 内容为：

```yaml
rtl2spec:
  workspace: ./xiangshan-spec-workspace  # [工作区路径]
  module: Sbuffer                       # [目标模块名]
  workflow: xiangshan-design-document
  output: outputs                       # [本次输出目录]
  mode: run
  export_docs: true

runtime_options:
  rtl2spec_export_figures: false       # 设为 true 可在专家包中附离线图册

common:
  agent:
    backend:
      key_name: codex                        # [已配置的后端]

template_overwrite:
  XS_CONFIG: DefaultConfig              # [香山配置类名]

fmagent:
  enabled: true
  mode: run
  resume: false
  isolate: false
  submodule: src/main/scala/xiangshan/mem/sbuffer  # [更换目标模块时同时修改分析范围]
```

准备后的目录为：

```text
~/rtl2spec-runs/xiangshan/
├── rtl2spec.yaml
└── xiangshan-spec-workspace/
    ├── inputs/
    │   └── Sbuffer.interfaces.json  （可选，按需创建）
    └── third_party/
        └── XiangShan/
            ├── .git/
            ├── src/main/scala/
            └── ...（其余仓库文件及递归子模块）
```

已有干净的源码仓库时，可将完整 Git checkout 放在工作区的 `third_party/XiangShan/`，并初始化递归子模块。不需要把 `Sbuffer.scala` 单独复制到 `inputs/Sbuffer/`，也不需要事先提供 RTL；插件从该源码版本和配置生成证据。

### 替换成其他香山模块或配置

| 位置 | 如何修改 |
| --- | --- |
| `rtl2spec.yaml` 的 `rtl2spec.module` | 将 `Sbuffer` 改为目标模块名，使用该源码版本中实际存在的 Chisel 类及对应生成模块名 |
| `rtl2spec.yaml` 的 `template_overwrite.XS_CONFIG` | 将 `DefaultConfig` 改为该源码版本中实际存在的配置类名；它会影响生成 RTL 使用的硬件参数 |
| 上述 `git checkout` 的提交号 | 按设计需求选择源码版本，然后重新执行递归子模块初始化，保持工作树干净 |
| `rtl2spec.yaml` 的 `workspace` / `output` | 按需换工作区；更改模块、源码或配置后，用新的空输出目录生成 |

`workflow` 保持 `xiangshan-design-document`，源码目录仍为所选工作区下的 `third_party/XiangShan/`。目标模块还须能在所选配置的生成结果中找到，详细要求见[香山输入指南](src/rtl2spec/guide_doc/xiangshan_input_guide.md)。

完成配置和源码准备后，继续[启动文档生成](#启动文档生成)，选择香山的任务目录。

## 启动文档生成

前面两个示例完成的是配置和输入准备。`--init` 用于首次创建 YAML；现在使用已有的 YAML 启动生成，无需再次导出模板。

### 1. 进入要运行的任务目录

如果准备的是 GenericBlock，执行：

```bash
cd ~/rtl2spec-runs/generic
```

如果准备的是 Sbuffer，执行：

```bash
cd ~/rtl2spec-runs/xiangshan
```

两者选择一个。切换目录是为了让后续命令中的 `rtl2spec.yaml` 指向你刚准备的配置文件；输入源码仍位于该配置指定的工作区内。

### 2. 开始生成文档

确认配置和输入准备好后，在同一目录执行：

```bash
rtl2spec --config rtl2spec.yaml
```

`--config rtl2spec.yaml` 指定要读取的配置文件。这条命令读取 YAML，启动选定的后端，并按 `workflow` 执行获取证据、编写草稿、源码复核和最终验收。通用工作流读取 `inputs/模块名/` 中的 RTL；香山工作流先根据源码和 `XS_CONFIG` 生成目标 RTL，再编写文档。配置有误时按报错提示修正，再执行同一条命令。

默认导出的文档包见命令最后打印的 `RTL2Spec documents:`。使用本页配置时，两个任务的轻量包分别位于：

| 任务 | 输出目录 |
| --- | --- |
| GenericBlock | `~/rtl2spec-runs/generic/generic-spec-workspace/GenericBlock_Doc/` |
| Sbuffer | `~/rtl2spec-runs/xiangshan/xiangshan-spec-workspace/Sbuffer_Doc/` |

如果想从其他目录启动，可以直接指定配置文件的完整路径。例如下面的命令仍运行同一个 GenericBlock 任务：

```bash
rtl2spec --config ~/rtl2spec-runs/generic/rtl2spec.yaml
```

完整原件在实际任务目录的 `output` 子目录。新建任务时启动器会打印 `RTL2Spec task:` 和任务目录。更换输入或配置后，建议换用新的工作区；只改 `output` 不会改变轻量包的导出位置。其他字段与后端配置见[启动配置参考](docs/reference.md#启动配置)。

## 查看生成结果

交付后的字段、附录标签和验收数字见 [DVSpec 交付字段速查](../DVSpec/src/dvspec/spec/Extensions/delivery.md)，专家评审包也附有离线副本。运行过程中返回的候选、分组和操作提示见[工具参考](docs/reference.md#runtime-fields)。

RTL2Spec 按 [DVSpec](../DVSpec/README.md) 生成设计文档、验证计划、共享模型和双向索引。可对照 [GenericBlock 示例](../DVSpec/src/dvspec/spec/Model/example/GenericBlock_design_document_zh.md)查看四份文件如何互相跳转。

下表是完整任务输出，`[模块名]` 来自 YAML 的 `rtl2spec.module`。轻量包只含前四项、正文插图和按流程选取的规格，修订发布时另附 `revision.yaml`，不含源码复核和验收原件。

| 文件或目录 | 内容 |
| --- | --- |
| `[模块名]_design_document_zh.md` | 面向 CPU 集成，开篇解释中英文术语，正文讲功能、接线与启动，按需补充专题；从正文链接到附录查明细。[设计模板](../DVSpec/src/dvspec/spec/Design/design_document_zh.md) · [写法与完整示例](src/rtl2spec/guide_doc/design_document_guide.md) |
| `[模块名]_verification_plan_zh.md` | 由模型生成，按功能和验证目标查看场景、判据与分档。[计划模板](../DVSpec/src/dvspec/spec/Verification/verification_plan_zh.md) · [核对方法](src/rtl2spec/guide_doc/verification_plan_guide.md) |
| `[模块名]_model.yaml` | 机器可读的 DVSpec 模型，记录来源、功能、行为和验证目标之间的关系。[字段定义](../DVSpec/src/dvspec/spec/Model/README.md) · [交付要求](docs/reference.md#dvspec) |
| `[模块名]_trace.md` | 双向索引，按编号定位 YAML 定义、设计说明和验证目标 |
| `[模块名]_document_quality_review.md` | 两份文档共用一份报告，记录复核发现、限制与自动验收结果。[质量报告模板](src/rtl2spec/templates/document_quality_review.md) · [写法与完整示例](src/rtl2spec/guide_doc/quality_review_guide.md) |
| `semantic_review.json` | 各行为的源码复核记录 |
| `validation.json` | 最终验收结果和文件摘要 |
| `[模块名]_ExpertReview.zip` | 可直接发给专家的[离线评审包](docs/reference.md#专家评审包)，含已验收的设计文档、验证计划及评审附件；`expert_review.json` 在工作区保留归档校验记录 |
| `evidence/` | RTL、精确端口清单、输入基线；`ports.md` 提供端口明细骨架 |
| `logs/` | 工具调用和阶段耗时 |

先读设计文档，再按行为编号对照验证计划，最后查看质量报告与验收记录。文档验收检查结构、引用和证据一致性；计划中的目标与分档不代表硬件验证已通过或已命中。常见报错与修复入口见[工具参考](docs/reference.md#常见问题)。

可选 Skill 辅助辨别接口事务、把行为转成检查点，以及绘制有证据的图解；关闭 Skill 不改变验收标准。设计文档直接显示本地 SVG，单独复制 Markdown 时请带上同目录的 `diagrams/`。需要按图号浏览并取得独立图源时，启用[离线图册](docs/reference.md#离线图册)。

## 相关文档

- [接口参考](docs/api.md)：按名称查找命令、工作流、工具操作、Python 接口和 Checker 的参数与用法。
- [应用接入与修订接口](docs/integration.md)：从其他程序生成、复用、修订和检查文档。
- [工作流与工具参考](docs/reference.md)：操作、验收和排障。
- [插件原理与设计](docs/architecture.md)：背景、数据流、检查依据及能力边界。
- [开发与验证](docs/development.md)：代码结构、测试和打包。


# RTL2Spec

面向香山模块生成独立的中文设计文档和验证计划，两者按行为编号关联，共享源码证据和质量报告。通用 Verilog/SystemVerilog 流程可用 GenericBlock 学习如何启动和阅读产物；香山成品见 [CtrlBlock 评审示例](../../../examples/RTL2Spec/XiangShan_CtrlBlock/README.md)。

## 安装

需要 Python 3.11+（含 pip）、Linux/macOS 和 UCAgent `>=2.0.0,<3.0.0`。从保留在本地的源码安装：先安装 UCAgent 核心，再运行插件一键安装脚本，最后检查当前 Python 环境能否加载插件及其依赖：

```bash
cd "[你的UCAgent仓库绝对路径]"
python -m pip install .
bash ucagent/applications/RTL2Spec/scripts/install.sh --python python
ucagent --validate-plugin rtl2spec
```

核心和插件须安装在同一 Python 环境。脚本安装插件及依赖，获取 FM-Agent 源码、调用原生安装器并保存路径。安装可能联网并更新用户工具及配置；模型配置与认证见 [FM-Agent 文档](https://github.com/fmagent-project/FM-Agent)。macOS 安装前设置 `export ARCHFLAGS="-arch $(uname -m)"`。下文使用 Codex 后端，先按 [UCAgent 使用说明](https://github.com/XS-MLVP/UCAgent/blob/main/README.zh.md)配置后端。

### 复用已有 FM-Agent

已有源码时，可补装依赖；已有完整环境时，可直接指定解释器：

```bash
bash ucagent/applications/RTL2Spec/scripts/install.sh --python python --fmagent-root /path/to/FM-Agent --skip-fetch
bash ucagent/applications/RTL2Spec/scripts/install.sh --python python --fmagent-root /path/to/FM-Agent --fmagent-python /path/to/env/bin/python --skip-fetch --skip-install
```

源码默认放在插件的 `third_party/FM-Agent`，路径选择保存在 `rtl2spec.local.toml`。安装后请保留 UCAgent 源码目录；当前采用源码安装方式。分步管理命令、路径覆盖和安装选项见 [FM-Agent 管理参考](docs/reference.md#fm-agent-管理)。

## 目录约定

安装完成后，在独立的任务目录准备输入并启动，不必留在 UCAgent 仓库中。下面两个示例分别使用 `~/rtl2spec-runs/generic/` 和 `~/rtl2spec-runs/xiangshan/`：

| 位置 | 用途 |
| --- | --- |
| UCAgent 仓库根目录 | 执行安装命令，提供插件源码和示例 RTL |
| 任务目录 | 存放 `rtl2spec.yaml`，执行模板导出和启动命令 |
| YAML 的 `rtl2spec.workspace` | 存放输入与生成结果；相对路径以 YAML 所在目录为基准 |
| YAML 的 `rtl2spec.output` | 工作区内的输出目录，必须为空或尚不存在 |
| 工作区的 `inputs/<DUT>.interfaces.json` | 可选。按组声明接口类型、用途和行为规则，按端口补充有效电平、时钟或寄存等集成信息。见[接口定义填写指南](src/rtl2spec/guide_doc/interface_definition.md)。 |

任务目录可以自行更换，后续 `cd` 路径保持一致。`rtl2spec --init` 在当前目录导出任务配置，不覆盖已有文件，也不检查 FM-Agent 环境或保存 root/python。下面的 YAML 示例展示任务字段。`guide_doc/`、`.ucagent/` 和输出由运行时生成，无需手工创建。

## FM-Agent 模块规格

新任务默认通过 FM-Agent 准备预期规格，需要先完成安装和环境准备。不使用 FM-Agent 时，在任务 YAML 中显式设 `fmagent.enabled: false`。已有原生规格时可选择 `fmagent.mode: reuse`；操作和输出目录约束见[参考手册](docs/reference.md#可选自动规格准备)。

四个下游阶段分别读取原生资料中的 spec/info。进入草稿阶段时自动向 `{OUT}/specs/` 原样导出全部发现的 `*_spec.md`，保持原层级、文件名和字节，info 仅保留为可选参考。没有 spec 时创建空目录；不要求正文非空、格式或模块覆盖，不生成占位 spec，也不修订其正文。中文文档的原验收保持，specs 不纳入其质量签核。完整配置、直接 UCAgent 入口和失败处理见[参考手册](docs/reference.md)。

## 香山 FM-Agent 分析

按[香山示例](#示例二香山example-sbuffer)准备工作区和工程，使用以下模板启动分析流程。生成模式需要已绑定的 FM-Agent `chip V0.2` 或更新版本。

```bash
rtl2spec --init xiangshan-fmagent-analysis --config analysis.yaml
rtl2spec --config analysis.yaml
```

启动前按需编辑模块、构建配置和 `fmagent.analysis`。采证后先准备模块分析卡和约束，再生成设计文档、验证计划和专家评审包。复用分析资料、仅导出既有双文档以及失败恢复见[香山 FM-Agent 分析参考](docs/reference.md#香山-fm-agent-分析)。

## 轻量文档包导出

默认将 DUT 设计文档和验证计划原样平铺到 `<workspace>/<DUT>_Doc/`，规格流程也会带入已有 specs。`rtl2spec.export_docs: false` 关闭这处导出，专家评审包和 UnityTest 开关独立。

仅导出已有文档时，设置 `rtl2spec.mode: reuse`、`rtl2spec.source: ../previous-workspace/outputs`，保持 `unitytest.enabled: false`，无需工程、硬件工具或模型环境。文档包可用于原生 `examples/<DUT>/Doc/`；硬件与验证由用户准备。路径与冲突规则见[参考手册](docs/reference.md#轻量文档包导出)。

## 可选接续完整 UnityTest

在同一 YAML 中设置 `unitytest.enabled: true`，统一入口会完成文档生成、DUT 包准备和文档交接，再显式启动独立的 `unittest:unittest` 工作流。省略此字段或设为 `false` 时不启动验证，默认仍导出文档包。接续前需另行准备 PATH 中的 picker、Verilator 及 Python 仿真依赖；只支持 Verilator，波形使用 FST。

`unitytest.workspace` 默认是上游工作区内的 `verification`；请选择无既有 DUT 包、准备记录或验证状态的新目录。Generic 继续使用现有 `rtl2spec.json` 的文件顺序、include、宏和参数。香山使用本次生成结果和完整生成器 filelist，不重复调用生成入口。

复用已有文档并接续验证时，将 `rtl2spec.mode` 改为 `reuse` 并设置 `rtl2spec.source` 为旧输出目录，同时设置 `unitytest.enabled: true`。`source` 相对 YAML 解析，只提供文档。硬件仍来自当前工作区的输入工程。此模式跳过整个文档生成流程，无需 FM-Agent 环境。香山分析流程若需要补编译，会使用已配置的顶层 Scala 映射。

下游 `{DUT}_Doc/` 使用与轻量导出相同的文档选集，按原字节平铺。同名冲突、构建或示例失败均停止并保留现场。配置隔离、参数支持条件和运行布局见[接续参考](docs/reference.md#完整-unitytest-接续)。

## 示例一：通用 RTL（Example: GenericBlock）

### 准备配置和输入

先用 `mkdir -p` 创建保存本次配置的任务目录，再用 `cd` 进入它。`--init generic` 将[通用 RTL 配置模板](src/rtl2spec/launch_configs/generic.yaml)导出为当前目录的 `rtl2spec.yaml`，供下一步编辑：

```bash
mkdir -p ~/rtl2spec-runs/generic
cd ~/rtl2spec-runs/generic
rtl2spec --init generic
```

接着创建工作区的 `inputs/GenericBlock/`。插件按 `inputs/模块名/` 查找通用 RTL，因此把示例源码和参数配置复制到这里，作为本次生成的输入：

```bash
mkdir -p generic-spec-workspace/inputs/GenericBlock
cp -R "[UCAgent仓库绝对路径]/ucagent/applications/RTL2Spec/examples/GenericBlock/." generic-spec-workspace/inputs/GenericBlock/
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

unitytest:
  enabled: false
  workspace: verification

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

GenericBlock 仅用于练习入口和产物。若只想从 RTL 跑通教程，可显式设 `fmagent.enabled: false`，无需准备 FM-Agent 环境。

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

可从两个完整示例对照设计文档、验证计划和离线图册。GenericBlock 用四个时钟沿解释写入、保持与复位，香山 CtrlBlock 用三张图解释接口边界、派发通路和一次异常冲刷。见[示例与复现配置](../../../examples/RTL2Spec/README.md)。

只有 RTL 时可直接启动。若希望生成的文档逐条核对你提供的接口约定，启动前把示例 JSON 保存为 `generic-spec-workspace/inputs/GenericBlock.interfaces.json`，无需修改 YAML。见[可直接使用的 GenericBlock 示例](src/rtl2spec/guide_doc/interface_definition.md#genericblock-示例)。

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

unitytest:
  enabled: false
  workspace: verification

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

结果写入 `workspace` 下的 `output` 目录。使用本页配置时，两个任务分别输出到：

| 任务 | 输出目录 |
| --- | --- |
| GenericBlock | `~/rtl2spec-runs/generic/generic-spec-workspace/outputs/` |
| Sbuffer | `~/rtl2spec-runs/xiangshan/xiangshan-spec-workspace/outputs/` |

如果想从其他目录启动，可以直接指定配置文件的完整路径。例如下面的命令仍运行同一个 GenericBlock 任务：

```bash
rtl2spec --config ~/rtl2spec-runs/generic/rtl2spec.yaml
```

更换模块、输入或配置后开始新任务时，将 YAML 中的 `output` 改为新的空目录，如 `outputs/run-002`，用于保留上一轮结果并避免新旧证据混用。同一次运行中可以修订当前文档并重新验收。其他字段与后端配置见[启动配置参考](docs/reference.md#启动配置)。

## 查看生成结果

结果保存在配置指定的工作区和输出目录中，下表的 `[模块名]` 由 YAML 的 `rtl2spec.module` 自动替换，无需手工创建这些文件：

| 文件或目录 | 内容 |
| --- | --- |
| `[模块名]_design_document_zh.md` | 以 Databook 的顺序说明产品、功能、参数、信号、寄存器、使用流程、验证范围和集成要求；附录供追溯。[设计模板](src/rtl2spec/templates/design_document_zh.md) · [写法与完整示例](src/rtl2spec/guide_doc/design_document_guide.md) |
| `[模块名]_verification_plan_zh.md` | 检查点、覆盖、属性、签核与场景。[验证计划模板](src/rtl2spec/templates/verification_plan_zh.md) · [写法与完整示例](src/rtl2spec/guide_doc/verification_plan_guide.md) |
| `[模块名]_document_quality_review.md` | 两份文档共用一份报告，记录复核发现、限制与自动验收结果。[质量报告模板](src/rtl2spec/templates/document_quality_review.md) · [写法与完整示例](src/rtl2spec/guide_doc/quality_review_guide.md) |
| `semantic_review.json` | 各行为的源码复核记录 |
| `validation.json` | 最终验收结果和文件摘要 |
| `[模块名]_ExpertReview.zip` | 可直接发给专家的离线评审包，含两份文档、质量报告及核对用的源码和证据；`expert_review.json` 在工作区保留归档校验记录 |
| `evidence/` | RTL、精确端口清单、输入基线；`ports.md` 提供信号说明骨架 |
| `logs/` | 工具调用和阶段耗时 |

先读设计文档，再按行为编号对照验证计划，最后查看质量报告与验收记录。文档生成的验收覆盖结构、引用和证据一致性，不等于仿真或形式化验证，未执行项目保留 `Unrun`/`Open`。启用 UnityTest 接续后，验证结果另见验证工作区中的默认阶段、测试报告与产物；常见报错与修复入口见[工具参考](docs/reference.md#常见问题)。

可选 Skill 辅助辨别接口事务、把行为转成检查点，以及绘制有证据的图解；关闭 Skill 不改变验收标准。需要让专家直接看图时，在运行配置中启用[离线图册](docs/reference.md#离线图册)。

## 相关文档

- [工作流与工具参考](docs/reference.md)：操作、验收和排障。
- [插件原理与设计](docs/architecture.md)：背景、数据流、检查依据及能力边界。
- [开发与验证](docs/development.md)：代码结构、测试和打包。

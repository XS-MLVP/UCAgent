# Formal

Formal 是独立的 UCAgent 应用，提供基于 SystemVerilog Assertions（SVA）的验证规划、功能检测点、属性实现、FormalMC 运行、覆盖率分析、Bug 报告与验证总结。执行单元测试请选 `toffee-ut:ut`；Formal 不会启动单元测试工作流。

Python 发行包名为 `ucagent-formal`，应用 ID 为 `formal`，工作流为 `formal:formal`。独立安装需要 Python 3.11+ 和 `UCAgent>=2.6.0,<4.0.0`。从源码运行时请使用同一检出版本的核心与 Formal。

## 安装与依赖

从 UCAgent 仓库根目录执行。源码模式会发现仓库内的应用，无需单独安装 Formal：

```bash
python3 -m pip install .
python3 -m ucagent --validate-plugin formal
```

在仓库外使用开发版时，按[同源码配套安装](../../../docs/content/01_start/00_installation.md#local-wheels)。已安装满足版本要求的正式版核心时，在同一 Python 环境中单独安装 Formal。

```bash
python3 -m pip install ./ucagent/applications/Formal
ucagent --validate-plugin formal
```

`--validate-plugin` 只验证应用能否加载。属性检查会根据 RTL 和 `.formal_records.yaml` 生成 checker、wrapper 和 TCL；执行 SVA 证明还需另行准备华大九天 FormalMC（可执行文件 `FormalMC` 在 `PATH` 上，厂商授权和运行环境可用）。Python 包和仓库的 Docker 镜像均不提供 FormalMC。

## 选用方式

从仓库根目录使用样例 `Adder`（输出到编号任务目录 `workspace/task-N@Adder@formal@formal/formal_test/`）：

```bash
make formal_Adder
```

直接启动会创建编号任务目录并准备输入。以下命令使用已安装的 Formal 应用，源码模式在仓库根目录把 `ucagent` 替换为 `python3 -m ucagent` 即可：

```bash
ucagent formal ./workspace Adder --source /path/to/Adder-rtl --output formal_test --tui
```

`ucagent formal ...` 等价于 `ucagent ... --application formal:formal`；也可在任务配置中设置 `applications: ["formal:formal"]`。输出默认放在编号任务的 `formal_test/` 下。可用 `--output reports/formal` 选择其他工作区相对目录，模板、阶段引用、检查器和技能使用同一个输出目录。续跑时传入已有编号任务目录，保持输出目录一致，省略 `--source`。

在任务配置中设置 `skill.use_skill: false` 可关闭技能。按阶段提示和 `guide_doc/`，用 `ReadTextFile`、`ReplaceStringInFile` 或 `EditTextFile` 维护 `formal_test/.formal_records.yaml`，通过 `Check` 查看生成结果和诊断，记录阶段日志后调用 `Complete`。启用技能时按当前阶段列出的技能完成使用记录；两种方式的产物和证明要求相同。

基本信息阶段须从当前 `basic_info` 成功生成 `02_<DUT>_basic_info.md`。完整字段列表和可直接套用的 YAML 结构见 [basic_info 记录契约](src/formal/guide_doc/basic_info.md)。功能分组时登记 `spec.parameters` 与 `spec.whitebox_signals`，分组、功能点和检测点检查均要求保留 `FG-API` 和 `FG-COVERAGE`。

## RTL 输入与证明依赖

输入目录内应提供同名顶层 Verilog/SystemVerilog 文件和完整依赖；自动环境渲染从顶层文件读取 ANSI 风格的端口声明。已有设计文档可作为参考；用 `--source` 创建 Formal 任务时，源工作区根目录的 `<DUT>_Doc/` 会复制到新任务目录的 `<DUT>/Doc/`。仍须提供可独立编译的 RTL。RTL2Spec 的单元测试接续不会替你创建 Formal 任务。[Formal 示例](../../../examples/Formal/README.md)说明 MCP 接入和实际交付物。

在 Web Launch 中将顶层文件标为 **Main RTL**，依赖的 `.v`、`.sv`、`.vh`、`.svh` 标为 **Extra RTL**。如有需求文件，将其标为 **Verification Needs**，补充资料标为 **Spec**。保留源目录层次，顶层文件可位于子目录。**Other Source** 只作为辅助文件复制，不作为编译单元或需求入口。

请一并提供所有直接和间接引用的文件，包括标为 **Other Source** 的 `.inc` 等片段。证明校验会跟踪 `` `include "logic/body.sv" `` 引用的源码片段，以及 `$readmemh`、`$readmemb` 加载的 ROM 初始化文件。Web Launch 中请将 ROM 文件标为 **Other Source**，并在 RTL 中使用字面量文件名。依赖内容发生变化后须重新证明。所有条件分支中的引用都必须能唯一定位到 DUT 目录内的文件。宏拼接、缺失文件或同名路径冲突会阻止确认结果，请改用明确的相对路径。

CLI 准备时会从引用文件所在目录、所属编译单元目录和原始 RTL 根目录查找依赖。例如，`--source /src/Block` 下有 `Block.sv` 和 `logic/rom.hex`，可在 `Block.sv` 中写 `$readmemh("logic/rom.hex", rom)`。`../../Block/logic/rom.hex` 若只能从任务的 `formal_test/tests/` 找到，在准备时就会报 `cannot resolve`。

证明校验还会检查实际执行目录（默认 `formal_test/tests/`）。如果同一路径在这里指向另一份文件，校验会拒绝复用旧证明。准备成功后仍需确认 FormalMC 能在实际运行环境中读取这份 ROM。

每次证明需为当前 DUT 的每条断言和覆盖属性返回明确结果。未决、缺项、重名或旧日志均不能通过检查。FALSE 和覆盖失败进入后续分析，TRIVIALLY_TRUE 需解释成因。

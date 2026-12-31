# RCA v1 调查、交接与复算

[English](workflows.en.md) · [初审一条指控](../README.md)

## 选择入口

从 UCAgent 源码根目录执行下列命令。使用同一修订的框架与应用，在独立环境安装需要的组件。模型与后端由操作者配置，要求能调用原生工具。

```sh
python -m pip install . ./ucagent/applications/RCA
# 需要提取 RTL 或进行跨报告主动调查时
python -m pip install ./ucagent/applications/RTL2Spec
# 进行仿真时还要准备 Picker、仿真器和编译工具链
python -m pip install -r ucagent/applications/ToffeeUT/requirements.txt
```

框架随附 ToffeeUT 和 DVSpec。每次指定一个带工作流名的应用，再追加工具提供方。只运行可信工程提供的测试代码。Master 负责准入、排队、重试与恢复，可用 `--max-subs` 调整同时执行的评审任务数。

每次运行创建新任务。用 `ucagent tasks --root ./jobs` 核对成功状态，再使用启动时显示的**任务目录**。原始输入、工作区、原生包和波形保留原路径。交接目的地必须是原件目录之外的新目录。失败和取消的任务保留现场，仅凭文件存在不能认定任务成功。

|目的|输入与入口|
|---|---|
|审查单条指控|给 `rca:review` 提供[证据清单](../examples/ready/case.json)|
|评估重复性|在初审命令后加 `--override runtime_options.rca_rounds=3`|
|跨报告归并|用 `rca:group` 比较已有证据，需要补证时用 `rca:investigate`|
|核对实际行为|用 `rca:trial` 获取可重验的原版观察|
|检验修复假设|用 `rca:propose` 登记预测，独立运行两份候选，再用 `rca:challenge` 反证|

## 按需调查与归并

将 `group.json` 放在输入根目录。每个成员对应一个含 `case.json` 和所列 `evidence/` 文件的子目录。例如 `{"dut":"Block","members":["D1","S1"]}` 选择 `D1/case.json` 和 `S1/case.json`。至少提供同一个 DUT 的两份不同报告。准备环节按内容去重，共享原件只能登记为一种证据类型。既有意见不会进入新任务。若添加 `"shared_evidence": true`，各成员仍有自己的 `case.json`，但文件名统一相对报告根目录的 `evidence/` 解析。多份指控可直接引用同一份原件，无需复制。可用 `context` 类型登记测试源码和局部摘录等辅助材料。这些材料不满足任何维度的必需来源。

```sh
ucagent run ./reports --root ./jobs --dut Block --app rca:group --multi
ucagent run ./reports --root ./jobs --dut Block --app rca:investigate \
  --app toffee-ut --app rtl2spec --plugin dvspec --multi
ucagent run ./reports/D1 --root ./jobs --dut Block --app rca:extract --app rtl2spec --single
```

主动调查目前支持通用的 Verilog 和 SystemVerilog 编译单元。将待核查的顶层 `.v` 或 `.sv` 文件登记为 `rtl`。将它实例化的模块、包装模块和头文件登记为 `dependency`。这类支持文件不能单独充当驱动或规格证据。两个入口均保留末级文件名，要求名称互异，把 `.v` 和 `.sv` 列为编译单元。`.vh` 和 `.svh` 仅供包含，不单独编译。简化的编译视图使用空的宏定义、参数覆盖和额外头文件目录。缺少依赖时保留失败任务，补齐清单后创建新任务。

例如，某个成员的 `case.json` 可以登记以下来源。

```json
{
  "dut": "Block",
  "claim": "A stalled request can trigger a response.",
  "sources": {
    "evidence/Block.sv": "rtl",
    "evidence/Adapter.sv": "dependency",
    "evidence/Constants.svh": "dependency",
    "evidence/protocol.md": "requirement"
  }
}
```

调查角色先读索引，再按缺口选择 RTL2Spec 源码和端口事实，或读取同一根目录下可选的 `trial.json` 执行原生仿真。仿真顶层必须与索引中的 RTL 相同。必要时可查阅规格、覆盖率或适用的 CASE。提供方重新核对证据。至少需要一份有效源码映射或一套实测回归，单查目录无法通过验收。

随后，原生 Master 把校验后的 `supplement.json` 和原件交给相互隔离的分析、反证角色。两者分别提交完整分组、逐项引用、理由和反例。只有成员完全一致，驱动、规格义务、触发和消费可达性四个维度都同意，并且双方引用同一条 RTL 驱动行时，才列为同根候选。未决项保留，不做传递合并。实现事实不能单独建立规格义务。

## 受控回归

在输入根目录写 `trial.json`，列出依赖文件、测试夹具、环境、用例、设计和验证文档等全部所选输入。下面的例子说明格式，具体路径必须匹配真实工程。

```json
{
  "dut": "Block",
  "question": "Does a stalled request produce a response?",
  "source": "Block_RTL/Block.sv",
  "dependencies": [],
  "files": [
    "Block_RTL/Block.sv", "specification.md", "ut_project/workspace.json",
    "ut_project/conftest.py", "ut_project/toffee.toml", "ut_project/pytest.ini",
    "ut_project/env/__init__.py", "ut_project/tests/test_block.py",
    "ut_project/docs/spec/design/Block.md", "ut_project/docs/spec/verification/Block.md"
  ],
  "seed": 7,
  "target": "tests/test_block.py::test_stall",
  "related": [],
  "controls": ["tests/test_block.py::test_idle"],
  "scope": "TOP.Block_top.Block",
  "clock": "clk",
  "cycle": 4,
  "signal": "response",
  "witness": "pending"
}
```

选择完整测试节点名和录制时保留端口方向的唯一顶层作用域。`cycle` 从观测到的第一个上升沿开始，以零计数。可选整数 `cursor` 必须与实际沿时间一致。时钟输入、待观察输出和独立内部信号均为单比特。将目标以外的全部原有失败列入 `related`，并至少选择一个通过的对照节点。当前试修范围是输出多报或漏报且内部状态应翻转的局部机制，其余因果模型留待工程调查。

```sh
ucagent run ./source --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
```

每次使用全新的测试工程，不带入既有结果或编译包。默认使用 Verilator 和单个编译作业。可在 `trial.json` 中用 `jobs` 指定 1 至 32 个编译作业，原版与候选共用这一配方。模型通过 UTProject 盘点、BuildToffeeDUT 构建，先调用 RunToffee 全量执行，再执行登记的定向节点，最后用 WaveInfo 取得带 `at_time` 的波形窗口。ToffeeUT 检查当前构建与运行环境、原生包、登记种子、用例阶段、首个断言、波形及采样点。全量与定向的重叠节点必须具有相同结果和上升沿轨迹。辅助测试可以发现退化，不能用作目标或对照。成功录制的断言失败可以作为观察结果。

## 预测、试修和反证

依次把 `BASE`、`PLAN`、`A`、`B`、`CHALLENGE` 设为对应阶段实际成功的任务目录。交接命令只核对公开产物、生成新文件。模型与工具仍由原生工作流调度。

```sh
python -m rca.handoff "$BASE" ./planning
ucagent run ./planning --root ./jobs --dut Block --multi --app rca:propose
python -m rca.handoff "$BASE" ./variants --proposal "$PLAN"
ucagent run ./variants/A --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
ucagent run ./variants/B --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
python -m rca.handoff "$BASE" ./comparison --proposal "$PLAN" --after "$A" "$B"
ucagent run ./comparison --root ./jobs --dut Block --multi --app rca:challenge
python -m rca.handoff "$BASE" ./final --proposal "$PLAN" --after "$A" "$B" --challenge "$CHALLENGE"
```

若独立规格规定沿后响应应当反映紧邻该上升沿的握手，第一次交接时加 `--handshake valid ready`，使用实际信号名。提供方读取每个沿前的两个引脚。登记后不可改换这两个信号。最终报告的 `transactions` 列出各版的握手数、响应数和未履约周期。只要还存在多响应、丢响应或未知采样，就保留疑点。未登记时对目标周期以外的变化采取保守判定。

预测阶段冻结两种假设、精确赋值位置、相反的内部信号预测、对其他失败的预测及可证伪条件。两个编辑任务分别拿到原版和已冻结计划，各自提交一条语句。仅允许替换所选信号或内部信号的简单赋值。表达式只支持现有信号和位运算，至多十个布尔输入。这个子集内拒绝常量、等价改写、反馈和消除原有依赖。导出 `A.patch`、`B.patch` 及两份独立输入，供工程人员复核。

最终交接重验原版与两份候选的构建、预测、原始输入、实测对照与独立反证，生成 `closure.json`。激励不同会使实验失效，新增失败会拦截候选，首错迁移、对照或无关输出变化会保留疑点。断言恢复但内部状态错误或丢失正常响应，可能只是掩盖症状。两位独立评审都援引规格并支持因果解释时，才可能得到局部机制支持。任何结果都不能自动批准工程修复。

需要反馈给原根因组时，最后一次交接加 `--group "$GROUP" --mapping report-nodes.json`。`GROUP` 是完成的归并任务。映射把每个报告编号对应到一个实测失败节点，尚无联系的填 `null`。多个报告引用同一节点只计一次。不同效果提示需重新审查，同样效果也不足以证明同根。原分组不会被覆盖。

## 复算和稳定性

```sh
python -m rca.replay "$REVIEW" --rounds 1 --output ./audit/review.json
python -m rca.replay "$BASE" --kind trial --expect "$SUMMARY_SHA256"
python -m rca.replay ./series.json --kind history --rounds 3 --expect "$SERIES_SHA256"
```

`--kind` 取工作流名，默认 `review`。传入独立保存的汇总摘要 `--expect` 可以和外部记录核对；未传时检查材料内部的一致性。原生证据复算需要原运行环境、编译产物和波形。复算不会证明模型或操作者身份。

普通初审执行一轮。三轮模式在相同输入上产生九份独立意见，逐对比较发生变化的维度和支持维度集合的 Jaccard 相似度，空并集不计分。

外部历史实验先由生成方验签，再对下面的中立导出文件独立留存摘要，`history` 强制校验该摘要。每轮的来源和根因族对应的报告节必须相同，子项编号仅在本轮本节内有效。示例中的摘要占位符需替换为 64 位小写十六进制字符串。

```json
{
  "format": "rca-series-v1",
  "rounds": [{
    "number": 1,
    "sections": {"D1": {"source": "SOURCE_SHA256", "claims": {"1": "rtl", "2": "open"}}},
    "families": {"F1": {"D1": ["1", "2"]}}
  }]
}
```

支持一轮或顺序编号的三轮。子项标签为 `rtl`、`test`、`open`、`refuted`。一个报告节或根因族中只要有一个映射子项获 `rtl`，即计入对应支持集合。复算会保留空缺根因族与未分配子项，拒绝重复归属，分别比较报告节和根因族的支持集合。这个入口只复算导出统计。

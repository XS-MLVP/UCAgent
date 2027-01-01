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
|完成调查或评估重复性|`rca:analyze` 默认一轮，可附加 `--override runtime_options.rca_rounds=3`|
|复核封存决策|`rca:audit` 和独立保存的清单摘要|
|跨报告归并|用 `rca:group` 比较已有证据，需要补证时用 `rca:investigate`|
|核对实际行为|用 `rca:trial` 获取可重验的原版观察|
|检验修复假设|用 `rca:propose` 登记预测，独立运行两份候选，再用 `rca:challenge` 反证|

## 在一个 Master 任务里完成调查

```sh
ucagent run ucagent/applications/RCA/examples/analysis \
  --root ./jobs --dut Ready --multi --app rca:analyze \
  --app toffee-ut --app rtl2spec --plugin dvspec
ucagent tasks --root ./jobs
```

用[示例清单](../examples/analysis/analysis.json)登记 DUT、`reports/` 下的原始 Markdown 和 `evidence/` 下的来源类型。每份内容只列一次。默认每份报告可引用全部来源。如需缩小范围，用 `evidence_by_report` 将每个报告编号映射到允许引用的文件列表。每份报告都需要 RTL，全部来源都要有归属。模型拿到的是目录和任务，通过原生文件工具按需检索。请保留独立的规格原文。

每轮由 Master 推进以下阶段。应用在 `Complete` 时检查本阶段的角色、输入、引用和结果，并为下个阶段准备独立视图。无需手工转交文件。

1. 拆分角色按原报告行号产生可证伪子项。每个非空行都必须归入子项。
2. 实现、测试和反例三个角色独立初审全部子项。取证角色只收到证据、索引和缺口。
3. 取证角色调查其他解释，按需使用 RTL2Spec 或登记的 ToffeeUT 仿真。提供方核验实际产物。
4. 复审和反证角色分别检查补证后的全部子项。引用实测触发条件时只能使用 `measurements.txt` 内对应子项的记录。
5. 归并和质疑角色独立比较驱动、义务、触发和消费路径。保留缺口、反例和未决项。

如需测量，在清单旁提供下文的 `trial.json`。在 `analysis.json` 中加入 `"nodes": {"D1":"tests/test_block.py::test_stall"}` 可绑定报告和已登记的故障节点。每个子项继承原报告的绑定。涉及不同节点时请分别登记报告。顶层 RTL 内容必须吻合。

只有显式设置 `"probe": true` 才要求实测基线和目标绑定。目标确实失败、对照通过时，Master 继续执行预测、独立编辑、A 回归、B 回归和独立反证五个阶段。两份候选分别从原版生成，各自拥有构建、全量和定向运行及波形。若实测目标通过且对照正常，检查器记录 `not_reproduced` 并跳过该轮试修。缺失回执或对照失败会阻止验收。若规格要求沿后响应匹配沿前握手，可同时登记 `"handshake": ["valid","ready"]`。

默认一轮。显式附加 `--override runtime_options.rca_rounds=3` 才在同一个 Master 任务中重复全部已登记阶段，每轮均重新拆分、调查和归并。`rounds/N/` 分开保存各轮输入视图、初审、补证、复审和归并，试修成功验收后在 `final/` 保存两份补丁与 `closure.json`。`rca_output/summary.json` 按原报告编号比较初审支持、复审支持、候选分组、未决项和证据类型的逐对 Jaccard 相似度。局部子项编号不跨轮匹配。登记试修后，`probe_effects` 以物理节点、恢复状态和判定结果比较各轮效果，不依赖 A、B 编号。`rca:review` 的三轮只重复单条指控初审。

以下独立入口适合单独复核某一步。完整流程请使用上述 `rca:analyze` 命令。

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

在 `rca:investigate` 中，可用 `group.json` 的 `nodes` 字段把成员编号映射到登记的测试节点。获得实测记录的成员可以用 `measurements.txt` 中对应的整行作为触发证据。未绑定的观测仅供参考。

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

选择完整测试节点名和录制时保留端口方向的唯一顶层作用域。`cycle` 从观测到的第一个上升沿开始，以零计数。可选整数 `cursor` 必须与实际沿时间一致。时钟输入、待观察输出和独立内部信号均为单比特。将目标以外的全部原有失败列入 `related`，并至少选择一个通过的对照节点。默认试修假设是输出多报或漏报且内部状态应翻转。

```sh
ucagent run ./source --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
```

全量和定向都要求 `waveforms=true`。如果全量缺少录制，重新执行全量后必须再次运行登记的定向节点并采样。先前的回执仍留在原位。

每次使用全新的测试工程，不带入既有结果或编译包。默认使用 Verilator 和单个编译作业。可在 `trial.json` 中用 `jobs` 指定 1 至 32 个编译作业，原版与候选共用这一配方。模型通过 UTProject 盘点、BuildToffeeDUT 构建，先调用 RunToffee 全量执行，再执行登记的定向节点，最后用 WaveInfo 取得带 `at_time` 的波形窗口。ToffeeUT 检查当前构建与运行环境、原生包、登记种子、用例阶段、首个断言、波形及采样点。全量与定向的重叠节点必须具有相同结果和上升沿轨迹。辅助测试可以发现退化，不能用作目标或对照。成功录制的断言失败可以作为观察结果。

需要时在 `trial.json` 合并下列可选字段，按实际录制和规格填写。头文件另列入 `headers` 和 `files`。同时提供 `stimulus` 和 `cursor` 时，工作区生成 `window.json` 供模型选取准确的定向节点与 WaveInfo 查询。

```json
{
  "cursor": 9,
  "stimulus": ["reset", "valid", "ready"],
  "protocol": {
    "witness_policy": "restore",
    "additional_pins": ["response_ok"],
    "protected": [{"signal": "response_ok", "cycle": 2, "phase": "post_edge", "value": 1}],
    "allow_extension": true,
    "focused": true,
    "clear_guard": false
  }
}
```

- `restore` 要求故障点的内部位反转，`preserve` 要求保持。`contrast` 只比较，不能据此支持修复。
- `protected` 约束正常功能，按零起算的上升沿检查 `pre_edge` 或 `post_edge` 值。额外单比特信号应登记在 `additional_pins`。缺失采样会阻止验收。
- `allow_extension` 仅在故障恢复后允许测试继续运行。旧区间的激励与其他输出仍逐沿核对。`focused` 将定向选择限定为目标和对照。全量仍须包括所有关联故障。已登记的全量独有超时或缺键诊断单列，变化时保留疑点。
- `clear_guard` 需要已有保护条件。授权后可在驱动该寄存器的同一上升沿块中、已有的非复位条件下插入一条清零语句。禁止修改测试、时钟、复位和判据。

如需对照全量波形，在 `trial.json` 里登记 `"survey": {}`。也可写 `"survey": {"reset":"reset", "qualifiers":{"payload":"payload_valid"}}`，使用真实的高有效复位、输出载荷及其有效信号名。每个原生全量用例都需要自己的录制。报告单列无时钟沿的用例、输入差异、仅在复位期间或无效载荷上的输出变化以及其他变化。分类只帮助诊断，不能抹去原始差异。核验耗时随录制数量和长度增加。

### 区分响应事件与载荷

默认 `signal` 是响应事件位，沿后从 1 变成 0 可能意味着少了一次响应。若观察的是响应中的一位载荷，例如异常标志，必须在运行前用 `survey.qualifiers` 显式登记该位对应的输出有效信号。将以下字段合并到 `trial.json`，按真实接口填写信号名。

```json
{
  "signal": "response_error",
  "survey": {"qualifiers": {"response_error": "response_valid"}}
}
```

原版在目标沿后的有效位必须为 1。检查器把有效位加入采样窗口，逐沿核对两版的沿后值。两版都无效时的载荷变化记录在 `payload.inactive`。有效位被压低意味着响应丢失。目标以外的有效载荷差异或无法判定的有效状态会保留疑点。`protected` 的独立保护条件始终生效。载荷模式与 `handshake` 代表不同的规格义务，不能同时用于同一个目标位。

启用全量波形时，`first_failures` 区分首错行变化和同一位置的首错内容变化。两种情况都会阻止局部机制支持。无效载荷分类也不会清除非目标节点的原始差异。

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

预测阶段冻结两种假设、精确赋值位置、相反的内部信号预测、对其他失败的预测及可证伪条件。两个编辑任务分别拿到原版和已冻结计划，各自提交一条语句。默认仅允许替换所选信号或内部信号的简单赋值。表达式只支持现有信号和位运算，至多十个布尔输入。这个子集内拒绝常量、等价改写、反馈和消除原有依赖。导出 `A.patch`、`B.patch` 及两份独立输入，供工程人员复核。

最终交接重验原版与两份候选的构建、预测、原始输入、实测对照与独立反证，生成 `closure.json`。激励不同会使实验失效，新增失败会拦截候选，首错迁移、对照或无关输出变化会保留疑点。断言恢复但内部状态错误或丢失正常响应，可能只是掩盖症状。两位独立评审都援引规格并支持因果解释时，才可能得到局部机制支持。任何结果都不能自动批准工程修复。

需要反馈给原根因组时，最后一次交接加 `--group "$GROUP" --mapping report-nodes.json`。`GROUP` 是完成的归并任务。映射把每个报告编号对应到一个实测失败节点，尚无联系的填 `null`。多个报告引用同一节点只计一次。不同效果提示需重新审查，同样效果也不足以证明同根。原分组不会被覆盖。

## 在 Master 中复核封存决策

`rca:audit` 接受中立的逐项记录。先在来源侧核对原件和导出内容，独立保存 `archive.json` 的 SHA-256。启动时用该摘要替换 `MANIFEST_SHA256`。运行成功后将 `AUDIT` 指向任务目录，`SUMMARY_SHA256` 使用独立保存的 `rca_output/summary.json` 摘要。

```sh
ucagent run ./ledger --root ./jobs --dut Archive --multi --app rca:audit \
  --override runtime_options.rca_archive_sha256="$MANIFEST_SHA256"
ucagent tasks --root ./jobs
python -m rca.replay "$AUDIT" --kind audit --expect "$SUMMARY_SHA256" --output ./audit/verified.json
```

`archive.json` 的 `format` 为 `rca-ledger-v1`。`anchor` 是来源封存摘要，`rounds` 为 1 或 3，`units` 列出 DUT。`batches` 把每个 `轮号/DUT` 映射到 `records/<SHA256>.json` 的内容摘要。每个批次含来源摘要、各子项的三份独立表决、引用状态、触发缺口、补证行为、成对复审、归并分区和根因族映射。完整字段见 [Manifest 和 Batch](../src/rca/ledger.py)，构造示例见[合成测试](../tests/test_ledger.py)。

检查器从记录重算法定票数、调查触发、复审和同根判断，拒绝漏批、重复归属和错配。保留未执行或引用无效的比较。该入口只复核所提供的决策证据。旧存储格式的读取和原件验签归来源方负责。历史调用身份、原始仿真真实性和资源消耗需要另外的凭据。

## 复算和稳定性

```sh
python -m rca.replay "$ANALYSIS" --kind analyze --rounds 1 --output ./audit/analysis.json
python -m rca.replay "$REVIEW" --rounds 1 --output ./audit/review.json
python -m rca.replay "$BASE" --kind trial --expect "$SUMMARY_SHA256"
python -m rca.replay ./series.json --kind history --rounds 3 --expect "$SERIES_SHA256"
```

`--kind` 取工作流名，默认 `review`。传入独立保存的汇总摘要 `--expect` 可以和外部记录核对。未传时检查材料内部的一致性。原生证据复算需要原运行环境、编译产物和波形。复算不会证明模型或操作者身份。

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

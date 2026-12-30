# RCA v1

[English](README.en.md)

RCA 在 UCAgent 工作区中复核 RTL 指控。默认工作流 `rca:review` 执行一轮拆分、A/B/C 独立初审、主动调查、反证与根因归并。有竞争性解释时，可以继续进行 [RTL 反事实验证](INTERVENTION.md)。一次修复试验只能提供局部机制证据，工程准入另行核查独立需求、触发条件、消费路径和 CASE。

## 安装

与 RTL2Spec 一样，RCA 是独立应用。使用 Linux、Python 3.11+、Git、已授权的 Codex 后端和匹配的 UCAgent 源码。在仓库根目录运行以下命令。使用本变更配套的 ToffeeUT，确保它支持保留历史运行。

```bash
python -m pip install . ./ucagent/applications/RTL2Spec ./ucagent/applications/RCA
ucagent apps
rca review --help
```

原生运行需在本机配置模型服务。随包示例使用 `OPENAI_API_BASE` 和 `OPENAI_API_KEY`，选择 `deepseek-flash` 和 `max`。凭据只在运行环境中提供。模型端点拒绝授权时停止相关调用并保留回执。静态审查无需仿真。动态复现与重建需要 DUT 工具链和 ToffeeUT 工程。

## 一轮复核

`SOURCE` 是原工程绝对路径，含 `Core_RTL/Core.sv` 和可选的 `specification.md`、`ut_project`。`REPORT` 是原始 Markdown 指控文件，`RUN` 是原生全量运行编号，例如 `results/<run-id>`。`ROOT` 必须是与原工程分离的新目录。多个报告可以重复提供 `--report`。只核查某个原文段落时使用从 1 开始的 `--section`。

```bash
rca review prepare "$SOURCE" "$ROOT" --dut Core --report "$REPORT" --run "$RUN"
rca review jobs "$ROOT"
rca review run "$ROOT"
rca review report "$ROOT"
rca review verify "$ROOT"
```

- 静态输入将 `--run "$RUN"` 换为 `--seed 37`。用 `--spec` 指定独立设计要求，`--consumer` 指定消费方原件。实现生成的规格仅证明实现事实。缺少 CASE、覆盖率、时序或可达性材料时保留缺口。
- `prepare` 默认 `--rounds 1`。仅在独立重复性验证时使用 `--rounds 3` 并换新目录。后续环节读取 `rounds.json`。三方初审与两份补丁都是一轮内的角色或实验。单轮没有跨轮 Jaccard，多轮按固定原文标识对比获得 RTL 多数意见的集合，空并集标为不可计算。
- `run` 按可用 CPU、内存、容器配额和任务数量放行独立工作区。笔记本最多同时两项，放电时一项。`--max-parallel` 可进一步限制。每次编译一个作业，同一工作区内有依赖的阶段依次执行。
- 每轮使用独立的 `<轮次>/Core/{prepared,work,home,codex,tmp,cache}`。原有仿真结果不进入可写结果区。`sources.json` 在执行前绑定原始文件和既有运行。`report` 重新核对原件与工具回执，只把新增文件复制到 `increment/files` 并写 `increment/manifest.json`、`review.json`。重试必须使用新目录，禁止覆盖已完成产物。
- `verify` 在原路径重算。它核查真实的 Master 分派、独立角色会话、产物摘要、证据行号、工具交接和使用过的数值波形。缺票、非法成员或不受支持的工具调用会阻止验收。原始投票与后来的补证意见分开记录。

## 接入 UCAgent

`rca review run` 使用官方 `ucagent run`，应用和模型选择与 [多角色配置](src/rca/launch_configs/review.yaml) 一致。检查配置时可以先对备料副本执行 `ucagent plan`。多应用联合启动使用 `--app rca:review --app toffee-ut --app rtl2spec --plugin dvspec`。需要调查一个已封存的复杂组时，使用 `rca:group` 和[分组配置](src/rca/launch_configs/multi.yaml)。原件和观测通过索引读取，不展开到分派消息中。

|任务|工作流|
|---|---|
|常规复核|`review`|
|已归组证据复核或阶段补查|`group`、`panel`、`investigate`、`counter`、`merge`|
|单项补证|`collect`、`capture`、`explore`、`reproduce`|
|RTL 候选验证|`predict`、`edit`、`trial`、`replay`、`challenge`|
|已有正式计划及 CASE 的复核|`audit`、`validate-fix`|

[证据与正式计划说明](src/rca/guide_doc/ut_evidence.md) 覆盖原生 CASE 的正式验收与只读历史复验。RCA 仅对自己的交付物封存签名。ToffeeUT schema 3 回执按文件、执行身份和 JUnit 逐项核对，历史签名在原位置读取，不能用新文件摘要替代。

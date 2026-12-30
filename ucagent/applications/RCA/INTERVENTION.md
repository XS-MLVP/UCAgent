# RCA v1 · RTL 反事实试修

## 输入和范围

先完成并验证一轮 [原生审查](README.md)。以下命令使用已审查的 `Core`，命令里的 `ROOT` 指向该审查根目录，`SOURCE` 为原生工程，`EXPERIMENTS` 在二者之外。`PROBE=$EXPERIMENTS/Core` 为尚不存在的新目录。`SCOPE` 是预先登记的 JSON 文件，示例如下。

```json
{
  "target": "tests/test_core.py::test_backpressure",
  "controls": ["tests/test_core.py::test_transfer"],
  "cycle": 4,
  "signal": "io_resp_valid",
  "witness": "resp_valid_reg"
}
```

目标必须来自当前审查，且在全量回执中是原生 DUT 的有效失败。对照须为纯 DUT 通过项。选取从零开始的上升沿序号、settled 输出和一位内部见证信号。不存在独立的恢复义务时在范围中增设 `"protocol":{"focused":true,"witness_policy":"contrast","guidance":"只比较两种内部机制，保留独立设计义务缺口。" }`。可按需登记 `additional_pins` 和 `protected` 观察点，禁止事后改判据。

## 冻结、执行和复核

```bash
PROBE="$EXPERIMENTS/Core"
python -m rca.intervention.intake "$ROOT" "$SOURCE" "$PROBE" "$SCOPE"
rca probe "$PROBE" predict
rca probe "$PROBE" before
rca launch run --workspace "$EXPERIMENTS" --mode trial --record baseline Core/before
rca launch run --workspace "$EXPERIMENTS" --mode predict --record predictions Core/predict
rca probe "$PROBE" freeze
rca launch run --workspace "$EXPERIMENTS" --mode edit --record edits Core/editA Core/editB
rca probe "$PROBE" A
rca probe "$PROBE" B
rca launch run --workspace "$EXPERIMENTS" --mode trial --record regressions Core/afterA Core/afterB
rca probe "$PROBE" challenge --indexed-review
rca launch run --workspace "$EXPERIMENTS" --mode challenge --record challenge Core/challenge
rca probe "$PROBE" report --indexed-review
rca probe "$PROBE" verify --indexed-review
```

- `intake` 重新计算审查交接和原生全量证据，默认选择第 1 轮。显式选取其他轮时使用 `--round 2` 或 `--round 3`。可用 `--replay results/<id>` 增加同一原版的失败复跑参照。正式试修仍要求新版修前全量和定向回归。
- `rca probe` 负责备料和验收，`rca launch` 仅调度已经准备好的独立工作区。模型通过官方文件工具、`BuildToffeeDUT`、`RunToffee` 与 `WaveInfo` 操作。补丁只能改候选顶层的已登记赋值，或在事先允许时在现有时钟守卫内清零一个寄存器。测试、规格与依赖不能变更。
- `before`、`A` 和 `B` 使用同一编译器、种子、文件列表和判据。大工程需在三处一致指定 `--build-timeout` 并相应提高运行配置的工具超时。`rca launch plan --mode trial --pending 2` 查看实时资源限制。`--mib-per-job` 和 `--reserve-mib` 分别设置单任务估计和系统预留。资源不足时暂停放行，不中断进行中的工作。
- 已有完整且同条件的修前任务时，可将 `before` 及其原生运行替换为 `inherit --from-job /absolute/path/to/before`。复用已有构建时以 `--from-build` 指定原始任务，后续使用 `replay`。失败任务留存，重试使用新名称，如 `A --after-a afterA02`，在后续步骤沿用相同参数。`--prior-job` 只把旧任务计入成本。
- 新证据和日志保留在增量树中。`report.json` 绑定原始物理失败、每个候选和独立反证，`report.md` 提供摘要。按唯一节点统计原失败、恢复、首错迁移、退化和正常响应损失。索引式交接可以还原完整反证材料。原裁决、根因机制和修复状态独立保存。即使通过全部测试，`probe_only` 也没有工程签发资格。
- 对旧版封存材料，可使用 `python -m rca.intervention.archive SOURCE ORIGINAL` 导入，在同一试验根目录执行 `rca probe ROOT history --source SOURCE` 和 `links --source SOURCE`。保留旧目录及原签名，不能在历史任务上运行新模拟。

## 已完成实验的事后关联

如果两项试验在不同工作区独立完成，先为新审查生成 `intake`，并用 `--replay` 指定已有的原版定向运行。只有 RTL、规格、测试、原版两份运行回执、首错、采样窗口、预测范围和对照组均一致，才允许将既有试修作为补充证据关联。`NATIVE` 是新审查的交接目录，`TRIAL` 是已完成的试修目录，`PRIOR_SOURCE` 是该试修的原始证据目录。输出路径必须在三个目录之外。

```bash
python -m rca.intervention.attach "$NATIVE" "$TRIAL" "$PRIOR_SOURCE" "$DELTA/association.json"
python -m rca.intervention.attach "$NATIVE" "$TRIAL" "$PRIOR_SOURCE" "$DELTA/association.json" --verify
```

此回执标为 `retrospective_evidence`。它既不增加独立实验次数，也不授予正式修复资格。

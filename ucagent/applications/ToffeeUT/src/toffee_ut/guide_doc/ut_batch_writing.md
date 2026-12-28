
# 结构化工件批量写入

## 何时使用

条目较多、同类字段重复或需要按 ID 更新时，使用 `UTBatchWrite`。它读取已登记的项目路径，
在既有 Markdown 的本 DUT YAML 块中合入记录；正文、其他 DUT 和未修改章节保留。
无需 Skill 或 shell，也无需为写文档调用 `RunToffee`。普通正文仍用文件编辑工具维护。

先分析语义并给出真实来源、预期、观察和理由。批量写入检查身份、重复、目标版本与覆盖选择器，
不证明判断正确，不授予人工批准或阶段通过。写入后仍按当前阶段调用 `Check`。

## 支持的工件和字段

| kind | updates 中的 section | 输入与记录身份 |
|---|---|---|
| design | requirements、behavior_groups、checkpoints（旧工程兼容）、channels、objects_state、operations、hazards、events、lemma_dispositions | items 列表，按 id 更新完整记录 |
| verification | checkpoints（含引理 CK）、scenarios | items 列表，按 id 更新完整记录 |
| verification | behavior_matrix | items 列表，按单元 id 更新完整记录，含 scenario、checkpoint、outcome 和 status（若已声明 `design.operations`，建议一并回引 `operations: [OP-*]`） |
| line_map | sources | items 列表，按 path 更新该文件完整 lines 数组 |
| static_review | sources、candidates | items 列表，分别按 path、id 更新完整记录 |
| stage_evidence | reviews.env_spec_review、reviews.env_review、reviews.refine_tests、reviews.random、reviews.review | fields 对象，仅合入显式给出的 run/source/observation/next_action |
| stage_evidence | reviews.random.strategies | items 列表，按 `scenario` / `operation` / `hazard` / `tier` 选择键更新完整记录 |
| spec_ledger | entries | items 列表，按 id 更新动态台账记录（位于 `docs/reviews/<DUT>-spec-ledger.md`，不影响 `source_after`） |
| handoff_inventory | metadata | fields 对象：schema_version 必须为 2，另可写 run、scope_review |
| handoff_inventory | items | items 列表，按 id 更新完整记录 |

设计、验证规格使用工程登记的路径；其余文件使用 `docs/spec/verification/<DUT>-line-map.md`
或 `docs/reviews/<DUT>-{static-review,stage-evidence,spec-ledger,handoff-inventory}.md`。文件不存在时创建带
标题和单一 typed YAML 的骨架，补充当前阶段需要的正文。批量添加不要求提前完成后续阶段。
需求、场景、行映射和静态审阅的完整合同分别见 `guide_doc/ut_contracts.md`、
`guide_doc/ut_stages.md`、`guide_doc/ut_static_review.md`；交接合同见 `guide_doc/ut_coverage.md`。

items 中已有身份会被本批提供的**完整记录**替换，未提及的其他记录保留；需要保留的字段一起提供。
空 items 不删除已有记录。删除失效记录或调整正文可用文件编辑工具，随后重新预览批次。
同一批次不能重复指定 section 或重复身份。引用是否有效、内容是否完整继续由当前阶段 Check 核对。
Bug 的发布、运行回执、原始计数与自动摘要不在本工具写入范围，沿用 `UTProject`、`RunToffee`
和当前阶段的专用工具。

## 预览和落盘

1. 调用 `UTBatchWrite(action="preview", kind=..., updates=...)`，覆盖率则使用下节的 coverage。
   预览不写文件，返回目标 path、更新数量、changed 和 current_sha256；新文件的版本为 `missing`。
2. 核对摘要，提交**相同批次**，只把 action 改为 `apply`，并加
   `expected_sha256=<预览返回的 current_sha256>`。成功返回 written 和 result_sha256。
3. 相同内容再次执行不重复追加。目标在预览后被修改会报冲突；先读取当前文件，合并新的分析，
   再预览。不要用旧版本覆盖别人补充的内容。
4. 运行当前阶段的 `Check`。更改需求、场景等测试输入后按既有规则复验；只改审阅无需重跑。

例如以下是一个完整请求，可直接作为工具参数，也可保存为项目 `docs/reviews/batch-request.json`：

```json
{
  "action": "preview",
  "kind": "stage_evidence",
  "updates": [
    {
      "section": "reviews.random",
      "fields": {
        "source": "inputs/queue-interface.md#mode",
        "observation": "S-MODE 的单比特模式已由定向场景穷举，随机不增加输入取值",
        "next_action": "继续维护两个定向取值的独立输出比较"
      }
    },
    {
      "section": "reviews.random.strategies",
      "items": [
        {
          "scenario": "S-MODE",
          "status": "not-applicable",
          "reason": "模式仅有两个合法值，定向场景已逐值定义比较义务"
        }
      ]
    }
  ]
}
```

对于 DUT Queue，apply 后对应的完整工件形状如下；真实任务替换为实际来源和观察：

````markdown

# Queue stage_evidence

```yaml
kind: stage_evidence
dut: Queue
reviews:
  random:
    source: inputs/queue-interface.md#mode
    observation: S-MODE 的单比特模式已由定向场景穷举，随机不增加输入取值
    next_action: 继续维护两个定向取值的独立输出比较
    strategies:
      - scenario: S-MODE
        status: not-applicable
        reason: 模式仅有两个合法值，定向场景已逐值定义比较义务
```
````

## 从覆盖证据批量展开

`kind="stage_evidence"` 时用 coverage 参数维护 `reviews.line_coverage`，不要通过 updates
手写原生零点集合。先用 `UTProject(action="runs")` 和 `CoverageInfo` 核对当前有效完整运行。
工具读取当前可定位的零点，按物理行输出 line，按合法 source-line 组输出 branch/toggle，
理由不同的同位置点保留精确 point。VCS 的累计未命中中仅可定位的 `line` 项有选择器；工具不会为不可定位的缺口合成选择器。预览返回数量和状态摘要。

coverage 参数包括：

- run：填写 `UTProject(action="runs")` 的 `full_run` 所指、仍匹配当前输入和种子的全量 `results/...` 路径，不用 `comparison_run`。RTL、构建输入或配方改变时，先请操作者归档旧包，再按 `guide_doc/ut_project.md` 用 `BuildToffeeDUT` 重建。全量缺失或不再适用时，用 `RunToffee()` 取得全量；证据损坏或冲突按 `guide_doc/ut_results.md` 处理。换 run 后重新 `preview`，按下文的 `reset` 要求重建审阅。
- source、observation、next_action：本次处置依据、真实核对范围和下一步。
- gap_reason：可选。明确用于登记**尚待分析**的剩余零点，全部保持 gap；省略时这些点仍未审阅。
  填满清单不代表分析完成，更不代表覆盖通过。
- rules：已分析范围，每项写 metric、build、source、status 和 reason。build/source 必须原样复制
  `CoverageInfo` 的精确值，不支持文件名模糊匹配。可选 line/end_line 限定范围，范围只展开真实零点；
  省略行号表示该精确 source 的该指标全部零点。精确 branch/toggle 点可用 line + point，不能同时给 end_line。
  每条规则须至少匹配一个真实零点，规则之间不能重叠。
- reset：默认 false。同一 run 保留未被规则更新的有效处置。换 run 时必须重新核验影响范围，
  显式 reset=true 才能重建；旧处置不自动继承，需保留的理由经核验后重新提供 rules。

例如同一合同适用于 `CoverageInfo` 返回的某文件第 42–49 行时，可提交下面的范围。
`<当前...>` 均须替换为工具实际值：

```json
{
  "action": "preview",
  "kind": "stage_evidence",
  "coverage": {
    "run": "results/<当前全量目录>",
    "source": "inputs/queue-interface.md#reset",
    "observation": "已核对复位范围的合法激励，其他零点仅登记为待分析",
    "next_action": "补充在途复位测试并分别核对行、分支和翻转的实际命中",
    "gap_reason": "尚未完成语义分析；逐范围对照独立合同并确定合法刺激和判据",
    "rules": [
      {
        "metric": "line",
        "build": "<当前build>",
        "source": "rtl/queue.sv",
        "line": 42,
        "end_line": 49,
        "status": "gap",
        "reason": "合同要求在途复位取消已接受事务，当前用例未验证该路径，需补独立终态检查"
      }
    ]
  }
}
```

这里的范围仅是批量输入方式，落盘仍为 `guide_doc/ut_coverage.md` 的规范逐点或位置组记录。
不能因文件名相似、零计数或已知 RTL Bug 就统一 justified；理由必须适用于选中范围的每一点。
optional 仍受原阈值规则约束。预览和 apply 返回的 review_state、unreviewed_total、by_status
用于安排后续分析；`written=true` 不能替代覆盖验收。

## 可选 Skill 脚本

Skill 启用且 `ext/toffee-ut/artifact-batch-writing` 可用时，可读取其 `SKILL.md`，然后用
`RunSkillScript` 调用 `write_batch.py --request <项目>/docs/reviews/batch-request.json`。
请求采用上面的同一 JSON 结构。apply 可追加 `--action apply --expected-sha256 <实际返回值>`。
脚本和普通工具使用相同写入规则及当前调用者权限。请求文件留在 docs/reviews，脚本无需复制到项目 tools，
也不要修改 fixture 或通过临时测试执行。Skill 关闭或缺失时直接使用 `UTBatchWrite`，验收标准相同。

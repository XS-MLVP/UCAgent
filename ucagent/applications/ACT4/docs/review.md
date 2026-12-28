
# 本地套件审查与常见用法

**想检查自己写的测试，不想改动原目录？** 给要读取的资产设置 `source: local`，把 `path` 指向已有源码，给 `workspace` 指定另一个新目录。未提交的修改也可以作为输入。

UCAgent-ACT4 没有单独的“只审查、不修复”开关。两个[生成工作流](generation.md)都会先根据指令集规范独立列出应测行为，再导入已有资产做初审，避免照抄旧计划的遗漏。默认的 `improve` 会保留正确实现，在**工作区副本**里补缺、修复和复验，不会把补丁自动写回原目录。只关心原版问题时，先看第 2 节的初审记录。

| 我想做什么 | 选哪个示例 |
| --- | --- |
| 检查本地整套测试，或复审上一次的输出 | [1. 复审本地套件](#1-复审本地套件) · `run-review.yaml` |
| 确认实际读到了哪些文件、原版有哪些问题 | [2. 核对导入记录和修复前后证据](#2-核对导入记录和修复前后证据) |
| 只有测试生成器改过，其他内容用上游版本 | [3. 混用本地和上游资产](#3-混用本地和上游资产) · `run-tests.yaml` |
| 已有本地计划和覆盖点，缺测试代码时请工具补齐 | [4. 缺少测试代码时自动生成](#4-缺少测试代码时自动生成) · `run-fill.yaml` |
| 按规范重做测试计划，继续检查覆盖点和生成器 | [5. 只重做测试计划](#5-只重做测试计划) · `run-plan.yaml` |
| 换成整数乘除等不需要检查异常的指令测试 | [6. 切换套件和工作流](#6-切换套件和工作流) · `run-m.yaml` |
| 任务中断、修改了输入，或想复现上一次的版本 | [7. 续跑与重新审查](#7-续跑与重新审查) |

## 1. 复审本地套件

先按[入门指南](quickstart.md)安装并激活环境。以影子栈套件 `Zicfiss` 为例，假设在项目目录里有以下文件。`my-act4/` 代表你**已有的 ACT4 项目源码目录**，不是 UCAgent 的安装目录。不要为通过预览而新建空输入目录。

```text
act4-demo/
├── run-review.yaml          本次新建的配置文件
├── my-act4/                 已有源码，作为输入
│   ├── testplans/           测试计划：要测什么
│   ├── coverpoints/         覆盖点：如何观察是否测到
│   ├── generators/          测试生成器：如何产生用例
│   └── docs/ctp/            测试计划文档：如何展示计划和规则
└── output/review-local/     本次新工作区，正式启动时创建
```

将下面的完整配置保存为 `run-review.yaml`。影子栈测试要设置保护状态并检查异常，所以选择特权工作流。换套件时，从[套件目录](test-suites.md)复制准确名称，并根据要测的行为选择工作流。

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/review-local
assets:
  testplan:    {source: local, path: my-act4}
  coverpoints: {source: local, path: my-act4}
  tests:       {source: local, path: my-act4}
  ctp:         {source: local, path: my-act4}
```

- **本地文件在哪里？** 把四处 `my-act4` 都换成自己的目录。例如复审[首次运行](quickstart.md#第一次运行)后的可编辑源码，四处均填上次 `act4-status` 返回的编号任务目录下的 `riscv-arch-test/` 完整路径。无需逐个列出文件。相对路径从 YAML 所在目录算起；也可填绝对路径。输入和新工作区不能相同或相互包含，路径不能经过符号链接。
- **为什么写四次？** 每类可分别选来源，不能在 `defaults` 中统一设为本地。这里四类均默认为 `mode: improve`、`on_missing: error`。其余[五类共享输入](run-configuration.md#按类别选择)沿用上游的 `repair_only` 策略。若一个文件供多类共用，需选相同来源和兼容的策略。
- **想使用整个本地仓库的某次提交？** 若是干净的 Git 仓库，可用 `upstream.act4_root` 指向该仓库作为基线，`upstream.act4_ref` 填该仓库当前 `HEAD` 的完整提交号。指定版本与实际检出版本必须一致。若要纳入尚未提交的资产，按本例逐类指定本地来源，不要把有改动的目录当作上游仓库。
- **只有上次的补丁怎么办？** `path` 可指向包含补丁的目录，例如上次的 `act4_assets/`，而不是某个 `.patch` 文件。需要能在选定的上游提交上准确还原所需源码，见第 7 节。补丁可能不含未改动的文件；能拿到完整源码时优先用源码。仅有 ELF、二进制或日志不够。

在配置文件所在目录操作。**终端 A** 先预览，不建工作区、不调用模型：

```bash
act4-run run-review.yaml --print-command
```

先看输出的 `configuration`：确认 `suite`、`workflow` 和新 `workspace` 正确；再展开 `assets`，逐项检查上述四类的 `source` 为 `local`，`path` 指向预期的输入目录。预览能检查配置和目录，**不能证明已找到套件文件**。

确认 Codex 已授权后，在终端 A 正式启动，保持窗口打开：

```bash
act4-run run-review.yaml
```

工作区创建后，在**终端 B** 激活同一环境，进入同一项目目录。查进度时传入工作区，不是 YAML 文件：

```bash
act4-status output/review-local
```

后面的配置都是独立示例，任选一份即可。按同样顺序预览、启动、查进度，将命令中的文件名和工作区替换成对应值。

## 2. 核对导入记录和修复前后证据

本例先打开 `act4-status output/review-local` 返回的 `workspace` 下的 `act4_assets/`。下表路径都从这里算起；换套件后，把 `Zicfiss` 换成实际名称。

| 想确认什么 | 打开哪个文件 | 怎么判断 |
| --- | --- | --- |
| 实际导入了什么？ | `intermediate/Zicfiss/asset-inputs/selection.yaml` 和同目录 `receipt.json` | 选单列出各类文件，`local_path` 相对于该类输入目录。导入完成后核对收据中 `local_inputs` 的实际路径和摘要。 |
| 规范要求测什么？ | `intermediate/Zicfiss/review/isa-plan.yaml` | 看独立计划中的要求，再对照原来的计划和实现，找遗漏。 |
| 原版有什么问题？ | `intermediate/Zicfiss/review/review.yaml` 和同目录 `evidence-before.json` | 在初审结果里找问题编号（如 `F3`），核对原始代码位置、检查结果和日志。 |
| 准备怎么补？ | `intermediate/Zicfiss/completion_plan.yaml` | 看具体缺口及复验要求。列入计划不代表已经修好。 |
| 改后验证到哪里？ | `final.md`、`intermediate/Zicfiss/review/evidence-after.json` | 按同一问题编号核对修复和未解决事项，对照同一配置的前后证据。测试通过数与覆盖命中数分开看。 |
| 应该采用哪些改动？ | `final.md` 的 **PR index**、`prs/PR-NN/changes.patch` | 单份补丁只包含相对本轮导入基线的改动，**不包含导入前就存在的本地修改**。没有改动时不生成 PR。 |

要请同事复核，发送 `Zicfiss-expert-review.zip`，原始日志保留在工作区。若报告标记 **Local inputs included**，本轮结论只针对导入的副本。准备向 ACT4 投稿时，在目标上游版本上重建并验证完整改动，见[专家如何审核](generation.md#专家如何审核)。

## 3. 混用本地和上游资产

保存为 `run-tests.yaml`。只把 `tests` 的来源改为本地，计划、覆盖点和 CTP 文档继续从上游开始。**来源选择不限制审查范围**：仍会检查生成器与其他资产是否一致，也可能修改副本里的其他文件。如果计划也在本地改过，必须同时指定 `testplan` 的本地来源。

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/review-tests
assets:
  tests:
    source: local
    path: my-act4
```

预览时确认 `assets.tests.source` 为 `local`，`assets.testplan.source` 为 `upstream`。测试生成器的配置键是 `tests`，不是目录名 `generators`。

## 4. 缺少测试代码时自动生成

保存为 `run-fill.yaml`。这里明确要求计划和覆盖点来自本地；测试代码优先用本地，确实找不到才生成。CTP 文档沿用上游策略。

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/fill-tests
assets:
  testplan:    {source: local, path: my-act4}
  coverpoints: {source: local, path: my-act4}
  tests:
    source: local
    path: my-act4
    on_missing: generate
```

`my-act4` 目录本身必须存在。`generate` 处理的是目录中**缺少这一类资产**，不会静默改用上游已有实现。若目的是核实同事是否交齐了测试代码，保留默认的 `error`，不要自动补齐。完成后用 `intermediate/Zicfiss/asset_checklist.yaml` 核对实际复用、生成和修复了什么。

## 5. 只重做测试计划

保存为 `run-plan.yaml`。`regenerate` 表示从规范重新设计该类别，不读取该类旧设计，因此同一项里不再写 `source`、`path` 或 `on_missing`。

```yaml
schema_version: 1
suite: Zicfiss
workflow: privileged-suite-generation
workspace: output/act4-plan
assets:
  testplan:
    mode: regenerate
```

其他三类不会被强制重写，也不会锁定：默认在上游版本上 `improve`，满足新计划就复用，缺项则修改并复验。若要沿用本地覆盖点和生成器，在 `assets` 下与 `testplan` 同级加入第 1 节的 `coverpoints` 和 `tests` 两行。

检查时沿着“新计划 → 规则映射 → 覆盖点定义 → 生成器用例”逐项核对，再从执行日志和覆盖记录确认实际命中。仅有名称对应，不能证明用例运行过。

## 6. 切换套件和工作流

换套件时不能只改 `suite`，还要检查工作流并换新工作区。例如要验证整数乘除的普通输入输出，不涉及异常或复杂状态序列，可保存为 `run-m.yaml`，使用非特权工作流。这里不指定本地来源，适合从上游已有测试开始。

```yaml
schema_version: 1
suite: M
workflow: unprivileged-suite-generation
workspace: output/act4-m
```

若要复审本地的 `M`，再加入第 1 节的 `assets` 段，并将路径指向含有 `M` 资产的目录。工作流按实际测试行为选择，不能只凭套件名字判断。

## 7. 续跑与重新审查

**同一任务中断**：以第 1 节为例，先运行 `act4-status output/review-local`。根据结果决定下一步：

| 状态 | 操作 |
| --- | --- |
| `process: running` | 看 `activity.next_action`，不要重复启动。 |
| `process: stopped` 且 `all_completed: false` | 查 `current_blocker` 和日志。解决原因后，用原配置、原工作区再执行 `act4-run run-review.yaml`。 |
| `process: stopped` 且 `all_completed: true` | 阶段已完成，去核对结果。 |
| `process: unknown` | 先核对工作区路径和启动日志，不凭等待时长判断任务已停。 |

**改了源码，想重新审查**：本轮输入已固定，导入后再修改原件会导致校验失败。保留原结果，给新任务换一个 `workspace`。换套件、工作流、来源、策略或限制同样要换工作区。

**想对照同一版本复查**：从上次输出的 `intermediate/<Suite>/resources/receipt.json` 读取 `resources.act4.identity.head` 和 `resources.manual.identity.head`，将两个完整提交号分别填到新配置顶层 `upstream` 下的 `act4_ref` 和 `manual_ref`。这固定的是 ACT4 项目与规范版本，不会自动带入本地修改，仍需指定相应的 `source: local`。只有补丁时，补丁基线必须与对应仓库的固定提交一致。

更多字段、状态解释和网页监看方法见[运行配置](run-configuration.md)。

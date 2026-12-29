
# ToffeeUT 参数与阶段速查

通过 `--config` 传入 YAML 配置文件。里面的输入路径以[任务工作区](project.md#paths)为基准，列表字段会整组替换之前的配置。框架级配置优先级见[工作流配置](../../03_develop/03_workflow.md)。下面这个 `toffee-ut:ut` 示例假设 RTL 位于 `Adder/rtl/`，并带有两个规格文件：

```yaml
runtime_options:
  ut_documents: [Adder/README.md, Adder/docs/interface.md]
  ut_rtl_dirs: [Adder/rtl]
  ut_timeout: 1800
  ut_workers: 2
```

## 主验证选项

| 字段 | 默认值 | 含义 |
| --- | --- | --- |
| `ut_document_mode` | `auto` | 自动模式下有文档即按 `provided` 处理，否则转为 `derive`；显式设为 `provided` 时至少需要一份非空文档。 |
| `ut_documents` / `ut_rtl_dirs` | `null` | 文档和 RTL 路径列表；留空时沿用已登记路径或自动发现。 |
| `ut_dut_package` | `null` | 复用与当前 Python 和 xcomm ABI 匹配的原生包（相对工作区路径）。工程内 `dut/<DUT>/` 优先级更高，换包前先归档旧包或换新工作区。 |
| `ut_native_build_recipe` / `ut_simulator` | `null` | [构建配方和仿真器](../../02_usage/15_simulators.md)。均未指定且无现成包时默认用 Verilator。 |
| `ut_task` / `ut_task_stages` | 空字符串 / `null` | [限定任务](ut.md#scope)时填入非空任务说明和去重后的阶段名列表，只跑已启用的阶段。 |
| `ut_timeout` / `ut_workers` | `1200` / `1` | 超时秒数 1–3600；并行 worker 数为正整数。 |
| `ut_run_seed` | `null` | 固定随机种子，范围 1–2147483647；留空时可在调用时指定。 |
| `ut_reference_model` / `ut_mock_components` | `false` | 分别开启参考模型、上游 Mock 阶段。 |
| `ut_human_env_spec_review` / `ut_human_env_review` | `false` | 分别开启测试环境规格、实现的人工审核。 |
| `ut_line_coverage` | `null` | Verilator、VCS 默认开启物理行复盘；GSim、UVS 不支持开启。 |
| `ut_native_coverage_thresholds` | `default` | 默认行 99%，已采集的分支 99%、翻转 90%。开启行复盘后可按 `line`、`branch`、`toggle` 设置 0–100 的百分比。 |
| `ut_waveform_readers` | `{}` | [波形解码器设置](../../03_develop/10_waveform_analysis.md)。 |
| `ut_lemma_packs` | `[]` | 显式启用的外部约束引理包 ID 列表（如 `[cache]`、`[axi4, chi]`）；留空时默认只加载内置 Tier 0 `core-rtl@0.1.0`。 |
| `ut_lemma_pack_paths` | `null` | 未安装外部 wheel 时的本地引理包目录列表（开发调试用）；安装 `uca-lemma-soc` 等包后无需设置。 |
| `ut_lemma_layers` | `null` | 默认保留全部层。可按 `best_layer` 选 `ut`、`formal`、`static`、`it`、`system` 的非空子集；例如 `[ut, formal, static]` 保留组合逻辑、锁存和 CDC 检查提示。 |
| `ut_lemma_auto_hint` | `true` | 启动时扫描 DUT 名与 RTL 端口给出未加载领域引理包的建议（仅提示，不自动加载）。 |

注意，自定义 `ut_native_coverage_thresholds` 会整套替换默认阈值。比如只写 `{line: 95}` 时，分支和翻转率就不再设门槛；想同时保留三项要求，请完整写出 `{line: 95, branch: 99, toggle: 90}`，并确认仿真器实际采集了这三项指标。

## 约束引理插件与外部规范包 {#lemmas}

UCAgent 内置能力插件 `lemmas`（`ucagent/plugins/Lemmas/`，可通过 `ucagent --list-plugins` 查看，不属于独立 application）提供 Tier 0 通用同步 RTL 底线引理 `core-rtl@0.1.0`（21 条），并通过标准 Python entry points 发现外部可选扩展包：

```bash
# 按需安装洁净室 SoC/CPU 领域引理包（Apache-2.0，19 个包 / 227 条）与官方 RISC-V PDF 规范包（CC-BY-4.0）
pip install uca-lemma-soc uca-lemma-riscv-spec
```

在 `toffee-ut:ut` 中无需额外指定 `--plugin lemmas`。普通 FIFO、UART 先用内置包；浮点单元可选 `fpu`，缓存可选 `cache`。`uca-lemma-soc packs` 列出外部包，`uca-lemma-soc show L-FPU-NAN-SIGNZERO-01` 展示一张卡片。以单精度 ALU 为例：

```yaml
runtime_options:
  ut_lemma_packs: [fpu]
  ut_lemma_layers: [ut, formal, static]
```

也可以通过命令行 `--override` 直接传入：

```bash
ucagent toffee-ut "$(mktemp -d)" ALU754 --source examples/ALU754 \
  --agent-mode single --backend opencode --no-embed-tools --use-skill --loop --exit-on-completion \
  --override "runtime_options.ut_lemma_packs=['fpu']" \
  --override "runtime_options.ut_lemma_layers=['ut', 'formal', 'static']"
```

- **初筛与复查**：启动提示按 RTL 和已有 profile 推荐候选，未推荐不等于不适用；`UTProject(action="lemmas", lemma_view="candidates")` 可按最新 profile 刷新。省略 `lemma_view` 查看所选层索引。补测时用 `lemma_view="all"` 查看全部已加载层，包括 `static`，不会自动启用外部包。上例用 0.1.0 包时，`loaded_packs` 为 `core-rtl@0.1.0` 和 `fpu@0.1.0`，所选层 26 条，全量 27 条。
- **落实验证**：用 `UTProject(action="lemmas", lemma_ids=["L-FPU-NAN-SIGNZERO-01"])` 获取激励和观察点。在 `lemma_dispositions` 记录 `APPLIES` 的依据和 `targets`，在 TestPlan 的 `checkpoints` 逐对象填 `lemma` 和 `target`，可同时引用功能需求 `requirement`。适用引理可凭同节点的失败比较和波形独立判错。`lemma_results` 汇总本轮全量证据，跨层移交不计通过。格式见运行时 `guide_doc/ut_contracts.md`。
- **资料与技能**：正式规范可用 `uca-lemma-riscv-spec path riscv-aia` 定位并复制到任务工作区 `inputs/docs/`，或在 `ut_documents` 列全所需文档。启用 Skill 时用 `ListSkill` 查看挂载项，`UTProject(action="lemmas", skill="uca-lemma-soc")` 可直接读扩展包说明。
- **跨工作流复用**：在 `formal`、`rtl2spec` 等其他应用中使用时，可通过 `plugin.selectors: [lemmas]` 激活 `lemmas` 能力插件，直接调用共享工具 `QueryLemmas` 并配置 `runtime_options.lemma_packs` / `lemma_layers`。

## 跟进本轮失败还是指定历史 CASE？ {#case-followup}

| 入口 | 选择对象 | 配置 |
| --- | --- | --- |
| `ut` 的 `follow_up_failed_cases` | 当前全量运行中的功能 FAIL | `ut_case_followup` 可选 `none`（默认）、`reproduce` 或 `fix`。设为 `ut_followup_cases: null` 时，要求每个功能 FAIL 都已有单节点 open CASE 和原回执，缺一个就会阻断跟进；也可以改为显式列出不重复的完整 pytest node ID（含参数）。 |
| 独立 [review](review.md) / [fix](fix.md) | 已登记的 CASE，可来自历史运行 | `ut_review_cases` 是非空、不重复的列表，必须写完整编号 `BUG-001-CASE-001` 或完整目录名（不能只写 `CASE-001`）。只有 `fix` 需要且允许设置 `ut_authorize_fix: true`。 |

- **完整验证后自动复现**：设置 `ut_case_followup: reproduce`。此时 `ut_followup_cases` 只筛选要跟进的失败项，主验证仍需先跑完并交付本轮全部结果。
- **只复核已有结果**：如果全量运行和失败证据都已经备齐，可以像下面这样[单独启动跟进阶段](ut.md#scope)（把节点换成实际报错的节点）。`ut_task_stages` 会跳过主验证阶段，本次只验收所选失败的复现证据：

```yaml
runtime_options:
  ut_task: 仅复现本轮材料完整的失败用例
  ut_task_stages: [follow_up_failed_cases]
  ut_case_followup: reproduce
  ut_followup_cases: ["testbenches/queue/tests/test_response.py::test_resume[stall-1]"]
```

`ut_case_followup: fix` 会先复现，确认首错一致、归因为 RTL 且构建可核验之后再尝试修复；独立 `fix` 则要求事先已有验收通过的复现记录。自动跟进需要 UCAgent 管理的 OpenCode 或 LangChain，multi 模式下由 Super 委派子 Agent 复核。

### 示例：让 Global 提交的新验证自动复现失败 {#global-followup}

先在 `ut` 的任务配置文件（例如 `/abs/ut-followup.yaml`）里开启复现，同时保留工程原有的构建配置。这里不限定阶段，让主验证先跑完测试并生成报告：

```yaml
runtime_options:
  ut_case_followup: reproduce
```

然后在启动目录的 `global.yaml` 中[给工作流指定配置文件](../../02_usage/13_global_agent.md#配置工作流目录)，路径换成上一步文件的绝对路径：

```yaml
multi:
  global:
    policy:
      target_configs:
        "toffee-ut:ut": /abs/ut-followup.yaml
```

运行 `ucagent --agent-mode multi --backend opencode --config global.yaml --tui` 提交新的 `toffee-ut:ut` 任务，完成后查看 `follow_up_failed_cases` 阶段以及各 CASE 旁的 `reproduce.md`。如果要对已有报告单独复核，先[定位原任务工作区](project.md#from-global)。

## 主验证阶段名速查 {#ut-stages}

下表按[工作流文件](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/src/toffee_ut/workflows/ut.yaml)的顺序列出了 `toffee-ut:ut` 的 21 个顶层阶段。限定任务范围时，`ut_task_stages` 只能填已启用的阶段名。子阶段展开后运行时索引会跟着变化，使用 `--skip`、`hmcheck_set` 或 `GoToStage` 时，以当前 `task_status` 显示的索引为准。

| 阶段名 | 工作内容或启用条件 |
| --- | --- |
| `requirement_analysis_and_planning` | 分析需求、制定计划 |
| `dut_function_understanding` | 梳理待测设计的功能 |
| `functional_specification_analysis` | 划分行为组、要求和检查点；没有输入文档时跳过逐行映射 |
| `functional_specification_refine` | 细化规格 |
| `static_bug_analysis` | 静态分析可疑问题 |
| `dut_wrapper_implementation` | 创建 DUT 和 pytest fixture |
| `coverage_model_implementation` | 实现覆盖组和覆盖点 |
| `test_environment_implementation` | 实现测试环境；人工审核和 Mock 子阶段默认关闭 |
| `basic_api_implementation` | 实现基础接口 |
| `reference_model_implementation` | `ut_reference_model: true` 时实现参考模型 |
| `reference_model_fixture_imp` | `ut_reference_model: true` 时接入参考模型 |
| `basic_api_functional_test` | 测试基础接口 |
| `create_test_case_templates` | 创建用例模板 |
| `comprehensive_verification_and_bug_analysis` | 分批实现和运行测试，分析失败 |
| `refine_test_cases_based_on_functional_points` | 根据功能点完善用例 |
| `static_bug_validation` | 复核静态分析发现的候选问题 |
| `generate_random_test_cases` | 生成随机用例 |
| `line_coverage_analysis_and_improvement` | `runtime_options.ut_line_coverage` 为 `null` 时仅 Verilator 和 VCS 默认启用 |
| `verification_review_and_summary` | 复盘验证范围与结果 |
| `record_and_report_bugs` | 登记问题，交付报告 |
| `follow_up_failed_cases` | `ut_case_followup` 为 `reproduce` 或 `fix` 时跟进失败用例 |

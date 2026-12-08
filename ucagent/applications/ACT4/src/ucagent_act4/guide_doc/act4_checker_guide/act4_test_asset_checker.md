
# ACT4TestAssetChecker

## 作用

在 04_generator 先预检必验配置的源文件选择，在 05_build 验证生成/构建结果，在 06_contribution 复核贡献准备状态。构建检查要求
每个适用于所选配置的生成 `.S` 是否具有同 stem 的最终 ELF、signature、results 和完整参考模型日志，并
把这些证据与 XLEN、VM contract、generation scope、experimental manifest、首选模型及
fallback 记录对齐。

## 主要输入与输出

- 输入：source/ELF/signature/results/log 的显式路径或 glob，source markers、禁止占位符、
  validation state、VM contract、experimental manifest 和多项 `require_*` gate。
- 可从冻结 ACT4 `constants.py` 读取 privileged testcase 分文件上限。
- `check_testcase_reachability=true` 时，检查 `.S` 中 testcase 描述符与入口标签的关联，
  并用只读 `nm` 统计所选 ELF 中实际保留的测试标签；`nm_executable` 可指定工具路径。
- `output_dir` 启用时写 `test-assets.json`；输出包括 artifact 计数、stem、完整运行数、
  signature progress、XLEN evidence、generation scope、contribution state 和
  `testcase_reachability`。

## 验收要点

1. 枚举配置的文件，读取 `.S` header/marker/testcase descriptor，拒绝空文件和占位符。
   `validate_test_config=true` 时必须存在唯一、位于代码前的原生 YAML header，检查必要字段、
   字段类型、未知/重复键，保留嵌套列表和 params 缩进。格式与边界见
   `guide_doc/act4_asset_authoring_guide.md section 4`；语法预检不证明目标适用性。
   超过派生 ACT4 分文件阈值时记 warning，审查是否存在不可拆分 chunk；显式配置的
   `max_testcases_per_source` 硬性上限仍可报错。
2. 读取 ELF identification 的 class 得到 RV32/RV64，结合源码 MARCH 模板、VM contract
   target XLEN 和同 stem ELF 建立 XLEN 证据。
3. 04_generator 在正式编译前逐个预检基线审查中所有非可选 `build` 配置。用原生
   testgen 生成正式源码，在各配置执行 `act --dry-run` 准备同一 WORKDIR 下的派生环境。
   05_build 和 06_contribution 重新计算选择集合。每个配置只与 `work_itgen_{DUT}/<配置名>`
   中的 ELF/signature/results/log 配对；全部正式源码必须至少被一个必验配置选中。
   `self_checking` 记录主签名构建；其余必验配置在 `reference_model_evaluation.attempts`
   逐项记录真实成功的签名构建，同一多配置命令可按实际 config_file 分列。缺失不得跨配置补证。
   启用原生 header 校验时，使用该 ACT 副本的 Python 环境及原生 config/header/selection API，
   读取所选 UDB 参数和同一 build 的 `env/extensions.txt`，确定适用源集合；同时遵守记录命令的
   EXTENSIONS、EXCLUDE_EXTENSIONS、TESTDIR、CERTIFICATE 和实验扩展开关。
   全部生成源仍须通过结构和不可达条件检查；只对适用源要求该配置内的配对产物。
   报告保留 `source_files`、`applicable_source_files` 和 `source_selection` 中的已选/排除清单，
   排除不代表源码未生成或该场景已验证。原生环境、参数或派生扩展清单缺失时应修复并重试，
   不得猜测不适用。仅做只读选择，不重新生成 UDB 文件、编译或运行参考模型。
   所选 UDB 的 MXLEN 用于与该配置 ELF 对照，并核对 contract 支持集合和匹配 target 的 XLEN；
   不把另一配置的全局 selected_target.XLEN 套到当前配置。双 XLEN 分别执行并保留各自结果，
   单次结果仅表示该次所选配置的参考链，不表示其他配置已验证。
   参考产物的相对路径以配置的 `act4_root` 为根；即使工作区另有 `riscv-arch-test/`，
   也不能把其他副本的日志或签名用于本次验证。
4. 在日志中要求对应 `RVCP-SUMMARY: TEST SIGRUN`、恰好一个终态 `SUCCESS`、无常见异常
   终止标记，并读取 begin/end 地址。signature granularity 优先来自日志；当前 ACT4
   原生签名命令按 XLEN/8 传参，新版模型未回显粒度时，可使用同一构建下匹配最终 ELF
   的 EI_CLASS。缺少日志粒度且无唯一匹配 ELF，或日志与 ELF 宽度冲突时仍报错，
   禁止从记录数反推粒度。
5. 启用区间完整性检查时，根据 signature 区间计算应有 record 数，与 `.sig` 非空行和
   `.results` 的 `.word/.quad` 操作数对照。signature 每条记录必须为十六进制值，长度
   不超过 granularity 对应位数，允许省略前导零；results 必须为整数数据记录，允许
   标签、空白、注释、逗号分隔操作数和 `.word/.quad` 混用，不强制按 XLEN 选择指令。
   不比较两个文件的数值；可用 sentinel 做最低 testcase progress 诊断。
6. 验证 validation state 的 self-checking、Sail coverage、contribution_ready、generation
   scope；coverage 与 signature 允许使用独立配置/模型，分别审查证据。
   验证首选模型尝试、failure diagnosis、fallback 不缩减范围；再与 VM contract
   和 experimental disposition 做集合比较。
   同一 attempt 内同一 target 的 diagnosis outcome 不得冲突；不同 attempt 可体现修复
   和后续失败，按记录顺序使用该目标最近的 diagnosis outcome 做最终范围一致性检查。
7. 从实际 `CONFIG_FILES` 解析 `ref_model_exe`，对照声明的模型、可执行文件和配置路径。
8. 若启用了 testcase reachability，保守解释完整的 `#if/#elif/#else/#endif` 条件：只有在
   RV32、RV64 两种 XLEN 下都能证明入口不可达时才产生 `testcase_guard_unsatisfiable` error。
   正常 XLEN/能力排除、未知宏、复杂表达式、缺失符号表和无法关联的描述符只产生
   warning 或 `unverified`，不会被当作生成错误。

`testcase_reachability` 报告至少区分 `source_descriptors`、`impossible_testcases`、每个
ELF 的 `compiled_testcases`、`excluded_labels` 和 `compiled_counts_complete`。已编译标签
不是执行命中，也不是功能覆盖率；最终报告必须把它与 `.sig.log`、DUT 执行和 coverage
backend 证据分开描述。

## 当前局限

- checker 明确是事后静态验证器，不编译也不启动参考模型；它信任已留下的文件，只检查
  文件结构和跨文件一致性。
- 日志关键词和 record 数提供运行链完整性的格式证据，但不能独立证明每个 testcase 的架构断言都
  设计正确。当前 signature 格式缺少精确 testcase-to-slot 元数据，progress 只是启发式。
- ELF class 只能证明位宽，不能完整证明所有链接选项、ISA 扩展或平台配置正确。
- `.sig` 与 `.results` 等长不代表值在真实 DUT 上正确；results 本身来自参考模型流程。
- `SUCCESS` 检查无法替代 simulator exit status 的原始执行记录，也无法识别所有可能的
  模型异常文本。
- Sail self-checking 通过不等于 RVVI/UCDB/VDB coverage 通过，checker 通过单独字段保持
  这两个结论分离。

## 当前阶段与结果解释

05/06 启用 signature/results/log、区间完整性、XLEN、模型评价、scoped VM、
generation_scope 和实验清单检查，signature_progress_mode=warning。
04、05、06 的 `test-assets.json` 分别在 reports 下的 `native-selection`、`act4_test_asset_check`、
`contribution-test-assets` 目录。`configs` 按 config_file 分列。04 的 `smoke_source` 是建议优先运行的代表源码，
不是模型通过记录；05 验收全部必验配置，06 另外要求 contribution_ready。阶段完成以正式 Complete 为准。
若必验构建因基线前置任务未通过而未执行，04 仍按已验收 `scope.yaml` 中该任务的选择参数预检，不删减配置。
计划命令不是执行证据；05/06 仍须提供该配置实际构建和参考模型运行的证据。

还需注意：
- 选定构建目录隔离了其他配置的历史产物，但 stem 匹配不证明同一目录内重复 stem 的
  唯一性或构建时效性；日志也没有完整的双向多余项检查。
- `reference_runs_checked` 是找到匹配日志并进入检查的计数；`complete_reference_runs`
  只统计同时具备 signature/results、通过日志和区间格式检查且无 error 的链路。
  未启用区间完整性检查时，后者为 0；它不表示最终 ELF 已在 DUT 上运行。
- signature 检查验证格式与记录数，不逐值证明 .sig 转换为 .results 的正确性。
  SUCCESS 后允许普通统计输出，不要求 SUCCESS 是物理最后一行。
- 单文件数量与 constants.py 的上限比较，不逐个对照 generator 选的更小阈值。
- CONFIG_FILES 从记录命令解析，模型族按 executable 名推断；原生只读选择需要已准备的
  `<act4_root>/.venv/bin/python` 和同一构建的派生扩展清单。不执行构建命令、查询版本或
  验证 ELF 与源码构建 hash。用显式选择参数记录实际命令，不依赖隐藏环境变量。
- VM checker 检查 contract 字段/集合，不模拟页表或证明生成代码绑定了每个 profile。
- testcase reachability 是保守的静态条件和符号检查，不是完整 C 预处理器；无法证明时保留
  `unverified`，不以猜测替代编译器结果。没有 `nm` 或 ELF 被剥离时，编译数量为未知而不是 0。
- sail_coverage.passed 的一致性检查不读取 UCDB/VDB 来证明命中；coverage 与 signature
  可以选择不同模型，仍须分别保留真实命令与证据，不能把 signature 通过写成 coverage 命中。

使用[验证模板](../act4_template/privileged_validation_handoff_template.md)保留原始执行证据，
区分 signature ELF 运行、最终 ELF 生成和 DUT 执行。

## 完整参考运行记录示例

以下仅演示一个 RV64 测试的完整签名记录链，不能直接复制为本轮运行证据。
假定 `.S` 为本轮 generator 生成，最终 ELF 与其同 stem，且区间中有两个 8 字节记录。
每个文件使用自己的实际构建路径，不能用其他 ACT4 副本或配置的同名文件替代。

`H-00.sig.log`：

```text
RVCP-SUMMARY: TEST SIGRUN - Test File "H-00.S"
setting signature-granularity to 8 bytes
begin_signature: 0x1000
end_signature: 0x1010
SUCCESS
```

`H-00.sig`：

```text
0000000000000001
0000000000000002
```

`H-00.results`：

```asm
.quad 0x1
.quad 0x2
```

该链证明格式与区间记录数一致，不证明最终 ELF 已在 DUT 上执行，也不证明动态 coverage。
validation state 的完整字段按
`guide_doc/act4_template/privileged_validation_handoff_template.md` 填写，最终报告按
`guide_doc/act4_checker_guide/act4_final_report_checker.md` 的完整示例组织。

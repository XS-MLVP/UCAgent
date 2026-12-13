
# 贡献集的原生运行验收

证明声明的贡献集可独立消费，而不是依赖本轮未交付的脚本、配置或缓存。

## 操作

先完成原生资产和文件清单，在 `validate_native_contribution` 调用：

```text
Check(stage_args={"action":"validate","timeout":3600})
Check()
Complete()
```

原生命令在本轮导入基线的临时独立副本执行，只应用 `contribution_set`。日志和收据位于
`{OUT}/intermediate/{DUT}/native-validation/`，通过其中的 `receipt.json` 查看结果。执行包括 `make tests` 的生成一致性、`prek`、必要的 UDB 查询、CTP 构建、
选定 native configs 的 ELF 编译和运行。完整输入与报告示例见
`guide_doc/act4_generation_guide.md section 6` 和
`guide_doc/act4_generation_guide.md section 7`。

每个所选的 `config/sail/` 配置分别执行原生覆盖率测量。读回成功时查看 `coverage_<序号>-readback-*.log` 的覆盖组及逐点 hit/total；`.dat`、读回报告、失败的 Verilator 日志都有收据摘要。命中数不足不是采集失败：对本轮目标补激励、修复采样或记录有证据的排除，不宣称全部命中。覆盖命令的编译、仿真或读回失败须修复；仅缺兼容工具时可带明确的 `coverage_unavailable` 限制交付。某配置失败不取消其他配置的测量。

## 结论

失败、超时、零 ELF、贡献集遗漏应交付的生成结果或 hooks 改写源码都不能通过。缺少必需的非商业依赖时，准备工具或实现缺项后重试；覆盖工具的例外见上文。
商业覆盖工具的可选性单独记录，不免除原生生成、hooks、CTP、编译与运行。
所选配置通过不代表全部 CI、可选覆盖或真实 DUT 认证通过。
UDB 查询结果在 `udb_parameters.log`，诊断在 `udb_parameters.stderr.log`；参数缺失、重复、输出无效或命令失败仍须修复。
CTP 默认构建整书。仅当范围外未修改的映射在独立冻结基线复现相同缺规则错误，且贡献集只涉及本轮必需的原生资产或 `tests/`、没有改动文档或共享 CTP 工具时，才可验收套件表格。
这要求重新生成计划表、规则表和适用的参数表，按原章节的 include 使用原生构建渲染 HTML 和 PDF。查看 `ctp_baseline.log`、`ctp_suite_render.log` 和两份渲染产物；在报告中保留 `ctp` 限制，不得声称整书通过。其他错误或缺失渲染依赖仍然阻塞。
`baseline_limited` 和 `coverage_unavailable` 允许带限制通过此阶段。在最终报告按配置引用 `run_<序号>.log`，报告实际通过的 ELF 数量。`generation_result` 保留受限步骤及原因；人工签署和维护者审批始终独立。

普通 `Check` 和 `Complete` 核验当前贡献、环境和日志，修改后需重跑 `validate`。

## 修复

阅读错误所指日志，修改真正的原生源码、更新 manifest/hash，再运行 validate。
缺工具时回到环境准备，不能修改测试范围去掩盖失败；源文件被 hook 改写时将正确格式
应用到工作副本，不编辑临时验证副本。仅声明本次实际执行范围。

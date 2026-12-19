
# ACT4NativeValidationChecker

证明声明的贡献集可独立消费，而不是依赖本轮未交付的脚本、配置或缓存。

## 操作

先完成原生资产和 file manifest。有源码改动时，按 `guide_doc/act4_checker_guide/act4_review_package_checker.md` 编写 `{OUT}/intermediate/{DUT}/pr-series/plan.yaml`，再调用：

```text
Check(stage_args={"action":"validate","timeout":3600})
Check()
Complete()
```

先在独立副本验证整组贡献。若有多份 PR，再为每份重新建立同一导入基线，只应用该份补丁，执行相同的原生检查。单份 PR 与总改动相同时共用一次验证。超时预算覆盖本次全部检查。查看 `native-validation/receipt.json`：`results` 为整组，`prs.PR-01.results` 等为逐份结果，对应日志在 `native-validation/PR-01/` 等目录。若某份失败则停止，不得用整组通过或旧日志替代。缺少关联实现时调整拆分计划并重跑；修改源码必须先返回 `review_repair`。

单份补丁先检查原生资产是否完整。若 `asset_preflight` 失败，读该份日志目录的 `asset_preflight.log`，核对缺失的计划条目、规则映射或配套文件。即使整组修复了导入基线的问题，也不能假定单份已包含这些修复。
每个副本再检查源码 hooks、`make tests` 生成一致性、必要的 UDB 查询和目标 CTP 渲染。
首次失败就停止预检；收据中 `preflight_passed: false` 表示本次没有启动 ELF 编译、模型运行或覆盖率采集，不要引用旧日志当作本轮结果。修复后重新 `validate`，全部预检通过才执行所选配置。完整输入与报告示例见
`guide_doc/act4_generation_guide.md section 6` 和
`guide_doc/act4_generation_guide.md section 7`。

每个 `config/sail/` 配置分别执行原生覆盖率测量。读回成功时查看 `coverage_<序号>-readback-*.log` 的覆盖组及逐点 hit/total；`.dat`、读回报告、失败的 Verilator 日志都有收据摘要。命中数不足不是采集失败：对本轮目标补激励、修复采样或记录有证据的排除，不宣称全部命中。编译、仿真或读回失败须修复；仅缺兼容工具时可带明确的 `coverage_unavailable` 限制交付。某配置失败不取消其他配置的测量。

## 结论

失败、超时、零 ELF、未提交生成变更或 hooks 改写源码都不能通过。这里运行的原生消费者
都是非商业验证依赖；缺失时应安装或实现并重试，不能以“不可用”结束验收。
商业覆盖工具的可选性单独记录，不免除原生生成、hooks、CTP、编译与运行。
所选配置通过不代表全部 CI、可选覆盖或真实 DUT 认证通过。
UDB 查询结果在 `udb_parameters.log`，诊断在 `udb_parameters.stderr.log`；参数缺失、重复、输出无效或命令失败仍须修复。
CTP 读取 `native_plans`，以及目标、子计划和选定原生入口的规则与参数映射。检查声明章节引用的目标表格并渲染 HTML 和 PDF，不构建整本 CTP 文档。日志为 `ctp_testplans.log`、`ctp_suite_tables.log` 和 `ctp_suite_render.log`；有参数映射时另有 `ctp_suite_parameters.log`。
普通 Check/Complete 仅核验当前贡献、环境和日志，修改后需重跑 validate。
最终报告需引用收据，且 generation_result 与实际结果一致；人工签署和维护者审批始终独立。

## 修复

阅读错误所指日志，修改真正的原生源码、更新 manifest/hash，再运行 validate。
缺工具时回到环境准备，不能修改测试范围去掩盖失败；源文件被 hook 改写时将正确格式
应用到工作副本，不编辑临时验证副本。仅声明本次实际执行范围。

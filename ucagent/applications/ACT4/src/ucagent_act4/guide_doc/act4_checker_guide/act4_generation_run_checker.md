
# 来源策略检查

完整输入示例和输出约定见 `guide_doc/act4_run_guide.md`。

## 输入阶段

先完成独立 ISA 计划，再在 `import_asset_sources` 调用 `Check(stage_args={"action":"discover"})`；写好 `{OUT}/intermediate/{DUT}/asset-inputs/selection.yaml` 后调用 `Check(stage_args={"action":"import"})`。
评估九类，但不要求都有文件。已选源文件关联适用的 I 编号；未选时可留空文件和编号并写原因。共享输入缺失按配置 report/error，不生成替代品。本地缺源默认报错。补丁需精确基线和可应用性验证。
普通 Check/Complete 检查冻结的配置、选择文件、输入基线及原本地文件未变。
缺项时修复明确指出的来源选择，不能直接改 receipt；导入后改变选择必须新建工作区。

## 最终阶段

完成生成复验后，在 `{OUT}/final.md` 保留验收的审查摘要及详细审查链接，按 `guide_doc/act4_generation_guide.md section 7` 预留 `policies` 段，由 `Check` 写入完整来源策略表。
`policies.md` 已根据验收结果生成独立可见行，例如 `Finding scope: partial; fixed: 2; local pending: 1; external pending: 1.`；连同表格纳入报告，不必手算。没有待定项时为 `complete`；dismissed 不计入 fixed。模型实跑和覆盖结果另列，不以阶段全部完成代替问题关闭。
重生成类别不能声明 reuse；当前工作源码必须与复验一致。验证通过后自动发布 changes.patch。
配置只能表示期望，真正结果以九类 checklist 和实际命令证据为准。

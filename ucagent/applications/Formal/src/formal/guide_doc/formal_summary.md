

# 形式化验证总结编写指南

总结阶段填写 `{OUT}/.formal_records.yaml` 的 `summary`，检查后渲染 `05_{DUT}_formal_summary.md`。对照规划、`run_results`、`tests/avis.log`、`tests/avis/fanin.rep` 和 `bugs`；不要直接编辑生成的报告。

- `core_function`：总结 DUT 职责。
- `overall_result`：说明已验证的配置、约束、实际结果和遗留问题。
- `coi_assessment.unreachable_notes`：逐项记录未覆盖、不可达或范围外逻辑及理由。没有时填 `[]`。
- `completeness.safety` / `liveness` / `cover`：逐类说明实际覆盖、未执行或不适用的理由。
- `severe_bugs`：列出 `bugs` 中的每项 `HIGH` 缺陷，各写一次。`bug_id` 和 `checker_link` 分别填写对应的 `id` 和 `property`，补充 `bug_type` 和 `desc`。没有时填 `[]`。
- `acceptance_conclusion`：说明是否建议验收，以及证明范围和阻塞项。

属性数量由当前规格确定，验证结果和 COI 数值取自本次 `tests/avis.log` 和 `tests/avis/fanin.rep`。仅填写上面的总结字段，勿在 `summary` 中另填统计。缺少 Dff 指标时，报告显示“未报告”。

总结前，逐一确认本次 TRIVIALLY_TRUE、失败断言和未命中覆盖点已有结论，所有已确认的 RTL 缺陷与生成的报告一致，Nets 实际覆盖比例达到工作流要求。若设计、属性或结果已变化，或者证明和覆盖率证据不完整，先重新完成对应的证明、分析与覆盖率检查。填写后用 `Check` 生成报告，核对内容并调用 `Complete`。覆盖达标不抹去已确认的缺陷。

## 完整报告示例

下例用构造的 Adder 结果展示报告结构和数值位置，不代表实际执行过形式化工具。

```markdown

# Adder 形式化验证总结报告

> 本文档由 `.formal_records.yaml` 自动生成，请勿手动编辑。

## 1. 验证实施概况

- **被测模块**: Adder
- **核心功能**: 对两个 64 位操作数和输入进位求和，输出低 64 位和独立进位。
- **工具引擎**: FormalMC
- **属性验证结果**: 本例检查默认 WIDTH=64 的算术位宽；断言有反例。

## 2. 断言与属性统计

| 属性类型 | 规格属性总数 | Log (Pass) | Log (Fail) | Log (Trivially_True) | 覆盖率(Cover) |
|----------|-----------------------|------------|------------|----------------------|---------------|
| Assume   | 0 | 无数据 | 无数据 | 无数据 | - |
| SVA (CK) | 1 | 0 | 1 | 0 | - |
| Cover    | 0 | - | - | - | 0/0 |

## 3. COI 覆盖率报告 (Cone-Of-Influence)

| 类型 | 目标总数 | 已覆盖数 | 未覆盖数 | 覆盖率 |
|------|----------|----------|----------|--------|
| Net | 5 | 5 | 0 | 100.0% |
| Dff | 0 | 0 | 0 | 0.0% |

**未覆盖信号说明：**
- 本例是组合逻辑，无 Dff；Net COI 达标不会改变位宽缺陷。

## 4. 验证完备性评估

### 4.1 Safety (安全性) 评估

已检查算术结果位宽；反例暴露输出截断。

### 4.2 Liveness (活跃性) 评估

不适用：纯组合逻辑。

### 4.3 Cover (可达性) 评估

本例未执行可达性覆盖。

## 5. 发现的严重漏洞汇总

| Bug ID | 类型 | 描述 | Checker 关联 |
|--------|------|------|--------------|
| BG-FORMAL-001 | RTL_BUG | sum 少一位 | A_CK_SUM_WIDTH |

## 6. 验收结论

位宽缺陷未修复，不建议验收。
```

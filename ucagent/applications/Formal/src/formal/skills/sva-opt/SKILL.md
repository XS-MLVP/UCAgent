---
name: sva-opt
description: 指导解释覆盖率报告并优化未覆盖死角的技能
---

# 形式化覆盖率优化工作流 (Coverage Optimization)

本技能指导如何根据覆盖率检查结果对断言集合进行增补，实现 COI 覆盖闭环。

本阶段的主要写入口是 `.formal_records.yaml.spec` 与对应的 `sva_body` 字段。

> **COI 概念、fanin.rep 格式、信号映射表参见 `guide_doc/coi_coverage.md`**
> **SVA 编码规范参见 `guide_doc/sva_property.md`**

`checker.sv` 是派生产物。新增断言后从 YAML 渲染，再按实际运行结果判断 COI。

## 步骤

### 1. 读取 Checker 反馈

调用 Check → 读取 Checker 返回的 COI 覆盖率数据和未覆盖信号列表。
Formal 工具的执行时间可能很长，尤其在多时钟域和大状态空间设计上，这是正常现象。不要因为短时间没有输出就频繁中断或重试，优先等待更长时间的结果再做判断。

### 2. 分析每个未覆盖信号

对照 `guide_doc/coi_coverage.md` 中的信号→断言映射表，判断每个未覆盖信号：
- 是有效业务逻辑 → 需要补断言
- 是不可达死逻辑 → 标记 UNREACHABLE

### 3. 补充断言（先更新 YAML，再自动同步）

1. 使用 `update_spec.py` 在 `.formal_records.yaml` 中新增 `CK-XXX` 检测点条目。
2. 使用 `update_sva_body.py` 为新检测点编写 SVA 代码实现：

```python
RunSkillScript(commands=[["ext/formal/sva-gen", "update_sva_body.py", "CK-SAMPLE-DATA '@(posedge clk) disable iff (!rst_n) en |=> (q == $past(d));'"]])
```

3. 调用 `Check`，核对渲染后 `checker.sv` 包含预期属性。若未使用技能脚本，直接用文本工具修改 YAML 中对应的 `spec` 字段。

⚠️ **必须用 assert 验证行为正确性，不能仅靠 cover 刷 COI**


### 4. 重跑验证

使用 `RunSkillScript` 工具执行以下命令重跑验证，并查看新的 COI：

```python
RunSkillScript(commands=[["ext/formal/sva-opt", "run_formal_verification.py", "-timeout 3600"]])
```

如果设计状态空间明显较大，可以将 `-timeout` 继续提高到 7200 或更长。
该脚本重跑工具并显示日志摘要；阶段接受结果以 `Check` 为准，填写总结前请核对统计与本次日志一致。

### 5. 完成后调用 Complete

## 核心规则

1. 用 assert 检查未覆盖的实际行为义务；cover 用于可达性
2. 补断言时必须先更新 `.formal_records.yaml`，不要直接编辑 checker.sv
3. `[UNREACHABLE]` 只记录有据可查的限制，不替代当前的 Nets COI 门槛（见 `guide_doc/coi_coverage.md`）

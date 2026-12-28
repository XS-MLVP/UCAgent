---
name: cex-gen
description: 根据 RTL_BUG 反例编写 Python 引脚级复现用例，并检查属性和测试函数的对应。
---

# 反例测试用例生成

## 概述

启用反例阶段后，交付 `{OUT}/tests/test_{DUT}_counterexample.py`。本阶段检查测试代码，实际仿真由操作者在准备好对应 DUT 包后执行。

## 步骤

### 1. 读取已分类缺陷

从 `{OUT}/.formal_records.yaml` 的 `analysis.fa_entries` 读取 `resolution: RTL_BUG` 的属性。查看 `avis.log` 及反例轨迹，对照 RTL 端口、采样时序和规格。

### 2. 填写测试逻辑

使用 `EditTextFile` 创建文件。每个属性编写一个 `test_cex_*` 函数，例如 `A_CK_SUM_WIDTH` 对应 `test_cex_ck_sum_width`。按 `guide_doc/counterexample.md` 的完整示例驱动引脚。在 `try` 中对 `dut` 的实际输出或已读取的局部变量写可达的 `assert`，在对应的 `finally` 中调用 `dut.Finish()`。若无 `RTL_BUG`，创建仅含说明注释的文件。

### 3. 检查并完成

调用 `Check` 确认文件、函数和断言齐全，按当前阶段的技能状态与日志要求完成后调用 `Complete`。缺少仿真证据时，不得把代码结构通过当作复现成功。

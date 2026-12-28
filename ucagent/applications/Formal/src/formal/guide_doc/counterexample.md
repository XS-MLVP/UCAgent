

# 形式化反例 Python 测试用例编写指南

本文档介绍如何使用 picker 生成的 Python DUT 包编写形式化反例测试用例，用于复现和验证形式化验证发现的 RTL 缺陷。

## 概述

启用反例测试阶段后，为每个在 `{OUT}/.formal_records.yaml` 中分类为 `RTL_BUG` 的属性编写 Python 复现用例。结合实际反例、RTL 和独立规格，按反例中的信号值和采样边沿驱动 DUT。`FALSE` 还可能来自约束或断言错误；先完成归因再编写复现。

在 `{OUT}/tests/test_{DUT}_counterexample.py` 手工编写测试，可从下方完整示例起步。该阶段核对文件、函数名、断言与已分类缺陷的对应，不构建 DUT 包或执行仿真。实际运行需操作者另备对应配置的 Picker Python DUT 包和仿真环境；若证据缺失，说明缺口，不宣称已复现。

## picker DUT 基本用法

### DUT 实例化

从生成的 Picker DUT 包导入实际导出的类。以下以 `Adder` 的 `DUTAdder` 为例：

```python
from Adder import DUTAdder

# 创建 DUT 实例
dut = DUTAdder()
```

### 时钟初始化

时序电路须按 DUT 包的实际时钟端口调用 `InitClock`，按原 RTL 确认复位极性和采样边沿。生成的形式化 Wrapper 中的别名不一定是仿真端口名。

```python
# 常见时钟名
dut.InitClock("clk")      # 或 "clock", "sys_clk" 等
```

**组合电路不需要 InitClock。**

### 引脚操作

```python
# 写入引脚值
dut.a.value = 0xFF
dut.b.value = 0x01
dut.cin.value = 1
dut.rst_n.value = 0

# 读取引脚值（无符号）
result = dut.sum.value

# 读取引脚值（有符号）
signed_result = dut.sum.S()

# 读取/修改指定位
lsb = dut.addr[0]     # 读取最低位
dut.addr[2] = 0       # 修改第2位
```

### 电路推进

```python
# 推进 N 个时钟周期
dut.Step(1)   # 推进 1 个周期
dut.Step(5)   # 推进 5 个周期

# 组合电路也使用 Step 推进
dut.Step(1)
```

### 资源释放

在 `finally` 中调用 `Finish()`，确保断言失败时也释放 DUT 资源：

```python
try:
    dut.Step(1)
finally:
    dut.Finish()
```

## 反例测试用例标准结构

### 文件命名

测试文件为 `{OUT}/tests/test_{DUT}_counterexample.py`。没有 `RTL_BUG` 时，仍创建此文件，用一行注释说明当前没有需要复现的缺陷。

### 函数命名

每个测试函数命名为 `test_cex_{ck_name}`，其中 `{ck_name}` 为对应断言名去除 `A_` 前缀后的小写形式。

例如：属性 `A_CK_SUM_WIDTH` → 函数 `test_cex_ck_sum_width`

### 完整示例

下面以默认 `WIDTH=64` 的 Adder 展示位宽与进位检查的写法。数值来自此样例规格及源码；写本次任务时应使用实际反例，只为已分类的 `RTL_BUG` 添加相应函数。

```python
"""Adder 位宽反例测试（默认 WIDTH=64）。"""

from Adder import DUTAdder


def test_cex_ck_sum_width():
    """A_CK_SUM_WIDTH：低 64 位应为 2**63，当前 63 位 sum 只能输出 0。"""
    dut = DUTAdder()
    try:
        dut.a.value = 2**63 - 1
        dut.b.value = 0
        dut.cin.value = 1
        dut.Step(1)

        assert dut.sum.value == 2**63
    finally:
        dut.Finish()


def test_cex_ck_cout_logic():
    """A_CK_COUT_LOGIC：加法得 2**64，应有进位；当前 cout 取到第 63 位为 0。"""
    dut = DUTAdder()
    try:
        dut.a.value = 2**63
        dut.b.value = 2**63
        dut.cin.value = 0
        dut.Step(1)

        assert dut.cout.value == 1
    finally:
        dut.Finish()
```

### 时序电路示例

以下假想 8 位计数器在低有效复位后从 0 开始。实际复现应依 DUT 的时钟、复位和反例序列编写：

```python
def test_cex_ck_counter_overflow():
    """反例测试：CK_COUNTER_OVERFLOW — 计数器溢出后未正确归零

    对应属性: A_CK_COUNTER_OVERFLOW
    反例条件: 连续计数至最大值后继续递增
    预期行为: count 溢出后归零
    实际行为: count 溢出后保持最大值
    """
    dut = DUTCounter()
    try:
        dut.InitClock("clk")
        dut.enable.value = 0
        dut.rst_n.value = 0
        dut.Step(1)
        dut.rst_n.value = 1

        dut.enable.value = 1
        dut.Step(255)
        assert dut.count.value == 255
        dut.Step(1)
        assert dut.count.value == 0
    finally:
        dut.Finish()
```

## 注意事项

1. 从本次 RTL 与 DUT 包确认端口名、极性和时序；从 `avis.log`、反例轨迹及 `{OUT}/.formal_records.yaml` 确认属性和分类。
2. 函数 docstring 写明属性、反例条件、预期与已观察行为。
3. 在 `try` 中用 `assert` 比较实际输出与独立规格。以 `dut` 为实例名，直接读输出引脚（如 `dut.sum.value`、`dut.sum.S()` 或 `dut.sum[0]`），也可先读入局部变量再断言。确保断言可达，保留能复现真实缺陷的失败。
4. 在同一 `try` 的 `finally` 中直接调用 `dut.Finish()`。保存复现代码后调用 `Check`，代码结构通过不代表仿真已执行。


### IEEE 754 ALU

本示例验证 IEEE 754 单精度浮点 ALU。顶层 [`ALU754.v`](ALU754.v) 的 `op` 选择加法 (`000`)、乘法 (`001`)、除法 (`010`) 或比较 (`011`)；没有单独的减法操作码。算术操作检查 `result`、`overflow` 和 `underflow`，比较操作检查 `gt`、`lt`、`eq`。

Source: https://github.com/ThamadaAnkita/IEEE754-Floating-Point-ALU

### 验证目标

验证上述浮点运算及标志，依据规格独立计算预期结果。测试范围以功能为主，无需另行验证波形导出功能。


### 其他

所有的文档和注释都用中文编写

### bug分析

在bug分析时，请参考源码：ALU754/ 目录下的 *.v 文件

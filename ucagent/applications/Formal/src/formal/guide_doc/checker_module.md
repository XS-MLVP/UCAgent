

# {DUT} 形式化验证环境 (Checker Module) 指南

用 `{OUT}/.formal_records.yaml` 的 `basic_info.clock_reset`、`spec.parameters`、`spec.whitebox_signals` 和每个 CK 的 `sva_body` 定义验证环境。调用 `Check` 后核对 `tests/{DUT}_checker.sv`、`tests/{DUT}_wrapper.sv` 和 `tests/{DUT}_formal.tcl`；需要修正时更新 YAML，生成文件会随检查重建。

## 完整 Checker 示例

以寄存器 `SampleReg` 为例，端口为 `clk`、`rst_n`、`en`、`d`、`q`。规格要求非复位时，采样到 `en` 的边沿把 `d` 锁存到 `q`。在 `CK-SAMPLE-DATA` 的 `sva_body` 中填写这一条属性的正文；`property ... endproperty` 与 `A_CK_SAMPLE_DATA` 由工作流生成：

```systemverilog
module SampleReg_checker (
  input clk,
  input rst_n,
  input en,
  input d,
  input q
);

  // 使能时采样输入。
  // Style: Seq
  property CK_SAMPLE_DATA;
    @(posedge clk) disable iff (!rst_n)
    en |=> (q == $past(d));
  endproperty
  A_CK_SAMPLE_DATA: assert property (CK_SAMPLE_DATA);

endmodule
```

## 注意事项

1. **端口列表**：核对 Checker 的观察端口和 Wrapper 的连接是否反映 RTL 名称、位宽和参数。需要观察内部寄存器时，在 `spec.whitebox_signals` 添加实际存在的信号声明。
2. **时钟与复位**：使用设计实际的时钟、复位与采样边沿。不要依赖默认时钟或默认复位块已生成；为时序属性明确写出采样事件，按性质决定是否屏蔽复位。验证复位本身时不能用同一复位信号禁用属性。
3. **组合逻辑**：无时钟和复位的 DUT 不虚构端口。使用直接的函数关系检查，在脚本校验阶段确认工具可求解该表达式。独立参考表达式应按规格选定宽度，避免把有缺陷的 DUT 输出宽度当作运算宽度。
4. **属性编写**：用 `guide_doc/sva_property.md` 中与 `style` 对应的形式；采用符号化索引时同时处理稳定性、范围和已知值约束。

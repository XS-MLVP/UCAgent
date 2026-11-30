
# OpenIOMMU HPM：PSCID 低位不等仍触发计数 · Bug Report · BUG-001-CASE-002

**项目/版本**：OpenIOMMU / `iommu_acd_hpm_top`；受验构建 `2b486a91`。  
**主题**：计数器 23 处于 PSCID 过滤模式时，将其他进程软上下文的 TLB miss 事件误计入目标上下文。  
**依据**：RISC-V IOMMU v1.0.1 `IOHPMEVT` 过滤条款及事件支持表、受验 RTL、同轮 lane 1 波形与逐拍比较（§13）。  
**报告状态**：FAIL / open / rtl；已确认本例端口违约，未修复、未复验。

## 1. Bug 概述

计数器 23 被设置为统计 `PSCID=0x21` 的 TLB miss 事件。lane 1 送入合法的 `eventid=4` 事件，进程软上下文标识有效，但取值为 `0x20`。两者不相等，计数器本应保持基线 `0x3000`。41 ps 波形显示 PSCID 比较结果误置为匹配；43 ps 顶层计数输出变为 `0x3001`。

事件类型和身份有效位均满足合同；偏差来自标识比较，而非输入事件编码非法。计数器实现对 PSCID 施加了原本只适用于设备标识的掩码。此例单独验证 `IDT=1` 分支，只修正 PID 分支不能使本例关闭。

## 2. 问题摘要

| 项目 | 内容 |
|---|---|
| 模块 | `iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt`，事件 lane 1 |
| 触发条件 | `eventid_i=4, idt_i=1, dmask_i=1, pv_pscv_i=1`；目标 `0x21`；`valid=1, pscv=1, pscid=0x20` |
| 直接错误 | 41 ps：`pscid_match[1]` 应为 0，实为 1；`count_enable` 应为 `00`，实为 `10` |
| 受影响机制 | TLB miss 事件按进程软上下文标识归属的过滤功能 |
| 最终现象 | 43 ps：`iohpmctr_counter_o[23]` 期望 `0x3000`，实测 `0x3001` |
| Bug 类型 | RTL 功能错误：部分匹配越过 `DID_GSCID` 字段边界 |
| 修复原则 | 在 PSCID 过滤有效时比较两个原始 20 位标识；保留 `pscv` 门控和合法事件支持范围 |

## 3. 相关硬件架构

配置端按计数器编号 `1..31` 分发条件，事件端把两条 lane 广播到各计数器。索引 **23** 决定观察哪个计数寄存器；索引 **1** 决定比较哪个事件。HPM 在本层接收事件包，不承担产生 TLB miss 的职责；本例没有执行整机页表查询。

| 顶层端口（相对 DUT） | 方向 | 计数器 23 的连接与职责 |
|---|---|---|
| `iohpmevt_idt_i[23]`、`iohpmevt_pv_pscv_i[23]`、`iohpmevt_pid_pscid_i[23]` | 入 | 对应 `idt_i=1`（选择 PSCID）、`pv_pscv_i=1`（启用过滤）、`pid_pscid_i=0x21`（目标标识） |
| `iohpmevt_dmask_i[23]`、`iohpmevt_dv_gscv_i[23]` | 入 | `dmask_i=1`；本笔 `dv_gscv_i=0`，不筛选设备标识 |
| `riscv_hpmevt_intf_i[1]` | 入 | 打包事件中 `valid=[98]`、`pscv=[35]`、`pscid=[34:15]`、`eventid=[14:0]`；无 `ready` 端口 |
| `iohpmctr_counter_o[23]` | 出 | 对应子实例 `counter_o[63:0]`；提交的计数结果 |

波形实例前缀：`TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt`。数组元素显示为 `.[1]`；`pscid_match[1]` 和两位 `count_enable` 均为实例内信号。

## 4. 正常行为与规范依据

RISC-V IOMMU v1.0.1 的事件支持表允许 `eventid=4` 配 `IDT=1`。`pscv=1` 只说明事件携带可用的 PSCID，不说明它与配置相等。过滤启用后须同时满足有效位和 20 位全等。本笔 `0x20 != 0x21`，即使 `valid=1, eventid=4` 且计数未冻结，预期增量仍为 **0**。`DMASK` 对 `DID_GSCID` 的规则不改变这个结果。

## 5. 当前 RTL 行为

`inputs/rtl/iommu_acd_riscv_hpm_cnt.sv:65–72,88,99–101`。以下为受验源码节选（OpenIOMMU，Mulan PSL v2；省略无关行与行尾注释）：

```systemverilog
if(dmask_i & (pid_pscid_i[i-1]==1'b0))
    pid_mask_bits = 20'hfffff << i;
assign pid_pscid_masked = pid_pscid_i & pid_mask_bits;
assign pscid_masked[evtn] = riscv_hpmevt_intf_i[evtn].pscid & pid_mask_bits;
assign pscid_match[evtn] = (idt_i==1'b0) ? 1'b1 :
                           (pv_pscv_i==1'b0) ? 1'b1 :
                           (riscv_hpmevt_intf_i[evtn].pscv & (pscid_masked[evtn]==pid_pscid_masked));
```

`idt_i=1, pv_pscv_i=1` 选中最后一个分支。波形实测 `pid_mask_bits=0xFFFFC`，`pid_pscid_masked=0x20`，`pscid_masked[1]=0x20`。比较器判断的是两个掩码后的值，而非输入端口上的两个原始值。

## 6. 缺陷触发过程

| 阶段／波形时刻 | 硬件事务与输入 | 内部判定或状态 | 输出：期望／实测 |
|---|---|---|---|
| 基线装载，33–35 ps | `inhibit_i=0`，前拍锁存 `inhibit=1`；装载数据为 `0x3000` | 35 ps 上升沿后解除冻结并完成装载 | `0x3000`／`0x3000` |
| 首错，41 ps 高相至 42 ps 低相 | lane 1：`valid=1, gv=1, pscv=1, pscid=0x20, eventid=4`；配置保持 `0x21` | `pscid_match[1]=1`（应为 0）；`count_enable=10` 表示 lane 1 有效，`incr_value=1` | 输出仍为 `0x3000` |
| 错误提交，43 ps 上升沿后 | 沿前使能为 `10`，沿后事件及使能已撤下 | 计数寄存器提交一条事件；使能的二进制 `10` 不表示加二 | **`0x3000`／`0x3001`** |

## 7. 设计意图与边界

本笔按 PSCID 过滤，所以相关身份有效位是 `pscv`；`pv=0` 不应使它变成非法事件。设备／客体标识与进程软上下文标识是独立的过滤维度。若将 `IDT=1` 的所有 TLB miss 禁止计数，会同时丢失精确命中事件，不符合事件支持表。

## 8. 故障传播与影响

事件侧和配置侧的低位差异消失后，`pscid_match[1]` 错置；由 RTL 第 109–117 行传播到 `count_enable[1]`。第 121–127 行计算增量，137–148 行更新寄存器并驱动顶层输出。实测本事件只造成一次错误加一；checker 在 cycle 19–24 报的是同一未消除的偏差。本行其他计数器未变；不能由此推出整机 TLB miss 统计的误差规模。

## 9. 根因分析

错误在于把设备域的部分匹配当作所有身份字段的匹配策略。与该解释相符的对照是：`DMASK=0` 时同样的 `0x20` 被排除；`DMASK=1` 时差高位的 `0x80021` 也被排除。41 ps 已在 DUT 内部读到错误的 `pscid_match[1]` 和使能，故最终差异不能单归因于输出监视器采样。

## 10. 修复建议

**候选差异（未应用、未复验）**：`inputs/rtl/iommu_acd_riscv_hpm_cnt.sv:101`，仅列 PSCID 比较分支，省略行尾注释。

```diff
- (riscv_hpmevt_intf_i[evtn].pscv & (pscid_masked[evtn]==pid_pscid_masked));
+ (riscv_hpmevt_intf_i[evtn].pscv & (riscv_hpmevt_intf_i[evtn].pscid==pid_pscid_i));
```

保留 `idt_i`、`pv_pscv_i` 和事件 `pscv` 门控。本例应在 42 ps 看到 lane 1 的计数使能撤销；精确命中仍应加一。此路径与 PID 分支不同，不能用 CASE-001 的复验结果替代。

## 11. 修复前后行为对比

| 条件（`eventid=4, IDT=1`） | 修前实测 Δ | 修后预期 Δ | 修后实测 |
|---|---:|---:|---|
| `DMASK=1`，有效 PSCID `0x20` | +1 | 0 | 未复验 |
| `DMASK=1`，有效 PSCID `0x21` | +1 | +1 | 未复验 |
| `DMASK=1`，有效 PSCID `0x80021` | 0 | 0 | 未复验 |
| `DMASK=0`，有效 PSCID `0x20` | 0 | 0 | 未复验 |

## 12. 结论

计数器 23 对一笔不应命中的 PSCID 事件多计一次。本节点九组输入均执行，只有 `DMASK=1, pscid=0x20` 的增量不符。修复需在正式构建上通过本节点并保持精确命中；同组 PID 用例通过不能替本例关闭。当前保持 open。

## 13. 参考信息

- 独立要求：`docs/spec/design/iommu_acd_hpm_top.md`，`R-HPM-MATCH`；固定规范 `iommu_registers.adoc:1312–1316,1345–1369,1389–1403`。
- RTL：`inputs/rtl/iommu_acd_hpm_top.sv:54–68`（接线）、`iommu_acd_pkg.sv:162–172`（打包事件）、`iommu_acd_riscv_hpm_cnt.sv:65–148`（掩码、比较及计数）。
- 运行：`results/20261122T143138Z-0db3d5ec`；请求 seed `45028`；原件 `waveforms/main/7b71aa4c5585a56c/dut-21.fst`（相对运行目录）。同轮 `cases.json`、`junit.xml` 可查 call 诊断；用例 `testbenches/iommu_acd_hpm_top/tests/test_scenarios.py::test_match_pscid_dmask_invariance`。
- 原工程记录 `E-HPM-001-0DB3D5EC`；本文 CASE 号为逐例示范编号。

## 机器关联

```yaml
kind: issue
run: results/20261122T143138Z-0db3d5ec
nodeids:
  - testbenches/iommu_acd_hpm_top/tests/test_scenarios.py::test_match_pscid_dmask_invariance
classification: rtl
requirement: R-HPM-MATCH
evidence: 41 ps 比较器误判；43 ps 计数器 23 多加一次。JUnit 九行均完成，仅低位近似值行的增量错误。
next_action: 设计核对 PSCID 全等与有效位门控；验证在修后构建复跑原节点及设备掩码控制。
waveform_evidence:
  - nodeid: testbenches/iommu_acd_hpm_top/tests/test_scenarios.py::test_match_pscid_dmask_invariance
    waveform: results/20261122T143138Z-0db3d5ec/waveforms/main/7b71aa4c5585a56c/dut-21.fst
    at_time: 41
    signal_groups:
      inputs:
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.pid_pscid_i
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.riscv_hpmevt_intf_i.[1]
      outputs:
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.counter_o
      internal:
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.count_enable
    values:
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.pid_pscid_i: '00000000000000100001'
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.riscv_hpmevt_intf_i.[1]: '100000000000000000000000000000000000000000000010000000000000000100000000000000100000000000000000100'
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.counter_o: '0000000000000000000000000000000000000000000000000011000000000000'
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[23].U_riscv_hpm_cnt.count_enable: '10'
    analysis: 41 ps 的有效 PSCID 为 0x20，配置 0x21；按规范该 lane 不应置计数使能，实际置位。
```

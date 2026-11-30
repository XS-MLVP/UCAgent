
# OpenIOMMU HPM：PID 低位不等仍触发计数 · Bug Report · BUG-001-CASE-001

**项目/版本**：OpenIOMMU / `iommu_acd_hpm_top`；受验构建 `2b486a91`。  
**主题**：事件 PID 与配置 PID 仅 bit 0 不同时，设备掩码错误参与进程标识比较，计数器 22 多计一次。  
**依据**：RISC-V IOMMU v1.0.1 `IOHPMEVT`、受验 RTL、同轮 lane 0 事件波形及计数器比较记录（§13）。  
**报告状态**：FAIL / open / rtl；已确认本例端口违约，未修复、未复验。

## 1. Bug 概述

计数器 22 被配置为只统计进程 `0x21` 的未翻译请求。lane 0 送入一个有效事件，进程号为 `0x20`。按进程过滤规则，此事件不应改变计数器。实测在 41 ps，两个不同的 PID 在比较器中被判为相等；在 43 ps 上升沿后，计数输出从 `0x3000` 增至 `0x3001`。

发生错误的是**计数使能的生成**。计数寄存器对使能执行了一次正常加一。应恢复进程标识的精确比较，同时保留设备标识的部分匹配功能。

## 2. 问题摘要

| 项目 | 内容 |
|---|---|
| 模块 | `iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt`，事件 lane 0 |
| 触发条件 | `eventid_i=1, idt_i=0, dmask_i=1, pv_pscv_i=1`；配置 PID=`0x21`；事件有效且 `pv=1, pid=0x20` |
| 直接错误 | 41 ps：`pid_match[0]` 应为 0，实为 1；`count_enable` 应为 `00`，实为 `01` |
| 受影响机制 | 按进程筛选性能事件；相邻进程事件被归入当前计数器 |
| 最终现象 | 43 ps：`iohpmctr_counter_o[22]` 期望 `0x3000`，实测 `0x3001` |
| Bug 类型 | RTL 功能错误：设备字段的掩码语义被用于进程身份比较 |
| 修复原则 | 在 PID 过滤有效时比较两个完整的 20 位 PID，保留有效位与其他事件门控 |

## 3. 相关硬件架构

HPM 是事件消费者。CSR 侧给每个计数器独立的配置，事件生产侧提供两条共享 lane。本例模拟 HPM 边界接收到的一笔总线侧未翻译请求事件，未验证整条上游总线。事件口无 `ready`，不是 `valid && ready` 事务。

| 顶层端口（相对 DUT） | 方向 | 计数器 22 实例端口及含义 |
|---|---|---|
| `iohpmevt_pid_pscid_i[22]`、`iohpmevt_pv_pscv_i[22]`、`iohpmevt_idt_i[22]` | 入 | `pid_pscid_i` 为 20 位目标值；`pv_pscv_i=1` 启用进程过滤；`idt_i=0` 选择 PID |
| `iohpmevt_dmask_i[22]`、`iohpmevt_dv_gscv_i[22]` | 入 | `dmask_i=1`；本笔 `dv_gscv_i=0`，不筛选设备标识 |
| `riscv_hpmevt_intf_i[0]` | 入 | 99 位打包事件：`valid=[98]`、`pv=[73]`、`pid=[72:53]`、`eventid=[14:0]` |
| `iohpmctr_counter_o[22]` | 出 | 来自实例 `counter_o[63:0]`，由上升沿更新的寄存器驱动 |

波形实例前缀：`TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt`。以下 `pid_mask_bits`、`pid_match[0]` 和 `count_enable` 都是该实例内部信号，不是 DUT 输入。数组元素在波形目录中显示为 `.[0]`。

## 4. 正常行为与规范依据

`R-HPM-MATCH` 引用 RISC-V IOMMU v1.0.1：`DMASK` 的部分匹配适用于 `DID_GSCID`；启用 PID 过滤时，事件须有有效进程标识，且与 `PID_PSCID` 精确相等。本笔事件类型相符、进程号有效、计数未冻结，但 `20'h00020 != 20'h00021`。因此本 lane 的预期增量为 **0**。这个判据由条款与输入推出，与 DUT 的比较结果无关。

## 5. 当前 RTL 行为

`inputs/rtl/iommu_acd_riscv_hpm_cnt.sv:65–72,86,91–93`。以下为受验源码的相关语句节选（OpenIOMMU，Mulan PSL v2；省略无关行与行尾注释）：

```systemverilog
if(dmask_i & (pid_pscid_i[i-1]==1'b0))
    pid_mask_bits = 20'hfffff << i;
assign pid_pscid_masked = pid_pscid_i & pid_mask_bits;
assign pid_masked[evtn] = riscv_hpmevt_intf_i[evtn].pid & pid_mask_bits;
assign pid_match[evtn] = (idt_i==1'b1) ? 1'b1 :
                         (pv_pscv_i==1'b0) ? 1'b1 :
                         (riscv_hpmevt_intf_i[evtn].pv & (pid_masked[evtn]==pid_pscid_masked));
```

在配置值 `0x21` 下，循环最终生成 `pid_mask_bits=0xFFFFC`。配置侧 `0x21 & 0xFFFFC = 0x20`；事件侧 `0x20 & 0xFFFFC = 0x20`。二者唯一不同的 bit 0 已被清除。该掩码、两个操作数和比较结果均已从本例波形核对。

## 6. 缺陷触发过程

| 阶段／波形时刻 | 输入端口与事务 | 内部判定或状态 | 输出：期望／实测 |
|---|---|---|---|
| 建立前态，33–35 ps | 解除 `inhibit_i`，装载总线为 `0x3000` | 33 ps 延迟寄存器 `inhibit=1`，35 ps 上升沿装载基线 | `0x3000`／`0x3000` |
| 首错，41 ps 高相至 42 ps 低相 | lane 0：`valid=1, eventid=1, pv=1, pid=0x20`；目标 PID 保持 `0x21` | `pid_match[0]=1`（应为 0），`count_enable=01, incr_value=1` | 输出仍为 `0x3000`；此时仅组合判定已错 |
| 错误提交，43 ps 上升沿后 | 沿前 lane 0 的使能为 1；沿后事件撤下，使能回到 `00` | 寄存器按沿前使能加一 | **`0x3000`／`0x3001`** |

## 7. 设计意图与边界

PID 标识进程；`DMASK` 允许按一组设备而非单个设备筛选事件。设备组匹配不能使两个独立进程变成同一进程。取消所有 `DMASK` 或禁止全部进程事件均会破坏合法计数。此 CASE 只确认 lane 0 的 PID 路径；lane 1 的 PSCID 路径独立归档。

## 8. 故障传播与影响

`pid_match[0]` 错置 → `count_enable[0]=1`（RTL 第 109–117 行）→ `incr_value=1`（121–127 行）→ `counter` 在上升沿加一并驱动 `counter_o`（137–148 行）。checker 在 cycle 19–24 连续读到同一偏差；这是**多计一次后持续六次比较不符**，不是多计六次。该行未观察到其他计数器变化；未评估系统级统计偏差。

## 9. 根因分析

实现把“设备标识允许掩码比较”扩展成了“进程标识也允许掩码比较”。该解释同时符合首错位置和邻近对照：关闭 `DMASK` 后同一 `0x20` 被排除；打开 `DMASK` 后，精确命中的 `0x21` 计数、差高位的 `0x80021` 不计数。错误并非计数器普遍多加，也不是测试端把另一索引当成 22。

## 10. 修复建议

**候选差异（未应用、未复验）**：`inputs/rtl/iommu_acd_riscv_hpm_cnt.sv:93`，仅列 PID 比较分支，省略行尾注释。

```diff
- (riscv_hpmevt_intf_i[evtn].pv & (pid_masked[evtn]==pid_pscid_masked));
+ (riscv_hpmevt_intf_i[evtn].pv & (riscv_hpmevt_intf_i[evtn].pid==pid_pscid_i));
```

保留 `idt_i`、`pv_pscv_i` 和事件 `pv` 门控，只把比较操作数换为原始 20 位 PID。本例应在 42 ps 看到 `count_enable=00`；精确命中 `0x21` 时仍应加一。该片段不改变设备字段的掩码逻辑。

## 11. 修复前后行为对比

| 条件（均为有效事件） | 修前实测 Δ | 修后预期 Δ | 修后实测 |
|---|---:|---:|---|
| `DMASK=1`，PID `0x20`，低位不等 | +1 | 0 | 未复验 |
| `DMASK=1`，PID `0x21`，完全相等 | +1 | +1 | 未复验 |
| `DMASK=1`，PID `0x80021`，高位不等 | 0 | 0 | 未复验 |
| `DMASK=0`，PID `0x20` | 0 | 0 | 未复验 |

## 12. 结论

本例确认计数器 22 在启用 `DMASK` 时错误接受低位不同的 PID。原用例九组输入中只有这一组增量错误。关闭条件：在正式修后构建中复跑原节点，低位不等的事件被拒绝，精确匹配和其余控制行仍符合独立预期。当前保持 open。

## 13. 参考信息

- 独立要求：`docs/spec/design/iommu_acd_hpm_top.md`，`R-HPM-MATCH`；固定规范 `iommu_registers.adoc:1312–1316,1345–1369`。
- RTL：`inputs/rtl/iommu_acd_hpm_top.sv:54–68`（顶层接线）、`iommu_acd_pkg.sv:162–172`（事件字段）、`iommu_acd_riscv_hpm_cnt.sv:65–148`（比较与更新）。
- 运行：`results/20261122T143138Z-0db3d5ec`；请求 seed `45028`；原件 `waveforms/main/c11013686d861cb1/dut-20.fst`（相对运行目录）。同轮 `cases.json`、`junit.xml` 可查 call 诊断；用例 `testbenches/iommu_acd_hpm_top/tests/test_scenarios.py::test_match_pid_dmask_invariance`。
- 原工程记录 `E-HPM-001-0DB3D5EC`；本文 CASE 号为逐例示范编号。

## 机器关联

```yaml
kind: issue
run: results/20261122T143138Z-0db3d5ec
nodeids:
  - testbenches/iommu_acd_hpm_top/tests/test_scenarios.py::test_match_pid_dmask_invariance
classification: rtl
requirement: R-HPM-MATCH
evidence: 41 ps 比较器误判；43 ps 计数器 22 多加一次。JUnit 九行均完成，仅低位近似值行的增量错误。
next_action: 设计核对 PID 全等比较；验证在修后构建复跑原节点及设备掩码控制。
waveform_evidence:
  - nodeid: testbenches/iommu_acd_hpm_top/tests/test_scenarios.py::test_match_pid_dmask_invariance
    waveform: results/20261122T143138Z-0db3d5ec/waveforms/main/c11013686d861cb1/dut-20.fst
    at_time: 41
    signal_groups:
      inputs:
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.pid_pscid_i
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.riscv_hpmevt_intf_i.[0]
      outputs:
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.counter_o
      internal:
        - TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.count_enable
    values:
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.pid_pscid_i: '00000000000000100001'
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.riscv_hpmevt_intf_i.[0]: '100000000000000000000000010000000000000010000000000000000000000000000000000000000000000000000000001'
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.counter_o: '0000000000000000000000000000000000000000000000000011000000000000'
      TOP.iommu_acd_hpm_top_top.iommu_acd_hpm_top.hpm_cnt_gen[22].U_riscv_hpm_cnt.count_enable: '01'
    analysis: 41 ps 的有效 PID 为 0x20，配置 0x21，按规范不应置计数使能；该 lane 实际使能为 1。
```

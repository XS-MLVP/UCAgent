
# RTL2Spec 质量复核报告

## 输入基线

- 模块：`GenericBlock`
- 配置：`Generic`
- RTL/source 基线：`db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637`
- RTL 生成状态：`provided`
- 实际复核输入：`outputs/evidence/GenericBlock.sv`、`outputs/evidence/GenericBlock.preprocessed.sv`、`outputs/evidence/source_map.json`、`outputs/evidence/ports.csv`、`outputs/evidence/manifest.json`、`inputs/GenericBlock/rtl2spec.json`。编译单元为 `GenericBlock.sv`，include_dirs 与 defines 为空，参数覆盖为 WIDTH=32。

## 源码复核发现

`P-REGISTER-UPDATE` 对应同一个上升沿过程中的两条赋值。第 13 行在复位分支将整个输出清零，第 15 行仅在复位分支未取且写使能有效时采入数据。其余上升沿没有赋值，寄存值保持。RTL 未指定上电初值，复位也没有异步事件控制。因此检查保持前应先建立已知前值，检查复位应分别施加跨越上升沿和完全处于沿间的脉冲。见 E-RTL-01 与 OPEN-RESET-INIT-01。

复核将沿间复位脉冲和复位释放后的首沿纳入恢复场景，并为零、非零两个保持分箱分别设置前置写入。覆盖在各自的观察时点按参考结果计数。当前接口没有消费者应答，测试无需等待响应消费。

配置文件将声明默认值 8 覆盖为 32。端口表给出四个输入和一个寄存输出，其中输入、输出数据各为 32 位。五个端口在本次配置中均存在，写使能控制采样，消费者读值没有副作用。软件地址译码、队列和数据旁路均不适用。见 E-RTL-02 与 E-REL-A63E93E7094D。

对照 E-RTL-01 复算 FIG-REGISTER-EDGES：T1 写入 `0x55555555`，T2 禁写并翻转所有输入位，沿后仍为 `0x55555555`。T3 若误写入则得到 `0xFFFFFFFF`，若误保持则仍为前值，正确结果为全零。三个结果可区分；只看第 0 位不能区分误写入和误保持。以上为静态推导。

## 结构化事实统计

| 统计项 | 数量 | 说明 |
| --- | ---: | --- |
| P-* 总数 | 1 | `P-REGISTER-UPDATE` 包含清零、写入和保持三个互斥结果 |
| asserted | 1 | 同一行为含两条显式非阻塞赋值。保持源自两个赋值分支均未取，源码没有自赋值语句 |
| no_deterministic_fact | 0 | 两条直接赋值均可定位到采样事件和完整条件 |
| 关联 OPEN-* | 4 | 系统接口、启动约定、参数范围和未执行验证各一项 |

## OPEN 与限制

| 项目 | 需要补充的证据 |
| --- | --- |
| `OPEN-ENV-01` | 系统连接、下游采样、输入时序与电源域由集成资料确认 |
| `OPEN-RESET-INIT-01` | 启动约定应说明消费者何时可依赖首次复位或写入得到的已知输出 |
| `OPEN-WIDTH-RANGE-01` | 已复核的配置为 WIDTH=32，其他受支持参数值需设计方确认 |
| `OPEN-VERIFY-01` | 硬件功能与实现签核需要相应的执行工件 |

## 未执行验证

仿真、综合、回归、断言编译、形式化证明和覆盖率采集六项均为 `Unrun`。属性实现和覆盖目标列入配套验证计划，签核保持开放。

## 验收范围

文档验收核对当前配置的端口映射、行为与源码位置、两条赋值及七类语义复核记录，以及交付文件的完整性。硬件验证执行状态见上一节。

<!-- rtl2spec-related-sources:start -->

### Related source file references

The current document may cite these source files with the listed evidence IDs.

| Evidence ID | Module | Source location | Source SHA-256 | Document references |
| --- | --- | --- | --- | --- |
| E-REL-A63E93E7094D | rtl2spec.json | `inputs/GenericBlock/rtl2spec.json:1` | `84ee98184d1ab25d16bbfec7a40ba397146f841196265eee1de32edfb7e8a076` | GenericBlock_design_document_zh.md lines 115, 123, 127, 234, 236, 244, 248, 250 |

<!-- rtl2spec-related-sources:end -->

<!-- rtl2spec: {"config": "Generic", "date": "2026-12-16", "generation_status": "provided", "module": "GenericBlock", "rtl_sha256": "b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6", "source_baseline": "db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637", "template_version": "v14.0.0"} -->

<!-- rtl2spec-acceptance:start -->

## 自动验收结果

以下结果仅证明文档结构、证据和复核记录完整性；不代表行为已通过仿真或形式化证明。

| 检查项 | 结果 | 说明 |
| --- | --- | --- |
| 结构与精确端口 | Pass | 信号说明中的端口与当前 RTL 证据逐项一致 |
| 源码复核记录 | Pass | 每个 P-* 的结构化事实或不适用理由、复核项、引用与当前文档/源码摘要一致 |
| 动态验证与形式化 | Unrun | 本工作流未运行综合、仿真、回归、SVA 或 formal |

<!-- rtl2spec-acceptance:end -->

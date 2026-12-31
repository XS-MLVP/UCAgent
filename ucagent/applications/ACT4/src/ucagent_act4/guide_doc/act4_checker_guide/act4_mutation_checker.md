
# 按 PR 验证新增检错能力

在 `validate_pr_mutations` 阶段，回答“原有测试漏掉、这份 PR 能抓住的实现错误是什么”。读 `{OUT}/prs/PR-NN/message.md` 和 `changes.patch`、`{OUT}/intermediate/{DUT}/native-validation/receipt.json`，逐份选择与改动直接相关的指令和触发条件。不要改 ELF、签名、预期、日志或正式源码。

## 完整计划示例

以 Zcd 的 `PR-01` 为例，假设旧测试没有指定的 NaN 载荷，新增测试会检查两条存储指令的内存结果。将以下结构写入 `{OUT}/intermediate/{DUT}/mutation/plan.yaml`，按实际补丁和已验证的 Spike 配置替换内容。

```yaml
prs:
  PR-01:
    config: config/spike/spike-rv64-max/test_config.yaml
    faults:
      - instruction: c_fsd
        field: rvc_fs2s
        mask: 0xffffffffffffffff
        value: 0x7ff0000000000001
        effect: skip
        reason: Drop the compressed store of this signaling NaN; the new memory readback must detect stale data.
      - instruction: c_fsdsp
        field: rvc_fs2
        mask: 0xffffffffffffffff
        value: 0x7ff0000000000001
        effect: skip
        reason: Drop the stack-relative store for the same payload and check the stack-relative regression.
```

`prs` 必须精确列出所有非豁免草案。仅修改已验收的共享 `repair_only` 原件时自动豁免；混合修改仍要测。无 PR 或全部豁免时省略计划，仍运行验证以记录范围。独立依赖补丁不混入套件。

- 每份 PR 选择一个原版和新版都支持的 `config/spike/.../test_config.yaml`，须已在原生验证中通过。每份给 1–8 个不同的故障，逐个注入。`reason` 用一行纯文本说明可能的实现错误和新增测试如何观察，不得按标签、PC 或版本挑选。
- `instruction` 是 Spike 指令名，如 `add`、`c_fsd`。触发条件是 `(field & mask) == value`；两数均为无符号 64 位整数，`value` 不能在掩码外置位，同时为零表示无条件。`bits` 取指令编码；`rs1`、`rs2`、`fs1`、`fs2` 取相应寄存器值的低 64 位。压缩格式用 `rvc_rs1`、`rvc_rs2`、`rvc_rs1s`、`rvc_rs2s` 或对应的 `rvc_fs1`、`rvc_fs2`、`rvc_fs1s`、`rvc_fs2s`，按实际编码选字段，后缀 `s` 表示紧凑寄存器组。
- `effect` 选 `skip`（忽略指令）、`illegal`（错误触发非法指令）、`flip_rd` 或 `flip_fd`（执行后翻转整数或浮点目的寄存器最低位）。后两种只用于目的寄存器确实由编码位 11:7 指定的写回指令。不要针对测试框架或报错路径制造失败。

## 运行与判定

调用 `Check(stage_args={"action":"validate","timeout":3600})`。分别从同一导入版本构建原版和只应用本 PR 的原生 ELF；先运行正常 Spike，再让同一个故障作用于两套测试。两套正常自检必须全部通过，故障模型必须实际触发且产生明确自检失败才算检出。零 ELF、无法构建、超时、崩溃或只有非零退出码都不能当作检出。

查看 `mutation/receipt.json` 的 `prs.PR-01.faults` 和相对 `mutation/` 的日志，核对触发位置、操作数、失败用例和原版结果。`new_detection` 为原版通过、新版检出；`already_detected` 为两版都能检出；`regression` 为丢失原有检出；`survived` 为新版触发但未检出；`not_triggered` 为新版未触发。每份非豁免 PR 至少需要一项新增检出，且不能有回退。原版不触发是可能的，不能把新版未触发当作检出。

存储漏写示例：若目标槽已预填本次要写的值，跳过 `c.fsd` 仍能读回正确值。此时故障虽已触发，结果仍是 `survived`。回到测试设计，先让目标槽持有不同值，再执行存储并独立读回比较。不要动预期值或跳过原生签名生成。核对 `test_info` 和 `mismatch`（若模型输出提供），确认失败确实来自这次观察。

若不满足要求，核查刺激、观察和故障假设。更改测试须返回 `review_repair`，更改拆分或配置须重新执行 `validate_native_contribution`，再重新注入。缺工具或无法比较时报告具体阻塞，不伪造结果。普通 `Check()` 和 `Complete()` 仅复核已有证据；最终报告自动汇总全部保留的故障，不能推断真实 DUT 有缺陷。

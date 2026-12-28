
# DesignWithPPA 规格逐行映射

从 `CurrentTips` 读取本批 Spec 行块、原文及规范 `map_file`。将每个非空物理行关联到 `{OUT}/{DUT}_functions_and_checks.md` 中语义准确的 `FG-*/FC-*/CK-*` 路径。若规格揭示检测点缺失，先补正式检测点，再更新该行映射及受影响的已有引用。阅读上下文时保留 Spec 原文，不能编辑源文件来绕过检查。

所有范围使用从 1 开始且两端均包含的 `start-end`，单行也用 `10-10`。并列范围以英文逗号分隔，每个范围不超过当前行块。没有功能、接口、时序、约束或边界语义的行可使用 `IGNORE/FC-*/CK-*`，在该行追加 `#` 和具体原因。空白源行无需映射。对同一源文件累计更新唯一 `map_file`，不新建按批次编号的副本。

## 完整映射文件示例

假定 `Adder/spec/interface.md` 有十二行，其中第五行为空、其余行的语义如下，且下列正式 CK 均已登记。对应文件为 `{OUT}/line_map/Adder_spec_interface_md_line_func_map.txt`：

```text
# Target: Adder/spec/interface.md

FG-INTERFACE/FC-REQUEST/CK-REQUEST-ACCEPT: 1-4
FG-INTERFACE/FC-RESPONSE/CK-RESPONSE-LATENCY: 6-8
IGNORE/FC-DOCUMENT/CK-METADATA: 9-9 # 修订日期，不描述 DUT 行为或验证约束
FG-RESET/FC-SYNCHRONOUS/CK-RESET-OUTPUT: 10-12
```

每批调用 `Check` 核对范围、遗漏、路径和理由，再通过 `CurrentTips` 领取下一批。所有行块完成后调用 `Complete`。范围覆盖只是可追溯记录；每条映射还须与实际 Spec 语义一致。

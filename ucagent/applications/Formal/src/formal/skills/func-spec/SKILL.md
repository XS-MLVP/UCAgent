---
name: func-spec
description: 提取和分析被测模块(DUT)的功能规格和形式化检测点
---

# 功能规格与检测点分析工作流 (Functional Spec)

Markdown 排版契约：本技能生成、维护或展示的任何 Markdown 中，每个 `#` 到 `######` 标题前后各保留一个空行；标题前置空行没有例外：文件开头的标题、Markdown 示例围栏内首个标题和 `<a id="..."></a>` 锚点后的目标标题都必须有前置空行。标题前不得直接连接正文、列表、表格、下一级标题、代码围栏或锚点；字段标题后的规范机器标记（例如 `<BUG-*>`、`<ROOT-*>` 和 `<RELATED-BUGS>`）可以继续与标题紧邻。

依据规格和 DUT 基础信息，在 `{OUT}/.formal_records.yaml` 的 `spec` 中定义功能组、功能点和检测点。

> **功能点标签规范、Style 标注规则与高级模式示例参见 `guide_doc/functions_and_checks.md`**

## 步骤

### 1. 读取基础信息

阅读输入说明、RTL 源码或预生成的文档骨架，理解 DUT 的核心功能。

### 2. 规划三级标签结构

按照 `guide_doc/functions_and_checks.md` 中的规范，使用 `FG-XXX` (功能组)、`FC-XXX` (功能点)、`CK-XXX` (检测点) 组织层级。

### 3. 写入 YAML

用 `RunSkillScript` 调用 `update_spec.py`，或按 `guide_doc/functions_and_checks.md` 用文本工具修改同一 `spec` 子树。以下是新建一组合法输入约束时传给 `RunSkillScript` 的参数。已存在的标识先查看，再按需更新：

```json
{
  "commands": [
    ["ext/formal/func-spec", "update_spec.py", "-action add_fg -id FG-API -name '环境约束'"],
    ["ext/formal/func-spec", "update_spec.py", "-action add_fc -fg FG-API -id FC-API-INPUT -desc '限定协议规定的控制编码'"],
    ["ext/formal/func-spec", "update_spec.py", "-action add_ck -fc FC-API-INPUT -id CK-API-LEGAL-CONTROL -style Assume -desc '采样沿仅使用合法控制编码'"]
  ]
}
```

对同一技能和脚本，将第三项设为对应操作的参数字符串：

| 操作 | 参数示例 |
| --- | --- |
| 查看当前结构 | `-action show` |
| 更新描述 | `-action update -id CK-API-LEGAL-CONTROL -desc '采样沿的控制输入符合接口规定'` |
| 删除条目 | `-action delete -id CK-API-LEGAL-CONTROL` |
| 设置或删除参数 | `-action set_param -id WIDTH -value 64`；`-action delete_param -id WIDTH` |
| 添加白盒信号声明 | `-action add_signal -desc 'logic [WIDTH-1:0] internal_state'` |
| 删除白盒信号声明 | `-action delete_signal -desc 'logic [WIDTH-1:0] internal_state'`（使用完全匹配的声明字符串） |

全局参数和白盒信号在渲染 SV 环境时纳入生成文件。添加白盒信号后还需核对该信号是否与实际观测点正确连接。


### 4. 完成后调用 Check

`Check` 校验 YAML 并在通过后渲染 `{OUT}/03_{DUT}_functions_and_checks.md`。

## 核心规则

1. 对于每一个状态转移或者核心功能 Seq 检测点，尽最大可能配对提供一个 Cover 检查（证明其可达性）。
2. 在规划阶段严禁编写真实的 SystemVerilog 代码，只写逻辑描述。
3. 将所有 `Assume` 放到 `FG-API`（环境约束），所有 `Cover` 放到 `FG-COVERAGE`（可达性覆盖）。这两个组都必须存在。
4. FG、FC、CK 的标识在各自层级全局唯一。检测点标识以 `CK-` 开头，连字符替换为下划线后仍须唯一。
5. `style` 选择 `Assume`、`Comb`、`Seq` 或 `Cover`，其中至少有一条 `Comb` 或 `Seq` 断言检查 DUT 预期行为。

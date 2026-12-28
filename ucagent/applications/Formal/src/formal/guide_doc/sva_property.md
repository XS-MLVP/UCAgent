

# SVA 属性编码规范与参考

本文档是 SVA 代码编写的**领域知识参考**。包含编码原则、各 Style 代码模板、高级验证模式和常见错误清单。

在 `{OUT}/.formal_records.yaml` 的对应 CK 中填写 `sva_body`，只写 `property` 内的正文，包含末尾的分号。若技能可用，可用 `ext/formal/sva-gen` 的 `update_sva_body.py`；也可用文本工具修改该字段。下文完整属性展示渲染后的形态。

注意: 对于规划文档中的每一个检测点 `<CK-...>` 在实现时都要有一个属性与他对应 `property CK_...;`

---

## 1. 核心生成原则 (Core Principles)

### 原则 1：杜绝无效的“占位符”断言

- **完成条件**：每个 CK 都需要非占位的 `sva_body`。缺少必要输入或独立规格时，说明待解决的问题；不能用 `1'b1;`、`[LLM-TODO]` 或只有注释的属性代替验证。

### 原则 2：精确断言标志位 (Flags)

- **强制规则**: 必须基于精确的场景断言标志位。
- **正向**: 在明确会导致标志位有效的场景下，断言其**必须**为1。
- **负向**: 在明确保证不会触发标志位的“安全”输入子集下，断言其**必须**为0。
- **禁止**: 严禁做宽泛的假设（例如假设常规输入永远不会溢出）。

### 原则 3：分而治之 (Divide and Conquer)

- **强制规则**: 优先使用多个、具体的、独立的断言，而不是单一的复杂断言。
- **示例**: 将“零值加法”分解为 `CK_ADD_A_PLUS_ZERO` 和 `CK_ADD_ZERO_PLUS_B`。

### 原则 4：领域特定逻辑 (Domain-Specific Logic)

- **强制规则**: 必须遵守领域特定规则（如浮点数、总线协议）。
- **IEEE 754 浮点数关键规则速查表 (必须遵守)**:
    | 场景              | 结果  | 备注                       |
    | ----------------- | ----- | -------------------------- |
    | `x` op `NaN`      | `NaN` | `op`为任何运算             |
    | `x` 与 `NaN` 比较 | unordered | 例如普通等于为假、普通不等于为真；以 DUT 的比较操作及异常语义为准 |
    | `非零 / 0`        | `Inf` | 符号位由二者符号异或决定   |
    | `0 / 0`           | `NaN` |                            |
    | `Inf / Inf`       | `NaN` |                            |
    | `Inf - Inf`       | `NaN` | （同号的无穷大减法）       |
    | `0 * Inf`         | `NaN` |                            |
    | `+0` == `-0`      | `true`  | 在比较时相等               |

---

## 1.5 SVA 属性命名规范

### 名称前缀映射（文档 → 代码）

文档中的 `<CK-...>` 检测点在 SVA 代码中需按以下规则命名：

| 文档标签 | property 定义 | 实例化标签 | 说明 |
|----------|-------------|-----------|------|
| `<CK-NAME>` | `property CK_NAME;` | `A_CK_NAME: assert property(CK_NAME);` | Comb/Seq 风格 |
| `<CK-NAME>` | `property CK_NAME;` | `M_CK_NAME: assume property(CK_NAME);` | Assume 风格 |
| `<CK-NAME>` | `property CK_NAME;` | `C_CK_NAME: cover property(CK_NAME);` | Cover 风格 |

> **规则**：property 定义统一使用 `CK_NAME`（无前缀），实例化语句根据意图添加 `A_`/`M_`/`C_` 前缀。文档标签中的 `-` 在代码中替换为 `_`。

### Comb 风格禁止项

`Comb` 用于检查同一采样点，属性正文不应依赖以下跨时序操作：

- ❌ `##` — 时序延迟操作符
- ❌ `$past()` — 历史值函数
- ❌ `$rose()`, `$fell()`, `$stable()` — 边沿检测
- ❌ `s_eventually` — 活性操作符
- ❌ `|=>` — 非重叠蕴含（Comb 属性应使用 `|->` 或直接等式）

---

## 2. 标准代码模板 (Standard Templates)

根据规划文档中的 `(Style: ...)` 标签选择模板。

### 2.1 组合逻辑模板 (Style: Comb)

**适用**: 纯组合逻辑检查，不依赖时序历史。
无 DUT 时钟时不要引用虚构的信号；优先写直接等式。下例检查一位组合反相器：

```systemverilog
// <CK-INVERTER-RESULT>
property CK_INVERTER_RESULT;
  (out_bit == ~in_bit);
endproperty
A_CK_INVERTER_RESULT: assert property (CK_INVERTER_RESULT);
```

### 2.2 时序逻辑模板 (Style: Seq)

**适用**: 需要跨周期检查、状态机跳转、寄存器更新等。
写明实际采样事件；若设计有复位，明确复位在该性质中的作用。下例检查带使能的寄存器更新：

```systemverilog
// <CK-SAMPLE-DATA>
property CK_SAMPLE_DATA;
  @(posedge clk) disable iff (!rst_n)
  en |=> (q == $past(d));
endproperty
A_CK_SAMPLE_DATA: assert property (CK_SAMPLE_DATA);
```

### 2.3 覆盖属性模板 (Style: Cover)

**适用**: 验证场景是否可达，或者特定序列是否发生。

```systemverilog
// <CK-SAMPLE-ENABLED>
property CK_SAMPLE_ENABLED;
  @(posedge clk) disable iff (!rst_n)
  (en && d);
endproperty
C_CK_SAMPLE_ENABLED: cover property (CK_SAMPLE_ENABLED);
```

### 2.4 环境约束模板 (Style: Assume)

**适用**: 约束输入激励，排除非法输入组合。

```systemverilog
// <CK-UPSTREAM-HOLD>：仅当协议要求上游保持输入时使用
property CK_UPSTREAM_HOLD;
  @(posedge clk) disable iff (!rst_n)
  (valid_in && !ready_out) |=> (valid_in && $stable(data_in));
endproperty
M_CK_UPSTREAM_HOLD: assume property (CK_UPSTREAM_HOLD);
```

---

## 3. 高级验证模式 (Advanced Patterns)

### 3.1 符号化索引稳定性 (Symbolic Index Constraint)

**适用**: 当使用符号化索引 `fv_idx` 验证数组/RAM 时，**必须**添加以下约束以防止索引漂移和越界。

```systemverilog
// <CK-FV-IDX-CONSTRAINTS> (Style: Assume)
// 1. 稳定性: 防止 fv_idx 在验证过程中漂移，确保 $past() 采样正确
property CK_FV_IDX_STABLE;
  @(posedge clk) disable iff (!rst_n)
  $stable(fv_idx);
endproperty
M_CK_FV_IDX_STABLE: assume property (CK_FV_IDX_STABLE);

// 2. 有效范围: 防止越界访问 (注意：不使用 disable iff，复位期间也有效)
property CK_FV_IDX_VALID;
  @(posedge clk)
  fv_idx < NUM_PORTS; // 替换为实际数组大小参数
endproperty
M_CK_FV_IDX_VALID: assume property (CK_FV_IDX_VALID);

// 3. 确定性: 确保索引值不是 X 态
property CK_FV_IDX_KNOWN;
  @(posedge clk)
  !$isunknown(fv_idx);
endproperty
M_CK_FV_IDX_KNOWN: assume property (CK_FV_IDX_KNOWN);
```

### 3.2 符号化索引单点修改保证 (Symbolic Single Point Change)

**适用**: 验证存储阵列的数据更新。

```systemverilog
// 负向：没有向所观察地址写入时，该单元保持稳定
property CK_MEM_UPDATE;
  @(posedge clk) disable iff (!rst_n)
  ((write_en && addr != fv_idx) || !write_en) |=> $stable(fv_mon_data);
endproperty
A_CK_MEM_UPDATE: assert property (CK_MEM_UPDATE);
```

### 3.3 握手协议稳定性 (Handshake Stability)

**适用**：Valid/Ready 协议。输入生产者的保持义务可建模为 `assume`；若生产者是 DUT，应检查该义务（`assert`）。

```systemverilog
// Valid 建立后，在 Ready 到来前必须保持稳定
property CK_VALID_STABILITY;
  @(posedge clk) (valid && !ready) |=> (valid && $stable(data));
endproperty
M_CK_VALID_STABILITY: assume property (CK_VALID_STABILITY);
```

### 3.4 强制可达性覆盖 (Reachability Coverage)

**适用**: 证明关键状态（Full, Empty, Error）可达，防止环境过约束。

```systemverilog
// <CK-REACHABLE-STATE>
property CK_REACHABLE_STATE;
  @(posedge clk) disable iff (!rst_n)
  {SIGNAL} == {VALUE};
endproperty
C_CK_REACHABLE_STATE: cover property (CK_REACHABLE_STATE);
```

### 3.5 活性属性 (Liveness)

**适用**: 证明"某事**最终一定会发生**"，比 Cover（可达性）更强。

- Cover = 某个状态**可以**到达
- Liveness = 某个条件**一定会**最终满足（无论中间经历多少周期）

```systemverilog
// <CK-REQ-EVENTUALLY-GRANTED> (Style: Seq)
// 活性：每个请求最终都会被授予
property CK_REQ_EVENTUALLY_GRANTED;
  @(posedge clk) disable iff (!rst_n)
  req |-> s_eventually grant;
endproperty
A_CK_REQ_EVENTUALLY_GRANTED: assert property (CK_REQ_EVENTUALLY_GRANTED);
```

**使用场景**：FIFO 不会永久满/空、仲裁器请求最终被响应、状态机不会死锁。

**注意事项**：
- `s_eventually` 可能导致引擎超时。记录未完成的验证范围；仅当规格存在响应上界时，才用该上界写有界性质。
- 未决时核对求解设置、状态空间和外部前提。公平性约束必须来自独立的环境义务，不能为了让属性通过而假定 DUT 最终会响应。
- 对于纯组合逻辑设计（如 Adder），Liveness 不适用。

---

## 3.6 Assume 约束的禁忌（过约束防范）

所有 assume 都对应 `spec` 内声明为 `style: Assume` 的检测点，并说明独立输入要求或符号化选择的依据。

### 常见的过约束错误（绝对禁止）

1. **对输出信号加 assume**：`assume property (!$isunknown(dut_output))` — 这会掩盖 RTL bug 导致假阳性
2. **对内部信号加 assume**：`assume property (fsm_state != IDLE)` — 这会删除合法的状态空间
3. **在 wrapper 中隐式约束**：用 `assign` 强制拉死某个输入信号（等效于隐式 assume）
4. **过度约束输入范围**：如果 DUT 支持 0-255 的输入，不要约束为只测 0-15

### 过约束的后果

过约束会导致大量 TRIVIALLY_TRUE（属性在给定约束下永远为真），极大增加调试工作量。

---

## 4. 关键检查清单与最佳实践 (Checklist & Best Practices)

### 4.1 强制白盒验证 (White-box Verification)

当检查需要内部观察时，在 `spec.whitebox_signals` 声明实际信号，由 Wrapper 连接。能直接从 I/O 判定的性质仍用 I/O 独立验证。
- **FIFO**: 引出 `readPtr`, `writePtr`, `count`, `empty`, `full`。
- **FSM**: 引出 `state`, `next_state`。

### 4.2 复位极性核对 (Reset Polarity)

- 检查 RTL：`if (reset)` -> 高有效；`if (!rst_n)` -> 低有效。
- Wrapper 连接必须正确：`.reset(~rst_n)` 或 `.rst_n(rst_n)`。

### 4.3 优先级排除原则 (Priority Exclusion)

在验证常规行为（如计数器递增）时，**必须**在前提中排除高优先级信号：
- `(!io_flush)`
- `(!io_clear)`
- `(!is_bypass)`

### 4.4 Bypass 模式处理

- 如果设计有直通模式（Empty 时写直接读），内部存储通常不更新。
- 定义 `wire is_bypass = empty & write_valid & read_ready;` 并在涉及内部存储的断言中排除它。

### 4.5 时序操作符规范

- **组合逻辑/状态定义**: 使用 `|->` (Same cycle)。
- **时序逻辑/寄存器更新**: 使用 `|=>` (Next cycle)。

---

## 5. 最终质量自检 (Final QA)

1.  **Style: Comb 检查**: 确认只比较同一采样点的结果。
2.  **Style: Seq 检查**: 确认采样边沿和适用的复位条件符合规格。
3.  **占位符检查**: 确认没有 `|-> 1'b1`。
4.  **命名一致性**: 按 `CK-NAME` → `CK_NAME` 与 `A_CK_NAME` / `M_CK_NAME` / `C_CK_NAME` 的映射核对。
5.  **覆盖边界**：用 `Check` 检查实现完整性与生成文件；属性的编译和求解结论以后续 FormalMC 结果为准。

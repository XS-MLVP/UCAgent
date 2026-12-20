

# DUT 功能点与检测点描述指南 (Formal Verification Edition)

## 概述

本文档是形式化验证的**核心规划蓝图**。其主要目的不仅是定义“验什么”（功能点），更是明确“怎么验”（属性风格）。通过系统化的功能分组、功能点识别和检测点设计，为后续自动生成高质量的 SVA 属性奠定基础。

### 核心原则与设计指南

**1. 对应性原则**：在 `{OUT}/.formal_records.yaml` 的 `spec.function_groups[].functions[].check_points[]` 定义每个检测点。每个 `<CK-...>` 都需实现对应 SVA。`03_{DUT}_functions_and_checks.md` 是检查通过后渲染的输出。

**2. 独立性原则**：检测点之间应尽可能独立，避免逻辑交叉覆盖，确保 Bug 定位的精准性。

**3. 高质量形式化断言设计指南 (Design Philosophy)**：
   - **输入空间与证明边界**：属性结论受实际参数、复位、环境约束和求解结果限制。精确定义合法输入（Assume），核对关键场景可达，超时或未决不得记为通过。
   - **完备性 (Check Completeness)**：
     - **Safety (安全性)**：坏事永远不发生（例如：FIFO 永不溢出，One-hot 信号永不多选）。
     - **Liveness (活性)**：好事最终会发生（例如：请求最终被响应）。
   - **正负向结合 (Positive & Negative)**：
     - **正向**：在特定条件下，状态**必须**发生变化（例如：写使能 -> 计数器+1）。
     - **负向 (Frame Conditions)**：在非特定条件下，状态**必须**保持不变（例如：无写使能 -> 计数器 $stable）。这是 Formal 发现隐蔽 Bug 的利器。
   - **X 态**：当模型支持相关未知值语义时，按协议检查关键控制信号的值域。说明合法输入为何必须已知；不要用 assume 限制待验证的输出。

## 文档结构层次

功能组、功能点和检测点构成树状结构。每一层的标识在整份规格中必须唯一，分属不同父节点的 FC 或 CK 也不能同名。

### 层次关系

```
DUT整体功能
├── 功能分组 <FG-*>
│   ├── 功能点1 <FC-*>
│   │   ├── 检测点1 <CK-*> (Style: ...)
│   │   ├── 检测点2 <CK-*> (Style: ...)
│   │   └── ...
│   ├── 功能点2 <FC-*>
│   │   └── ...
│   └── ...
└── ...
```

### 标签系统

- **功能分组标签**：`<FG-{group-name}>` - 标识功能分组, 标识大的功能模块或逻辑分类。
- **功能点标签**：`<FC-{function-name}>` - 标识具体的设计意图或功能规格。
- **检测点标签**：`<CK-{check-point-name}>` - 标识具体的断言点。



**重要提醒**：
- 在 YAML 中填写 `FG-`、`FC-`、`CK-` 标识，渲染的 Markdown 会为它们加上 `<` 和 `>`。每组至少有一个 FC，每个 FC 至少有一个 CK；使用唯一标识。
- CK 标识在 `CK-` 后使用英文字母、数字、连字符或下划线。将连字符替换为下划线后仍须唯一，例如 `CK-DATA-OUT` 和 `CK-DATA_OUT` 会生成同名属性。
- 检查点`<CK-{check-point-name}>` 之间需要尽可能的独立，不要出现对应功能交叉覆盖，以免后续出现bug导致覆盖率分析变得困难。

## 强制性要求：定义属性风格 (Style)

定义每个 CK 时，在 YAML 的 `style` 字段中写一种属性风格。至少添加一条 `Comb` 或 `Seq` 断言检查 DUT 的预期行为。仅有 `Assume` 和 `Cover` 无法验证功能正确性。

**可用风格标签：**
- **`(Style: Comb)`**: **组合逻辑断言**。描述同一采样点的逻辑等式（Invariant），优先使用直接等式或布尔条件，不使用跨周期操作符（如 `##`、`$past`、`|=>`）。
- **`(Style: Seq)`**: **时序逻辑断言**。描述跨周期的行为、状态转移或时序协议。代码中**必须**包含时钟 (`@(posedge clk)`) 和时序操作符。
- **`(Style: Cover)`**: **可达性检查**。用于检查设计和当前约束是否允许关键状态或触发条件到达；单条 Cover 命中只说明该场景可达。
- **`(Style: Assume)`**: **环境约束**。定义 DUT 输入端口的合法行为。这是 Formal 验证的基石，错误的 Assume 会导致验证结果无效。

符号化索引是实现方法。需要时在 `description` 和 `sva_body` 描述或实现，并按 `guide_doc/sva_property.md` 添加 `fv_idx` 约束；`style` 仍用上述四种之一。

### Style 类型与 SVA 意图映射

| Style | SVA 意图 | 属性名前缀 | 说明 |
|-------|----------|-----------|------|
| Comb | assert | `A_CK_` | 组合逻辑等式，禁止时序操作符 |
| Seq | assert | `A_CK_` | 时序逻辑断言，必须含时钟和时序操作符 |
| Cover | cover | `C_CK_` | 可达性证明，验证状态可达 |
| Assume | assume | `M_CK_` | 环境约束，约束输入信号行为 |

### 格式要求（正确 vs 错误示例）

```yaml
check_points:
  - id: CK-ADD-BASIC-WIDTH-CHECK
    style: Comb
    description: 按规格的 WIDTH 位结果和独立进位检查完整加法关系。
```

### 强制功能组声明

在 `{OUT}/.formal_records.yaml` 中用 `spec.parameters` 记录本次参数名到值的映射，用 `spec.whitebox_signals` 列出所需内部观察信号的完整声明，例如 `logic [WIDTH-1:0] internal_state`。无参数或内部观察时分别保留空映射和空列表。从分组阶段开始，`spec.function_groups` 必须保留以下两个准确的 `id`，不含尖括号：

1. **`<FG-API>`** — 环境假设与约束，包含所有 `(Style: Assume)` 的检测点。
   有时钟或复位时说明实际启动约束；仅约束合法环境，不凭空给组合 DUT 添加复位。
2. **`<FG-COVERAGE>`** — 可达性覆盖检查，包含所有 `(Style: Cover)` 的检测点。
   选择当前 DUT 实际具有的关键状态或边界输入。

Markdown 由 `Check` 在规格阶段渲染。FG 和 FC 标签单独成行，CK 标签、Style 和说明位于检测点列表；见下方完整产物示例。

## 命名规范和最佳实践

### 命名原则

1. **简洁性**：名称应简短但具有明确含义
2. **一致性**：同类功能使用统一的命名模式
3. **可读性**：名称应易于理解，避免缩写歧义
4. **层次性**：体现功能的层次关系

### 推荐命名模式

#### 功能分组命名

```markdown
<FG-ARITHMETIC>    # 算术运算组
<FG-LOGIC>         # 逻辑运算组
<FG-MEMORY>        # 内存操作组
<FG-CONTROL>       # 控制功能组
<FG-IO>            # 输入输出组
<FG-API>           # 接口约束组 (Formal必须)
```

#### 功能点命名

```markdown
<FC-ADD>           # 加法功能
<FC-FSM-TRANS>     # 状态跳转
<FC-FIFO-PUSH>     # 队列写入
<FC-ARB-GRANT>     # 仲裁授权
```

#### 检测点命名

```markdown
<CK-NORM-*>        # 正常行为
<CK-ERR-*>         # 错误/异常处理
<CK-STABLE-*>      # 稳定性检查 (Frame Condition)
<CK-LEGAL-*>       # 合法性检查 (Sanity Check)
<CK-LIVE-*>        # 活性检查 (Liveness)
```

## 高级形式化检测点模式 (Formal Verification Patterns)

为了确保形式化验证的完备性和有效性，在设计检测点时建议参考以下高级模式：

### 模式 1：数据稳定性与单点修改保证 (Stability & Frame Conditions)

- **目的**: 证明“只有该改的地方改了，其他地方都没动”。这是发现地址译码错误、数组越写、意外覆盖等 Bug 的关键。
- **模式**: 结合条件蕴含与 `$stable`。
- **示例**: `<CK-DATA-STABILITY> (Style: Seq)`：当写入另一地址时，符号化索引 `fv_idx` 观察的 `fv_mon_data` 保持稳定。

### 模式 2：强制可达性与过约束检查 (Reachability & Sanity)

- **目的**: 杜绝 `TRIVIALLY_TRUE`（无效证明）。如果环境约束写得太死（例如 `assume (reset == 1)`），所有属性都会伪通过。
- **强制规则**: 必须为每一个关键状态（Full, Empty, Hit, Error, State_X）定义 Cover 检测点。
- **示例**: `<CK-FULL-REACHABLE> (Style: Cover) 证明 FIFO 能够达到 Full 状态。`

### 模式 3：活性与不饥饿 (Liveness & No Starvation)

- **目的**: 验证设计不会死锁或饥饿（Something Good Eventually Happens）。Formal 工具会寻找无限循环的反例。
- **示例**: `<CK-REQ-EVENTUALLY-GRANT> (Style: Seq) 验证活性：如果 Request 置起且未撤销，Grant 最终必须置起 (s_eventually)。`

### 模式 4：构造正确性 (Construction Correctness)

- **目的**: 验证复杂数据结构（如链表、树、Ring Buffer）的内部指针逻辑一致性。
- **示例**: `<CK-PTR-MATH> (Style: Comb) 验证 FIFO 计数器：cnt == (wr_ptr - rd_ptr) & MASK。`

## 常用结构的典型检测点设计 (Best Practice Patterns)

### 1. 状态机 (FSM)

- `<CK-FSM-ONE-HOT>` (Style: Comb): 验证状态寄存器必须是独热码（针对 One-hot 编码的状态机）。
- `<CK-FSM-VALID-STATE>` (Style: Comb): 验证状态寄存器不会进入未定义的无效编码（针对二进制编码）。
- `<CK-FSM-TRANS-RESET>` (Style: Seq): 验证复位释放后，状态机必须处于 IDLE/RESET 状态。
- `<CK-FSM-DEADLOCK>` (Style: Seq): 验证状态机最终会回到 IDLE 状态（防止死锁）。

### 2. 握手协议 (Valid/Ready)

- `<CK-VALID-STABILITY>` (Style: Seq): 验证 Valid 建立后，在 Ready 之前 Data 和 Control 必须保持稳定（不允许撤回请求）。
- `<CK-HANDSHAKE-X-CHECK>` (Style: Comb): 验证 Valid 和 Ready 信号绝不为 X 态。
- `<CK-DATA-TRANSFER>` (Style: Seq): 证明当 `valid && ready` 发生时，数据被正确采样或传输。

### 3. 仲裁器 (Arbiter)

- `<CK-ARB-MUTEX>` (Style: Comb): 互斥性检查，同一时刻最多只有一个 Grant 有效（One-hot）。
- `<CK-ARB-FAIRNESS>` (Style: Seq): 公平性检查，高优先级请求不能永远饿死低优先级请求。

### 4. 存储/队列 (FIFO/Buffer)

- `<CK-FIFO-OVERFLOW>` (Style: Seq): 安全性检查，当 Full 时写请求必须被阻塞或忽略，且写指针不动。
- `<CK-FIFO-UNDERFLOW>` (Style: Seq): 安全性检查，当 Empty 时读请求无效，读指针不动。
- `<CK-FIFO-ORDERING>` (Style: Seq)：用符号化索引或记分板核对出队数据与对应入队记录，检查顺序及数据完整性。

## 完整示例：同步 FIFO

本例针对一个 16 深度、32 位数据的同步 FIFO；`flush` 优先于普通读写，所有读写在时钟上升沿采样。下列是渲染后的示例，填写时在 YAML 中定义其分组和检测点。

```markdown

# SyncFifo 功能点与检测点描述

## DUT 整体功能描述

> 本文档由 `.formal_records.yaml` 自动生成，请勿手动编辑。
>
> DUT 接口和功能概览见 `02_SyncFifo_basic_info.md`。

---

## 功能分组与检测点

### 1. 验证环境约束 (API)

<FG-API>

#### 输入合法性约束

<FC-INPUT-ASSUME>

**检测点：**
- <CK-API-RST-LEGAL> **(Style: Assume)** 依接口规定从一次有效的低电平复位采样进入正常运行。
- <CK-API-INPUT-KNOWN> **(Style: Assume)** 假设关键控制信号无 X 态：`!$isunknown({push, pop, flush})`。

### 2. 核心控制逻辑

<FG-CONTROL>

#### 标志位逻辑

<FC-FLAGS>

**检测点：**
- <CK-FULL-LOGIC> **(Style: Comb)** 验证 Full 生成逻辑：`full == (cnt == DEPTH)`。
- <CK-EMPTY-LOGIC> **(Style: Comb)** 验证 Empty 生成逻辑：`empty == (cnt == 0)`。

#### 指针与计数器更新

<FC-POINTERS>

**检测点：**
- <CK-CNT-INC> **(Style: Seq)** 非复位、非 flush 且只接受写入时，占用下一拍加一。
- <CK-CNT-DEC> **(Style: Seq)** 非复位、非 flush 且只接受读取时，占用下一拍减一。
- <CK-CNT-STABLE> **(Style: Seq)** 非复位、非 flush 时，实际接受的入队数与出队数相同则占用保持；满空边界分别确定实际接受条件。
- <CK-FLUSH-RESET> **(Style: Seq)** 验证清空：`flush |=> (cnt == 0 && wr_ptr == 0 && rd_ptr == 0)`。

---

### 3. 数据完整性 (Symbolic)

<FG-DATA>

#### 符号化数据一致性

<FC-DATA-PATH>

**检测点：**
- <CK-FIFO-ORDERING> **(Style: Seq)** 记录实际接受的入队顺序；未被 flush 取消的请求出队时，检查对应数据及顺序。
- <CK-MEM-STABILITY> **(Style: Seq)** 非复位、非 flush 时，当实际写地址不等于符号化索引，检查所观察单元的数据保持。

---

### 4. 安全性与异常

<FG-SAFETY>

#### 溢出保护

<FC-OVERFLOW-PROTECT>

**检测点：**
- <CK-NO-OVERFLOW> **(Style: Seq)** 非复位、非 flush 时，满且写请求不被接受则写指针和存储保持。
- <CK-NO-UNDERFLOW> **(Style: Seq)** 非复位、非 flush 时，空且读请求不被接受则读指针保持。

---

### 5. 可达性证明

<FG-COVERAGE>

#### 状态覆盖

<FC-STATE-COVER>

**检测点：**
- <CK-COVER-FULL> **(Style: Cover)** 证明 Full 状态可达。
- <CK-COVER-FLUSH-WHEN-FULL> **(Style: Cover)** 证明在满状态下可以 Flush。
- <CK-COVER-WRAP-AROUND> **(Style: Cover)** 证明指针可以回绕（Wrap around）。

---
```

## 质量检查清单

### 完整性检查

- [ ] 每个功能分组至少包含一个功能点
- [ ] 每个功能点至少包含一个检测点
- [ ] 所有标签格式正确且唯一
- [ ] 功能描述清晰完整

### 一致性检查

- [ ] 命名风格统一
- [ ] 标签放置位置正确
- [ ] 检测点覆盖主要场景
- [ ] 功能点之间无重复或遗漏

### 可测试性检查

- [ ] 每个检测点都可写成对应的 SVA 属性
- [ ] 检测条件明确可判断
- [ ] 边界条件和异常情况已考虑
- [ ] 测试数据可以设计

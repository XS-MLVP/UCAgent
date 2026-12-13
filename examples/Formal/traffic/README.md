

# Farm Control Component 规格说明文档

## 简介

- **设计背景**：`farm_control` 管理农场道路交通灯。`main` 连接 `farm_control`、`hwy_control` 和 `timer`；农场控制器接收高速路使能及定时器结果，并输出灯状态、启动定时器和使能高速路的信号。
- **规格版本**：v1.0（2026-01-30），对应本目录的 `traffic.v`。文件包含多个模块，`traffic` 是样例目录名；本文的验证目标是 `farm_control`。当前运行条件见[示例说明](../README.md)。
- **设计目标**：实现农场道路交通灯的智能控制，根据车辆存在情况和定时约束，实现安全高效的状态转换。

## 术语与缩写

| 缩写 | 全称 | 说明 |
| ---- | ---- | ---- |
| DUT | Design Under Test | 待测试设计 |
| RTL | Register Transfer Level | 寄存器传输级 |

## RTL源文件

- <ref_file>traffic/traffic.v:112-145</ref_file> `farm_control` 模块实现。

## 顶层接口概览

- **模块名称**：`farm_control` 农场道路控制模块
- **端口列表**：

  | 信号名 | 方向 | 位宽/类型 | 复位值 | 描述 |
  | ------ | ---- | -------- | ------ | ---- |
  | clk | input | 1-bit | - | 系统时钟 |
  | reset_n | input | 1-bit | - | 同步复位信号，低电平有效 |
  | car_present | input | 1-bit | - | 车辆检测信号，表示农场道路是否有车辆 (`YES`=1或`NO`=0) |
  | enable_farm | input | 1-bit | - | 农场灯使能信号，由hwy_control模块提供 |
  | short_timer | input | 1-bit | - | 短定时信号，由timer模块提供 |
  | long_timer | input | 1-bit | - | 长定时信号，由timer模块提供 |
  | farm_light | output | [1:0] | RED | 农场道路交通灯状态，编码为`GREEN`(0)、`YELLOW`(1)、`RED`(2) |
  | farm_start_timer | output | 1-bit | 取决于 `enable_farm` | 组合信号，复位将灯状态置 `RED` 后仍受 `enable_farm` 驱动（第 120–122 行） |
  | enable_hwy | output | 1-bit | 0 | 灯状态复位为 `RED` 后为低（第 123 行） |

- **时钟与复位要求**：单一时钟域。`reset_n` 在 `clk` 上升沿为低时，`farm_light` 更新为 `RED`。
- **外部依赖**：依赖上游模块提供时钟、复位、车辆检测、使能信号和定时器信号。

### 内部信号定义

- **内部寄存器**：
  - `farm_light`：reg [1:0]，内部状态寄存器，存储当前农场灯状态

## 功能描述

### 农场灯状态控制

- **概述**：Farm Control模块管理农场道路的交通灯状态，根据车辆检测和定时器信号控制灯的状态转换。
- **执行流程**：
  1. 在有效复位边沿，农场灯设置为 `RED`（第 124–126 行）。
  2. 在非复位状态下，根据当前状态进行转换：
     - 当farm_light为GREEN时：如果car_present等于NO或long_timer有效，则转为YELLOW
     - 当farm_light为YELLOW时：如果short_timer，则转为RED
     - 当farm_light为RED时：如果enable_farm，则转为GREEN
  3. 所有状态转换在时钟上升沿发生 (always @(posedge clk))
- **边界与异常**：确保农场灯状态始终在有效范围内（GREEN、YELLOW、RED）。
- **性能与约束**：状态转换在时钟上升沿发生。

### 定时器控制

- **概述**：根据当前农场灯状态生成定时器控制信号。
- **执行流程**：
  1. farm_start_timer信号由以下条件生成：
     - 当farm_light为GREEN且((car_present == `NO) || long_timer)时
     - 或者当farm_light为RED且enable_farm时
  2. enable_hwy信号在farm_light为YELLOW且short_timer时生成
- **边界与异常**：确保定时器控制逻辑的正确性。

### 内部逻辑实现

- **概述**：根据源代码实现，模块内部使用组合逻辑实现farm_start_timer和enable_hwy信号
- **信号生成**：
  - `farm_start_timer`：当灯为 `GREEN` 且（无车或 `long_timer` 有效），或灯为 `RED` 且 `enable_farm` 有效时置位（第 120–122 行）。
  - `enable_hwy`：当灯为 `YELLOW` 且 `short_timer` 有效时置位（第 123 行）。
- **行为组合**：
  - **正常路径**：根据状态和输入信号正确生成控制信号
  - **边界条件**：复位时强制farm_light为RED状态
  - **采样**：组合输出随当前状态和输入变化；检查在信号稳定后观察，无额外寄存延迟。

### 状态机与时序

- **状态机列表**：
  - `GREEN`：绿灯状态，允许农场道路车辆通行 (`define GREEN 2'd0)
  - `YELLOW`：黄灯状态，警告车辆即将转为红灯 (`define YELLOW 2'd1)
  - `RED`：红灯状态，禁止农场道路车辆通行 (`define RED 2'd2)

- **状态转移条件**：
  - `RED` → `GREEN`：enable_farm有效
  - `GREEN` → `YELLOW`：(car_present == `NO) 或 long_timer有效
  - `YELLOW` → `RED`：short_timer有效

- **时序行为**：
  - 所有状态转换在时钟上升沿（posedge clk）发生
  - 有效复位边沿将 `farm_light` 设为 `RED`（第 124–126 行）。
  - 其余状态转换使用非阻塞赋值（第 129–137 行）；未满足当前状态的转换条件时保持原状态。

### 配置寄存器及存储

无外部配置寄存器。
- **配置流程**：本模块无参数配置；`short_timer` 和 `long_timer` 是运行时输入信号。

### 复位与错误处理

- **复位行为**：`reset_n` 为低时在 `clk` 上升沿复位为 `RED`；复位优先于状态转换。
- **错误检测**：RTL 没有错误输出；用 SVA 检查有效复位后灯状态不会进入未定义编码。
- **自恢复策略**：无自恢复策略，系统依赖外部复位信号恢复。

### 输入输出约束

- **输入约束**：
  - `car_present`：应为有效的车辆检测信号值（`YES`=1或`NO`=0）
  - `enable_farm`：由hwy_control模块提供的使能信号
  - `short_timer`和`long_timer`：由timer模块提供的定时信号
- **输出约束**：
  - `farm_light`：输出必须为有效的交通灯状态（`GREEN`、`YELLOW`或`RED`）
  - `farm_start_timer`：根据内部状态和输入信号计算得出
  - `enable_hwy`：根据内部状态和输入信号计算得出

### 功耗、时钟与电源管理（如适用）

- **功耗模式**：无功耗管理模式，持续运行
- **时钟门控**：无时钟门控
- **电源域**：单电源域

### 参数化与可配置特性

无参数化特性。

- **编译宏**：源文件定义了 `SVA_ON`；对应代码块内的断言目前被注释，验证需提供自己的属性。

## 验证需求与覆盖建议

- **功能覆盖点**：需要验证农场灯状态转换逻辑、定时器控制信号生成、复位行为。
- **约束与假设**：从合法复位和真实的外部接口假设出发；`farm_light` 只取 `GREEN`、`YELLOW`、`RED` 是要检查的输出性质。
- **复位边界**：请检查 `farm_start_timer` 在复位边沿后是否须恒为 `0`。如果规格要求它为 `0`，保留 `enable_farm` 同时置位的检查；RTL 不会单独屏蔽该输出。
- **测试接口**：需要驱动接口控制输入信号（clk、reset_n、car_present、enable_farm、定时器信号）和监视接口观察输出信号（farm_light、farm_start_timer、enable_hwy）。

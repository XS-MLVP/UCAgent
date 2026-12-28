
## GenCov 功能覆盖示例

该示例演示如何将 IFU 的 HVP 测试点转换为可实现的功能覆盖率逻辑，并进行一致性检查。

### 目录结构

- `IFU/`：示例输入材料（hvp/rtl/doc/chisel）。
- `GenCov/`：配置模板、一致性检查脚本与覆盖骨架。
- `Makefile`：示例启动入口。

从仓库根目录按 [GenCov 使用说明](GenCov/USAGE.md) 准备独立工作区，再选择 API 或 MCP 入口。该示例通过自定义工作流生成 SystemVerilog 覆盖代码并核对 HVP 标签。

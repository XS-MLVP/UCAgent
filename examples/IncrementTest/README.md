
## 用 ToffeeUT 验证 Adder 的变更

使用两份独立工作区对比原版和新版。两次验证都用 Picker/Verilator 构建，运行证据保存在各自的 `ut_project/results/`。先按[安装指南](../../docs/content/01_start/00_installation.md)准备工具和模型后端，然后在本目录运行：

```bash
make baseline
make prepare
make verify
```

先完成原版验证。`make prepare` 将 `Adder_new.v` 和 `Adder_new_README.md` 放入新工作区，`make verify` 按新版规格验证；继续新版任务时再次运行 `make verify`。`BASELINE` 和 `WORKSPACE` 可指定两份独立的目录，`BACKEND` 可选择已配置的后端。

用 `RunToffee` 定向检查位宽边界、有符号运算和未改动的无符号路径，再按阶段要求跑全量。比较相同刺激和种子下的结果，并分别核对两次运行的回执、用例和判据。

### RTL 变更

1. 修复位宽问题：`sum` 输出为 `[WIDTH-1:0]`（与 `WIDTH` 一致）。
2. 增加有符号加法：新增输入 `signed_mode`。

   - `signed_mode === 1'b1`：按有符号数相加（对 `a/b` 做符号扩展）。
   - 其他情况：按无符号数相加（包含 `signed_mode` 为 `0/1`）。
   - `cin` 始终按 0/1 零扩展参与运算，避免 signed 语境下的歧义。

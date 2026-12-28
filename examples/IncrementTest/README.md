
## 用单元测试验证 Adder 的变更

使用两份独立工作区对比原版和新版。两次验证都用 Picker/Verilator 构建，运行证据保存在各自的 `ut_project/results/`。先按[安装指南](../../docs/content/01_start/00_installation.md)准备工具和模型后端，然后在本目录运行：

```bash
make baseline
make prepare
make verify
```

`make baseline` 在默认管理根 `workspace/increment-test/` 下分配一个编号任务，准备并启动原版验证。目录名包含 `task-N@Adder@toffee-ut@ut@baseline`。若已准备好基线，运行 `make resume_baseline` 续跑。完成后退出 TUI，再运行 `make prepare`，用 `Adder_new.v` 和 `Adder_new_README.md` 准备名为 `changed` 的编号任务。`make verify` 启动或续跑新版验证。可用 `PROJECT_ROOT` 选择另一个管理根。

两次准备均要求新的任务名。可通过 `BASELINE_NAME` 和 `CHANGED_NAME` 修改默认名称。续跑会先核对相应版本的 RTL 和 README，保留已有结果。

停止任务并备份结果后，在仓库根目录按每个目录名中的任务 ID 分别执行 `make clean_task-N WORKSPACE=workspace/increment-test`。清理基线和修改版时使用各自的序号。自定义管理根时，将 `WORKSPACE` 设置为对应的 `PROJECT_ROOT`。

`BACKEND` 默认 `opencode`，可替换为已配置的后端。

用 `RunToffee` 定向检查位宽边界、有符号运算和未改动的无符号路径，再按阶段要求跑全量。[共同配置](toffee_ut.yaml)固定测试种子为 `19`。比较同一刺激下的无符号结果，并分别核对两份工作区的回执、用例和判据。

### RTL 变更

1. 修复位宽问题：`sum` 输出为 `[WIDTH-1:0]`（与 `WIDTH` 一致）。
2. 增加有符号加法：新增输入 `signed_mode`。

   - `signed_mode === 1'b1`：按有符号数相加（对 `a/b` 做符号扩展）。
   - 其他情况：按无符号数相加（包括四态仿真中的 `0`、`X` 和 `Z`）。
   - `cin` 始终按 0/1 零扩展参与运算，避免 signed 语境下的歧义。

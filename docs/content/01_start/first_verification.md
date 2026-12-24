
# 用 Global 第一次验证 Adder

这次练习带你走完一次 UCAgent 任务：在 **Global** 对话框提交请求，找到正在执行的阶段，最后打开报告核对结果。你只需要准备下面两个文件，测试由 AI 编写并运行。

示例使用内置的 **ToffeeUT** 单元验证应用，模型通过 OpenCode 接入。我们给它一段有意写错的电路代码（Adder）和一份独立的需求说明，看看它能否找出问题。

先完成[安装与环境自检](00_installation.md)，确认 OpenCode 能对话、`toffee-ut` 可用、Picker 和 Verilator 已就绪。保持虚拟环境激活，在终端新建一个空的练习目录。若目录已存在，换一个新名字：

```bash
mkdir ~/ucagent-adder
cd ~/ucagent-adder
```

## 1. 准备两个输入文件 {#adder-input}

把下面两段命令分别完整复制到终端。`Adder/Adder.v` 描述电路，`a`、`b` 是两个加数，`cin` 是输入进位；输出 `sum` 是和，`cout` 是进位。练习故意让 `sum` 少一位，先保留它，看看测试会发现什么。

```bash
mkdir Adder
cat > Adder/Adder.v <<'RTL'
module Adder #(parameter WIDTH = 64) (
    input  [WIDTH-1:0] a, b,
    input              cin,
    output [WIDTH-2:0] sum,
    output             cout
);
    assign {cout, sum} = a + b + cin;
endmodule
RTL
```

把预期行为单独写进 `Adder/README.md`：

```bash
cat > Adder/README.md <<'SPEC'
验证 64 位无符号组合加法器 Adder，无时钟和复位，组合逻辑稳定后采样。
a、b 各 64 位，cin 为 1 位。计算完整的 a + b + cin，不能丢失结果位。
sum 应为低 64 位，cout 应为第 65 位进位。
验证零值、普通加法、进位输入、仅第 63 位为 1、最大值加 1 和随机输入。
SPEC
ls Adder
```

确认能看到 `Adder.v` 和 `README.md`。接下来的启动目录是包含 `Adder/` 的目录。

## 2. 启动 Global，提交任务

```bash
ucagent global --backend opencode --tui --log
```

顶部显示 `Global · Idle`、右侧任务树为空时，Global 正在等你输入。可以输入 `/help` 看操作提示。在底部输入框键入下面这句话，按 **Enter** 提交：

> 对 Adder 进行 ToffeeUT 验证，检查最高位和进位。

![Global 初始界面：右侧为 Agents 树，底部为按回车提交前的 Adder 请求](global-adder.png)

如果被问到源码位置，指定启动目录下的 `Adder/`，顶层为 `Adder`，需求在 `Adder/README.md`。Global 会把输入复制到 `workspace/` 下的独立任务目录，原始文件仍在 `Adder/`。

## 3. 找到正在执行的阶段

在右侧 **Agents** 树中选中负责验证 Adder 的 Super。也可以输入 `/agents` 查看列表，再用 `/open task-1` 打开任务。把 `task-1` 换成实际任务编号，也就是目录名中第一个 `@` 前的部分。

下图左上角的 **Mission** 显示 `Super · task-1@Adder@toffee-ut@ut`。在磁盘上，这个任务的目录是 `workspace/task-1@Adder@toffee-ut@ut/`。当前阶段是「盘点输入并约定验证范围」。右侧 **Message** 显示任务要求，下方 **Console** 显示运行日志。

![Adder 的 Super 任务页：Mission 显示完整目录名和当前阶段，右侧是 Message，下方是 Console](global-super-adder.png)

按 **Esc** 回到 Global，**等待任务结果通知**（顶部的 `Idle` 只是表示 Global 空闲、可以继续发消息）。如果遇到以下情况：

- 任务树仍为空：问 Global “请检查能否找到 Adder 和 ToffeeUT 主工作流，先不要启动新任务。” 如果模型没有回复，先看[运行排障](../02_usage/14_troubleshooting.md)。
- 任务等待人工回复：打开 Super，按提示补充信息或完成审核。需要暂停或下次继续时，保留项目目录和任务编号，按[任务生命周期](../02_usage/00_lifecycle.md)操作。

## 4. 用一条用例核对报告 {#read-delivery}

先在 **Global 的对话框**里提问，把 `task-1` 换成实际任务编号：

> 请查 task-1，列出 task_id、client_id、task_outcome 和 evidence_status。若已交付，请用 ReadAgentArtifact 读取已验收的报告，给出仿真运行 ID、最高位测试的完整用例名、输入、预期值、实测值和报告路径。若尚未交付，请说明卡在哪一步。

确认 `task_outcome=succeeded` 且 `evidence_status=accepted` 后再读交付报告。若还在运行或等待审核，回到第 3 步。若执行已结束但未通过验收，先[检查这次执行的诊断](../02_usage/14_troubleshooting.md)。**工作流验收通过，电路仍可能有错误。**

**先读报告。** 在 Global 返回的 `ut_project/docs/Report.md` 中，核对 **本轮运行** 和 **逐例运行详情**。`task_id` 标识任务，`client_id` 区分这项任务的不同执行，`run` 指向本次交付所引用的仿真。

**可选：在终端复核原件。** 保留 Global 窗口，另开终端。将 `task-1` 和 `CLIENT_ID` 换成上面查到的 `task_id` 和 `client_id`，按需修改 `cd` 的目录。脚本从默认项目的验收快照读取文件，核对回执、文件摘要和仿真轮次，再列出未通过的用例：

```bash
cd ~/ucagent-adder || exit 1
python3 - task-1 CLIENT_ID <<'PY'
import hashlib, json, sys
from pathlib import Path

task, client = sys.argv[1:]
root = Path('workspace/.ucagent/master_db/task_history') / task / client / 'accepted'
accepted = json.loads((root / 'receipt.json').read_text())
if (accepted['task_id'], accepted['client_id'], accepted['status']) != (task, client, 'succeeded'):
    sys.exit('Wrong execution or status')
digests = {a['path']: a['sha256'] for a in accepted['artifacts']}

def verified(path):
    key = path.relative_to(root).as_posix()
    if hashlib.sha256(path.read_bytes()).hexdigest() != digests.get(key):
        sys.exit(f'Not in receipt or changed: {key}')
    return path

project = root / 'ut_project'
summary = json.loads(verified(project / 'docs/delivery-summary.json').read_text())
run = project / summary['run']
receipt = json.loads(verified(run / 'receipt.json').read_text())
if receipt['run'] != summary['run'] or not receipt['full_selection']:
    sys.exit('Expected a matching full run')
print('Run:', receipt['run'], 'Full selection:', receipt['full_selection'])
print('Delivery:', summary['status'], 'Tests:', summary['tests'])
print('Report:', verified(project / 'docs/Report.md').resolve())
if (run / 'coverage.html').is_file():
    print(verified(run / 'coverage.html').resolve().as_uri())
for node, case in json.loads(verified(run / 'cases.json').read_text())['cases'].items():
    if case['status'] != 'PASS':
        print(case['status'], node)
PY
```

用编辑器打开 **Report** 后的文件，核对 **本轮运行**，再从 **逐例运行详情** 找到同名用例。如果打印了 `file:` 地址，也可以在浏览器打开，点击 **Test results** 下的失败用例查看 **Checks**。若找不到文件，先核对启动路径、任务编号和交付状态，别用其他轮次代替。

核对只置最高位的输入：`a = 2^63 = 9223372036854775808`，`b = cin = 0`。预期 `(sum, cout)` 为 `(9223372036854775808, 0)`。如果实测为 `(0, 1)`，数一下 `sum` 的位数：`[WIDTH-2:0]` 只有 63 位，最高位落到了 `cout` 上。

若未找到该测试，请 Global 补测这个边界。补测可能创建新任务或新执行。重新查询任务和执行 ID，等新结果通过验收后再按本节核对新的 `run`。

**完成标志**：你能指出本次运行、完整用例 ID、预期与实际输出，并说明报告还有哪些未验证范围。示例 RTL 故意有缺陷；具体用例数由本次验证计划决定。

输入 `/quit` 离开视图，Global 和子任务继续运行。要关闭 Global 控制器，在本地 Global 首页输入 `/shutdown`。接下来可以[核对交付范围](06_summary.md)，或[换成自己的 DUT](02_normal_mode.md)。

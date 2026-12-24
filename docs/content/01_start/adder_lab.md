
# 读懂 Adder 仿真报告：从覆盖率追到失败用例

这里用仓库预先写好的四个 Adder 用例说明怎样阅读 Toffee 的 `coverage.html`。可以直接对照截图，也可以用页末的脚本[检查本机仿真环境](#reproduce-report)。要让 UCAgent 根据需求设计测试并交付验证报告，请从[连接模型](00_installation.md#3-配置模型后端)和 [Global 验证教程](first_verification.md)开始。

## 1. 对比通过率与功能覆盖率

在 **Overview** 对比左侧 **Test results** 与中间的 **Functional coverage**：四种激励都命中了，只有两种算对了。**Passing-only coverage** 只计通过的测试，这里是 50%。右侧 RTL 覆盖统计的是另一组指标。

![Toffee 2.5.0 报告总览：2 PASS、2 FAIL，功能覆盖率 100%，通过用例覆盖率 50%](adder-overview.png)

## 2. 点开一次失败

在 **Test results** 下点击参数为 `[9223372036854775808-0-0]` 的失败链接。对照 **Checks** 中的 `M-bit63`：元组按 `(sum, cout)` 排列。`9223372036854775808` 就是 `2^63`。

![M-bit63 比较详情：预期 (9223372036854775808, 0)，实测 (0, 1)，命中 bit63](adder-bit63.png)

返回 **Overview**，点开另一条 FAIL，独立核对 `M-carry`。这轮的四组结果如下：

| 输入 `(a, b, cin)` | 预期 `(sum, cout)` | 实测 | 结论 |
| --- | --- | --- | --- |
| `(100, 200, 0)` | `(300, 0)` | `(300, 0)` | PASS |
| `(100, 200, 1)` | `(301, 0)` | `(301, 0)` | PASS |
| `(2^63, 0, 0)` | `(2^63, 0)` | `(0, 1)` | FAIL |
| `(2^64 - 1, 0, 1)` | `(0, 1)` | `(0, 0)` | FAIL |

## 3. 用波形区分两个边界 {#boundaries}

预期值怎么算？`examples/ToffeeUT/adder_cases.py` 用 Python 算完整的 `a + b + cin`，取低 64 位作为 `sum`，右移 64 位得到 `cout`。测试等组合逻辑稳定后读取输出。**不能把预期值也截成 RTL 当前的位宽**，否则可能漏掉缺陷。

本轮用 [WaveInfo](../04_case/toffee_ut/waveforms.md) 分别读取两条失败节点的录制。`TOP.Adder_top` 下的 `sum` 实际只有 63 位。两份录制的时间范围均为 0 到 1，在窗口 `[0, 2)` 的时刻 1 读到：

- `M-bit63`：只有 `a[63]` 为 1，`b = cin = 0`。`sum` 全为 0，`cout = 1`。输入还没有溢出，最高位却出现在了进位端。
- `M-carry`：`a` 的 64 位全为 1，`b = 0`、`cin = 1`。`sum` 全为 0，`cout = 0`。这次确实发生了溢出，进位端却没有置位。

对照 `examples/Adder/Adder.v`：`WIDTH = 64` 时，`[WIDTH-2:0]` 只给 `sum` 留了 63 位，所以 `{cout, sum}` 把第 63 位分给 `cout`，而真正的第 64 位进位被截断。复查自己的运行时，从 `cases.json` 取完整用例名，再查各自的信号和时间范围。

## 可选：复现报告，检查仿真环境 {#reproduce-report}

`examples.ToffeeUT.run` 是仓库自带的回归脚本，只负责构建电路并跑现成用例，不调用大模型。它能跑通，只说明本机能正常编译和仿真这个示例；要验证 UCAgent 是否连上了模型，还得另外测试工作流。

按[源码安装](00_installation.md#路径-b源码安装)安装当前检出版本，完成[仿真工具准备](00_installation.md#4-rtl-构建与仿真)，在仓库根目录执行。`adder-lab` 必须是尚不存在的目录；再次实验时换一个新名字。

```bash
status=0
python -m examples.ToffeeUT.run Adder --workspace adder-lab > adder-lab.json || status=$?
test "$status" -eq 1 && cat adder-lab.json
```

这里**预期退出码是 1**（因为示例 RTL 故意少写了一位）。在末尾打印的 JSON 里确认 `ok: true`、`full_selection: true`，以及 `tests` 中 `PASS: 2`、`FAIL: 2`——`ok` 表示脚本顺利跑完了，`tests` 才是用例结果。如果退出码为 1 却没有这四条结果，按[构建与运行排障](../02_usage/14_troubleshooting.md)排查第一条报错。

在同一个终端执行下面的命令。脚本使用本次返回的 `project_dir` 和 `run`，即使做过单节点重放，也能定位这次完整运行的报告和四个节点。

```bash
python - <<'PY'
import json
from pathlib import Path

result = json.loads(Path('adder-lab.json').read_text())
assert result['ok'] is True and result['full_selection'] is True
assert result['tests'] == {'PASS': 2, 'FAIL': 2}
run = Path(result['project_dir']) / result['run']
assert (run / 'coverage.html').is_file()
cases = json.loads((run / 'cases.json').read_text())['cases']
assert len(cases) == 4
assert {node for node, case in cases.items() if case['status'] == 'FAIL'} == {
    'tests/test_adder.py::test_addition[9223372036854775808-0-0]',
    'tests/test_adder.py::test_addition[18446744073709551615-0-1]',
}
print(run, (run / 'coverage.html').resolve().as_uri())
for node, case in cases.items():
    print(case['status'], node)
PY
```

在浏览器打开打印的 `file:` 地址，按上面的步骤核对两个失败。要核对一次完整验证的交付范围和正式缺陷记录，见[结果与交付](06_summary.md)。

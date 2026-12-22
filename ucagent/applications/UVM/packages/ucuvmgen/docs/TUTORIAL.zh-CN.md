# 从零构建 Adder 验证环境

[English](TUTORIAL.md)

以仓库里的 32 位组合 Adder 为例，从一个只有 RTL 和测试计划的目录开始，依次生成并填写 VIP、连接 DUT、实现检查和覆盖率，最后用 VCS 运行两个测试。教程复用 [Adder 示例](../examples/adder/README.md) 中的参考实现填充，每一步都能看到生成器创建了什么，以及要填的文件在哪里。

先按[安装与依赖](../README.zh-CN.md#安装与依赖)准备 Python 环境，再从 `ucuvmgen` 包目录依次执行以下命令。各步共用同一个 shell。

## 1. 准备 RTL 和测试计划

```bash
example="$PWD/examples/adder"
mkdir -p "$PWD/output"
project="$(mktemp -d "$PWD/output/adder-from-scratch-XXXXXX")"
cp -R "$example/rtl" "$project/rtl"
cp "$example/testplan.yaml" "$project/testplan.yaml"
printf 'Project: %s\n' "$project"
```

`rtl/adder.f` 指向 `Adder.v`。DUT 的输入是 `a` 和 `b`，输出 `sum` 是数学和的低 32 位。计划里有两个用例 `adder_smoke` 和 `wrap_to_zero`，覆盖组 `addition_cg` 用三个 bin 区分数学和低于、等于和高于 `2^32` 的情况。

## 2. 创建并填写 VIP

```bash
vip="$project/vip/adder_vip"
ucuvmgen vip init adder --sequence add -o "$vip"
```

此时已经有 `vip.yaml`、待填文件和 `$vip/preview/` 下的 Agent 骨架。Adder 的 VIP 在五个文件里定义行为。

| 填充文件 | 写什么 |
| --- | --- |
| `adder_if_declarations.svh` | 三个 32 位信号和用于仿真同步的 `sample_done` 事件 |
| `adder_txn_definition.svh` | 事务中的两个操作数和采样结果 |
| `adder_drive_trans.svh` | 给 `a`、`b` 赋值，等输出稳定，再触发 `sample_done` |
| `adder_collect_trans.svh` | 等待事件后读取 `a`、`b`、`sum`，发布观察事务 |
| `sequences/adder_add_seq.svh` | 从 Sequence 的参数构造并发送一笔加法事务 |

复制参考填充，再把 `vip.yaml` 的 `interface.drives` 设为 `[a, b]`。这两个信号由 VIP 驱动，`sum` 从 DUT 采样。

```bash
cp -R "$example/vip/adder_vip/fills/." "$vip/fills/"
python - "$vip/vip.yaml" <<'PY'
from pathlib import Path
import sys
import yaml

path = Path(sys.argv[1])
vip = yaml.safe_load(path.read_text())
vip["interface"]["drives"] = ["a", "b"]
path.write_text(yaml.safe_dump(vip, sort_keys=False, allow_unicode=True))
PY
ucuvmgen vip generate "$vip/vip.yaml"
```

现在可以在 `$vip/generated/` 查看接口、事务和 Agent package。后面组装 Testbench 时，生成器会直接读取 `vip.yaml`。

## 3. 初始化 Testbench 并接 DUT

```bash
bench="$project/testbench.yaml"
ucuvmgen testbench init adder -o "$project"
ucuvmgen testbench agent -a "$bench" agent \
  --spec vip/adder_vip/vip.yaml --mode active
```

`agent` 是这个 VIP 在 Env 中的实例名。映射使用 `<实例名>.<接口信号>` 作为键，使用 DUT 端口作为值。下面的脚本只补齐初始化时留下的 `tb.dut`，保留前一步登记的 Agent。

```bash
python - "$bench" <<'PY'
from pathlib import Path
import sys
import yaml

path = Path(sys.argv[1])
testbench = yaml.safe_load(path.read_text())
testbench["tb"]["dut"] = {
    "module": "Adder",
    "filelist": "rtl/adder.f",
    "ports": {
        "agent.a": "a",
        "agent.b": "b",
        "agent.sum": "sum",
    },
}
path.write_text(yaml.safe_dump(testbench, sort_keys=False, allow_unicode=True))
PY
```

`filelist` 和 Agent 的 `spec` 都相对于 `testbench.yaml`。这个组合 DUT 通过 VIP 的 `sample_done` 事件同步采样，事件留在接口内部。完整字段见 [YAML 格式说明](YAML.zh-CN.md#testbenchyaml)。

## 4. 登记覆盖率和测试，填写 Env 实现

```bash
ucuvmgen testbench coverage -s "$bench" --testplan "$project/testplan.yaml"
ucuvmgen testbench tests -s "$bench" --testplan "$project/testplan.yaml"
```

两条命令分别更新 `env.coverage.groups` 和 `tests`，并按计划创建缺失的填充文件。Scoreboard 的路径已经由 `testbench init` 登记。

```bash
cp "$example/fills/scoreboard_checks.svh" "$project/fills/scoreboard_checks.svh"
cp "$example/fills/coverage/addition_cg.svh" "$project/fills/coverage/"
cp -R "$example/fills/tests/." "$project/fills/tests/"
```

Scoreboard 在 `write_agent()` 中根据观察到的操作数计算期望值，和 Monitor 读到的 `sum` 比较。Coverage 用同一事务的两个操作数计算 33 位数学和。两个 Test 的 Virtual Sequence 通过 `p_sequencer.agent_seqr` 启动 VIP 的 `adder_add_seq`，分别覆盖单次回绕和普通、边界、回绕三笔加法。

## 5. 一次生成完整验证环境

```bash
ucuvmgen testbench generate "$bench" --testplan "$project/testplan.yaml"
```

完整源码位于 `$project/generated/`，各 fill 的插入位置可以在 `$project/preview/` 查看。

| 路径 | 内容 |
| --- | --- |
| `agents/adder_agent/` | 用于当前 Testbench 的 VIP 源码 |
| `env/` | Env、Virtual Sequencer、Scoreboard 和 Coverage |
| `tb_top.sv` | DUT、VIP 接口实例、端口连线和 Config DB 注册 |
| `rtl.f` | 指向项目的 DUT RTL 清单 |
| `tests/` | Virtual Sequence 基类、两个 case 和 Test package |

日常修改写到 `testbench.yaml`、`vip.yaml` 或对应填充文件。修改计划中的组 ID 或 case ID 时，先重跑对应的登记命令，再执行 `testbench generate`。

## 6. 编译并运行两个用例

在已配置好 VCS 的终端编译生成的测试平台。以下 Python 命令会定位 `ucuvmgen` 随包提供的 UVM 1.2 和基类。

```bash
uc_uvm="$(python -c 'from ucuvmgen.resources import uvm_home; print(uvm_home())')"
base_dir="$(python -c 'from ucuvmgen.resources import base_source_root; print(base_source_root())')"
agent_base="$base_dir/agent"
env_base="$base_dir/env"

(
  cd "$project/generated"
  adder_agent=agents/adder_agent
  vcs -full64 -sverilog -timescale=1ns/1ps -top tb_top \
    "+incdir+$uc_uvm/src" "+incdir+$agent_base" "+incdir+$env_base" \
    "+incdir+$adder_agent" "+incdir+$project" +incdir+. \
    "$uc_uvm/src/uvm_pkg.sv" "$agent_base/uc_agent_base_pkg.sv" "$env_base/uc_env_base_pkg.sv" \
    "$adder_agent/adder_if.sv" "$adder_agent/adder_txn_pkg.sv" "$adder_agent/sequence/adder_seq_pkg.sv" \
    "$adder_agent/adder_agent_pkg.sv" env/adder_env_pkg.sv \
    -f rtl.f tests/adder_test_pkg.sv tb_top.sv \
    -CFLAGS -DVCS "$uc_uvm/src/dpi/uvm_dpi.cc" -l compile.log
  ./simv -no_save +UVM_TESTNAME=wrap_to_zero_test -l wrap_to_zero.log
  ./simv -no_save +UVM_TESTNAME=adder_smoke_test -l adder_smoke.log
)
```

两个用例的 `UVM_ERROR` 和 `UVM_FATAL` 计数预期均为零。编译和仿真日志保存在 `$project/generated/`。

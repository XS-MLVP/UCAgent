# ucuvmgen Adder 示例

示例提供一套可直接生成的 32 位组合 Adder 验证环境，包括 RTL、VIP、验证计划及 SystemVerilog 填充。编辑 YAML 或填充文件后可重新生成。 [从零构建教程](../../docs/TUTORIAL.zh-CN.md) · [YAML 格式说明](../../docs/YAML.zh-CN.md)

| 输入 | 内容 |
| --- | --- |
| [vip/adder_vip/](vip/adder_vip/README.md) | VIP 描述、接口、事务、Driver、Monitor 和 `add` Sequence |
| [testbench.yaml](testbench.yaml) | DUT 连线、Agent 实例和 fill 路径 |
| [testplan.yaml](testplan.yaml) | DUT 行为、用例和功能覆盖计划 |
| [fills/](fills/) | Scoreboard、覆盖率实现、测试激励和项目共用的 Sequence |
| [rtl/adder.f](rtl/adder.f) | RTL 清单，以清单所在目录为基准引用 `Adder.v` |

## 刷新预览并生成源码

按[安装与依赖](../../README.zh-CN.md#安装与依赖)准备环境，在 `ucuvmgen` 包目录执行以下命令。示例已登记覆盖组和用例，可刷新预览后直接生成源码。

```bash
mkdir -p "$PWD/output"
project="$(mktemp -d "$PWD/output/adder-example-XXXXXX")"
cp -R examples/adder/. "$project/"
bench="$project/testbench.yaml"
plan="$project/testplan.yaml"

ucuvmgen testbench preview "$bench" --testplan "$plan"
ucuvmgen testbench check "$bench" --testplan "$plan"
ucuvmgen testbench generate "$bench" --testplan "$plan"
printf 'Example project: %s\n' "$project"
```

| 目录 | 用途 |
| --- | --- |
| `preview/` | 查看组件结构、fill 插入位置，以及计划中的覆盖组和用例说明 |
| `generated/` | 用于编译的完整 SV 源码，包含 `tb_top.sv`、`rtl.f`、`agents/`、`env/` 和 `tests/` |

增删覆盖组或用例后，分别用 `testbench coverage -s` 或 `testbench tests -s` 同步登记。修改实现后用 `testbench generate` 更新完整源码。

## 环境如何接起来

- `tb_top.sv` 实例化 `Adder` 和 `adder_if agent_bus`。`testbench.yaml` 中的 `agent.a: a`、`agent.b: b` 和 `agent.sum: sum` 将接口端点映射到 DUT 端口。VIP 驱动 `a` 和 `b`，并采样 `sum`。
- Monitor 等待接口内部的 `sample_done` 事件，再发布操作数和结果。Scoreboard 在 `write_agent()` 中计算期望值，检查实际的 32 位结果。 [Scoreboard fill](fills/scoreboard_checks.svh)
- Coverage 从 `observed.agent_item` 取出两个操作数，计算 33 位数学和，再采样低于、等于和高于 `2^32` 的三个 bin。 [Coverage fill](fills/coverage/addition_cg.svh)
- 每个 Test 创建 Env，并在 `env.vseqr` 上启动自己的 Virtual Sequence。两个用例都通过 `p_sequencer.agent_seqr` 启动 VIP 的 `adder_add_seq`。 [回绕用例](fills/tests/wrap_to_zero_body.svh) · [冒烟用例](fills/tests/adder_smoke_body.svh)

## 使用 VCS 运行两条用例

在已配置 VCS 的同一个 shell 中执行。编译使用 `ucuvmgen` 随包提供的 UVM 1.2 和 UnityChip 基类。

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
  ./simv -no_save +UVM_TESTNAME=wrap_to_zero_test -cm_dir wrap_to_zero_test.vdb -l wrap_to_zero.log
  ./simv -no_save +UVM_TESTNAME=adder_smoke_test -cm_dir adder_smoke_test.vdb -l adder_smoke.log
  urg -dir adder_smoke_test.vdb -format text -report adder_smoke_test-urg
)
```

`wrap_to_zero` 命中 `at_limit`。`adder_smoke` 覆盖 `below_limit`、`at_limit` 和 `above_limit`，各 bin 的命中次数可以在 `$project/generated/adder_smoke_test-urg/grpinfo.txt` 查看。

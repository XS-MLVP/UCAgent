
# 波形工具与查看器

要从一条失败用例查到信号值，先看[按用例查看波形](../04_case/toffee_ut/waveforms.md)。本页列出 `WaveInfo` 的查询参数、读取器依赖和 Web 查看器配置。

## WaveInfo 查询参数 {#query}

`RunToffee` 默认尝试为已登记、支持录制的原生 DUT 采集波形，发布到工程的 `results/<run-id>/waveforms/`（工程目录默认为 `ut_project/`）。每条用例的 fixture 在推进仿真前调用 `toffee_register_dut(dut)`，最后调用 `Finish()`。需要补采时，向 `RunToffee` 传入精确节点作为 `targets`，并设 `waveforms: true`。

| 参数 | 取值和约束 |
| --- | --- |
| `test_case_name` | `cases.json` 中的完整 pytest 节点 ID，保留参数化后缀。 |
| `run`、`waveform` | 默认读取仍适用的定向或全量运行。用 `results/<run-id>` 指定输入仍有效的归档。有多份候选时用工程相对路径选择录制。 |
| `signal_query`、`signal_offset`、`signal_limit` | 按点分路径、`*`、`**`、`{a,b}` 或 `/regex/` 筛选信号并分页。 |
| `signal_groups` | 从 `signals` 选精确路径。`inputs`、`outputs` 各至少一个信号，组合电路的 `clocks` 可为空，`internal` 可省略。各组共用最多 32 个信号，路径不重复。 |
| `begin_time`、`end_time` | 以目录结果为 `catalog`，左闭右开窗口须满足 `catalog.begin_time <= begin_time < end_time <= catalog.end_time + 1`。 |

`timeline` 记录窗口起点及之后的信号变化，最多包含 512 个时间点；同一时刻的变化会合并在该行的 `values` 中，并保留 X/Z 值。如果同一用例中同一个包的多个 DUT 实例无法唯一归属，请保留原始失败，调整 fixture 使每条用例仅使用该包的一个独立实例后再定向补采。

`WaveInfo` 只读取已绑定到用例的录制文件，不会重启仿真；Bug 证据格式与复核要求由 `guide_doc/ut_waveform.md` 和 `guide_doc/ut_results.md` 定义。对于 DesignWithPPA，当定向 RTL 检查返回 `rtl_debug.waveform` 时，将该工作区相对路径传给 `InspectDesignWaveform` 的必填参数 `waveform` 即可，其余信号目录与时间窗参数相同，但不要传 `test_case_name` 或 `run`。

- **读取信号声明**：在目录查询中加上 `signal_metadata=true` 可返回声明范围、方向、类型和枚举；按实际 HDL 索引查询单 bit 或范围时，会保留升序、负索引和数组维度。
- **定位候选时刻**：长录制可先传 `events: [{signal: TOP.out_valid, event: rising}]`，或 `cycle: {clock_signal: TOP.clk, logged_cycle: 11, cycle_tolerance: 1}`（两者同时给出时只匹配同一时刻的变化），核对事务后再取精确窗口作为证据。
- **逐拍联合条件检索（`cycle_search`）**：按时钟边沿（`clock_signal`、`clock_edge` 为 `rising`/`falling`、`sample_phase` 为 `pre_edge`/`post_edge`、`cycle_origin`、`[start_cycle, end_cycle)`）检索同一采样点的四态联合条件 `where`（`all`/`any` 最多嵌套 4 层、共 16 个原子条件，支持 `equals`/`not_equals`/`signal_eq`/`signal_neq`/`has_xz`/`known`）。`match_mode` 对齐 `toffee.ConditionMode`（`each_sample` 默认每拍命中、`enter` 仅假→真首次进入、`change` 真假切换并附带 `matched`，后两者须提供 `where`），单页 `limit` 最多 100，按 `next_start_cycle` 连续分页（自动预读前一拍状态保证跨页衔接）。该参数与 `events`、`cycle`、显式时间窗及 `statistics` 互斥，结果标记 `confirmed: false`，正式取证仍需另查明确窗口。
- **双波形对齐差分（`WaveDiff`）**：只读对比 `baseline` 与 `target` 两份运行绑定录制。按对齐时钟周期（`clock_signal`、异名时钟时填 `target_clock_signal`、`cycle_origin_baseline`/`cycle_origin_target`、`sample_phase`）比较最多 32 个等宽信号或 `{baseline, target}` 配对，支持 `ignore_signals`（仅跳过差异判定、仍保留在快照中，不可忽略全部信号）、`context_cycles`（默认 2、最大 8）及 `max_divergences`（默认 16、最大 64）。返回 `diverged`（含 `first_divergence`、`context_window` 与 `next_start_cycle`）、`identical` 或 `length_mismatch`；结果标记 `confirmed: false`。
- **引用与缓存**：窗口查询指定 `at_time` 后，`WaveInfo` 会返回任务内的 `observation_id`。`UTProject(action="export_case")` 可据此展开草稿中的 `observation_id` 和 `analysis` 并在重新核对原件后发布完整证据；`ReviewUTCase` 的 `replay_wave` 与 `record_reproduction` 使用独立的复跑引用。每个引用表最多保留最近 128 项，重启或引用过期后需重新查询；静态文件与离线命令始终需要完整证据。

## 解码器和浏览器查看

在 UCAgent 工作区文件浏览器中点击录制文件的 **Wave**。从 `WaveInfo` 返回值定位时，将工程目录加到工程相对的 `waveform` 路径前，例如 `ut_project/results/<run-id>/waveforms/main/dut-0.fst`。浏览器查看使用框架的波形元数据，与 `WaveInfo` 的用例和运行校验相互独立。

| 录制 | `WaveInfo` 读取依赖 | 浏览器入口 |
| --- | --- | --- |
| FST / VCD | 默认 `pywellen>=0.25.7,<0.26`，备选 `wavekit>=0.7.0,<0.8` | Surfer |
| FSDB | `wavekit>=0.7.0,<0.8.0` 与 Verdi `libNPI.so` | Xpra 中的 Verdi |
| USDB | `dap` / `usdbaccess`，需配置 `UVD_HOME`，也在 `UVS_HOME/bin` 中查找 | Xpra 中的 UVD |

编译和录制设置见[仿真器与构建配方](../02_usage/15_simulators.md)。启动 Verdi/UVD 的 CMD 服务须能够访问原录制文件和查看器；配置 [Xpra](../02_usage/09_web_xpra.md) 后再在浏览器打开。FSDB 的 NPI、许可证和设计库配置见 [VCS 指南](../02_usage/10_vcs.md)，USDB 的工具和设计库配置见 [UVS](../02_usage/15_simulators.md#uvs)。

框架和应用的完整 requirements 默认会安装两个读取器；单独安装 ToffeeUT 时，也可按需选择 `ucagent-toffee-ut[pywellen]` 或 `ucagent-toffee-ut[wavekit]`（前者借助 `pylibfst` 读取 FST 声明范围），插件加载本身不要求两库同时存在。运行时会按格式检查版本和可导入性，仅在打开文件时因读取依赖不可用才会按顺序回退到下一个读取器；若遇到解析失败、信号缺失、时间越界或原件被修改，会直接报错而不会改用其他文件、实例或运行。离线命令固定使用默认顺序。

```yaml
runtime_options:
  ut_waveform_readers:
    fst: [pywellen, wavekit]
    vcd: [wavekit]
```

未指定的格式沿用默认顺序；单项固定读取器。只允许 `fst` 和 `vcd`，列表须非空且不重复。`WaveInfo`、`WaveDiff`、CASE 发布、Checker、复核和 `InspectDesignWaveform` 按任务使用该策略。

## 查看入口和元数据

在 UCAgent Web 中打开 ToffeeUT 的 `report.md`，点击 **打开波形并定位**。`export_case` 把核对过的信号和窗口随 CASE 发布；例如 `[4,16)`、`at_time=9` 对应查看器的 `start=4`、`end=15`、`cursor=9`。单点观察只定位到该点。每份交付录制旁都有签名的同名 `.json`，仅保存查看配置。未附观察的录制按普通视图打开，文件浏览器的 **Wave** 按钮复用同一配置。

交付的原波形名为 `waveform-<CASE 目录名>.<扩展名>`，例如 `waveform-BUG-001-CASE-001-保持3拍重复触发.fst`。同例多份录制在扩展名前加 `-1`、`-2` 等序号。超长名称保留前缀并加摘要，为同名 `.json` 预留空间。

复核时用 `replay_wave` 选取本次观察并通过 `record_reproduction` 记录。项目内发布会将 `waveform-<CASE 目录名>-reproduce.<扩展名>` 和对应配置加入原 CASE，`reproduce.md` 链接复跑视图。隔离复核在 `review/waveforms/<复跑 ID>/<CASE>/` 保存复跑视图。仅沿用原件观察时，从 `report.md` 打开原视图。

发布前若要查看原运行，可用 `UTProject(action="focus_wave", observation_id=...)` 创建定位链接。它会重新验证本轮观察和写权限，生成配置前若发现同名配置已存在会报错且不会覆盖；按提示从工作区打开现有配置并定位到返回的时间点。

浏览器通过 `GET /api/waveform/viewers` 获取已配置的扩展名。选择录制文件后，前端向 `POST /api/waveform/metadata` 提交工作区相对路径（例如 `{"waveform_file":"waves/a.fst"}`）。服务端仅在同目录不存在 `a.fst.json` 时生成该文件，保留已有有效配置，并返回 `/wave/?meta=<工作区相对 JSON 路径>` 查看链接；每条链接固定指向对应的录制文件，不会切到其他运行或格式。

元数据格式及约束如下：

- **字段结构（`schema_version: 1`）**：包含同目录录制名 `waveform_file`、`signals`、`source_files` 和 `dut_python_path`（未关联源码用空列表，未确定 DUT Python 入口用 `null`），可选 `test_file` 与 `test_case` 保存文件及精确节点。关联文件路径相对于 JSON 目录，解析符号链接后仍须留在工作区内。
- **精度与体积上限**：时间窗的 `start`、`end`、`cursor` 使用非负十进制字符串保存原生时间戳，避免 JavaScript 整数精度丢失；整份元数据上限为 1 MiB，去重后的信号数量上限为 64 个。
- **签名校验与恢复**：写入元数据时生成的 `integrity_hmac` 绑定内容与工作区相对路径，密钥按工作区绝对路径从服务用户的 `~/.ucagent/waveform_keys/` 中选取（`WaveInfo` 不会创建查看器 JSON）。CMD 在分发、向 Surfer 返回配置或创建 Xpra 会话前都会验签。
- **目录迁移与维护**：移动目录可能使原链接和签名失效，归档后仍可用相对链接读取原文件；交给独立复核者时，通过 `prepare-review` 为新工作区生成本地链接。已发布 CASE 的查看配置受交付摘要保护，缺失或损坏时应恢复原件；只有普通查看配置失效时，才先备份并移开同名 JSON 再重新生成。查看元数据不能替代 `WaveInfo` 对运行、用例和录制工件的校验。

## 配置查看器

查看器按扩展名配置在 `cmd_api.waveform_viewers`。例如：

```yaml
cmd_api:
  waveform_viewers:
    fst:
      kind: web
      url: /surfer/
    fsdb:
      kind: xpra
      script: verdi/launch_verdi.py
      args: ["--meta", "{wave_meta}", "--verdi", "verdi"]
      env: {}
      idle_timeout: -1
```

`kind: web` 指向同源、以 `/` 开头和结尾且不含查询参数的查看器路径。Surfer 通过 `GET /api/waveform/metadata?meta=...` 读取校验后的配置，加载文件并恢复信号、窗口和游标。

`kind: xpra` 的 GET 入口只负责校验元数据并展示启动页；页面向 `POST /api/xpra/sessions` 发送 `{"wave_meta":"waves/a.fsdb.json"}` 后，CMD 会再次验签并按服务配置启动桌面查看器（相同查看配置可复用存活会话）。

其中相对 `script` 路径从当前 UCAgent 包的 `ucagent/scripts/` 下解析，Python 脚本由运行 CMD 的 Python 执行，参数列表中的 `{wave_meta}` 会替换成校验后的 JSON 绝对路径。可用 `env` 传入环境变量，`idle_timeout` 支持 `-1` 或 `1` 至 `4294967` 之间的整数秒；修改配置文件后需重启运行 CMD 的 UCAgent。

## Surfer 总线和重建

多 bit 数字信号默认折叠为总线。点击展开按钮可查看各位；位标签沿用原始声明索引，并保留 X/Z。包含 ARRAY、ENUM 或 PACK 层次属性的 FST 在浏览器中转为 VCD 供 Surfer 显示，工作区中的原录制不受影响。

内置 Surfer 使用[上游提交 `3ab79e7`](https://gitlab.com/surfer-project/surfer/-/tree/3ab79e7220f937cb3fadf1117f15d344e5f7e990)，源码补丁和许可位于 `ucagent/scripts/surfer/`。在该提交初始化子模块（`instruction-decoder` 为 `02bdcbfd5663a72e4a0b1b9d54519412d417fab1`，`f128` 为 `e60de395f0d6454c1dc546b87f06a6358425b6b6`）并保留 `Cargo.lock`。使用 Rust 1.90+、`wasm32-unknown-unknown` 目标、`patch` 和 `wasm-bindgen-cli 0.2.113` 重建：

```bash
python ucagent/scripts/surfer/rebuild.py --source /absolute/path/to/surfer
```

脚本校验依赖和工具版本，并更新 JS/WASM 与完整性摘要。可用 `--wasm-bindgen` 指定工具路径，或用 `--output` 指向已有预览资源目录。安装 Playwright Chromium/WebKit 后，可回归 VCD/FST、窗口、游标和逐位展开：

```bash
UCAGENT_RUN_SURFER_BROWSER_TESTS=1 python -m pytest -q tests/test_surfer_metadata_browser.py
```

可用 `UCAGENT_SURFER_CHROMIUM_EXECUTABLE` 指定已安装的 Chrome。

## 无 Verdi 时验证 Xpra 查看链路

`tests/fixtures/fake_verdi.py` 可验证 CMD、Xpra、Tcl 参数和浏览器交互。它使用测试夹具，不解码真实 FSDB。安装 Xpra、HTML5 客户端资源、Xvfb、Python Tk 和项目测试依赖后运行：

```bash
UCAGENT_RUN_WAVE_XPRA_INTEGRATION=1 python -m pytest -q tests/test_waveform_xpra_runtime.py
```

验证浏览器实际绘制、信号/时间定位和重连时，可启动夹具服务，再使用信息文件中的测试密码：

```bash
python tests/test_waveform_xpra_runtime.py --serve --host 127.0.0.1 --port 8765 --info /tmp/wave-xpra-info.json
```

```bash
export UCAGENT_WAVE_XPRA_URL=http://127.0.0.1:8765
export UCAGENT_WAVE_XPRA_PASSWORD='<password from the private info file>'
export UCAGENT_WAVE_XPRA_ARTIFACTS=/tmp/wave-xpra-screenshots
python -m pytest -q tests/test_waveform_xpra_browser.py
```

可用 `UCAGENT_XPRA_CHROMIUM_EXECUTABLE` 指定 Chrome。真实 FSDB 解码和 Verdi 版本兼容性仍需在相应运行环境验证。

旧版重放、扩展注册和 Bug 文档示例见 [v2.3.2 的历史文档](https://github.com/XS-MLVP/UCAgent/blob/v2.3.2/docs/content/03_develop/10_waveform_analysis.md)。

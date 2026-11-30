
# ToffeeUT

一个 DUT 对应一个长期验证工程。规格、环境和用例就在工程里维护；复核和试修用的是同一工程、同一 CASE，不需要手工准备复跑目录或候选目录。

## 开始验证

使用能导入 `toffee.project.check_project` 和 `init_project` 的 `uc-toffee`，与 Legacy Toffee 1.x 分开安装。`uc-toffee 2.3.0` 没有这两个接口；安装和验证方式见[开发和运行契约](docs/development.md#安装边界)。实际编译需要 Picker 和 Verilator。

```bash
python -m ucagent /abs/workspace MyDUT --output ut_project \
  --plugin ./ucagent/applications/ToffeeUT --plugin-workflow toffee-ut:ut \
  --agent-mode single --backend opencode --no-embed-tools --mcp-server --mcp-server-port -1 --loop
```

首次可通过 `--config` 登记 `runtime_options.ut_documents` 和 `ut_rtl_dirs`（工作区相对路径）；已有原生 DUT 也可登记 `ut_dut_package`，或使用 `BuildToffeeDUT` 为真实 RTL 建包。新工程由 Toffee 初始化 `env/`、`tests/`、`dut/` 和 `toffee.toml`；ToffeeUT 创建验证规格模板和证据入口，不生成替身或占位 Python 用例。

## 继续已有工程

用相同 workspace、DUT 和 `--output` 重新打开。工程就是工作区时用 `--output .`。已有 `testbenches/<DUT>/` 工程先核验再沿用，不搬目录、不重写可以复用的规格和测试。只接手部分工作时，可用 `toffee-ut:adopt` 盘点，或在 `ut` 用 `ut_task` 和 `ut_task_stages` 指定范围。

已有问题时，在相同启动命令中**只换工作流和 CASE 选择**：

| 入口 | 操作者提供 | 工作内容 |
|---|---|---|
| `toffee-ut:review` | `--override "runtime_options.ut_review_cases=['BUG-001-CASE-001']"` | 核对原运行、精确用例、种子和首错；有已验收的复现就复用，不改 RTL。 |
| `toffee-ut:fix` | 同一 CASE 选择，另加 `--override runtime_options.ut_authorize_fix=True` | 已确认是同一 RTL 失败且原构建配方可核验时，只改候选、实际重编、复验原例。 |

选多个 CASE 时，用 `--config` 提供 `runtime_options.ut_review_cases` 的 YAML 列表，每例各自复核和交付。`fix` 不重走 UT，不重跑已经验收的原版，也不关闭缺陷。若一开始就希望在同一次 UT 中处理失败，可显式设置 `ut_case_followup: reproduce` 或 `fix`；默认 `none`。旧 `bug_review` / `prepare-review` 用于独立调试，不是前置步骤。

## 去哪里看结果

| 路径（相对工程） | 内容 |
|---|---|
| `docs/spec/design/`、`docs/spec/verification/` | 长期维护的设计依据和验证规格。 |
| `docs/README.md`、`docs/delivery-summary.json` | 人读总览与独立机器摘要。 |
| `docs/bugs/open/BUG-…-CASE-…-症状/report.md` | 一例一目录，既是在册问题，也可直接打包给设计。`report.md` 保留 UT 初判；同目录有本例原日志和原波形（如有），复核、试修验收后才追加各自的记录。 |

`latest` 更新不改变历史 CASE 的来源。清除已验收步骤的临时副本不影响上述交付；不要清除签名运行、构建原件或工程验收记录。旧散档和旧交付包原样保留，不自动迁移。移动工作区后旧报告仍可读，但不能把旧绝对路径或一轮新构建当成原版复现。候选仅定向通过，不是全量回归通过。

上述命令直接打开指定工程；不依赖 Global 自动复制执行目录。工具、权限、入口及开发回归见[开发和运行契约](docs/development.md)。

# UnitTest

`UnitTest` 是面向 UCAgent 的可安装插件，提供 UCAgent 默认的芯片验证工作流：DUT 文档生成与精炼、测试模板与用例实现（含 must-pass / free / mock / 批量实现）、行覆盖映射、静态与动态 Bug 分析、波形证据链等。工作流资产（`workflows/unittest.yaml`、`templates/unit_test`、`skills/`、`Guide_Doc/`）随包分发。

Python 发行包名为 `ucagent-unittest`，插件 ID 为 `unittest`，要求 Python 3.11 及以上。

## 构建与安装

从源码构建并安装：

```bash
cd ucagent/applications/UnitTest
python3 -m pip install build
python3 -m build .
python3 -m pip install dist/ucagent_unittest-0.1.0-py3-none-any.whl
ucagent --validate-plugin unittest
```

UCAgent 主发行包和源码树均附带本应用。运行 RTL 验证时，在独立环境安装仓库根目录的
`requirements-legacy-unittest.txt`，并用 `python -m pip install --no-deps .` 安装 UCAgent。

## 选用方式

```bash
# 默认工作流
ucagent <workspace> <dut>

# 显式选择应用与工作流
ucagent unittest <workspace> <dut>
ucagent unittest <workspace> <dut> --plugin-workflow incremental
```

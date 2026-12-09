# UnitTest

`UnitTest` 是面向 UCAgent 的验证应用，支持 DUT 文档生成与精炼、测试模板与用例实现（含 must-pass / free / mock / 批量实现）、行覆盖映射、静态与动态 Bug 分析、波形证据链等。`workflows/`、`templates/unit_test`、`skills/` 和 `guide_doc/` 随包分发。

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

UCAgent 主发行包和源码树均附带本应用。使用 `python -m pip install .` 安装 UCAgent 和 Toffee 2 运行依赖。

## 选用方式

```bash
# UnitTest 的默认工作流
ucagent unittest <workspace> <dut>

# 选择同应用的增量工作流
ucagent unittest <workspace> <dut> --application incremental
```

源码仓库的 `make init_<DUT>` 通过 Picker 准备 UnitTest 工作区；`make test_<DUT>`、`make test_multi_<DUT>` 和 `make test_with_master_<DUT>` 继续使用这套配方。已有任务使用原配置和工作区续跑。

## 复用阶段

`workflows/unittest.yaml` 编排 UnitTest 的 `unittest` 工作流。`workflows/base.yaml` 提供按阶段名索引的 `stages`，以及可一次展开的 `stage_groups.functional_specification`。该组依次执行需求分析与验证规划、DUT 功能理解、功能规格分析与测试点定义、规格细化。

同目录工作流可以使用 `./base.yaml`。其他应用可以用 `unittest:workflows/base.yaml` 引用同一份定义，例如：

```yaml
stage:
  - '$(expand: unittest:workflows/base.yaml::stage_groups.functional_specification)'
  - '$(ref: unittest:workflows/base.yaml::stages.static_bug_analysis)'
```

也可以单独引用 `stages.functional_specification_analysis` 或 `stages.coverage_model_implementation`。复用方需提供引用阶段所需的 UnitTest Checker、`guide_doc` 和前序产物。功能规格分析使用 `DOC_PATH`，静态 Bug 分析使用 `RTL_PATH`。启用 Skill 时，复用方需提供阶段声明的 UnitTest Skill。

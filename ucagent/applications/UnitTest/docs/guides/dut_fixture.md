
# DUT Fixture 指南

本文档介绍如何为DUT（Design Under Test）创建必要的 pytest fixture，确保测试的稳定性和可维护性。

## DUT Fixture 创建

### 概述

根据验证需要，unit_test 定义了 2 类 Fixture：

- dut：必须实现（有且仅有一个），用于获得待验证模块的实例。
- env：针对dut的抽象封装（引脚封装，功能封装，环境封装等），至少有一个，根据需要可以有多个

### dut Fixture

DUT fixture负责：

1. **实例化DUT**：创建和初始化被测设计
2. **功能覆盖设置**：配置覆盖率组和采样机制
3. **时钟管理**：为时序电路初始化时钟
4. **测试清理**：测试结束后的资源清理和数据收集

> **阶段边界：** 本节模板只允许在DUT/API/fixture所属实现阶段按任务要求完善。进入测试模板创建、批量测试实现、静态Bug验证或随机测试阶段后，`{DUT}_api.py`中的`create_dut`、`dut/env` fixture、fake DUT分支和覆盖率绑定应作为稳定公共基础设施使用。不得为绕过某个测试的setup、`mark_function`或覆盖率错误而重写fixture、返回自建fake对象、移除`get_coverage_groups(dut)`/`fc_cover`绑定或取消`set_func_coverage`。若确有基础设施缺陷，必须用最早traceback和接口契约定位后做最小修复，并重新运行对应fixture/API Checker。

在实现 dut Fixture 之前，需要先实现 `create_dut(request)` 函数。路径辅助函数必须接收当前 `dut`，分别通过 `test_utils.get_default_subfix(dut, "coverage")` 和 `test_utils.get_default_subfix(dut, "waveform")` 获取不带点的默认后缀，不要写死后缀。DUT 没有 `SIMULATOR` 属性时默认使用 Verilator；属性存在时必须是受支持的非空名称，名称忽略大小写及两端空白。遇到无效名称，应核对 DUT 构建信息并联系环境维护者确认支持情况。

创建路径时使用 `new_path=True`，清理上报时传入同一个 `dut` 并使用 `new_path=False`。覆盖率路径可能指向目录，仍须将完整路径传给 `SetCoverage` 和 `set_line_coverage`。以下为从导入、路径生成、DUT 创建到 fixture 清理的完整参考示例：

```python
import pytest
from unit_test import test_utils
from {{DUT}}_function_coverage_def import get_coverage_groups
from unit_test.pytest_report import set_func_coverage, set_line_coverage, get_file_in_tmp_dir

# import your dut module here
from {{DUT}} import DUT{{DUT}}  # Replace with the actual DUT class import

import os


def current_path_file(file_name):
    """Resolve a path relative to this API module."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), file_name)


def get_coverage_data_path(request, dut, new_path:bool):
    """Get a per-test coverage path using the DUT's simulator defaults."""
    # 使用get_file_in_tmp_dir方法可以让各用例产生的文件名称不重复 (获取新路径需要new_path=True，获取已有路径new_path=False)
    # 获取测试用例名称，为每个测试用例创建对应的代码行覆盖率文件
    tc_name = request.node.name if request is not None else "{{DUT}}"
    suffix = test_utils.get_default_subfix(dut, "coverage")
    return get_file_in_tmp_dir(request, current_path_file("data/"), f"{tc_name}.{suffix}",  new_path=new_path)


def get_waveform_path(request, dut, new_path:bool):
    """Get a per-test waveform path using the DUT's simulator defaults."""
    # 使用get_file_in_tmp_dir方法可以让各用例产生的文件名称不重复 (获取新路径需要new_path=True，获取已有路径new_path=False)
    # 获取测试用例名称，为每个测试用例创建对应的波形
    tc_name = request.node.name if request is not None else "{{DUT}}"
    suffix = test_utils.get_default_subfix(dut, "waveform")
    return get_file_in_tmp_dir(request, current_path_file("data/"), f"{tc_name}.{suffix}",  new_path=new_path)


def create_dut(request):
    """
    Create a new instance of the {{DUT}} for testing.
    
    Returns:
        dut_instance: An instance of the {{DUT}} class.
    """
    # 如果是正在生成测试模板，返回fake DUT用于提速（模板中不会真运行DUT）
    if test_utils.is_imp_test_template():
        return test_utils.get_fake_dut(DUT{{DUT}})

    # Replace with the actual instantiation and initialization of your DUT
    dut = DUT{{DUT}}()

    # 设置覆盖率生成文件(必须设置覆盖率文件，否则无法统计覆盖率，导致测试失败)
    dut.SetCoverage(get_coverage_data_path(request, dut, new_path=True))

    # 设置波形生成文件
    dut.SetWaveform(get_waveform_path(request, dut, new_path=True))

    return dut


@pytest.fixture(scope="function") # 用scope="function"确保每个测试用例都创建了一个全新的DUT
def dut(request):
    """Create one DUT per test and report its functional and line coverage."""
    # 以下覆盖组创建、fc_cover绑定、采样和teardown上报同时服务于真实DUT与模板阶段fake DUT，属于fixture结构契约，不得删除或绕过。
    dut = create_dut(request)                         # 创建DUT
    func_coverage_group = get_coverage_groups(dut)
    # 请在这里根据DUT是否为时序电路判断是否需要调用 dut.InitClock
    # dut.InitClock("clk")

    # 上升沿采样，StepRis也适用于组合电路用dut.Step推进时采样.
    # 必须要有g.sample()采样覆盖组, 如何不在StepRis/StepFal中采样，则需要在test function中手动调用，否则无法统计覆盖率导致失败
    dut.StepRis(lambda _: [g.sample()
                           for g in
                           func_coverage_group])

    # 以属性名称fc_cover保存覆盖组到DUT
    setattr(dut, "fc_cover",
            {g.name:g for g in func_coverage_group})

    try:
        yield dut
    finally:
        try:
            set_func_coverage(request, func_coverage_group)
        finally:
            dut.Finish()
        if not test_utils.is_imp_test_template():
            set_line_coverage(
                request, get_coverage_data_path(request, dut, new_path=False),
                ignore=current_path_file("{{DUT}}.ignore"), dut=dut,
            )
```

#### 时钟配置指南

不同类型的电路需要不同的时钟配置：

##### 时序电路

```python
# 单时钟系统
dut.InitClock("clk")

# 多时钟系统  
dut.InitClock("clk_core")    # 核心时钟
dut.InitClock("clk_mem")     # 内存时钟
```

##### 组合电路

```python  
# 组合电路不需要InitClock
```

**重点：**
- 常规情况下，无论是组合电路还是时序电路，都统一使用 `dut.Step(...)` 推进电路；通过 `dut.StepRis(...)` 在上升沿回调中自动采样功能覆盖
- 混合电路（同时包含时序电路与组合电路）的推进逻辑：`dut.RefreshComb() + dut.Step(1) + dut.RefreshComb()`
- 一定要记住 `dut.RefreshComb` 不能单独用来推进电路，必须和`dut.Step`协同使用

#### 查找时钟引脚名称

可以通过以下方式确定时钟引脚名称：

1. **查看DUT模块定义**：检查 `{DUT}/__init__.py` 或相关模块文件
2. **查看端口列表**：使用 `dir(dut)` 查看所有属性
3. **参考设计文档**：查看RTL设计的端口定义

```python
# 动态查找时钟引脚示例
def setup_clock(dut):
    clock_names = ['clock', 'clk', 'clk_i', 'clk_in', 'sys_clk']
    for clk_name in clock_names:
        if hasattr(dut, clk_name):
            dut.InitClock(clk_name)
            print(f"时钟已初始化: {clk_name}")
            return
    print("警告：未找到时钟引脚，可能是组合电路")
```

## Env 与端口绑定

使用 Bundle.bind(dut, mapping) 将公开字段绑定到真实的 DUT 端口。输入通过 value
或 drive(mapping) 写入，输出通过 value 或 sample() 读取。初始化时只写输入引脚。

以下示例包含端口分组、DUT 步进接口和 env fixture。按实际 DUT 替换端口名。

```python
import pytest
from toffee import Bundle


class InputPorts(Bundle):
    """DUT input interface."""


class OutputPorts(Bundle):
    """DUT output interface."""


class DUTEnv:
    """Group ports and expose the simulator step used by tests."""

    def __init__(self, dut):
        self.dut = dut
        self.inputs = InputPorts.bind(dut, {"valid": "io_in_valid", "data": "io_in_data"})
        self.outputs = OutputPorts.bind(dut, {"valid": "io_out_valid", "data": "io_out_data"})
        self.inputs.drive({"valid": 0, "data": 0})

    def Step(self, cycles=1):
        return self.dut.Step(cycles)


@pytest.fixture(scope="function")
def env(dut):
    return DUTEnv(dut)
```

#### StepRis 回调函数

`StepRis` 是 DUT 对象提供的回调注册机制，用于在每个时钟周期的上升沿自动执行指定的回调函数。这是实现功能覆盖率自动采样、驱动 Mock 组件、监控信号变化等功能的核心机制。

##### 基本用法

```python
class TestEnv:
    def __init__(self, dut):
        self.dut = dut
        # 注册上升沿回调函数
        self.dut.StepRis(self.step_ris_cb)
        
    def step_ris_cb(self, cycles):
        """上升沿回调函数
        
        Args:
            cycles: 当前时钟周期数
        """
        print(f"Clock rising edge at cycle: {cycles}")
        # 在这里可以执行：
        # 1. 功能覆盖率采样
        # 2. 驱动 Mock 组件
        # 3. 监控信号变化
        # 4. 记录调试信息
    
    def Step(self, c=1):
        return self.dut.Step(c)


@pytest.fixture(scope="function") # 用scope="function"确保每个测试用例都创建了一个全新的Env
def env(dut):
    return TestEnv(dut)


def test_with_callback(env):
    # 每次调用 Step 时，每个时钟周期的上升沿都会调用 step_ris_cb
    env.Step(10)  # step_ris_cb 会被调用 10 次
```

##### 函数原型

```python
class DUT{{DUTClass}}:
    def StepRis(self, callback, args=(), kwargs={}) -> None:
        """注册时钟上升沿回调函数
        
        Args:
            callback: 回调函数，签名为 callback(cycles, *args, **kwargs)
            args: 传递给回调函数的位置参数（元组）
            kwargs: 传递给回调函数的关键字参数（字典）
        """
        pass
```

##### 常见应用场景

**1. 功能覆盖率自动采样**

这是 `StepRis` 最常见的用途，在 dut fixture 中自动注册：

```python
@pytest.fixture(scope="function") # 用scope="function"确保每个测试用例都创建了一个全新的DUT
def dut(request):
    dut = create_dut(request)
    func_coverage_group = get_coverage_groups(dut)
    
    # 注册覆盖率采样回调
    dut.StepRis(lambda _: [g.sample() for g in func_coverage_group])
    
    setattr(dut, "fc_cover", {g.name: g for g in func_coverage_group})
    yield dut
    
    # 清理...
```

**2. 驱动 Mock 组件**

使用 `StepRis` 驱动内存模型、总线模型等 Mock 组件：

```python
from toffee import Bundle


class MockMemory:
    def __init__(self):
        self.data = {}
        self.pending_writes = []
    
    def on_clock_edge(self, cycles):
        """在时钟上升沿处理待处理的操作"""
        # 处理延迟写入
        if self.pending_writes:
            addr, data = self.pending_writes.pop(0)
            self.data[addr] = data

    def bind(self, dut):
        self.dut = dut
        self.io = Bundle.bind(dut, {"req": "io_mem_req", "addr": "io_mem_addr", "data": "io_mem_data"})
        self.dut.StepRis(self.on_clock_edge)


class CacheTestEnv:
    def __init__(self, dut):
        self.dut = dut
        self.memory = MockMemory()
        self.memory.bind(dut)
    
    def Step(self, c=1):
        return self.dut.Step(c)
```

**3. 信号监控和断言检查**

```python
class MonitorEnv:
    def __init__(self, dut):
        self.dut = dut
        self.error_count = 0
        self.dut.StepRis(self.monitor_signals)
    
    def monitor_signals(self, cycles):
        """监控关键信号并进行断言检查"""
        # 检查总线协议
        if self.dut.valid.value and not self.dut.ready.value:
            print(f"Warning: valid but not ready at cycle {cycles}")
        
        # 检查数据一致性
        if self.dut.error_flag.value:
            self.error_count += 1
            print(f"Error detected at cycle {cycles}")
    
    def Step(self, c=1):
        return self.dut.Step(c)
```

**4. 多个回调函数注册**

可以注册多个回调函数，它们会按注册顺序依次执行：

```python
class ComplexEnv:
    def __init__(self, dut):
        self.dut = dut
        
        # 注册多个回调
        self.dut.StepRis(self.sample_coverage)    # 第一个：采样覆盖率
        self.dut.StepRis(self.drive_memory)       # 第二个：驱动内存
        self.dut.StepRis(self.monitor_signals)    # 第三个：监控信号
        self.dut.StepRis(self.log_state)          # 第四个：记录状态
    
    def sample_coverage(self, cycles):
        # 采样功能覆盖率
        pass
    
    def drive_memory(self, cycles):
        # 驱动内存模型
        pass
    
    def monitor_signals(self, cycles):
        # 监控信号
        pass
    
    def log_state(self, cycles):
        # 记录调试信息
        if cycles % 100 == 0:
            print(f"Cycle {cycles}: Running...")
    
    def Step(self, c=1):
        return self.dut.Step(c)
```

**5. 带参数的回调函数**

通过 `args` 和 `kwargs` 传递额外参数：

```python
class ParameterizedEnv:
    def __init__(self, dut, log_interval=100):
        self.dut = dut
        
        # 传递额外参数给回调函数
        self.dut.StepRis(
            self.periodic_log,
            kwargs={'interval': log_interval, 'prefix': 'TEST'}
        )
    
    def periodic_log(self, cycles, interval=100, prefix=''):
        """周期性记录日志"""
        if cycles % interval == 0:
            print(f"{prefix}: Cycle {cycles}")
    
    def Step(self, c=1):
        return self.dut.Step(c)
```

**6. 如何删除StepRis注册的回调函数**

可以通过`dut.xclock.RemoveStepRisCbByDesc(cb_func.__name__)`删除注册的cb_func函数。

例如:
```python
class TestEnv:
    def __init__(self, dut):
        self.dut = dut
        # 注册回调
        self.dut.StepRis(self.on_cb_1)
        self.dut.StepRis(self.on_cb_2)

    def on_cb_1(self, c):
        pass

    def on_cb_2(self, c):
        pass

    def clear_cbs(self):
        # 删除所有本Env注册的回调
        self.dut.xclock.RemoveStepRisCbByDesc(self.on_cb_1.__name__)
        self.dut.xclock.RemoveStepRisCbByDesc(self.on_cb_2.__name__)

# in test
def test_clear_env(env):
    ...
    env.clear_cbs() # 清空env注册的回调函数
```

##### 使用注意事项

1. **性能考虑**：回调函数会在每个时钟周期执行，应避免复杂的计算
2. **异常处理**：回调函数中的异常会中断仿真，建议添加异常处理
3. **组合电路**：对于组合电路，虽然没有实际时钟，但仍然可以使用 `StepRis` 配合 `Step(1)` 实现统一的采样机制
4. **与 RefreshComb 的关系**：`RefreshComb` 不会触发 `StepRis` 回调，只有 `Step` 才会触发

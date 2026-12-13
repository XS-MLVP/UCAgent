
### 双端口栈

两个端口共享同一个后进先出栈，每个端口都可以提交 `PUSH` 和 `POP` 请求。两路可以同时提出请求，栈逐个接受并返回响应。

除了时钟 `clk` 和高有效复位 `rst`，两路端口采用相同的请求/响应接口。下面的 `in_*` 和 `out_*` 分别对应 RTL 的 `in0_*` / `in1_*` 和 `out0_*` / `out1_*`。

请求端口（in）
- in_valid 输入数据有效信号
- in_ready：DUT 输出的请求就绪信号
- in_data：8 位输入数据
- in_cmd：2 位输入命令（0: PUSH，1: POP）

响应端口（out）
- out_valid 输出数据有效信号
- out_ready：接收方输入给 DUT 的响应就绪信号
- out_data：8 位输出数据
- out_cmd：2 位输出命令（2: PUSH_OKAY，3: POP_OKAY）

当我们想通过一个端口对栈进行一次操作时，首先需要将需要的数据和命令写入到输入端口，然后等待输出端口返回结果。

例如，`PUSH` 时驱动 `in_data`、将 `in_cmd` 置 0 并拉高 `in_valid`。保持请求稳定，直到 `clk` 上升沿同时采样到 `in_valid` 和 `in_ready` 为高。

通过 `out_valid` 和 `out_ready` 在 `clk` 上升沿的握手接收响应。用 `out_cmd` 确认操作类型，`POP` 的返回值在 `out_data` 上。

两路请求同时有效且均满足接受条件时，端口 0 优先。

### 验证目标

对双端口栈的压栈，和弹栈功能进行验证，考虑边界条件，例如栈满等情况。不要验证其他功能，例如波形，接口等。

[`DualPort_env.py`](DualPort_env.py) 中的 `DualPortEnv` 是早期通过 `Step` 和回调驱动事务的辅助实现，可用来参考端口映射。编写当前单元测试时，按[单元测试环境约定](../../ucagent/applications/ToffeeUT/src/toffee_ut/guide_doc/ut_environment.md)注册环境 fixture，由 Toffee `Execution` 统一推进时钟。

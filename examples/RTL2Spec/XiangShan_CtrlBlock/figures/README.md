
# 设计图册

各图均由已验收的设计文档生成；图示不是仿真记录。

## FIG-BOUNDARY：普通指令从哪里进入，派发和重定向又分别送到哪里？

![普通指令从哪里进入，派发和重定向又分别送到哪里？](FIG-BOUNDARY.svg)

条件：DefaultConfig 单核实例，仅画前端输入、发射请求与 FTQ 重定向的载荷方向。结论：发射队列接收微操作，FTQ 接收重定向，两处的有效条件分别判断。

依据：P-INPUT, P-DISPATCH, P-REDIRECT, E-SRC-INPUT, E-ISSUE-OUT, E-SRC-REDIRECT。[查看图源](FIG-BOUNDARY.mmd)

## FIG-DISPATCH：前端指令怎样到达发射队列？

![前端指令怎样到达发射队列？](FIG-DISPATCH.svg)

条件：DefaultConfig 下未被冲刷的普通发射路径。结论：前端接收和发射队列接受是不同事件，箭头不代表固定拍数。

依据：P-INPUT, P-DISPATCH, E-SRC-INPUT, E-SRC-DISPATCH, E-PIPE-DISPATCH, E-ISSUE-OUT。[查看图源](FIG-DISPATCH.mmd)

## FIG-ROB-FLUSH：一次 ROB 异常冲刷何时到达各观察点？

![一次 ROB 异常冲刷何时到达各观察点？](FIG-ROB-FLUSH.svg)

条件：DefaultConfig，孤立异常，无复位或其他重定向干扰，T0 为 ROB 发起拍。结论：各观察点分拍生效；未列拍点不代表低电平，这是 RTL 推导而非实测波形。

依据：P-REDIRECT, E-PIPE-REDIRECT, E-SRC-REDIRECT, E-ISSUE-OUT, E-RTL-REDIRECT。[查看图源](FIG-ROB-FLUSH.events.json)

## FIG-DISPATCH-READY：正常时哪一步才算发射队列接受？

![正常时哪一步才算发射队列接受？](FIG-DISPATCH-READY.svg)

条件：DefaultConfig，单条非融合整数操作，无冲刷，目标队列就绪。结论：入口和发射队列接受是独立观察点；间隔不写固定拍数，本图为 RTL 推导。

依据：P-DISPATCH, E-SRC-INPUT, E-PIPE-DISPATCH, E-ISSUE-OUT。[查看图源](FIG-DISPATCH-READY.events.json)

## FIG-DISPATCH-WAIT：队列恢复就绪就能记为接受吗？

![队列恢复就绪就能记为接受吗？](FIG-DISPATCH-WAIT.svg)

条件：单条非融合整数操作，无冲刷；可选队列先受阻再恢复，不固定选路。结论：恢复就绪时仍须检查通道有效位；两者可以同沿成立，图中事件不代表固定拍数。本图为 RTL 推导。

依据：P-DISPATCH, E-REL-DISPATCH, E-ISSUE-OUT。[查看图源](FIG-DISPATCH-WAIT.events.json)

## 专家参考草图（未核验，非实测）

虚线表示待核问题；这些草图不计入正式设计图数。

### OPEN-HIER：多路重定向竞争时的跨模块冲刷实测时序

![未核验参考草图](sketches/01-OPEN-HIER.svg) · [查看文字图源](sketches/01-OPEN-HIER.txt)

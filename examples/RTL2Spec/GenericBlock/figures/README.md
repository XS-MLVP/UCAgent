
# 设计图册

各图均由已验收的设计文档生成；图示不是仿真记录。

## FIG-REGISTER-EDGES：四个采样沿上，何时写入、保持或清零？

![四个采样沿上，何时写入、保持或清零？](FIG-REGISTER-EDGES.svg)

条件：WIDTH=32，输入在每个上升沿前稳定，图示第 0 位，沿后读取输出。结论：T1 写入 1，T2 输入变为 0 时仍保持 1，T3 同时请求复位和写入时清零。

依据：P-REGISTER-UPDATE, E-RTL-01, E-RTL-02。[查看图源](FIG-REGISTER-EDGES.wave.json)

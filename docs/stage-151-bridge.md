# 第 151 阶段：AHB-Lite 地址交接时，谁拥有 APB 的写操作？

[试跑 20 拍](../experiments/stage151/bridge/README.md#原生入口)。第 2 拍地址指向增益寄存器，HWDATA 为 0x55。这还不是本笔数据。第 3 拍才出现 0xfee，接着有两拍等待，第 6 拍 APB 接受 0xfee。**同一沿 AHB-Lite 可以交出下一地址，但还不能用这个地址改写当前目标。** 第 11 拍读回 0xfee。第 17 拍读清错误寄存器，旧值为 0x44，同沿硬件送来的 0x80 保留给第 19 拍。

## 接线与约束

用显式库根导入 [`io.ahb_apb`](../experiments/stage151/bridge/lib/io/ahb_apb.xum)。[桥](../experiments/stage151/bridge/lib/io/bridge.xum)按接受地址保存方向、字地址和掩码，写数据用当前数据相位的 HWDATA。相较第 97 阶段的[固定拍数适配](stage-97-protocols-ahb.md)，完成由目标的 PREADY 决定。每笔一次准备、一次或多次访问。首个成功访问沿也是 AHB-Lite 完成沿。发生目标错误时，在 APB 完成沿返回第一拍 ERROR，下一拍 PSEL 已撤销，返回第二拍 ERROR。桥内拒绝则不启动 APB，也分两拍返回错误。

- 单一返回路径、同一上升沿和同步高复位，复位优先取消未完成事务。无 HSEL 多路复用、异步复位转换、突发或跨钟。主机仅发 IDLE、NONSEQ，非锁定 SINGLE、HPROT=3，APB PPROT=1。等待时保持地址请求和本笔写数据。
- 32 位小端。读仅支持对齐整字，避免窄读影响整字读清。写可按字节、半字和整字自然对齐；地址低两位决定 PSTRB，保留其余 30 位。窄写由主机将数据放到对应字节。桥不保存地址表，也不确定哪个寄存器有副作用。
- [工程](../experiments/stage151/bridge/window.xum)复用 [APB 适配器](../experiments/stage123/bus/apb_panel.xum)与 [APB 端点](../experiments/stage97/protocols/apb/lib/io/endpoint.xum)。从 [panel.toml](../experiments/stage123/panel.toml) 同时生成电路和 C、Rust 访问定义。把增益从 0 移至 16 后，两个软件偏移跟随变化，高位别名、旧地址和写只读寄存器均失败，桥不需要改动。
- [可复用监测器](../experiments/stage151/bridge/lib/io/monitor.xum)只采样引脚，用 `--verify` 检查准备、等待中的命令稳定性、响应时点、读掩码和两拍错误。它不推断寄存器值或主机意图。七条断言和三条覆盖均在每份完整轨迹命中。

## 从真实引脚查首差

[验收条件](../experiments/stage151/bridge/README.md#验收条件)冻结于 `2cdb3ff0`，电路和独立事务日历为 `b4471d76`。主机先排好各笔地址、下一地址、等待和撤销，再用[字节模型](../experiments/stage123/bus/oracle.py)计算寄存器；不从 DUT 获取预期。基线工具 `3f2e46a8` 的解释和静态 ORC 在无 Python、无仓库挂载的环境下按[独立复测步骤](../experiments/stage151/bridge/README.md#独立复测)通过，分项数字见[原始结果](../experiments/stage151/bridge/results.json)。

两档各 866 拍：AHB-Lite 接受 214 笔，完成 212 笔，其中 211 次同时接受下一地址，另有 2 笔在等待时复位取消。六笔桥内拒绝；APB 准备 208 次、完成读写各 103 次（含 17 笔错误），累计等待 416 拍，最长连续等待 4 拍。成功读清 26 次，写掩码覆盖 1、2、3、4、8、12、15。核对读清同拍新值、写一清零与硬件置位优先级。

| 注错 | 首个可见差异 |
| --- | --- |
| version 与 pending 重叠 | `xumi regmap` 报 `E_REGMAP`，定位 0x8 两个条目，未发布文件 |
| 缺少桥库根 | `E_IMPORT` 指向 `io.ahb_apb`，恢复显式路径后编译 |
| 等待中翻转 HWDATA 最低位 | 监测器在第 5 拍沿前报 `command` |
| 复用下一笔地址 | 第 7 拍沿前 PADDR 应为 0，实为 12 |
| 截掉地址高位 | 第 61 拍沿后 PADDR 应为 0x80000000，实为 0 |
| 字节写扩大为整字 | 第 19 拍沿后 PSTRB 应为 1，实为 15 |
| 成功写后继续访问 | 第 6 拍沿后 HREADY 应为 0，实为 1；第 7 拍沿前 `follow_setup` 失败。继续执行，增益从 0xfee 被再次写成 1 |
| 目标错误时立即给出 HREADY | 第 38 拍沿后 HREADY 应为 0，实为 1；第 39 拍沿前 `fault` 失败 |

五项源码注错均在偏移 0 的工程执行，输出只保留首错以前的正确拍。逐项撤回后重跑完整轨迹与监测器。Yosys 0.52 `synth -flatten -noabc`、Icarus 12.0 在两组正常地址表上分别回放双 RTL 与两级 RTLIL 综合前后结果，每条路径 1,731 个观察时刻。成本为触发器位 / 组合单元 / 最长逻辑级数，包含桥、端点与面板，不推断器件时序。

| 增益偏移 | V、SV | 字级 RTLIL | 门级 RTLIL |
| --- | ---: | ---: | ---: |
| 0 | 72 / 426 / 24 | 70 / 428 / 25 | 70 / 423 / 24 |
| 16 | 72 / 428 / 24 | 70 / 430 / 25 | 70 / 426 / 25 |

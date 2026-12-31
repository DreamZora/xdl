# 第 97 阶段　APB 写入必须等到真正完成

GPIO 写入既不能在准备拍发生，也不能在等待时发生。可选库 [io.apb.endpoint](../experiments/stage97/protocols/apb/lib/io/endpoint.xum) 把总线响应和本地读写使能放在同一个组合模块中。外设仍决定地址、权限、掩码、读值、等待与复位。用[四拍写入例](../experiments/stage97/protocols/apb/README.md#直接使用)直接运行。

```xumi
import io.apb

// 放在外设内部，与地址译码和寄存器更新同域。
inst bus = apb.endpoint(
    psel = psel, penable = penable, pwrite = pwrite, ready_in = ready_in,
    fault = !(pwrite ? latch_addr : readable), read_data = latch_addr ? pins : gpio_in
)
```

[GPIO](../experiments/stage97/protocols/apb/gpio_target.xum) 用 `bus.write_fire` 更新被选字节，[定时器](../experiments/stage97/protocols/apb/timer_target.xum) 用它改周期或清除中断。读有副作用时按 `bus.read_fire` 处理。两个信号均为**本拍**使能，不存储事务。同步高复位在外设内优先。上升沿前的返回值属于这次交付，沿后读值可能已经变化。主端负责建立准备拍，持有请求直到就绪，然后撤销 PENABLE。违规连续保持访问时，此无状态组件不会去重。

## 结果与取舍

按 [`fd18ccab` 的约定](../experiments/stage97/protocols/apb/README.md)，复用 [R4c 独立寄存器模型](../experiments/mcu/basic.py)。模型在等待期间继续计时，但屏蔽本地访问。原工程和未加入等待的同引脚数据使用同一零等待预期。另在原工程内直接加入等待条件，作为相同功能的面积对照。

| 调用方 | 原工程零等待 | 等待版逐沿结果 | 反例首差 |
| --- | ---: | --- | --- |
| GPIO | 216 拍 | 228 拍内完成 33 读、18 写，含 1 错误。等待 123 拍，取消 1 笔 | 在准备或等待时写，分别第 2、3 拍沿后提前改变引脚。吞掉错误在第 223 拍暴露 |
| 定时器 | 212 拍 | 219 拍内完成 16 读、33 写，含 21 错误。等待 118 拍，取消 1 笔 | 第 2、3 拍沿前分别提前返回读值，吞掉错误在第 67 拍暴露 |

在解释器、双 RTL 及两级 RTLIL 的原始与综合后回放中，等待版两种写法通过同一激励。RTLIL 原始回放经 Yosys 读入并写出 Verilog。采用 `synth -flatten -noabc`，GPIO 为 32 个触发器，定时器为 34 个，两种写法相同。下表每格为组合单元数 / 最长组合层数，左为直接写等待，右为使用库。库将读写共用的错误判断放在使能前，组合逻辑少一个单元，路径有时更长。层数不等于器件时序。

| 外设 | Verilog、SystemVerilog、字级 RTLIL | 门级 RTLIL |
| --- | --- | --- |
| GPIO | 123 / 12 → 122 / 13 | 123 / 12 → 122 / 13 |
| 定时器 | 420 / 29 → 419 / 31 | 280 / 26 → 279 / 26 |

**两库互操作。** 由[组合脚本](../experiments/stage97/protocols/apb/__main__.py)把 [AXI4-Lite 桥](../experiments/stage97/protocols/axi_lite/apb_bridge.xum) 与两个外设分别接成完整电路。每个 124 拍，6 次读和 5 次写完成，另一次写在等待中复位取消。GPIO 3 次错误、定时器 2 次错误，均核对回到 AXI 的响应。B、R 通道分别受阻 20、10 拍。仿真和四种输出逐拍核对两侧接口与实际外设引脚。

**检查边界。** [APB 轨迹检查](../experiments/mcu/bridge.py)用于单一被观察主端，在这里要求空闲时命令归零，读时没有写选通和写数据。漏准备、等待中改地址和跳过下一次准备，分别在第 2、3、5 拍检出。它不适合把共享总线的未选中外设单独当作主端来检查。另用原工程的负例测试未选中时 PENABLE 仍高、读时选通非零等情况。

**升级。** [初版](../experiments/stage97/protocols/apb/lib/io/apb.xum)（`b9c5dff8`）和[增加完成指示的版本](../experiments/stage97/protocols/apb/v2/io/endpoint.xum)按各自显式根接入。后者多一个 `completed` 输出，成功与失败都计入。两个版本分别在解释器验证 W=1、17、32、65 共 352 组，穷举所有选择、使能、读写、就绪和错误组合。任意正 W 合法，这里仅说明本地数据宽度。两个外设只用 32 位。升级与回退时复核真实来源及行为，双向拒绝过期映射，回退后原映射逐字一致。缺根和双根分别触发 `E_IMPORT` 和 `E_LIBRARY`。升级版只核对解释、来源和映射。

## 复测

使用仓库根的 release 构建。完整对照另需 Python 3.10+、Icarus 12.0、Yosys 0.52。[原始记录](measurements/stage-97/protocols/apb/results.json)按外设分列故障、握手、等待和综合单元。范围为两态、同一时钟和共同复位，未验 APB 扩展信号、独立域复位或物理时序。

```sh
python3 -m experiments.stage97.protocols.apb > target/apb97.json
cmp target/apb97.json docs/measurements/stage-97/protocols/apb/results.json
```

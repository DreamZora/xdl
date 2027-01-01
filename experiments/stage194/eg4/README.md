# 在主机上核对 YADAN 的灯与串口

从仓库根用开发版 `xumi` 运行，无需安装厂商工具。三个测试输入和[失败判据](oracle.md)先于板级实现登记在 [`593f8f47`](https://github.com/DreamZora/xumi/tree/593f8f479e5507cc6876faafa558133865d75a8ec3a918d36caaf071b01b8e8f/experiments/stage194/eg4)。

```sh
x=target/release/xumi
p=experiments/stage194/eg4
"$x" bench examples/blink/compare/Blink.xum -P CLK_HZ=24000000 -P BLINK_HZ=2 \
  --timing "$p/Blink.xumt" --test "$p/Blink.xumb"
"$x" bench "$p/yadan_blink.xum" --timing "$p/yadan_blink.xumt" --test "$p/yadan_blink.xumb"
"$x" bench "$p/yadan_monitor.xum" --lib examples/r8/SerialTx.xum \
  --timing "$p/yadan_monitor.xumt" --test "$p/yadan_monitor.xumb"
```

上升沿按实际拍数跑，不缩分频器。检查 `status=sampled`、`first=null` 和每段 `checks`。按顺序，三组 `steps` 应为 24,000,002、36,000,011、265,013。一个时钟周期占两个 tick；停钟断言另计。板级灯与原版的复位不同；串口用[已有双字节发送器](../../../examples/r8/SerialTx.xum)。

## Actions 联验

在同一提交构建 release，另备 Git、Python 3.10+ 标准库、Icarus Verilog（含 `vvp`）和 Yosys。运行：

```sh
python3 -B experiments/stage194/eg4/check.py target/release/xumi
```

[脚本](check.py)先跑故障，要求在指定引脚和 tick 首次出错，再恢复原稿全跑。它把实际 IR 端口、L0 时钟和[板图接线](yadan.json)与两份原生约束（[灯](yadan_blink.pins.json)、[串口](yadan_monitor.pins.json)）逐脚核对。两种 RTL 独立按 Verilog-2001、SystemVerilog 解析；字级和通用门级 RTLIL 用 Yosys 直接读取、检查、转写。四条路径都用[外部台架](tb.sv)从顶层引脚回放，包括灯亮和串口发送中途停钟复位。

成功时标准输出为一份 JSON，见 [Actions 53167709465 的原件](../evidence/actions-53167709465/yadan.json)。检查 `negative.first` 中的实际首差、`pin_checks.rejected`、`recovered` 与 `external`。该目录是板级输入，只有它时 `implement` 应报 `E_DEVICE_DATA` 且不留下产物。设备数据、独立镜像恢复和实板条件见[第 194 阶段 EG4 记录](../../../docs/stage-194-eg4.md)。

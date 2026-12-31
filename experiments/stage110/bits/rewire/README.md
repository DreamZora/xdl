# 反转位序还是交换字节？

用显式根 `--library-root experiments/stage110/bits/rewire/lib` 导入 `rewire.order`。试用组件 [reverse_groups](lib/rewire/reverse_groups.xum) 将 W 位输入按 G 位一组颠倒组序，组内位序不变。W、G 为正整数，`W / G` 必须整除。零拍组合连线，没有状态和副作用。

- [单色行镜像](scanline.xum)：G=1，整个像素行按位反转，不要求整字节。单像素直通。
- [帧载荷换序](frame.xum)：保留最高 3 位状态，仅对低位整字节载荷用 G=8。例如载荷 `12 34 56` 变为 `56 34 12`。总长 14 位时载荷只有 11 位，编译器在 `frame.endian` 的除号处报 `E_DIV`，不会悄悄舍去 3 位。

固定短字段可直接[手写拼接](direct/)。可变宽度时复用同一个组序组件，不另设两种内建运算。两种调用都保留试用，未独立完成保留工程与配对修改。

## 验证

| 调用 | 总位宽 | 输入数 | 其中含 X |
| --- | --- | ---: | ---: |
| 镜像 | 1、5、13、65、129 | 672 | 425 |
| 换序 | 11、19、27、75、131 | 546 | 273 |

[逐项结果](results.json)中另有两份手写对照，复用 5 位和 27 位共 301 条输入。1、5 位穷举 0、1、X；较宽时逐位移动单热点与未知位，另测全零、全一、全 X 和混合模式。Python 参考分别反向读取字符与字节序列，检查每一个已知位与未知位的位置。解释器用[复位前寄存器](cold.xum)提供 X，硬件直接驱动含 X 的输入。双 RTL 和两级 RTLIL 各自综合前后逐位通过，12 个配置的 48 份输出经 Yosys `synth -flatten -noabc` 后均为 0 个组合单元、0 个触发器、0 级逻辑。布线仍有物理延迟，本项未测器件时序。

两种误接都能编译：将镜像的组宽改为整行，或把换序改成逐位反转。首个全零输入不能判错，第二项输入 1 分别得到 1 而非 16、8,388,608 而非 65,536。恢复接线后两项都通过。

从仓库根复测。实测使用 `b9e43c1a` 的默认 release、Python 3.14.4、Icarus 12.0、Yosys 0.52。需先将所用二进制放在 PATH 或传入相应路径。

```sh
d=experiments/stage110/bits/rewire
target/release/xumi "$d/frame.xum" --library-root "$d/lib" --emit sv
python3 -m experiments.stage110.bits.rewire target/release/xumi
```

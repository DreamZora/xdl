# 第 101 阶段　从两个等价表达式追到两颗 LUT

查错时应保留**共享表达式的全部来源和每条输出自己的路径**。[这个组合电路](../experiments/stage101/devices/origin/tap_pair.xum#L5-L9)写了两次 `a & b`。在通用综合网表里它们共用一个与门，在 HX1K-TQ144 上两条输出又分别计算了这个条件。只拿优化后留下的一个名字去标 Xumi 行号，会漏掉另一处来源。

## 四种输出发生了什么

[预先登记的判据](../experiments/stage101/devices/origin/README.md)见 `ec016136`。[实测记录](measurements/stage-101/devices/origin.json)保留各输出单元、引脚、源区间、布局位置与反例。用 `--verify-map` 核对四份实物和同一次构建的 `netmap`，回读声明、驱动运算符和操作数，再按每份网表自己的线号验证唯一驱动与连接。

| 产物 | 第 5、6 行与项对应的产物行 | 合并后留下的原单元来自 | 第 7 行无负载异或对应的产物行 |
| --- | --- | --- | ---: |
| SystemVerilog | 9、10 | 第 6 行 | 11 |
| Verilog | 12、13 | 第 5 行 | 14 |
| 字级 RTLIL | 24、37 | 第 5 行 | 50 |
| 门级 RTLIL | 26、37 | 第 5 行 | 48 |

1. **合并与删除。** Yosys 在 `proc -noopt` 后还有五个单元。`opt_merge` 把两个与门合成一个，其输出同时接到两路异或。第三个异或的输出既没有内部负载，也不接外部端口。`opt_clean -purge` 恰好删除它。消失的另一个与项名称仍有等价的双端负载，不能将其功能记为删除。
2. **功能复制。** 从清理后的同一图分别做 `synth -flatten -noabc` 与 `synth_ice40 -device hx`。前者为一个与门、两个异或门。后者的两颗 `SB_LUT4` 直接读顶层输入。按 I0 到 I3 顺序，`y` 使用 `0,c,b,a`，`z` 使用 `0,d,b,a`，两表均为 `0x3ccc`。第 8、9 行的两条输出路径分开，两表都实现第 5、6 行的共同条件。不能将等价的两个与项分别独占归给某颗 LUT。
3. **实际实现。** 种子 41，沿封装引脚、`SB_IO` 和活动的 `ICESTORM_LC` 反查，`y` 在 `X1/Y12/lc5`，`z` 在 `X1/Y13/lc6`。这里只计两条输出的逻辑，不将打包器常量或布线资源算成表达式副本。位流解包再打包逐字节相同。通用门、映射、布线与解码四种视图各穷举 16 组二态输入，只有 `a=b=1` 时反相 `c,d`，全部匹配。

在映射网表翻转驱动 `y` 的 LUT 表项 0，仅 `abcd=0000,0001` 的 `y` 翻转。给位流解码电路交换输出，8 组 `c≠d` 都在两端报错，首差 `0001` 为 `01→10`。恢复后再次核对所有正常视图。上述证据支持这一组合电路的端点和二态函数追踪。未从位流解码器的辅助线推断每根物理连线的 Xumi 作者，也不据此声明任意综合流程可逆。

## 复测

按[器件环境](stage-11.md)配置 PATH 和 `XUMI_ICE_ROOT`。使用 Yosys 0.52、nextpnr-ice40 0.9-3、IceStorm 和 Icarus 12.0。原始器件模型按 Verilog-2005 运行。工作目录须尚不存在。

```sh
python3 -m experiments.stage101.devices.origin --compiler target/release/xumi --work target/hx-origin
cmp target/hx-origin/results.json docs/measurements/stage-101/devices/origin.json
```

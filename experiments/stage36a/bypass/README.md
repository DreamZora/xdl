# 36a 补充 · 同步读新值的显式旁路

## 事前约定

同一份 256 × 16 带 DATA 镜像的 [RAM](../README.md) 改为 `read_new` 时，初试 Yosys 0.52 的 `synth_ice40 -device hx` 映射成 4,112 个触发器和 8,032 个 LUT。用普通 Xumi 在 `read_old` 上显式实现旁路，保留接口、时钟沿、吞吐和可见延迟。以下判据只用于这个配置。

- 用独立数组逐拍核对原写法和候选。读写同址时在该沿后返回掩码合并的新字，异址读取旧数组内容。读使能关闭时，即使同址再写也必须保持上次输出。同步复位清读口、禁止写入、保留数组内容。
- 同一版编译器输出 SV，在独立进程综合。要求候选保留一个带初值的 `SB_RAM40_4K`。单列寄存器及 LUT 成本。只据综合不能推断布局、频率或引脚行为。

## 结果和复查

[候选](Ram.xum)在读使能有效时把同址写掩码与写入数据分别寄存。无碰撞时掩码为零。它们与同步读旧值同时更新，掩码为 1 的位选择写入数据。地址越界禁止旁路。关闭读口同时保持两组旁路寄存器和读口。多出的状态为 2W 位，吞吐和延迟不变，输出增加组合选择。按位反相掩码用异或全一向量表达，`(forwarded & 0) -% 1` 使全一向量与掩码同宽。

[对照程序](check.py)从仓库根运行，使用 [DATA](../data.hex)。默认 Xumi 0.6.0 解释器逐拍对照独立数组，两种实现各通过 148,004 拍。其中 256 × 16 配置各 135,682 拍，枚举 65,536 个掩码，每次紧接一次关闭读口的同址全写。故意取消掩码寄存器的读使能保持，首差在第 259 拍沿后。另验深度与位宽分别为 1 × 1、3 × 8、5 × 65 的配置，含越界与复位。覆盖已知值输入，未证明任意参数与未知位等价。

```sh
python3 experiments/stage36a/bypass/check.py
target/release/xumi experiments/stage36a/bypass/Ram.xum --image DATA=experiments/stage36a/data.hex --emit sv -o target/bypass.sv
yosys -p 'read_verilog -sv target/bypass.sv; synth_ice40 -top Ram -device hx; check -assert; stat'
```

256 × 16 的 SV 直接综合至 HX。内置 `read_new` 得到 4,112 个触发器和 8,032 个 LUT。显式旁路得到一个 `SB_RAM40_4K`、105 个触发器与 134 个 LUT，核查 4,096 位初值。工程方案保留，编译器默认规则未改。

# 第 98 阶段　F65 综合网表中的未知位

**需要检查含 X 的波形时，保留实际网表，另存回放副本。** 对本次 Yosys 0.52 的通用触发器与 LUT4，按顺序用 `lut2mux; dffunmap` 后直接写 Verilog。八位掩码寄存器的 722 个事件中，原映射模型有 320 个偏离逐位参考，副本全部一致。仅展开使能仍有 166 个偏差。该结果适用于本页的映射和输入，不是器件模型的传播保证。

从仓库根运行。以下两份网表中，`mapped.v` 保留原表示，`replay.v` 只用于仿真。不要用后者计硬件代价，也不要在 `dffunmap` 与写出之间再用可能提取使能的优化。

```sh
d=experiments/stage98/properties/unknown
o=$(mktemp -d)
target/release/xumi "$d/PatchRegister.xum" --library-root stdlib --emit sv > "$o/dut.sv"
(cd "$o" && yosys -p 'read_verilog -sv dut.sv; synth -top PatchRegister -flatten -noabc; abc -lut 4; clean; write_json mapped.json; write_verilog -noattr mapped.v; lut2mux; dffunmap; write_verilog -noattr replay.v')
```

## 先用 Xumi 找到第一个差异

[第 92 阶段的状态参考](../experiments/stage92/maskedit/__init__.py)逐位枚举可能的旧值、新值与写选通，独立判断值和变化。当前[寄存器](../experiments/stage98/properties/unknown/PatchRegister.xum)与[组合模块](../experiments/stage98/properties/unknown/Unit.xum)均显式导入正式根的 `bit_ops.mask_merge`。以下命令无需外部仿真器。前者用未写 RAM、后者用首沿前寄存器注入 X，综合被测电路时直接驱动引脚。

```sh
d=experiments/stage98/properties/unknown
x=target/release/xumi
"$x" experiments/stage92/maskedit/Observe.xum --lib "$d/PatchRegister.xum" \
  --library-root stdlib --events "$d/PatchRegister.jsonl" --known-bits
"$x" "$d/Unknown.xum" --library-root stdlib --events "$d/Unit.jsonl" --known-bits
```

- **LUT 地址**：组合例旧值和新值都是 0，掩码全 X。Xumi 的 `merged` 为 0、已知掩码为 255，`changed` 确定为 0。LUT 模型以未知地址右移真值表，给出全 X。寄存器例的第 6 个事件同样写入与旧值相同的数据，LUT 模型将 `changed` 从 0 变成 X。用选择树展开 LUT 后，未知选择两侧相同的位仍确定。
- **使能**：第 8 个事件是第 4 个上升沿后。把全 1 按全 X 掩码写入 10101010，Xumi 的 `word` 值和已知掩码均为 170，即 1x1x1x1x。通用网表的 8 个反馈触发器各以 `apply & mask[i]` 使能。Verilog 的过程语句 `if (E)` 遇 X 时不写，因此读到 10101010。只把独立参考的未知使能改成保持，复现了这一路全部 722 个事件，包括第 46 个事件才出现的 `changed` 首差。展开 LUT 不会改变这种保持行为。

## 分别还原两类模型

[归档](measurements/stage-98/properties/unknown/results.json)按与独立预期不同的事件计数，同一事件多个引脚不同只计一次。V、SV、字级和门级 RTLIL 四路逐一执行，计数、首差和结构统计相同。两级 RTLIL 先由 Yosys 转写成 Verilog。原始输出和解释器均与预期一致。

| 同一输入的回放模型 | 寄存器偏差 / 722 | 组合偏差 / 571 |
| --- | ---: | ---: |
| 原始输出 | 0 | 0 |
| 通用综合，未跑 ABC | 280 | 0 |
| 通用综合再 `dffunmap` | 0 | 无触发器，未单跑 |
| `abc -lut 4` | 320 | 273 |
| LUT4 仅 `dffunmap` | 166 | 273 |
| LUT4 仅 `lut2mux` | 280 | 0 |
| LUT4 先 `lut2mux` 后 `dffunmap` | 0 | 无触发器，未单跑 |

寄存器映射共 19 个 LUT，组合共 18 个。寄存器映射的差异有 712 位从 X 变成确定值，120 位丢失确定位。组合映射只丢失确定位。未出现确定的 0 与确定的 1 相反。原输出的端口变化和寄存器状态均保留，统计没有把 X 当成通配符。

[扩宽复核](measurements/stage-98/properties/unknown/widths.json)覆盖第 92 阶段[全部 14 个位宽](stage-92-mask.md#未知位和硬件)，包含上述 8 位组合例。每路 28,184 个组合输入中，`merged` 和 `changed` 分别在 14,388 和 9,210 个输入丢失确定位，二者可以重叠。仅执行 `lut2mux` 后，每路恢复全部已测值。1～3 位穷举 0、1、X，其余为定向与固定随机样本。该扩宽结果只覆盖组合电路。

**二态形式证明**使用独立 Verilog 对照实际写出的网表，每路 4 份组合逻辑、6 份状态转移，共 40 份通过。组合覆盖任意二态输入，寄存器对任意二态旧状态与输入证明单个上升沿的结果。证明范围为八位设计。不能用二态等价代替 X 传播检查，也不能推及重汇合逻辑、异步时序、硬 RAM 或物理器件。

## 复测

[合同](../experiments/stage98/properties/unknown/README.md) `751bfa93`、[八位回放](../experiments/stage98/properties/unknown/__main__.py) `493753ad`、[扩宽脚本](../experiments/stage98/properties/unknown/widths.py) `4704abb4`。程序源码基线 `e6f26189`，小写库 `199a5880`。实测环境 Python 3.14.4、Yosys 0.52 含 ABC、Icarus 12.0。换版本时去掉 `--compare` 可查看实测统计，原反例可能因外部工具重写策略改变。

```sh
python3 -m unittest discover -s experiments/stage98/properties/unknown -t .
python3 -m experiments.stage98.properties.unknown --compiler target/release/xumi --compare
python3 -m experiments.stage98.properties.unknown.widths --compiler target/release/xumi --compare
```

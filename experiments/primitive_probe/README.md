# 能接上同名端口，复位仍会出错

对照 [XDL ShiftIn](../../examples/shift/next.xdl) 取 `W=1` 后直接生成的 Verilog-2001，和 [Yosys v0.52 的 iCE40 SB_DFFESR 仿真模型](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/cells_sim.v#L566-L580)。XDL 上升沿优先同步清零，该模型则先查使能，再决定清零或采样。测试台手写两个候选绑定，未改动编译器，未调用自动工艺映射。

## 复现

从仓库根运行。需要 Python 3.10+、Icarus Verilog 与 vvp，并明确传入相应版本的模型文件。本机用 Python 3.14.4、Icarus 12.0、Ubuntu 的 Yosys 0.52。若工具安装在其他位置，替换文件路径。

```sh
sh experiments/primitive_probe/check.sh /usr/share/yosys/ice40/cells_sim.v
```

[脚本](check.sh)为 Icarus 定义 `NO_ICE40_DEFAULT_ASSIGNMENTS`，所有输入都显式连接。[测试台](compare.sv)先复位，再写入已知旧值，逐一比较旧值、复位、使能和数据的 16 种二态组合。每次上升沿更新完毕后读值，另用独立表达式计算预期。未比较上电初值。

| 绑定 | 使能引脚 | 实测符合预期 | 旧值 1，复位 1，使能 0，数据任意 |
| --- | --- | ---: | --- |
| XDL 直接导出的 RTL | 由逻辑描述 | 16/16 | 清零 |
| 原语按同名信号接线 | `en` | 14/16 | 保持 1，两个数据值都错 |
| 原语加补偿逻辑 | `en \| rst` | 16/16 | 清零 |

反例也必须出现，脚本才会通过。另在临时副本把补偿改回直连，测试在第一个冲突组合（编号 12）报错。只测正常写入或始终使能的复位会漏掉它。

**证据边界。** [Lattice 技术库 3.3 第 18 页](https://www.latticesemi.com/-/media/LatticeSemi/Documents/TechnicalBriefs/FPGA-TN-02026-3-3-iCE40-Technology-Library.ashx?document_id=52206#page=18)的 1.7 节标题与图示是同步复位 R，紧随的文字却描述了置位 S。因此这里明确以所链接的开源模型为对照。未使用厂商模型、器件时序库、布局布线或实板。结果不说明硅上优先级、额外逻辑的实际资源开销或 Yosys 自动映射有错。把这个例子用于原语包验收时，还要核对目标单元、控制引脚、实际网表及时序。

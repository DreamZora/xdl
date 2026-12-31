# 第 141 阶段独立题：多钟快照与掩码表

用同一个带 LLVM ORC 的程序跑[预登记的两题](plan.md)。从仓库根执行：

```sh
python3 -m experiments.stage141hold /path/to/kit/xumi
```

主机检查器使用 Python 3.10+ 标准库、Icarus Verilog 及 Yosys；工具目录须在 PATH。
解释和 ORC 都由传入的 `xumi` 原生执行，无需安装 Python 工具或加载仓库库根。
单独试跑原生命令时，用第一个时钟电平初始化历史，再同时给两个上升沿：

```sh
xumi experiments/stage141hold/meters.xum --events - --engine orc --known-bits <<'DATA'
{"inputs":{"ca":0,"cb":0,"clear_a":1,"clear_b":1,"run_a":1,"run_b":1,"delta_a":9,"delta_b":12},"expect":{"a":null,"b":null,"old_a":null,"old_b":null}}
{"inputs":{"ca":1,"cb":1,"clear_a":1,"clear_b":1,"run_a":1,"run_b":1,"delta_a":9,"delta_b":12},"expect":{"a":0,"b":0,"old_a":0,"old_b":0}}
DATA
```

- [整数判据](oracle.py)按每域历史求和，掩码表按单独的位存放。两种有效沿组合、两种碰撞策略均须通过。
- [引擎检查](__main__.py)对照每个观测点、实际引擎、检查总数、第一处错误及其前缀；在同一会话里复用计划，失败后必须恢复初始状态。
- [硬件检查](hardware.py)独立解析两种 RTL，回放它们及两种 RTLIL 的综合前后结果。RAM 在 Yosys 通用综合后须保留 65 个独立的 `$_DFFE_PP_` 单元和各地址的命名；缺失或变化会中止探针检查。写入来自综合后触发器的数据、使能和输出，包含同值覆盖。

另在原题之外去掉镜像，用 14 个显式事件分别检验读新与读旧。三次写依次覆盖
`0x1001`、`0x0010`、`0x0fee`，第三次停读。核对 `--known-bits` 的逐位结果，包括
全未知、写成已知零、输出保持、恢复读取，以及复位后保留值。

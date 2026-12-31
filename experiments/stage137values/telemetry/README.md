# 遥测字：保留补码读数和最近两笔有效样本

在仓库根用本次构建的 `xumi` 运行。默认每条原始数据占 8 位，高两位是传感器编号，中间五位是补码读数，最低位表示故障。

```sh
d=experiments/stage137values/telemetry
target/release/xumi "$d/telemetry.xum" --sim "$d/short.jsonl"
target/release/xumi "$d/manual.xum" --sim "$d/short.jsonl"
```

两个版本都在上升沿更新。同步高复位和 `clear` 都优先于接收；`capture=0` 时保持。最近一笔不论好坏都更新 `latest`，只有无故障读数才进入 `history`。告警是寄存的故障标志或最近读数小于**当前**阈值。端口没有另加有效位，清零后如果阈值为正，零也会触发低值告警。

[六拍样例](short.jsonl)中第 2 拍输入 96 指传感器 1、读数 −16，触发低值告警。第 3 拍读数 15 与阈值相等，不告警。第 4 拍输入 193 报告故障，历史保持 15、−16；第 5 拍不接收。第 6 拍同时清零、接收，记录与历史都必须变零。

[原写法](manual.xum)逐段抽取输入，显式恢复补码，再在复位和清除两处重复字段。用[整体值](telemetry.xum)后，只有记录声明决定输入位序；`Sample.zero`、`Pair.zero` 既可初始化寄存器也可作组合选择。改变外部协议时仍要维护独立位序约定，不从信号名字猜测。

## 联合验证

从原写法开始，先只换记录清零，再换数组清零，最后改为直接解包。四个版本按相同输入、相同判据复跑，逐项检查硬件成本。

宿主机需 Python 3.11+、Linux x86-64、bubblewrap、Yosys、Icarus Verilog 和 vvp。验证器只向临时根挂载程序、基础动态库和当前例子的输入，清空环境并断网。解释、四路硬件生成及失败后撤销都在其中运行。宿主将实际导出的 Verilog、SystemVerilog、字级和门级 RTLIL 分别综合，以 Icarus 对照综合前后；RTLIL 先经 Yosys 转为 Verilog。两个 RTL 按各自语言标准独立解析后才接入测试台。

```sh
python3 -m experiments.stage137values.telemetry target/release/xumi
```

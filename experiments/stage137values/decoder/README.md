# 逐字节命令译码与半字节更新

在仓库根运行 [译码器](decoder.xum)。六个[启动事件](startup.jsonl)故意在首次同步复位前送入一条只改头部的指令。

```sh
d=experiments/stage137values/decoder
target/release/xumi "$d/decoder.xum" --events "$d/startup.jsonl" --known-bits
```

- `raw[7:6]` 为操作码，`[5:4]` 为目标，低四位为操作数。上升沿按复位、接收、保持的顺序更新。只改头部时保留旧操作数。输出是寄存的译码电平，保持不代表再次接收。
- 第 2 个事件的 `echo` 为 `0110xxxx`（已知掩码 240，值 96）。操作码 `01` 才是 `Operation.zero`，故清除请求为 1。`trace` 按先高后低记录最近两次接收的操作码，此时为 `xx01`。
- 第 4 个事件完整收到 213。保留码 `11` 不丢失，但合法位和两种请求均为 0。第 6 个事件同步清零整条记录和两项历史。此时操作码 `00` 为合法空闲，不发请求。

[原写法](manual.xum)用单元素数组解释原始位串，两处解码各需一次构造和索引。新版直接 `unpack(Item, raw)`，按声明位序恢复嵌套字段；复位改用 `Item.zero` 和 `History.zero`，不再逐字段维护。非法码仍须单独检查 `enum_valid`。

## 联合复测

从原写法开始，先只换记录清零，再换数组清零，最后改为直接解包。四个版本按相同输入、相同判据复跑，逐项检查硬件成本。

宿主需要 Python 3.11+、Linux x86-64、bubblewrap、Yosys、Icarus Verilog 和 vvp。

```sh
python3 -m experiments.stage137values.decoder target/release/xumi
```

逐一写入 256 个可能字节，对每个字节再改头和停收一次，连同启动共 1,542 个事件。独立模型用码表和字符串保留未知位。隔离环境先拒绝同宽异名的 `Reply`，再运行正例。宿主另对照 Verilog、SystemVerilog、字级与门级 RTLIL 的综合前后输出，按各自语言模式单独解析两个 RTL，RTLIL 经 Yosys 转为 Verilog 回放。

两版在相同输出路径上开销相同。Yosys `synth -flatten -noabc` 后均为 10 个触发器，最长组合链 3 级；门级直出 9 个组合单元，其余路径 10 个。两项历史的最新操作码与当前记录同值，综合后无需另存这一对位。这里测的是通用单比特逻辑，并非器件时序。

# 第 103 阶段：正交编码器独立修改

**四份终稿都通过。XDL 首稿用了保留字 `step`，只改名便通过了第二稿。** 另三份首稿即通过。XDL 终稿枚举了八种方向变化，综合后有 71 个通用单元；其余三份用位运算，各 34 个。收卷后用普通 XDL 写相同的位运算也得到 34 个单元。因此本题建议保留显式位运算，选用便于区分方向和合法性的名称；没有证据需要扩展语言。

## 从计数到判向，最容易漏掉的是下一拍

[原题](../experiments/stage103/transfer/sealed/task.md)要求把检测到变化就加一的计数器改为四倍频正交解码器。输入已经同步。每次有效采样按 `00→01→11→10→00` 判向，四位位置正反向回绕，合法移动置 `tick`。跳过一格时只置 `fault`，**错误相位仍是下次判向的基准**。暂停保持位置和相位，两个事件清零；回零命令即使遇到暂停也要采入相位。同步复位优先，清零全部状态。

[预登记](../experiments/stage103/transfer/README.md) `8e264104` 早于候选 `7348fd8b`。发题前复算封存承诺相符。四个同一默认模型设置的新会话只拿到各自语言材料、同一题面和六拍公开短例。收卷后在 `c5e7e9ac` 揭示[独立预期及七个反例](../experiments/stage103/transfer/sealed/check.py)。验收用静态 `target/stage103/final/kit/xdl`、Veryl 0.23.0、SpinalHDL 1.15.1、Chisel 7.17.0 与 firtool 1.162.0。复测入口见[归档说明](../experiments/stage103/transfer/README.md#揭示与复测)。

## 首稿、修复与交卷

| 语言及终稿 | 首稿 | 修订次数 | 终稿增行 / 删行 | 发题到交卷（秒） | 发题到隐藏验收结束（秒） |
|---|---|---:|---:|---:|---:|
| [Veryl](../experiments/stage103/transfer/answers/veryl/try-1/Trial.veryl) | 1/1 | 0 | 13 / 2 | 21.133 | 63.796 |
| [SpinalHDL](../experiments/stage103/transfer/answers/spinal/try-1/Trial.scala) | 1/1 | 0 | 12 / 3 | 24.349 | 54.910 |
| [XDL](../experiments/stage103/transfer/answers/xdl/try-2/Trial.xdl) | 0/1 | 1 | 10 / 4 | 26.411 | 47.982 |
| [Chisel](../experiments/stage103/transfer/answers/chisel/try-1/Trial.scala) | 1/1 | 0 | 9 / 2 | 23.484 | 40.436 |

- [XDL 首稿](../experiments/stage103/transfer/answers/xdl/try-1/Trial.xdl)第 13 行第 13 列被 [E_NAME](measurements/stage-103/transfer/xdl/try-1/public.txt) 拒绝，提示改用 `step_data`。作者在第 13、16、17 行改成 `moved`，无其他差异。首次编译结束为发题后 22.476 秒。第二稿通过[公开短例](measurements/stage-103/transfer/xdl/try-2/public.txt)。四份答卷都只改一个设计文件，额外改动文件数为零。
- [Veryl 的公开日志](measurements/stage-103/transfer/veryl/try-1/public.txt)含 Icarus 对 `always_comb` 常量索引的敏感列表提示，按整向量触发，回放通过。另见 [SpinalHDL](measurements/stage-103/transfer/spinal/try-1/public.txt) 和 [Chisel](measurements/stage-103/transfer/chisel/try-1/public.txt)。
- [时间记录](measurements/stage-103/transfer/collection.json)从各次发题调用前开始，交卷止于首个成功公开测试。隐藏验收在全部收卷后串行执行，含等待其他答卷及调度时间。四份均在 8 分钟内交卷。每种语言只有一个样本，模型具体修订和 token 未测，不能据此排列生产率或推断真人效率。

## 逐拍验收和故障

[模型](../experiments/stage103/transfer/sealed/check.py)只按输入和相位环上的距离算方向。1,553 拍按优先级分成复位 87、回零 213、暂停 492、合法移动 428、非法跳变 154 和不变 179 拍。合法移动包括正向回绕 22 次、反向回绕 67 次。首次复位前不约束初值；其后检查每个沿前和沿后的全部输出，共 3,105 个采样点。

[七个故障](measurements/stage-103/transfer/baseline.json)逐个注入[单独的参考电路](../experiments/stage103/transfer/sealed/specimen.sv)，模拟首差的拍、相位、信号和两侧数值都符合预期。按 0 起算，方向反转、事件残留、暂停仍采样、漏报错误、错误后不更新相位、暂停掩盖回零采样、下溢钳位分别在第 1、2、3、4、5、7、9 拍沿后暴露。例如第 4 拍从 01 跳到 10，故障版也报告错误；直到第 5 拍输入 00 时，故障版仍用 01 作基准，从 1 减到 0；正确结果是从 1 加到 2。这七处只计判据自查。

## 同一状态，方向逻辑的写法改变综合规模

[四份起点](measurements/stage-103/transfer/baseline.json)和[终稿](measurements/stage-103/transfer/collection.json)的 SystemVerilog 均经 Icarus 12.0 直接回放，并在 Yosys 0.52 `synth -flatten -noabc` 后重放相同输入。XDL 另验解释器、Verilog、结构级和门级 RTLIL，均通过。各起点均为 7 位状态、21 个单元；修改后均为 8 位状态，新增一位故障记录。下表为包含触发器的通用单元数。

| 实现 | SystemVerilog | Verilog | 结构级 RTLIL | 门级 RTLIL |
|---|---:|---:|---:|---:|
| Veryl、SpinalHDL、Chisel 各自终稿 | 34 | — | — | — |
| XDL 枚举终稿 | 71 | 71 | 71 | 73 |
| [事后对照：逐位判定](measurements/stage-103/transfer/control.json) | 34 | 34 | 34 | 36 |
| [事后对照：故障改用等值判定](measurements/stage-103/transfer/equality.json) | 37 | 37 | 37 | 39 |

[普通 XDL 对照](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage103/transfer/control/Trial.xdl)以 `changed = ab ^ prev` 检测变化。两位异或为 1 时移动，`bit_at(prev, 1) ^ bit_at(ab, 0)` 决定方向，两位相与表示非法跳变。仅把最后一项换成 `changed == 3`，同一路径多 3 个单元。两份事后对照都通过同一验收，未改动原答卷。差异取决于表达和综合选项；未测器件面积或频率。

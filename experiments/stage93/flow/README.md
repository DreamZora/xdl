# 缓冲器的替换条件

四类候选都接上升沿、同步高复位。复位沿取消在途项，忽略两端握手。否则沿前
`valid_in & ready_in` 计接受，`valid_out & ready_out` 计交付。两者同拍时
交付旧首项，空槽旁路交付新项。沿后用同一组输入观察更新后的引脚。源在阻塞时
应保持请求。没有不同步时钟、永久停顿保证或异步复位。

| 接口 | 容量 | 空时可直通 | 全满可同沿换入 | 载荷无效时 | 读口 |
| --- | ---: | --- | --- | --- | --- |
| 已有 std.flow.stored | 1 | 否 | 是 | 末次接收值 | 寄存器 |
| std.flow.skid | 1 | 是 | 否 | 0 | 寄存器和旁路 |
| std.flow.cut_ready | 2 | 否 | 否 | 0 | 寄存器 |
| std.queues.fifo | D | 否 | 是 | 0 | 组合，深度 2 用寄存器 |
| std.queues.sync_fifo | D | 否 | 是 | 0 | 同步，含预取，预取不扩容 |

以 `728c782b` 的 [11 拍反例](../../stage91/flow/__init__.py)、[手写两槽](../../../examples/fifo2/next.xdl)
和[普通 XDL 队列](../../../examples/storage/fifo.xdl)为基线。开发版 stored 使用
`cedfa971` 后的小写接口。W、D 分别为数据位宽和单词数，正整数，used 为 bits(D)
位，含当前可见首项。未在验证点内只提示。切断 ready 反传需要在全满弹出时
拒绝新项，不能无条件互换。

## 预先登记

1. [独立模型](model.py)穷举 W=1 时各可见状态和 16 种输入，核对 D=1、2、3
   及宽载荷、奇数深度、指针绕回、停顿、同步取消、重新满载。比较四种输出
   综合前后、已知值解释和适用的 ORC。逐项注入下游就绪错接，记录首次输出偏差，
   另查 W=0、D=0、数据宽度不符和缺少库根。对照综合后的正向、反向组合路径。
2. [UART](../../../examples/uart/UartTx.xdl) 与[变长记录](../../../examples/rle_fifo/BufferedRle.xdl)
   各自保留手写实现。比较沿前交付、实际输出和综合成本，重现历史 112 → 123 个单元。
3. [保留任务](hold/README.md)由独立作者封存，先提交实现，再揭题。不能为通过保留题改合同。
4. 冻结同一新修改题、题面和机器判据。两名独立 AI 分别用库、手写实现，在
   相同语法说明、编译器和十分钟预算下作答；保存首稿、首诊、修复及隐藏判据结果。
   只有一个样本对，不作效率排名；不可观测的模型版本或 token 单列。

从仓库根运行 `python3 -m experiments.stage93.flow.model` 自检判据；
综合与采样入口为 `python3 -m experiments.stage93.flow --compiler target/release/xdl --orc target/stage92/finalorc/release/xdl`。

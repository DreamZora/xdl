# 独立 AI 修改题

实现 conveyor.xdl.in，保留全部端口。把收到的字节沿 A → B → C → D 移动，不增减额外级数。所有模块同一上升沿，同步高复位。复位沿优先于所有交易并清空在途项。否则一个有效字节和接收端就绪在沿前同时成立就确认交付，沿后重算引脚。

- A 为一槽。空槽时输入直接供 B 使用，如果 B 不收则沿上暂存；满时只能输出已存项，不能同拍换入。A 的 ready 输出为槽空。
- B 为两槽，空时不直通，ready 输出为未满。两槽都满时，即使正要交付也不能同拍接收新项。
- C 为两项先入先出队列，全满可在弹出时同拍替换。D 同样，但容量为三项。两者空时不直通。C 首项使用寄存器或组合读，D 使用同步读，预取项算在容量中。同拍弹出和进入时交付原首项。
- 模块入口接 A，出口接 D。无效输出的 data_out 必须为零。hops 从高到低表示 A→B、B→C、C→D 各处的 valid & ready 组合值，counts 高两位为 C 的实际占用数，低两位为 D 的实际占用数。hops 不屏蔽复位，复位只改变沿上的状态与记账。

库版依次用 import std.flow、import std.queues 提供的 flow.skid、flow.cut_ready、queues.fifo、queues.sync_fifo。四者共同参数 W 为 8，后两者另传 D=2 与 D=3。共同端口 clk、rst、valid_in、data_in、ready_out、ready_in、valid_out、data_out 与本题同名。两个队列另有 used: uint[bits(D)] 输出。手写版用局部信号、寄存器和 RAM 完成，不使用任何库或生成器。

两名独立作者仅查本题、模板、docs/syntax.md、docs/storage.md、docs/modules.md 与同一程序的命令帮助。十分钟内各在自己的目录保存首稿 first.xdl 与终稿 final.xdl。先用 date +%s > start，再写代码，每稿用以下命令将诊断保存到 first.log 或 final.log。依次保留中间稿和编译结果，记录改动原因。完成后 date +%s > end。允许自行设计输入，不可读隐藏判据、其他答案、组件源码或其它案例。

```sh
source target/p38/env.sh
target/release/xdl <稿件路径> --library-root experiments/stage93/flow/lib --emit sv > /dev/null 2> <日志路径>
```

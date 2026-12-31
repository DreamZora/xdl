# 双钟票号核销：检查实际交付，而不是沿后的队首

在仓库根运行下面的命令。第一条只用原生程序，第二条另需显式提供 Yosys；第三条用 Python 3.10+ 标准库作宿主裁判，检查全部轨迹、两份独立修改及求解反例。

```sh
h=experiments/stage134properties/hold
x=target/release/xumi
"$x" properties "$h/tickets.xum" --events "$h/tickets.jsonl" \
    --ordered ticket receipt --domain issue --accept push space \
    --deliver-domain claim --deliver valid take
"$x" verify "$h/route.xum" --equiv "$h/route_swap.xum" --yosys "$(command -v yosys)"
python3 "$h/check.py" "$x" "$(command -v yosys)"
```

## 首轮漏报反例，修复后按原题复测

[预登记](../../through136/README.md)后，独立会话按 [16995004 的账本](plan.md)先固定输入和首差，再运行冻结版 `ed4f09f4`。四槽队列每笔 6 位，写端上升沿、读端下降沿，两侧共用异步复位。第 20 行同时接收 4、交付 37；此时若取沿后队首就会错记为 10。第 38 行两端都无沿，复位仍取消 55 和 44。重启后连续接收两个 37，应当交付两次。工具报告和下表均按 **1 起的输入行号**，比预登记的事件号大 1。

| 输入 | 接收 / 正确交付 / 取消 | 未决 | 修复版 `d44efda7` |
| --- | --- | --- | --- |
| 前 8 行 | 0 / 0 / 0 | 空 | `not_triggered`，退出 3 |
| 前 20 行 | 4 / 1 / 0 | 10、61、4 | `pending`，退出 3 |
| 前 38 行 | 6 / 4 / 2 | 空 | `sampled`，退出 0 |
| 前 62 行 | 9 / 6 / 2 | 8 | `pending`，退出 3 |
| 全部 65 行 | 9 / 7 / 2 | 空 | `sampled`，退出 0 |
| 第 20 行阻止出队 | 4 / 1 / 0 | 10、61、4 | 第 24 行应为 10，实际 37，退出 1 |
| 第 54 行阻止出队 | 9 / 6 / 2 | 8 | 第 60 行应为 8，实际 37，退出 1 |

冻结版前五项符合预期。两次故障均返回 `error`、退出 2：`expected combinational or single-clock synchronous IR; latches unsupported`。多域错误追踪走了单钟路径，因此首次迁移失败。修复后两例都返回 `counterexample`，保留截至首差的输入和 `claim` 域的 `Tickets.receipt` 来源。这是原题回归。边沿核对使用事件解释器，不推断停钟后最终必达，也不证明物理跨域安全。

单独重放第一次故障，将下式的 20 改为 54 可重放第二次：

```sh
sed '20s/"block":0/"block":1/' "$h/tickets.jsonl" |
    sh "$h/pair/native/check.sh" "$x" "$h/tickets.xum" -
```

## 哪些结论可以超出 8 步

在 `d44efda7` 上用 Yosys 0.52、SystemVerilog 入口，检查深度为 8。[裁判](check.py)把形式求解返回的输入分别交给原电路和故障电路重放。

- **有界等价**：[Stamp](stamp.xum) 用 `ticket & 63` 代替 `ticket`。时序 `verify --equiv` 从复位后第 2 步查到第 8 步，报告 `bounded`。
- **完整证明**：两份组合选择器的 `verify --equiv` 报告 `proved`，另用选择真值逐项检查两份设计共用的 8,192 种输入。Stamp 的 `properties --past ticket receipt --formal sv` 也报告 `proved`：复位后确有可检查的义务，且从任意二态初值走完[一拍历史窗口](../../../docs/stage-118.md)均成立。这个结论只针对上一拍关系。
- **反例**：把 Stamp 的下一票号改成 `ticket ^ 1`，等价和历史检查均有反例。历史检查给出的第 2 拍输入 43 在第 3 拍沿前读到 42，独立重放相符。求解器可选其他票号，判据是上一拍票号的最低位被翻转。

## 两份限时独立修改

两会话同用 `d44efda7`、默认模型设置、[相同起点和公开样本](pair/task.md)，每份限 15 分钟，首稿后最多两次公开诊断修改。分别在 UTC 2026-12-29 17:01:58 和 17:02:07 开始，从第一次到最后一次命令各 20 秒。模型具体修订、token 和单独工具等待未测。

- [显式宿主对照](pair/explicit/check.sh)首稿通过，51 行。需自行同步时钟极性、复位优先级、沿前值、双握手、队列和终态判断。用前一行的沿后输出作当前沿前值，只适用于本题这类输出仅依赖状态的电路。
- 原生组[首稿](pair/native/first.sh)给复位脚额外指定 `--cancel rst`，公开检查报 `expected a data pin, got rst`，退出 2。去掉该项后由域处理复位，[修订稿](pair/native/check.sh)通过，6 行。仍须选择域、握手条件和票号引脚。

两份定稿各通过表中 7 项隐藏检查，只修改核销命令，均无误改。两组复用同一个硬件设计和事件仿真；没有给电路加状态，不以此推断综合、物理代价或人类效率。

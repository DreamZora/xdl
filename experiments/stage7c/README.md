# 7c 独立验收约定

在仓库根运行 `python3 -m unittest experiments.stage7c.test_oracle` 核对预期。完整验收入口为 `python3 -m experiments.stage7c --compiler target/release/xumi`，使用 Icarus 与 Yosys。

输入为 `UartTx[DIV]` 和现有 `Fifo2[W=8]`。上升沿同步高复位，复位沿不接收。其余沿前 `valid_in && ready_in` 时接收一个字节，首字节经队列于下一拍沿后开始。满队若正要取走队首，允许同拍接收。串行线 `tx` 空闲高，一个起始低，8 位低位先发，一个停止高，每位 DIV 拍。排队字节无额外帧间空拍。禁止取用队列及发送器的内部状态作测试台判据。

[独立预期](oracle.py)按握手预约绝对发送时段。逐拍检查沿前和沿后的 `ready_in` 与 `tx`，第一拍沿前未知。DIV 取 3 和 8，分别执行以下测试。

- 连续输入 `00 ff 55 a3`，第一拍复位，第 2 拍接收，第 3 拍起始。另用覆盖全部字节值的 256 帧突发，队满时保持输入，检查每次背压和满队同拍出入。
- 发出 `13` 的第 4 个数据位时复位，队内还有 `42 b9`，输入保持 `de`。复位后应清空队列并立即回到高电平，仅发送新输入 `5a c7`。
- 仅送 `00 ff`，把停止位的结束条件提前一拍，避免首错被满队握手掩盖。第 1 帧停止位最后一拍应为 1，实际为 0。DIV 为 3、8 时分别是第 32、82 拍。首个正确帧的计时截止到下一帧起始，确保能检查停止位长度。
- 同一进程按原样、重复、改 DIV、仅移动源行、缩短停止位、修复顺序构建，与各自独立冷构建对照。每次重放从复位开始，顶层变更应复用 Fifo2。

## 入口与结果

[使用和测量说明](../../docs/stage-7c.md)列出两个版本的复现命令、首错位置、原始结果和计时边界。`examples/uart/short.jsonl` 可直接用于默认参数的 `--sim`。它只观测到下一帧开始，完整验收由 Python 生成逐拍激励。

```sh
python3 -m unittest discover -s experiments/stage7c -t .
python3 -m experiments.stage7c --compiler target/release/xumi --json target/uart.json
cargo run --locked --release --example measure_uart > target/uart-edits.csv
python3 -m experiments.stage7c.measure --compiler target/release/xumi --rounds 1 --bursts 1 --csv target/uart-smoke.csv
```

首条验收检查固定的源文件和激励摘要。调整预期需要先核对握手、逐位序列、复位与失败位置，再更新摘要。计时工具每轮对三条路径做相同的引脚核对，另起进程测峰值，需 GNU time。

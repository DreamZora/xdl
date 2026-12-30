# 在工程里组合标准库

当前标准库示例 [Blend](Blend.xdl) 使用 `numeric.round_even`、`bit_ops.mask_merge` 和 `queues.delay`，检查复位、停顿、推进和空泡。默认示例的六拍全部带预期。其他旧名见[迁移表](../../stdlib/README.md#组件改名与迁移)。

```sh
cargo build --release --locked --bin xdl
target/release/xdl examples/std/Blend.xdl --library-root stdlib --sim examples/std/blend.jsonl
```

## 一条命令，两个接收端

[命令派发器](dispatch.xdl)用 `std.stream` 将仲裁、弹性槽、FIFO、两级流水和广播接在一起。`Job` 里的操作码、标签和补码增量保持为一条记录。用 `connect` 连接端点时，数据与有效位向前，`ready` 向后。

```sh
target/release/xdl examples/std/dispatch.xdl --library-root stdlib --sim examples/std/dispatch.jsonl
```

[九拍预期](dispatch.jsonl)中，第 2、3 拍分别接收 13、5。第 7 拍只有执行端接收 13，审计端停顿。第 8 拍审计端补收 13 后，两个接收端都能看见 5，第 9 拍同时取走。查看[各级状态与代价](../../docs/stage-126.md#选择缓冲还是流水)时，注意 `used` 只计 FIFO 里的命令。

## 累计用量并区分刚好用完与超额

[额度计数器](quota.xdl)只计入 `grants` 选中的请求。三路 4 位无符号请求可同时获准。`sum_tree` 计算本拍合计，`sat_add` 把它加到当前 6 位计数。同步复位或 `clear` 优先，清空计数和超额标志，但不改变当拍的组合合计。

```sh
target/release/xdl examples/std/quota.xdl --library-root stdlib --sim examples/std/quota.jsonl
```

[八拍输入](quota.jsonl)中，第 3 拍 45 加 18 刚好达到 63，`exceeded=0`。第 4 拍再加 1，计数保持 63，`exceeded=1`，直到第 6 拍清除。

## 在两个时钟之间按组传递记录

[双钟通路](transport.xdl)用 `gather` 每两条记录组成一个数组，用 `crossing` 把整组送进异步 FIFO，再用 `scatter` 逐条交付。`path` 在发送块例化，但其输出属于接收域，所以把 `connect path.dst -> split.src` 写在 `sync rx`。仿真时显式驱动两端时钟。按各自上升沿**之前**的 `valid & ready` 计算交付。

```sh
target/release/xdl examples/std/transport.xdl --library-root stdlib --events examples/std/transport.jsonl
```

[58 个事件](transport.jsonl)中，源端先送入 19、14、24、3。19 的高位 `ok` 为 1，低四位 `delta` 为 3。目的端停钟又恢复，第 23 个事件后看到 19，直到第 27 个事件才取走；此时沿后已经能看到 14。第 35 个事件接收了 10，随后复位取消这半组。重启后只交付新组的 18 和 28。

## 一个位置，两路独立读取

[位置读出器](position_log.xdl)把 8 位格雷码解为位置，加上 7 位有符号偏移后按 256 回绕。用 `+& 0` 将偏移符号扩展到 8 位，`as_uint` 保留位型。广播槽向两端各交付一次：低路直接读位置，高路读修正后的格雷码。两路同一时钟，不能靠格雷码转换跨域。

```sh
target/release/xdl examples/std/position_log.xdl --library-root stdlib --sim examples/std/position_log.jsonl
```

[十拍输入](position_log.jsonl)中第 2 拍输入位置 1，`offset=126` 的七位补码表示 −2。修正结果为 255，对应格雷码 128。第 3 拍低路先取走，第 4 拍不能重复领取。第 5 拍高路取走时同时换入下一项。第 8 拍同步复位取消待交付项。

## 两路告警配对与双读日志

[告警记录器](alert_log.xdl)将两路告警掩码用 `merge` 轮询合并，再用 `join` 把第 n 个掩码与第 n 个测量值配对。它统计同时置位的告警数，只向最低置位编号对应的地址写入幅度。全零掩码仍消费本次配对，但不写表。采样和读取在同一个时钟域。

```sh
target/release/xdl examples/std/alert_log.xdl --library-root stdlib --sim examples/std/alert_log.jsonl
```

[13 拍预期](alert_log.jsonl)中，第 2 拍两路同时请求，A 先被接受。第 3 拍收到八位补码 −128。第 4 拍停顿，输出保持掩码 9 对应的计数 2 和编号 0。第 5 拍写入 128，低读口在同址读取时取得新值。第 12 拍复位取消半对数据，清空读输出但保留存储内容；第 13 拍两口读回 3 和 9，`readings=2307`。只有非复位沿的 `write_request` 才表示实际写入。

## 历史试用库示例

以下示例显式选择 `experiments/stdlib`，沿用实验时的名称。

从仓库根运行 `cargo build --release --locked`。每条命令只绑定调用者实际导入的库。把 `--sim 文件` 或 `--events 文件` 换成 `--emit signature` 查顶层端口与时钟，换成 `--emit netmap` 查实例、参数和实现来源。

```sh
xdl=target/release/xdl
"$xdl" examples/std/MaskedPick.xdl --library std.bits=experiments/stdlib/std/bits.xdl \
  --sim examples/std/MaskedPick.jsonl
"$xdl" examples/std/Quantize.xdl --library std.numeric=experiments/stdlib/std/numeric.xdl \
  --sim examples/std/Quantize.jsonl
"$xdl" examples/std/GrantPair.xdl --library std.arb=experiments/stdlib/std/arb.xdl \
  --library std.flow=experiments/stdlib/std/flow.xdl --sim examples/std/GrantPair.jsonl
"$xdl" examples/std/StoredFifo.xdl --library std.flow=experiments/stdlib/std/flow.xdl \
  --library std.storage=experiments/stdlib/std/storage.xdl --sim examples/std/StoredFifo.jsonl
"$xdl" examples/std/LevelMonitor.xdl --library std.cdc=experiments/stdlib/std/cdc.xdl \
  --events examples/clocks/level.jsonl
```

- [MaskedPick](MaskedPick.xdl) 先按掩码更新 W 位候选，再挑最低置位。第一行候选为 3，选中 1，`multiple=1`。`changed` 比较合并前后的整字。优先策略和是否写回由调用者决定。
- [Quantize](Quantize.xdl) 先最近偶数舍入，再补码饱和。令 R=W−F+1。为算出 R 位有符号残差 `rounded − data_out`，先把截到 N 位的结果符号扩回 R 位。因此这里额外限制 `2 ≤ N < R ≤ 2N`。第 5 行 511 得到 64，限幅到 15，残差 49。`inexact` 只描述小数，`clipped` 只描述限幅。
- [GrantPair](GrantPair.xdl) 显式把来源和载荷同存。第 4 拍沿前队列满，先交付 A 的 43，两个 `take` 均为 0。沿后显示 B 的 149，下一拍才恢复接受。输入应分别使用 `valid_a & take_a`、`valid_b & take_b` 判断交付。`ready_in` 只表示队列有空间。
- [StoredFifo](StoredFifo.xdl) 一级缓冲接 D 项队列，容量 D+1。第 2 拍沿后首字只在缓冲，第 3 拍沿后队头可见，最早第 4 拍交付。第 10 拍从全满同时出入，沿前读旧项。总占用为 `staged + fifo_used`。接口允许增加一拍和一个槽时才可放在原队列前。
- [LevelMonitor](LevelMonitor.xdl) 复用[显式事件](../clocks/level.jsonl)检查源上升沿、目的下降沿、停钟及同时沿。单个长稳电平可见，短脉冲可能漏掉。

[接口范围及复位合同](../../experiments/stdlib/std/README.md) · [验证工具](../../experiments/stdlib/verification/README.md) · [综合前后对照](../../docs/stage-22.md)

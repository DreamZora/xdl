# 在工程里组合标准库

从仓库根验证全部示例。组合电路和单时钟电路使用[逐拍测试](xumi.toml)，双时钟电路使用[显式事件](events.toml)。两个清单都指定了[标准库根](../../stdlib/README.md)。

```sh
cargo build --release --locked --bin xumi
target/release/xumi project examples/std/xumi.toml --matrix
target/release/xumi project examples/std/events.toml --matrix --events
```

## 逐位选择、舍入与限幅

```sh
xumi=target/release/xumi
"$xumi" examples/std/Blend.xum --library-root stdlib --sim examples/std/blend.jsonl
"$xumi" examples/std/MaskedPick.xum --library-root stdlib --sim examples/std/MaskedPick.jsonl
"$xumi" examples/std/Quantize.xum --library-root stdlib --sim examples/std/Quantize.jsonl
```

- [Blend](Blend.xum) 将最近偶数舍入、掩码更新与可停顿流水线串联。停顿时组合结果仍然可见，流水线中的数据保持。
- [MaskedPick](MaskedPick.xum) 先按掩码更新候选，再清除最低置位，用异或找回该位。[第 1 行](MaskedPick.jsonl)候选为 3，选中 1，剩余 2，所以 `multiple=1`。
- [Quantize](Quantize.xum) 将补码输入舍入到 R = W − F + 1 位，再饱和到 N 位。[第 5 行](Quantize.jsonl)中 511 舍入为 64，限幅到 15，残差 49。`inexact` 表示舍去了非零小数，`clipped` 表示发生限幅。

把 `--matrix` 换成 `--config quantize_one_bit` 可看 [N = 1 时的 −1 和 0](one_bit.jsonl)；换成 `--config quantize_same_width` 可看 [N = R 时的零残差](same_width.jsonl)。`N_UNVERIFIED_PARAMS` 表示参数超出组件标注的验证样本，仍会核对每条向量。

## 辨别两种满队列握手

```sh
target/release/xumi examples/std/GrantPair.xum --library-root stdlib --sim examples/std/GrantPair.jsonl
target/release/xumi examples/std/StoredFifo.xum --library-root stdlib --sim examples/std/StoredFifo.jsonl
```

- [GrantPair](GrantPair.xum) 用 `stream.merge` 轮流选源，把来源和数据作为同一条记录送入双向隔断的 `stream.cut`。第 4 拍沿前两个槽都满，交付 A 的 43 时不能接收新项；沿后队头变成 B 的 149。输入交付看各自的 `valid_a & take_a`、`valid_b & take_b`，`ready_in` 只表示还有空槽。
- [StoredFifo](StoredFifo.xum) 用 `flow.stored` 暂存一项，后接 D 项 `queues.fifo`。第 10 拍从全满状态同时出入，沿前读出旧项。总占用为 `staged + fifo_used`，容量 D + 1。

## 在两个时钟之间传递稳定电平

[LevelMonitor](LevelMonitor.xum) 显式例化[电平同步器](../clocks/level.xum)，源端上升沿更新，目的端下降沿采样。[事件序列](../clocks/level.jsonl)包含停钟和同时沿。短脉冲可能落在两个采样沿之间，不适用这个电路。

```sh
target/release/xumi examples/std/LevelMonitor.xum --lib examples/clocks/level.xum \
  --events examples/clocks/level.jsonl
```

## 一条命令，两个接收端

[命令派发器](dispatch.xum)用 `std.stream` 将仲裁、弹性槽、FIFO、两级流水和广播接在一起。`Job` 里的操作码、标签和补码增量保持为一条记录。用 `connect` 连接端点时，数据与有效位向前，`ready` 向后。

```sh
target/release/xumi examples/std/dispatch.xum --library-root stdlib --sim examples/std/dispatch.jsonl
```

[九拍预期](dispatch.jsonl)中，第 2、3 拍分别接收 13、5。第 7 拍只有执行端接收 13，审计端停顿。第 8 拍审计端补收 13 后，两个接收端都能看见 5，第 9 拍同时取走。查看[各级状态与代价](../../docs/stage-126.md#选择缓冲还是流水)时，注意 `used` 只计 FIFO 里的命令。

## 接收乱序响应，按发出顺序交付

[三槽窗口](retirement.xum)用 `stream.reorder` 在请求发出时预留结果槽。对比 `available`（能预留的槽数）与 `waiting`（还没收到结果的请求数）。结果先到只会减少后者；按发出顺序交付才归还槽位。

```sh
target/release/xumi examples/std/retirement.xum --library-root stdlib --sim examples/std/retirement.jsonl
```

[13 拍输入](retirement.jsonl)中，前三个响应按标签 1、2、0 返回。标签 1 的 `response=18` 表示失败位为 1、数值为 2。按**沿前**引脚计，第 5 拍的重复响应和第 9 拍的非法标签 3 被拒绝。第 8～11 拍依次交付 9、18、7、11；第 8 拍交付和新发同时发生，标签 0 立即复用。末拍复位取消未返回的请求，上游也必须撤销旧响应。

## 让有效掩码和帧尾随数据一起排队

[分组器](packetizer.xum)用 `stream.repack` 把每拍三个输入字节紧排成每拍两个字节。把数据、有效掩码与尾标一起存成一条 `Packet`，先经 `stream.cut` 切断正反向组合路径，再交给深度 2 的 `stream.ram_fifo`。`used` 只统计 RAM 队列。

```sh
target/release/xumi examples/std/packetizer.xum --library-root stdlib --sim examples/std/packetizer.jsonl
```

[18 拍输入](packetizer.jsonl)的第 2 拍，`src_keep=5` 从 `0x02ff01` 选出 1 和 2。接收端阻塞，队列在第 5 拍沿后占满。第 10 拍起首帧依次交付 `0x0201`、`0x0403` 和 `0x0005`，末项只有一个有效字节。第 16 拍沿前的空尾带有 `dst_valid=1` 和 `dst_last=1`，不能因掩码为零而忽略。

## 一组传完再换源

[两路字节流](group_mux.xum)共用一个输出。每个来源的 `last` 位跟随自己的字节，只有该路被选中时才决定是否结束一组。第 0 路占 `words` 的低字节。无效时或组中空拍，数据和授权都为零。

```sh
target/release/xumi examples/std/group_mux.xum --library-root stdlib --sim examples/std/group_mux.jsonl
```

[12 拍输入](group_mux.jsonl)中，第 1 路先送 177，首拍受阻。即使第 0 路也请求，第 3 拍仍由第 1 路交付。第 4 拍原来源暂时无数据，`grant=0`；第 5 拍尾字节 178 受阻，第 6 拍沿前才交付。第 0 路的 10 要到第 7 拍才交付。第 11 拍同步复位取消未完的组；复位沿不计交付。

## 将检查结果按目的地汇合

[检查点收集器](inspection.xum)每组对每个检查点收一项。`stream.arbitrate` 按来源轮转，`stream.route` 用结果高两位选目的地，`stream.join_many` 分别暂存并在收齐后交出一组。输入方须保证本组不会先重复发送某个检查点而阻塞尚缺的检查点。

```sh
target/release/xumi examples/std/inspection.xum --library-root stdlib --sim examples/std/inspection.jsonl
```

[11 拍输入](inspection.jsonl)中，第 2～4 拍按来源顺序接受 17、3、13；按检查点顺序从低位到高位是 3、13、17，每项 5 位，所以 `frame=17827`。第 5 拍保持本组；第 6 拍交付的同时收下下一组首项。第 10 拍目的地为 3，越界导致 `miss=1`，未接受数据，随后复位取消该输入。

## 累计用量并区分刚好用完与超额

[额度计数器](quota.xum)只计入 `grants` 选中的请求。三路 4 位无符号请求可同时获准。`sum_tree` 计算本拍合计，`sat_add` 把它加到当前 6 位计数。同步复位或 `clear` 优先，清空计数和超额标志，但不改变当拍的组合合计。

```sh
target/release/xumi examples/std/quota.xum --library-root stdlib --sim examples/std/quota.jsonl
```

[八拍输入](quota.jsonl)中，第 3 拍 45 加 18 刚好达到 63，`exceeded=0`。第 4 拍再加 1，计数保持 63，`exceeded=1`，直到第 6 拍清除。

## 在两个时钟之间按组传递记录

[双钟通路](transport.xum)用 `gather` 每两条记录组成一个数组，用 `crossing` 把整组送进异步 FIFO，再用 `scatter` 逐条交付。`path` 在发送块例化，但其输出属于接收域，所以把 `connect path.dst -> split.src` 写在 `sync rx`。仿真时显式驱动两端时钟。按各自上升沿**之前**的 `valid & ready` 计算交付。

```sh
target/release/xumi examples/std/transport.xum --library-root stdlib --events examples/std/transport.jsonl
```

[58 个事件](transport.jsonl)中，源端先送入 19、14、24、3。19 的高位 `ok` 为 1，低四位 `delta` 为 3。目的端停钟又恢复，第 23 个事件后看到 19，直到第 27 个事件才取走；此时沿后已经能看到 14。第 35 个事件接收了 10，随后复位取消这半组。重启后只交付新组的 18 和 28。

## 一个位置，两路独立读取

[位置读出器](position_log.xum)把 8 位格雷码解为位置，加上 7 位有符号偏移后按 256 回绕。用 `+& 0` 将偏移符号扩展到 8 位，`as_uint` 保留位型。广播槽向两端各交付一次：低路直接读位置，高路读修正后的格雷码。两路同一时钟，不能靠格雷码转换跨域。

```sh
target/release/xumi examples/std/position_log.xum --library-root stdlib --sim examples/std/position_log.jsonl
```

[十拍输入](position_log.jsonl)中第 2 拍输入位置 1，`offset=126` 的七位补码表示 −2。修正结果为 255，对应格雷码 128。第 3 拍低路先取走，第 4 拍不能重复领取。第 5 拍高路取走时同时换入下一项。第 8 拍同步复位取消待交付项。

## 两路告警配对与双读日志

[告警记录器](alert_log.xum)将两路告警掩码用 `merge` 轮询合并，再用 `join` 把第 n 个掩码与第 n 个测量值配对。它统计同时置位的告警数，只向最低置位编号对应的地址写入幅度。全零掩码仍消费本次配对，但不写表。采样和读取在同一个时钟域。

```sh
target/release/xumi examples/std/alert_log.xum --library-root stdlib --sim examples/std/alert_log.jsonl
```

[13 拍预期](alert_log.jsonl)中，第 2 拍两路同时请求，A 先被接受。第 3 拍收到八位补码 −128。第 4 拍停顿，输出保持掩码 9 对应的计数 2 和编号 0。第 5 拍写入 128，低读口在同址读取时取得新值。第 12 拍复位取消半对数据，清空读输出但保留存储内容；第 13 拍两口读回 3 和 9，`readings=2307`。只有非复位沿的 `write_request` 才表示实际写入。

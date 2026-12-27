# 第 16 阶段　V1 长轨迹的内存

[F24](stage-12a.md) 的新选项仅影响 `--session-v1` 中带 `sim` 或 `events` 的请求。省略或传 `false` 保持原回复。示例从仓库根执行。

```sh
printf '%s\n' '{"version":1,"top":"examples/clocks/level.xdl","events":"examples/clocks/level.jsonl","stream_trace":true}' | target/release/xdl --session-v1
```

有轨迹时先写 `trace` 数组，其他字段在其后。仍然一行一个 JSON 对象，只在读到完整回复并检查 `ok` 后判定结果。开始仿真之前失败时不添加空轨迹。运行中失败保留原前缀，捕获包按原始 CLI JSONL 增量计算摘要。写出失败则终止该会话，残行无效。大于 64 KiB 的完整轨迹可以分段到达。客户端按整行解码仍需存放一行。

[回归](../tests/stream_trace.rs)覆盖无输入、未知位、首行错误、跨缓冲区首错、下一请求、捕获后删除原激励再离线重放和显式 ORC。代码见 `cade395`。旧版回复与候选默认路径在下面的同一负载内逐字节一致。流式路径只移动顶层 trace 字段，数组内容也与批量 CLI 对齐，包括末项摘要。

## 七轮交错对照

使用 [Fifo2](../examples/fifo2/next.xdl)，131,072 拍，输入 8,070,144 字节。Linux x86-64，Rust 1.93.1，LLVM 21.1.8，Python 3.14.4。基线 `f3d6050`，候选 Rust 源码截至 `24321f7`。按单进程统计，P50 与 P95 取排序后第 4 和第 7 个样本。下表比较候选的两种模式。

| 引擎与输出 | 总字节 | 峰值 RSS 中位数 / P95，KiB | 墙钟中位数 / P95，ms |
| --- | ---: | ---: | ---: |
| [解释器](../experiments/session_trace/interpreter.json) 默认 | 15,900,317 | 28,264 / 28,456 | 415.7 / 422.8 |
| 解释器先写轨迹 | 15,900,317 | 13,052 / 13,144 | 321.0 / 368.6 |
| [ORC](../experiments/session_trace/orc.json) 默认 | 15,900,309 | 94,956 / 95,720 | 575.9 / 685.7 |
| ORC 先写轨迹 | 15,900,309 | 79,596 / 79,796 | 469.9 / 571.0 |

[复测与原始判据](../experiments/session_trace/README.md)。两种引擎的峰值中位数均减少约 15 MiB。同期有其他构建和试验，耗时仅代表这次测量。没有打开捕获或额外输出。输入快照、全部编译产物和可选捕获包仍会占内存。需要逐拍往返时沿用 CLI 的 `--sim -` 或 `--events -`。

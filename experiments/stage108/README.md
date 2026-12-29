# 单槽广播与独立背压

试用库根为 `experiments/stage108/lib`。从仓库根运行：

```sh
d=experiments/stage108
target/release/xdl "$d/split.xdl" --library-root "$d/lib" -P W=8 --emit sv
```

[试用组件](lib/trial/broadcast.xdl)沿用[第 97 阶段逻辑](../stage97/additions/scatter/lib/trial/broadcast.xdl)。`import trial.flow` 后例化 `flow.broadcast[N = 2, W = 8]`。正整数 N 为接收端数，W 为每词位数。第 i 路用 `ready_out` 和 `valid_out` 的第 i 位、`data_out` 中从 W×i 开始的 W 位。无效路数据为零。[两路示例](split.xdl)把低位接 A、高位接 B。

- 上升沿、同步高复位。复位沿取消所有未交付副本，不接受也不交付；复位不会组合屏蔽沿前的旧引脚。
- 非复位沿按沿前值握手。上游须保持有效和数据直到 `ready_in` 或复位。每个接受的词只存一份，各路分别在第一次有效且就绪的沿交付一次。最早下一沿交付，无直通，最后一路交付的同沿允许接受新词。
- 一个 W 位词和 N 个待确认位。任一路持续停顿都会阻止下一词进入。存在 `ready_out` 到 `ready_in` 的组合路径，不能接成组合环；不能用于跨域或允许丢给慢接收端的广播。

公开两路判据和故障输入由第 109 阶段先行冻结于 `34ab79f4`。再用命令派发和测量值成组的独立事务参考，对照原双路分发与参数化版本，核对每路接受、交付、复位取消和排空。只按已验证参数标注覆盖，额外配置仍可例化。

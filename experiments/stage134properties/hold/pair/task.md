# 独立修改：从输出波形到事务核销

把 [start.sh](start.sh) 改成核销 [Tickets](../tickets.xum) 的命令 `sh check.sh Xumi FILE EVENTS`。三个位置参数依次为 xumi 可执行文件、设计、显式事件。每行 JSON 的 inputs 给出全部引脚输入，首行复位；输入均是合法二态值。

- 在 w 上升沿，push 且 space 时接收 ticket；r 下降沿，valid 且 take 时必须交付最早未交付的票号。按沿前值，同一事件先交付再接收。block 是故障注入开关，不得用它修改核销条件。rst 高时立即取消所有未决票号，不论是否有沿。重复票号逐笔记账。
- 标准输出一个 JSON 对象（允许额外字段）。字段 accepted、delivered、cancelled 为接收、正确交付和取消数，pending 为未决票号数组；status 为 sampled（已接收且全部交付或取消，退出 0）、pending（有未决，退出 3）、not_triggered（无接收，退出 3）或 counterexample（首个错号，退出 1）。错号时 first 对象须含 sample（从 1 起的事件行号）、expected 和 actual；数据截至错误交付前。
- 公开检验只用 [one.jsonl](one.jsonl) 和它的任意前缀。全段接收一次、交付一次；前 11 行有一张 22 号未决。允许阅读根 AGENTS.md、docs/storage.md 的双钟交付接口，运行 `target/fixed-xumi --help`、`target/fixed-xumi properties --help` 和公开检验，不读取实现或其他题目与答案。
- 明写对照用 xumi FILE --events 后在宿主独立记账（可用 Python 3 标准库）；原生组只用 xumi properties。两组均只修改自己的 check.sh。15 分钟，留存首稿与首条诊断；如需修正仅依据公开检验，最多两次。

# 126　用同一类端点交付结构化载荷

[命令派发](dispatch/dispatch.xdl)把两路命令送到执行和审计端。只用原生程序，显式指定冻结试用根：

```sh
d=experiments/stage126
target/release/xdl "$d/dispatch/dispatch.xdl" --library-root "$d/lib" --sim "$d/dispatch/short.jsonl"
```

第 2、3 拍依次接受 13 和 5。第 7 拍只有执行端接收 13；第 8 拍审计端补收 13，沿后两端都能看到 5。第 9 拍交付 5，两个输出都清空。

## 组件合同

`import trial.stream`。每个调用方在本地声明 `interface Link { out data: Job, out valid: bit, in ready: bit }`，把自己的具体类型显式绑定为 `T`。组件之间用 `connect` 连接；接线不插拍。设 `B = $packed_width(Job)`。各组件都要传 `clk`、`rst`。上升沿同步高复位，清空全部状态、取消未交付项，复位沿不计交付，不组合屏蔽沿前引脚。首次复位后非复位沿按沿前 `valid & ready` 传输；源在受阻期间保持有效和数据。无效输出数据为零。

| 组件 | 接口和行为 | 声明状态 |
| --- | --- | --- |
| [slot](lib/trial/slot.xdl) | `src → dst`，无直通，满可同沿换入 | B+1 位 |
| [fifo](lib/trial/fifo.xdl) | `src → dst`，D 个寄存槽，D 为正整数、默认 3。无直通，最早下一沿交付，满可同沿换入。输出 `used: uint[$uint_bits(D)]` | D×B + `$uint_bits(D)` 位，弹出时移位，不推定 RAM |
| [pipeline](lib/trial/pipeline.xdl) | `src → dst`，N 级弹性槽，N 为正整数、默认 2。输入 `stop: uint[N]` 的位 i 仅阻止第 i 级接收，不撤销已有输出；0 为靠近 src 的一级。无停顿时输入沿后第 N 个沿交付 | N×(B+1) 位，逐级组合反压 |
| [merge](lib/trial/merge.xdl) | `a, b → dst`，直通不缓存，另输出 `source_b: bit`。同时请求时复位后先选 a，受阻锁住来源，交付后另一端优先；空闲时两端 ready 跟随下游 | 1 位 |
| [broadcast](lib/trial/broadcast.xdl) | `src → a, b`，无直通，两端各取一次。最后一端接收时可同沿换入；慢端阻止下一笔 | B+2 位 |

所有组件均有组合反压，连接时避免形成环。只能由输入侧按自己所属的域提供时钟与复位，不能把同步组件直接接入异步释放域。

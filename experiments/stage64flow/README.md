# 64a　双域缓冲事件计数

## 事前判据

在 [双向握手](../../examples/stage61/Toggle.xum)的发送侧增加深度三的事件缓冲，保留双域各自的三位计数器。使用普通 Xumi 子实例，两个时钟均为直接上升沿。接口沿用 [EventMeter](../../examples/stage61/EventMeter.xum)，另输出两位 `queued`。无载荷，事件用独立参考队列中的编号识别。可观察结果只证明数量和交付时序，不能证明未携带的载荷或同质事件之间的顺序。

1. 以沿前空间判断接受。空队列同拍输入不能旁路，满队列即便同拍移出也不接受。非空、非满时可同拍进出。最多等待三项，另有一项可在链路上。发送端按接受计数，接收端按交付计数，均模八。
2. 一次发送在之后的第二个接收沿后可见，最早再下一沿交付。交付确认在之后的第二个发送沿后可见。两个时钟同时上升，各取沿前的对端状态。任意一端停钟不能使该端前进，接收端反压须保持未交付项。
3. 同时断言两个同步高有效复位，保持到两端均采到复位，可分别释放。清除排队、在途、待交付与确认中的事件。复位期间不计新握手，零事件重新开始。独立单边复位不在本协议内。
4. 核对每一个事件的所有输出，分开统计满、空、同拍进出、停钟、同时沿、反压恢复、取消位置、回绕、最终排空与首差。故障必须在实际编译出的变体上观察到。初始未见复位有效沿的未知值单列，不能从观察窗口中任意删掉中间事件。

## 复测

在仓库根构建默认 release。使用 Python 3.11+，动态回放另需 Yosys 0.52、ABC 与 Icarus 12。两条命令均要求新输出目录。保留 `--compare` 按已归档的工具与文件摘要校验，去掉它可在变更工具版本时生成新的对照结果。

```sh
cargo build --release --locked --bin xumi
python3 -m unittest discover -s experiments/stage64flow -t .
work=$(mktemp -d)
python3 -m experiments.stage64flow --compiler target/release/xumi --out "$work/flow" --compare
python3 -m experiments.stage64flow.reset --compiler target/release/xumi --out "$work/reset" --compare
```

`flow/vectors.jsonl` 可直接用于 `xumi --events`。同目录的 `contract.json` 只给出逻辑端口、时钟与采样约定，须由[映射回放](../stage64map/README.md)补齐器件单元清单、模型和引脚对照。正常工程和五次源码变异的[判据](results.json)与[六条复位边界](reset.json)单列，见[报告](../../docs/stage-64flow.md)。

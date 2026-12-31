# 同一波形，在哪个事件采样？

从仓库根运行。每行输入是一次完整的电平观测，`expect` 是更新后的输出，`null` 表示尚未写入的未知值。

```sh
x=target/release/xumi
d=examples/clocks
"$x" project "$d/xumi.toml" --events --matrix
"$x" project "$d/xumi.toml" --events --config phases --emit sv
"$x" "$d/both.xum" --events "$d/both.jsonl"
```

[上升沿](rising.xum)、[下降沿](falling.xum)和[双沿](both.xum)使用相同的 18 个输入事件。第 1 行只建立时钟历史；低有效同步复位也要等到有效沿。

| 事件 | 输入变化 | 上升沿 q | 下降沿 q | 双沿 q |
| --- | --- | ---: | ---: | ---: |
| 2 | 复位中，时钟上升 | 0 | 未知 | 0 |
| 5 | 复位已释放，上升采 1 | 1 | 0 | 1 |
| 7 | 下降采 0 | 1 | 0 | 0 |
| 16 | 保持高电平，断言复位 | 1 | 1 | 1 |
| 17 | 复位中，时钟下降 | 1 | 0 | 0 |

[工程矩阵](xumi.toml)检查六个可综合配置，共 116 个事件。双沿写同一个寄存器只支持事件仿真，用 `--sim-rtl --emit sv` 导出行为模型。若需要两个独立的状态，选 [phases](phases.xum)，它分别在上升沿和下降沿更新。

- [high](high.xum) 和 [low](low.xum) 是透明锁存器，门控有效时跟随数据，不等待边沿。第 4 行同时关闭高电平锁存器并改变输入，输出保持 0。
- [level](level.xum) 把稳定电平从源上升沿传到目的下降沿。[事件 24～27](level.jsonl#L24) 的脉冲在目的停钟时消失。需要逐笔传输时，改用[异步队列](../stage8c/README.md)。

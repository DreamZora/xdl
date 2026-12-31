# 跨时钟传事件：从握手到单侧重启

从仓库根运行。每行给出两个时钟的电平，握手看上升沿前的值，`expect` 核对沿后的输出。两域在第 2 行一起同步复位。

```sh
x=target/release/xumi
"$x" project examples/stage61/xumi.toml --events
"$x" project examples/stage64/xumi.toml --events
"$x" project examples/stage65/xumi.toml --events
```

| 电路 | 在向量中观察 |
| --- | --- |
| [单项握手](../stage61/EventMeter.xum) | [第 12 行](../stage61/short.jsonl#L12)接收端暂停，`pending` 保持为 1。第 14 行取走，确认经两级同步返回，第 20 行才重新就绪。 |
| [加入三槽队列](../stage64/BufferedMeter.xum) | 接收时钟暂停时，一项在途、三项排队。[第 12 行](../stage64/short.jsonl#L12)拒绝第五项，第 54 行累计交付四项。 |
| [单侧重启](../stage65/RestartMeter.xum) | [第 8 行](../stage65/short.jsonl#L8)发送端重启，只清本地计数。队列和在途请求仍在，第 44 行 `sent=0`、`received=2`。 |

## 检查同宽误接

把 `fence.tx_restart` 接到同域的 `offer` 仍能编译。[接线合同](../stage65/wiring.json)会报告 `E_WIRING`，指出两处信号的源位置。

```sh
d=examples/stage65
"$x" wiring check "$d/wiring.json" "$d/RestartMeter.xum" \
  --lib "$d/RestartFence.xum" --lib examples/stage64/EventQueue.xum --lib examples/stage61/Toggle.xum
```

## 检查时钟与同步复位

`--emit timing` 查看约束和控制接线。实际静态时序分析另需 Yosys、ABC、OpenSTA 和 [IHP 三个工艺角的 Liberty 文件](../../docs/stage-135-timing.md)。把库目录设为 `XUMI_LIBERTY` 后运行：

```sh
"$x" project examples/stage61/xumi.toml --events --emit timing
out=$(mktemp -d)
"$x" timing examples/stage61/xumi.toml --relation examples/stage63/reviewed.toml \
  --target extensions/ihp/sg13g2_v131_native/target.toml --liberty "$XUMI_LIBERTY" \
  --yosys "$(command -v yosys)" --abc "$(command -v yosys-abc)" --sta "$(command -v sta)" \
  --out "$out"
echo "$out/report.json"
```

- **工程共用预算**：[单项](budgets.xumt)、[缓冲](buffered.xumt)和[重启](../stage65/budgets.xumt)都用 `reset … relative rising(…)`。同源时钟可选 [related.toml](related.toml)；若异步，需逐条审阅同步器首级路径。[单项](reviewed.toml)和[重启](../stage65/reviewed.toml)的例外不能互换。
- **按场景给预算**：单独编译 `stage61` 或 `stage64` 的顶层与子模块时，可搭配该目录自己的 `budgets.xumt` 和 `related.toml` / `reviewed.toml`，复位预算只写在关系文件里。与工程预算叠加会触发 `E_BUDGET`。[未知时钟关系](../stage61/unknown.toml)即使没有负裕量也返回 `unresolved`。

若服务重启会丢失提交记录，参见[三种接收侧恢复策略](../stage67/README.md)。

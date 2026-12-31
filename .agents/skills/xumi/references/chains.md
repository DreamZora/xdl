# 从显式步骤生成和核对一条流路径

用 `wiring plan` 列出已选步骤、接线来源和各段状态成本；选择 `chain` 时不会自行插入流水或换钟。例如下列 `path.json` 先切断反压，再接两级弹性流水：

```json
{
  "top": "relay",
  "chain": {
    "width": 8, "clock": "clk", "reset": "rst", "max_state": 27,
    "steps": [
      {"name": "spill", "component": "std.stream.cut",
       "params": {"MODE": 2}, "max_state": 9},
      {"name": "delay", "component": "std.stream.pipeline",
       "params": {"N": 2}, "zero": {"stop": 2}, "max_state": 18}
    ]
  }
}
```

```sh
"$x" wiring plan path.json --library-root "$std"
"$x" wiring emit path.json chain --library-root "$std" > relay.xum
"$x" wiring check path.json relay.xum --library-root "$std"
```

只重定向到新文件。预期 27 位逻辑状态；把第一段上限改成 8，规划必须在 `relay.spill` 报错。修改生成文件中的 `MODE` 也要被原合同拒绝。实际交付、延迟和关键路径另验。

- 每个组件必须由显式库根提供。默认传 `T = uint[位宽]`，参数是宽度值时填 `"width_param": "W"`。`zero` 按给定宽度检查绑零输入。
- 在一个多路仲裁段上给 `lanes` 时，入口多出逐路 `last`，仲裁段给出即时 `grant`。其他步骤把尾标放在数据最高位一起传送，仲裁前的每一步按路复制，状态上限按整步合计。
- 两域时在换钟步骤写 `"crossing": true`，同时在 `chain` 给出独立 `output_clock` 和 `output_reset`。两侧均为上升沿、同步高复位，复位释放须由工程协调。声明不能证明同步电路正确。

## 交完一组才切换来源

逐项轮询用 `stream.arbitrate`。如果帧内有空拍且不能插入其他来源，用 `stream.group_arbiter`。每路分别接尾标，不能让空闲或未选中的路提前释放。例中低 W 位是第 0 路，第 1 路先交付一个非尾项；下一拍只有第 0 路请求时，输出仍无效。第 1 路交付尾项才允许第 0 路继续。

```xumi
import std.stream

module grouped[W: pos = 8](
    in clk: clock, in rst: bit, in words: Lanes,
    in valid: uint[2], in last: uint[2], in take: bit,
    out accepted: uint[2], out data: uint[W], out active: bit, out tail: bit
) {
    array Lanes[2]: uint[W]
    sync rising(clk) reset high(rst) {
        inst pick = stream.group_arbiter[T = uint[W], N = 2](
            clk = clk, rst = rst, src.data = words, src.valid = valid,
            last = last, dst.ready = take)
        drive accepted = pick.src.ready
        drive data = pick.dst.data
        drive active = pick.dst.valid
        drive tail = pick.final_item
    }
}
```

用 `--library-root "$std"` 显式传入带此模块的标准根。接受条件看非复位上升沿前的 `active & take`，只有同时为尾项才轮转。受阻时发送者须保持有效、数据与尾标。无数据缓冲，仲裁声明 N+1 位状态。遗漏组尾会一直占用，复位取消在途组。若有下游队列，区分进入队列和最终交付的时刻。

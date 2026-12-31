# 三级流水：停钟时复位

[两个子实例](Pipeline.xum)共用 [Stage](Stage.xum) 定义，状态各自独立。父模块在同一个上升沿读取第二级的旧值。三个寄存器都直接使用低有效异步复位。

```sh
x=target/release/xumi
d=examples/async_hierarchy
"$x" project "$d/xumi.toml" --events
"$x" wiring check "$d/wiring.json" "$d/Pipeline.xum" --lib "$d/Stage.xum"
```

从仓库根执行。[14 个事件](short.jsonl)中，第 8 行的输出是 `3、2、1`，暂停时保持。第 11 行没有时钟沿，复位仍立即将三路输出改为 `0、0、3`。第 12 行释放复位，第 14 行才移入新的数据。

将第二级的 `d = a.q` 换成 `d = data_in`，位宽仍正确，但[接线检查](wiring.json)会在 `Pipeline.b.d` 指出旁路。此例只展示逻辑行为；异步断言并按各域同步释放见[跨域工程](../stage8c/README.md)。

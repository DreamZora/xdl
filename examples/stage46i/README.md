# 同一拍读写，应该看见哪个值？

两个示例都用上升沿同步读、逐位写掩码和两个独立的 RAM。把第 4 列和默认路由都置为 `0xA5`，再用 `0x3C` 替换低四位，比较同址更新那一拍的读数。

从仓库根运行：

```sh
x=target/release/xumi
d=examples/stage46i
"$x" "$d/LineTap.xum" --events "$d/line_tap.jsonl" --known-bits
"$x" "$d/RouteLookup.xum" --sim "$d/route_lookup.jsonl"
```

- [上一行像素](LineTap.xum)：列 0～4 和 5～6 分开存放。第 2 个上升沿首次写入，`read_old` 读到未初始化的旧字，因此事件 4 虽然 `hit=1`，但 `previous.known=0`。事件 6 局部更新时读到 165；事件 8 暂停读写，仍为 165；事件 10 再读得到 172。共检查 20 个电平事件。
- [路由补丁](RouteLookup.xum)：地址 0 是默认项，1～4 是普通项。查询和写入分别调用 `decode` 得到存储区与行号。第 3 拍 `read_new` 立即返回合并后的 172。第 6 拍只写不查，输出仍为 291；第 7 拍查到 3875。共检查 11 拍。

`hit` 只表示最近一次有效查询的地址在范围内。越界查询返回零且 `hit=0`；同步复位取消本拍写入、清除读出与选择状态，保留已存数据。

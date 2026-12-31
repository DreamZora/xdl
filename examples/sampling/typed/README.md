# 同一组传感器引脚，跨模块保留行列和符号

[顶层](readout.xum)与[选择器](pick.xum)各自声明 `Grid` 数组和 `Cursor` 记录。按字段名连接两个接口，`words` 仍只有一个数据引脚，行号在 `cursor` 的高位，列号占低位。[两种缓存位置](../README.md)共用这一接口。

默认 2 行、3 列、每个数为四位补码。编译后从仓库根执行：

```sh
d=examples/sampling/typed
f=examples/sampling
target/release/xumi "$d/readout.xum" --lib "$d/pick.xum" --lib "$f/slot.xum" \
  --sim "$f/short.jsonl"
```

读数和命中位在上升沿一起进入一个弹性槽，下一沿最早交付。第 2 拍收到最低格的 −8，输出位型为 8。第 3、4 拍下游停顿，槽内数据保持。第 6 拍沿后新位置的值为 6。第 7 拍选择第 3 列越界，仍得到一条有效记录，但 `reply_hit=0`。

只将选择器的 `Grid[ROWS, COLS]` 改成 `Grid[COLS, ROWS]` 后，总位宽不变，但 `connect` 在展开时就会报 `E_TYPE`。如果两端都按相同的错误顺序声明，仍须靠独立向量发现地址和数值错位。

也可以直接查询[库索引](../samples.xum)中公开的读出端口；改变形状后应看到 `Grid[3,2]: sint[4]`：

```sh
target/release/xumi catalog show demo.samples.readout --library demo.samples=examples/sampling/samples.xum -P ROWS=3 -P COLS=2
```

# 写回失败会丢掉脏数据吗？

从仓库根运行[写分配短测](short.jsonl)，再生成 SystemVerilog：

```sh
x=target/release/xumi
p=examples/r7/xumi.toml
"$x" project "$p"
"$x" project "$p" --emit sv > target/WordCache.sv
```

34 拍按上升沿前后核对接口。第 1 拍同步高复位，从沿后开始检查。

1. 向 `0x80004008` 写入 `0x1234`。未命中，先从下游读齐四个字，在最后一拍合并写入。第 19 拍沿后读命中，返回 `0x1234`。
2. 读 `0x80004020`，与上一行冲突。下游在脏行写回的第二个字报错，第 29 拍沿后 `rsp_error=1`。
3. 再读原地址，第 32 拍沿后仍返回 `0x1234`，无需重新填充。

[`WordCache`](WordCache.xum) 分开保存指令和数据，各有两行。每次接受一个对齐的 32 位请求，`Request` 保存请求，`Phase` 管握手，`Mode` 区分旁路、填充、替换写回和清理。[`CacheLine`](CacheLine.xum) 用数组保存四个字；只有整行填充成功才替换，写回失败则保留脏行。

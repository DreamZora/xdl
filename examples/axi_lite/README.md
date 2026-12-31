# AXI4-Lite：读清一次，响应可停多拍

从仓库根运行。桥分别跟踪 AW 和 W；从端按四个字节合并写入。读清与写入同沿时，
先返回旧值，再清零、掩码写入，两个副作用各计一次。

```sh
d=examples/axi_lite
xumi project "$d/xumi.toml"
set -- "$d/AxiLoop.xum" --lib "$d/AxiBridge.xum" --lib "$d/AxiDevice.xum"
xumi "$@" --sim "$d/short.jsonl"
xumi "$@" --sim "$d/loop-stall.jsonl" --verify
xumi wiring check "$d/loop.json" "$@"
```

- [逐拍检查](short.jsonl)：写 42 后读 `0x1004`，设备清零；应答停两拍，仍返回 42，`effects` 保持 2。
- [背压检查](loop-stall.jsonl)：在下笔请求已到达时压住写应答，`held` 检查 3 次。
- [同宽接线](loop.json)：检查六个地址、数据与响应端点。把从端 `awaddr` 误接到 `bridge.araddr` 会被拒绝。

## 换成 RV32I 主机

```sh
d=examples/axi_lite
r=examples/rv32
xumi "$d/CoreAxi.xum" --lib "$d/AxiBridge.xum" \
    --lib "$r/Core32.xum" --lib "$r/Decode32.xum" --lib "$r/Imm32.xum" \
    --lib "$r/RegFile.xum" --lib "$r/Alu32.xum" --lib "$r/Lane32.xum" \
    --sim "$d/core-stall.jsonl" --verify
```

[49 拍激励](core-stall.jsonl)分别阻塞写地址、写数据、读地址。
三条断言各检查 4、3、4 次：等待 READY 时，VALID 不撤销，载荷不变。

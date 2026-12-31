# 三入三出、不同跳数的片上路由网络

从仓库根运行。矩阵分别用 8 位和 65 位标签检查三路争用、反压与排空。

```sh
xumi project examples/noc/xumi.toml --matrix
xumi examples/noc/Fabric.xum --lib examples/noc/Merge.xum --library-root stdlib --sim examples/noc/short.jsonl
xumi examples/noc/Fabric.xum --lib examples/noc/Merge.xum --library-root stdlib --emit sv -o Fabric.sv
```

```text
A ─┐
   ├─ pair ─┐
B ─┘        ├─ core ─┬─ zero ─────────── 0
C ──────────┘        └─ transit ─┬─ one ─ 1
                                 └─ two ─ 2
```

- [Fabric](Fabric.xum) 的包从高到低是目的、来源（各 2 位，编号 0～2）和 `W` 位标签。只在边界打包，内部按 `Packet` 字段选路。默认 `W=8`，两个轮询位和六个 `std.stream.slot` 共 80 位状态。
- [Merge](Merge.xum) 在空位可用时才仲裁。成功入槽后优先另一侧，受阻不预留名额。空网时 C 到 0 经两级寄存器，A/B 到 1 或 2 经四级。
- 上升沿前按 `taken` 接收、按 `present & ready` 交付。未接收的输入要保持；同步复位取消当拍交易并清空网络。[短例](short.jsonl)第 5 拍沿后，出口 2 仍保留受阻的 `0xa33`，第 6 拍三个出口同时交付。

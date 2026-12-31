# 保留 FIFO 两端的载荷类型

把[旧图像通路](../stage126/imaging/typed/scan.xum)中的 `$packed_width(Grid)`、`pack(capture.dst.data)`、`Grid(link.data)` 分别换成 `Grid`、`capture.dst.data`、`link.data`。现在[图像通路](scan.xum)连同 FIFO 的读头都保留行、列和补码元素；给 FIFO 换成同宽的转置类型会在发送时失败。

从仓库根直接运行：

```sh
im=experiments/stage126/imaging
d=experiments/stage137cdc
target/release/xumi "$d/scan.xum" --lib "$im/typed/async_slot.xum" \
  --lib "$im/typed/pick.xum" --events "$im/pixel.jsonl"
target/release/xumi memory "$d/LampBank.xum"
```

事件 17 看到 `tile=61440`、`value=15`、`negative=1`，事件 19 清空。灯阵的 `commands$slots` 为两个八位槽，左、右图案的低位分别是 4、0。

## 重放两个工程

```sh
cargo test --locked --test channel_payloads --test channel_front --test channel_output --test channel_sim
python3 -m experiments.stage137cdc target/release/xumi
```

开发机使用 Linux、Python 3.11+、Bubblewrap、Icarus Verilog 12 和 Yosys 0.52。驱动在隔离目录仅以单个 `xumi`、系统运行库和输入执行会话；宿主机提供独立[灯阵](../stage46e/oracle.py)和[图像](../stage126/imaging/traffic.py)判据、编译并核对硬件。输出三行 JSON，每行给出事件、交付统计、错误和通用综合代价。见[结果与边界](../../docs/stage-137-cdc.md)。

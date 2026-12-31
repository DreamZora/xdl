# 用自己的库构造 Xumi 电路

从仓库根运行[三个示例](../examples/imports/README.md)。库根由[工程清单](../examples/imports/xumi.toml)给出，直接编译时用 `--library-root` 显式传入。

```sh
cargo build --release --locked
xumi=target/release/xumi
d=examples/imports
"$xumi" project "$d/xumi.toml" --matrix
```

## 先跑一个组合模块

[Widen.xum](../examples/imports/Widen.xum) 用 `std.numeric.extend` 做符号扩展。`EXTRA` 表示新增位数，`OUT` 在编译期由两个参数推导，不能单独覆盖。

```xumi
import std.numeric

module Widen[W: pos = 8, EXTRA: pos = 8, const OUT = W + EXTRA](
    in sample_in: uint[W], out sample_out: uint[OUT]
) {
    inst ext = numeric.extend[W = W, E = EXTRA](data_in = sample_in)
    drive sample_out = ext.sign_ext
}
```

```sh
"$xumi" "$d/Widen.xum" --library-root stdlib --sim "$d/Widen.jsonl"
"$xumi" "$d/Widen.xum" --library-root stdlib -P EXTRA=3 --emit sv
```

默认向量核对 0、127、128、255。8 位补码 128 表示 −128，扩到 16 位后为 65408。默认组合可能收到 `N_UNVERIFIED_PARAMS`：组件的 `@verified` 没有列出这组参数，并非位宽不合法。

## 创建一个带私有模块的库

[alerts.xum](../examples/imports/alerts.xum) 声明哪些模块可从外部调用。成员路径相对这个声明文件。

```xumi
library alerts {
    export lane from "alerts/lane.xum"
    private flags from "alerts/detail/flags.xum"
}
```

[AlarmPanel](../examples/imports/AlarmPanel.xum) 写 `import alerts`，分两次例化 [alerts.lane](../examples/imports/alerts/lane.xum)。每路用同库的[私有模块](../examples/imports/alerts/detail/flags.xum)保存 W 位状态。上升沿同步高复位清空两路；其余拍先清除已确认位，再记录新事件。同一位既确认又上报时保留告警，第 3 拍沿后电源、温度分别为 1 和 15。

```sh
"$xumi" "$d/AlarmPanel.xum" --library-root "$d" --sim "$d/AlarmPanel.jsonl"
"$xumi" "$d/AlarmPanel.xum" --library-root "$d" -P W=9 --emit netmap
```

## 组合两个同名模块

[AudioMeter](../examples/imports/AudioMeter.xum) 同时导入 `samples` 和 `alerts`。两库各导出一个 `lane`。

| 实例 | 调用 | 硬件职责 |
| --- | --- | --- |
| audio | [samples.lane](../examples/imports/samples/lane.xum) | [clip](../examples/imports/samples/detail/clip.xum) 调用 `numeric.narrow` 对补码样本限幅。`stream.slot[T = Sample]` 同时保存有符号值和削波标志。 |
| meter | [alerts.lane](../examples/imports/alerts/lane.xum) | 只在交付时记录削波方向。`pending` 位 0 表示正向，位 1 表示负向。`ack` 按位确认。 |

输入 W 位、输出 N 位，1 ≤ N ≤ W。缓冲容量一项，最早下一上升沿交付，满时允许同拍出旧入新。阻塞期间生产者须保持有效和输入值。复位取消在途样本并清零告警，空时数据和削波标志输出零。含有效位和两位告警共 N+4 位状态。

```sh
set -- "$d/AudioMeter.xum" --library-root "$d" --library-root stdlib
"$xumi" "$@" --sim "$d/AudioMeter.jsonl"
"$xumi" "$@" --emit sources
"$xumi" "$@" --emit netmap
```

默认从 10 位缩到 8 位。第 3 拍，+128 的限幅结果 127 受阻，告警仍为 0。第 4 拍交付 127，同时接收 −129。沿后 `pending=1`，输出换成 −128 的编码 128。第 5 拍交付这项后 `pending=3`。随后的 −128 编码相同，削波标志却为 0。

## 看依赖和来源

`--emit sources` 查库绑定、成员和可见性，`--emit netmap` 查实际例化路径和输出位置。两个 `lane` 分别出现在 `AudioMeter.audio` 和 `AudioMeter.meter`。省略自建库根会报 `E_IMPORT`；从顶层越过公开模块调用 `alerts.flags` 会报 `E_VISIBILITY`。

[源码库规则](source-libraries.md) · [跨包别名与验锁](../examples/stage47f/README.md) · [同一逻辑键切换根](../examples/stage81/README.md)

# 用自己的库构造 XDL 电路

## 先跑一个组合模块

从仓库根运行下面三条命令。只把顶层文件交给编译器，库和成员的路径写在 XDL 里。

```sh
cargo build --release --locked
target/release/xdl examples/imports/Widen.xdl
target/release/xdl examples/imports/Widen.xdl --sim examples/imports/Widen.jsonl
```

第二条命令输出 SystemVerilog。第三条命令核对 0、127、128、255 四个输入。输入 128 表示八位补码 −128，扩到十六位后输出 65408。下面是完整的 [Widen.xdl](../examples/imports/Widen.xdl)。

```xdl
import Trial from "../../experiments/stdlib/trial.xdl"

module Widen(in sample_in: uint[8], out sample_out: uint[16]) {
    inst ext = Trial.XExtend[W = 8, E = 8](data_in = sample_in)
    drive sample_out = ext.sign_ext
}
```

[Trial 声明](../experiments/stdlib/trial.xdl)导出七个[试用组件](../experiments/stdlib/README.md)。这里仅实例化 XExtend。参数 E 表示新增位数，`ext.sign_ext` 读取该实例的输出。已有显式 `--lib` 工程可沿用原来的文件清单。

## 创建一个带私有模块的库

[alerts.xdl](../examples/imports/alerts.xdl)声明哪些模块可以从外部调用。成员路径相对这个声明文件。

```xdl
library Alerts {
    export Channel from "alerts/Channel.xdl"
    private Flags from "alerts/detail/Flags.xdl"
}
```

[Channel.xdl](../examples/imports/alerts/Channel.xdl) 用 `inst flags = Flags[W = W](clk = clk, rst = rst, updated = merge.merged)` 引用同库的[私有寄存器](../examples/imports/alerts/detail/Flags.xdl)。它还要调用 Trial 的掩码合并，因此在文件开头写 `import Trial from "../../../experiments/stdlib/trial.xdl"`。这个路径从 Channel 所在目录算起。每个使用其他库的模块都要自行导入。

[AlarmPanel](../examples/imports/AlarmPanel.xdl) 用两次 `Alerts.Channel[W = W]` 分别处理电源与温度告警。每组有 W 个独立挂起位，默认 W=4。时钟上升沿采样，高有效同步复位清空全部状态。其余拍对每一位先响应确认清除，再记录新事件。同拍既确认又置位时保留告警。第 3 拍电源位 0 发生这种冲突，沿后电源、温度分别为 1 和 15。两个实例共享一个特化定义，共有 2W 位独立状态。

```sh
target/release/xdl examples/imports/AlarmPanel.xdl --sim examples/imports/AlarmPanel.jsonl
target/release/xdl examples/imports/AlarmPanel.xdl -P W=9 --emit netmap
```

## 组合两个同名模块

[AudioMeter](../examples/imports/AudioMeter.xdl) 同时导入 [Samples](../examples/imports/samples.xdl) 和 Alerts。两个库各导出名为 Channel 的模块。

| 实例 | 调用 | 硬件职责 |
| --- | --- | --- |
| audio | [Samples.Channel](../examples/imports/samples/Channel.xdl) | [私有 Clip](../examples/imports/samples/detail/Clip.xdl) 调用 Trial.XNarrow 夹紧补码样本。Trial.XStored 同时缓存 N 位样本和削波标志 |
| meter | [Alerts.Channel](../examples/imports/alerts/Channel.xdl) | 交付时记录削波方向，`pending` 的位 0 表示正向，位 1 表示负向。输入 `ack` 按位确认 |

输入 W 位、输出 N 位，2 ≤ N < W。容量一项，最早下一上升沿交付，满时允许同拍出旧入新，下游就绪组合返回。阻塞期间生产者应保持有效和输入值。复位取消在途样本并清零告警，空时数据和削波标志输出零。含有效位和两个方向位共 N+4 位状态。它处理整数幅度，不移动小数点，也不做重采样。

```sh
target/release/xdl examples/imports/AudioMeter.xdl --sim examples/imports/AudioMeter.jsonl
target/release/xdl examples/imports/AudioMeter.xdl --emit sources
target/release/xdl examples/imports/AudioMeter.xdl --emit netmap
```

默认 10 位缩到 8 位。第 3 拍，+128 的限幅结果 127 受阻，告警仍为 0。第 4 拍交付 127，同时接收 −129。沿后 `pending=1`，输出换成 −128 的编码 128。第 5 拍交付这项后 `pending=3`。随后的 −128 编码相同，削波标志却为 0。只比较输出数据会看漏这一区别。

## 看依赖和来源

`--emit sources` 列出声明和成员文件的库名、可见性与 SHA-256。直接运行 `target/release/xdl experiments/stdlib/trial.xdl --emit sources` 可以核对一份声明和七个公开成员。Widen、AlarmPanel、AudioMeter 分别读取 9、12、15 个文件。AudioMeter 中的两个库和私有 Clip 都引用 Trial，同一逻辑路径只出现一次。文件进入清单不意味着所有成员都实例化。

`--emit netmap` 提供可达的硬件定义、实例路径和输出位置。`AudioMeter.audio` 对应 `Samples$$Channel$W$10$N$8`，`AudioMeter.meter` 对应 `Alerts$$Channel$W$2`。名称里的库前缀和特化参数供生成文件与映射使用。源码仍写 `Samples.Channel` 或 `Alerts.Channel`。移动私有文件时同步修改库声明，重新生成映射。

- 顶层绕过公开入口调用 `Alerts.Flags` 会报 `E_VISIBILITY`。
- 从告警 Channel 单独删去 Trial 导入，即使 Samples 能找到同一个 Trial，也会在 `AudioMeter.meter` 报 `E_IMPORT`。
- 仅移动 Flags 并更新引用，旧映射报 `E_STALE_MAP`。关闭来源注释的四种输出逐字节不变，移回后原映射恢复。

[导入规则](source-libraries.md)和[复测方法](../experiments/import_usage/README.md#复测)分别说明语义与验收边界。两个领域示例与最小例均以公开输入验证。库本身的稳定性仍按[标准库计划](stdlib-plan.md)评估。

# 第二轮候选复测

参见[预登记](../../docs/round2-protocol.md)。所有实验从仓库根目录运行。先做离线测试，再构建未修改的正式版及[隔离的 F15 试验版](widths/README.md)。本轮没有修改工作树中的 Rust 语法和后端。

```sh
python3 -m unittest discover -s experiments/round2 -t .
cargo build --locked --release --bin xumi
python3 -m experiments.round2.widths.build
python3 -m experiments.round2 --quick --jobs 3
```

全量需要 Icarus、vvp、Yosys 和 [LLVM 21](../stage7d/README.md#7d3-进程内-orc)。下列命令分别构建 ORC 正式版与试验版。`--out` 使用空目录，保留十项报告、日志和编译器摘要。省略时使用临时目录。并发数默认 1，E 组两项始终依次执行。

```sh
export LLVM_CONFIG=llvm-config-21
cargo build --locked --release --features llvm-orc --bin xumi --target-dir target/8b-orc
python3 -m experiments.round2.widths.build --orc
python3 -m experiments.round2 --orc target/8b-orc/release/xumi --jobs 3 --out target/round2-run
python3 -m experiments.round2.verify target/round2-run
```

最后一条仅适用于相同工具和构建的全量报告。它核对摘要、八份确定性报告的原始字节与两份含计时的结果。仅忽略 E 组的耗时数值和系统负载，保留采样数量、硬件数据、故障与输出大小。使用其他构建时应分别对照版本、硬件与功能。以下链接列出分项命令和未复验路径。独立的开销实验按各自说明另跑，避免在并行回归期间推断性能。

| 组 | 分项入口 | 主要证据 |
| --- | --- | --- |
| A | [布局](layout/README.md)、[银行组](banks/README.md) | 源片段、坐标与端口，固定和动态读取，非法索引 |
| B | [时序监视](monitor/README.md) | 真实流量、首差、排空条件与漏检 |
| C | [弹性级](elastic/README.md)、[使能更新](enable/README.md) | 库和显式版本的状态、组合逻辑、交付和调用成本 |
| D | [位宽](widths/README.md)、[范围](ranges/README.md)、[关键字](names/README.md) | 局部类型、定宽常量、独立范围反例和冲突诊断 |
| E | [资源](resources/README.md)、[逐位观测](known/README.md) | 增量失效、综合归因、已知位和传输成本 |

全量命令成功表示预先指定的正反例均符合记录。已知漏检、未知位差异、预期诊断、不可用引擎及未做的证明都必须分开看待。

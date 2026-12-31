# 第 120 阶段：已有 RTL 能否替代 Xumi 设计中的一个叶实例？

使用主仓库 `90e451d3` 或更新的默认 `xumi`、Python 3.11+、Yosys 0.52、Icarus / vvp 12.0。从仓库根运行，只对可执行的受信任本地 RTL 运行外部工具。

```sh
cargo build --release --locked --bin xumi
export XUMI_COMPILER=target/release/xumi
python3 -m unittest experiments.stage120.test_rtl_ip
python3 -m experiments.stage120.public "$XUMI_COMPILER"
python3 -m experiments.stage120.hold --compiler "$XUMI_COMPILER"
```

- [CLI 回归](test_rtl_ip.py)用仓库中的实际 Blink 验证同名顶层、参数覆盖、确实交付外部实例和拒绝覆盖已有文件。参数截短、正向索引、共享定义、复合端口与不支持的时钟另验拒绝。两种预处理分支各自只让原始 RTL 或综合网表出错，必须定位到相应视图。
- [公开工程](public/)分别验证有符号中值处理和分层的报文计数器。更换顶层参数会改变叶实例的实际位宽。
- [独立验收](hold/README.md)在候选 `ae356c3e` 冻结后接入门控流水和另一份峰值记录器修改题。
- [调用方法和支持边界](../../docs/stage-120.md)说明如何从现有 HDL 的参数和端口开始，接入实际外部模块并查出首个差异。

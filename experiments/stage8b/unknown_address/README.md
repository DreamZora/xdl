# F19　未知地址的读值边界

[最小电路](Hidden.xum)把一位未初始化 RAM 作为两字 ROM 的读地址。ROM 字 0 和字 1 分别为 `a5`、`af`。同步复位禁止写入，首拍复位后地址仍然未知。

从仓库根运行，需 Python 3.10+、Icarus 和 Yosys。

```sh
cargo build --release --locked
python3 -m experiments.stage8b.unknown_address --compiler target/release/xumi
```

[脚本](__main__.py)在临时目录分别关闭写口（写入数据与使能都替换为常量 0），以及保留可写原文。两组都用 `--events --known-bits` 检查 Rust 解释器每次沿前、沿后的值和掩码。地址未知时要求 `known=0`、占位 `value=0`。四种硬件输出用 Icarus 重放，直出网表先经 Yosys `write_verilog -noattr`，综合统一从原产物执行 `synth -noabc -top Hidden`。

## 首拍实测

Xumi 0.6.0，程序 SHA-256 为 `75726f907719db8daf170baf8e5f7cc52dcd5473b9d6799df19a0391db5bb11d`。使用 Yosys 0.52（fee39a328）和 Icarus 12.0。各格依次为综合前和综合后的首拍输出。

| 写口 | SV、V、字级 RTLIL 各自结果 | 直接门级 |
| --- | --- | --- |
| 恒关 | `xxxxxxxx` → `10100101` | `1010x1x1` → `1010x1x1` |
| 可写 | `xxxxxxxx` → `1010x1x1` | `1010x1x1` → `1010x1x1` |

数组索引未知时，RTL 读出全 X。选择器展开后两字相同的位可能仍可见。恒关的未初始化地址还可能被综合器化简为常量。这里的 `10100101` 不保证地址为零，也不能用作硬件上电初值。实验记录未知地址的实测位串，允许工具和版本之间不同。

**已知地址严格比较。** 可写组第 2～5 拍依次写入 1、停写、写入 0、复位同时尝试写 1。解释器和四种输出在综合前后都必须逐拍返回 `af af a5 a5`，包括停写和复位保持。缺拍、未知位或任一值不符均失败。[66 组端口验收](../hardware/README.md)使用已知地址，未初始化数据位仍逐位检查 X。

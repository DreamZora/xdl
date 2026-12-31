# 39a　从字级网表到 HX1K 位流

[掩码写](../experiments/stage39chip/mask.bin.gz)和[整字写](../experiments/stage39chip/whole.bin.gz)都保留了一个 256×16 位 RAM 块。解释器、字级 RTLIL、器件映射、布线单元与位流解码各自重放 5,450 拍，10,899 个 16 位样本全部符合各自预期。仅限这两份带镜像的 `read_new` 配置，未覆盖其他深度或未知控制。

## 实际配置

[实测归档](../experiments/stage39chip/results.json)记录源文件、工具、原始和映射网表、位流及观测摘要。输入沿用 [36a](stage-36a.md) 的 HX1K TQ144、25 MHz、种子 41、heap、router1、初始化文件和外部端口。FF 和 LUT4 统计自映射结果，LC 为布局布线后的逻辑单元，频率仅为 nextpnr 的同域估计。

| 写入方式 | RAM 位置 | FF | LUT4 | LC | 已放置 SB_IO | 解码有效引脚 | 估计 MHz |
|---|---|---:|---:|---:|---:|---:|---:|
| 逐位掩码 | X10/Y3 | 123 | 127 | 235 | 68 | 68 | 164.88 |
| 整字 | X10/Y5 | 78 | 67 | 145 | 68 | 52 | 164.26 |

- 候选仅启用 `experimental-rtlil-forwarding`。使用 [36c 的生成器](../experiments/stage36c/__init__.py)生成两份普通 Xumi。逐项检查镜像、`netmap` 和 `--verify-rtlil`。独立 Yosys 进程读入原始 RTLIL 执行 `synth_ice40`，另一个进程导出供 Icarus 重放的原始 Verilog。两份字级输入和对应的映射结果均与 [39a 器件矩阵](../experiments/stage39a/results.json)中的文件摘要相同。
- [物理核对](../experiments/stage39chip/__init__.py)沿用 [36a 的位序与解码](../experiments/stage36a/audit.py)。核对仅一个 RAM 块、全部 4,096 位初值、读写时钟、逻辑位置及打包解包往返。IceStorm 导出的逻辑连接使用原始 `SB_RAM40_4K` 模型。每次从实际二进制配置重建。
- 整字写保留 `mask` 顶层输入。nextpnr 放置 68 个 SB_IO，16 个掩码输入在映射与布线后均无逻辑使用者。IceStorm 解码时仅还原其余 52 个脚。两个配置均使用[独立封装插座](../experiments/stage36a/bench.sv)驱动，整字配置只从解码端口连接中去掉这 16 项。输入文件仍逐拍读取同样的掩码，原始与映射、布线模型的输入也仍含这些位。缺其他引脚、方向不符或掩码意外接入均使验收失败。
- 与 [36d 的掩码双 RTL](stage-36d.md) 在相同设置下相比，掩码字级方案多用 28 个 LC，估计频率从 226.55 降至 164.88 MHz。该对照包含两种不同的寄存结构和映射输入，不能把差异单独归因于输出格式。整字方案的语义不同，不能用其较低占用代替有掩码的需求。

## 可检测的错误

每条路径分别比对[逐位写入](../experiments/stage36a/oracle.py)和整字写入的独立数组预期。首次同步复位前的读口不计入比较。关读、立即复位、保持内容、同址与异址操作和全数组扫描均核对沿前与沿后。

1. **写入方式选错。** 第 260 拍关读，向地址 97 写 `cafe`，掩码为 `ff00`。两组的输出都要保持。第 261 拍重读，掩码配置为 `ca68`，整字配置为 `cafe`。换用对方的写入判据，两份引脚轨迹都从这一拍沿后开始不同，各有 8,324 个样本能区分两种方式。
2. **位流初值错一位。** 在解包配置中翻转 `INIT_A[221]`，对应逻辑字 173 的第 11 位。重打包再解码，要求解包数据和解码网表仅此处发生变化，再用完整独立预期核对错误配置。两者都在第 175 拍沿后首先读到 `4dbc`，正确值为 `45bc`。各有 4 个样本受影响，重新写入后恢复。

归档的 `negative_control` 记录上述刻意的错配。所有正常轨迹必须先逐样本通过正确判据，损坏配置必须逐样本匹配故障预期。未验证实板、电气、上电过程或跨域时序。

## 复测

从仓库根运行。第一条离线核对不需要外部硬件工具。位流回放需要 IceStorm、Icarus 12.0 和固定版 Yosys 0.52 的 iCE40 模型。完整重建另需 [36a 的工具](stage-36a.md)。输出目录使用尚不存在的新路径。

```sh
set -eu
python3 -m unittest discover -s experiments/stage39chip -t .
mkdir -p target
work=$(mktemp -d target/chip39.XXXXXXXX)
python3 -m experiments.stage39chip --replay "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v" \
    --out "$work/replay"
cargo build --locked --release --bin xumi --features experimental-rtlil-forwarding --target-dir target/word
python3 -m experiments.stage39chip --compiler target/word/release/xumi --out "$work/build" --compare
```

[判据](../experiments/stage39chip/README.md)预登记于 `de6773e`，[重建与故障注入](../experiments/stage39chip/__main__.py)见 `69463e3`，[离线核对](../experiments/stage39chip/test_chip.py)见 `2267f1b`。使用 SHA-256 前缀 `001777a7` 的候选，两次独立构建的压缩位流与完整报告逐字节一致。更换编译器后，`--compare` 单列程序摘要变化，其他归档内容仍须相等。

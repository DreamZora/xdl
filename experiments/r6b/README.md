# R6b　把两级核接回原生 MCU

[先验约定](contract.md) · [阶段结论与完整复测](../../docs/stage-r6b.md) · [六组实测](results.json)

在仓库根目录操作。只需 Python 3.10+ 标准库即可用已审阅的机器字生成独立工程。重放需要 Xumi 的默认 release 构建。以下示例选择原 AXI4-Lite 和中断固件。输出目录须为空。

```sh
cargo build --locked --release --bin xumi
python3 -m experiments.r6b.system axi irq target/pipe-irq --compiler target/release/xumi
```

运行打印的两行命令即可从生成目录逐拍检查。第二行的 `--sim vectors.jsonl --batch-size 64` 也可换成 `--emit sv`、`--emit v`、`--emit rtlil` 或 `--emit gates` 检查对应输出。生成工程包含顶层 `NativeMcu.xdl`（[归档工程](../example_history.py)保留原文件名）、所需源文件、镜像、工程清单、地址头和逐拍预期。另两种主干为 `ahb`（寄存返回）、`fast`（直通）。轮询固件为 `poll`。生成时加 `--rebuild` 会重新构建固件并核对机器字。

## 六组整机怎样检查

```sh
python3 -m unittest experiments.r6b.test_system
python3 -m experiments.r6b --quick
python3 -m experiments.r6b --orc target/8b-orc/release/xumi --json target/r6b.json
diff -u experiments/r6b/results.json target/r6b.json
```

- [整机生成](system.py)从 R5 原工程替换唯一的核定义与绑定。[周期模型](board.py)在本地主机上接入[两级参考](model.py)，生成输入和逐拍预期。[交互入口](__main__.py)使用 Rust 解释器的观测驱动环境，再按 APB 操作调整后续 GPIO、RX。`--quick` 仍重放六组，只跳过 ELF 重建。实测重建使用 Clang 与 LLD 21。第二份二进制见 [ORC 构建](baseline/README.md#从仓库根复测)，整机明确检查存储拒绝。比较不同构建时单独看工具摘要。
- `checks.discarded` 记录本地接受与返回的拍号、字节地址和原因。六组主干地址相位都没有等待，已寄存的桥在本地接受后一拍给出地址。此处发现地址停顿即拒绝，受阻预取另见[本地等待试验](local/README.md)。CPU 端每次应答与地址按序配对，逐个核对真实 ROM 字，包括将被丢弃的字。按 ELF 字节和退休时寄存器重算 PC、写回及数据访问。
- `physical` 保留全部主机完成。`effective` 仅去除经上述检查的错路取指，两者都保留每次重试、APB 访问、RAM 写、提交和中断。每份摘要包含完整事件键序列的 SHA-256，另查 TX 与全部 ROM、RAM。`*_vs_axi` 保存直通版额外一次循环的全部事件与重新汇合点。[反例](test_system.py)篡改错路响应、真实写回、扫描和重试序列。
- [本地基线](baseline/README.md)、[五份固件](isa/README.md)、[精确陷入](traps/README.md)、[整机硬件](hardware/README.md)和[常驻换核](edits/README.md)分别验收。离线重建可核对归档，硬件重放需要实际导出和综合。

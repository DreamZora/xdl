# R6c　复制引擎与双主共享 RAM

[验收约定](contract.md) · [测量结果与取舍](../../docs/stage-r6c.md) · [整机归档](results.json)

## 生成可运行的 Xumi 工程

在仓库根运行。仅生成工程需要 Python 3.10+ 标准库。加 `--compiler` 会额外用给定的解释器运行固件，逐拍核对全部引脚。输出目录必须为空。

```sh
cargo build --locked --release --bin xumi
python3 -m experiments.r6c.system pipe race target/dma-demo --compiler target/release/xumi
```

运行打印的两行命令即可在新目录重放。保留第二行的库和镜像参数，将末尾的 `--sim vectors.jsonl --batch-size 64` 替换为 `--emit sv`、`--emit v`、`--emit rtlil` 或 `--emit gates` 可检查四种硬件输出。顶层 `DmaSoc.xdl`（[归档工程](../example_history.py)保留原文件名） 连接 13 个子实例。`project.json` 包含窗口、配置和输入摘要，两块镜像各 256 个 32 位字。`--rebuild` 用 LLVM 21 重建并比对[已审阅的固件](firmware/README.md)。

- `pipe` 选择两级核，`old` 选择多周期核。两者通过同一 AXI4-Lite 桥访问 ROM、控制寄存器和共享 RAM。DMA 数据侧走 AXI4 子集。`irq` 直接连接 MEIP。
- `quiet` 在等待中断期间仅读控制状态。`race` 循环读改写共享 RAM 中独立的暂存字。`retry` 令首个写响应报错，保留已落地的四个字，固件确认中断后重启一次。
- [生成器](generate.py)导出处理器、桥、各通道、仲裁和物理读写，共 147 个观察口。[独立参考](board.py)按同一沿前值推进所有设备。[系统检查](system.py)再通过 CPU 退休、数据传输、仲裁和整段扫描重建结果。上电复位沿前未定义。首次扫描沿前仍能看到下一次取指要约，复位沿不能将它传给任何目标。

## 复测入口

```sh
python3 -m unittest discover -s experiments/r6c -t .
python3 -m experiments.r6c --quick
cargo build --locked --release --bin xumi --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.r6c --orc target/8b-orc/release/xumi --json target/r6c.json
diff -u experiments/r6c/results.json target/r6c.json
```

`--quick` 跳过 ELF 重建，仍运行两个核与三个程序、错误重试和两处观测故障。完整命令需要 Clang、LLD、LLVM 21 与[可选 ORC 构建环境](../stage7d/README.md#7d3-进程内-orc)。含原生存储的顶层检查 ORC 明确拒绝。不同构建的二进制摘要单独核对。

| 范围 | 判据与复测 |
| --- | --- |
| 复制范围、拆分、错误后的落地字节 | [字节模型与分块器](bytespec/README.md)、[五通道与任务检查](protocol/README.md) |
| 单笔 | [控制寄存器](control/README.md)、[单笔引擎](single/README.md)、[故障首差](faults/README.md) |
| 并发 | [两槽长任务](pair/README.md)、[同 ID 和双 ID](concurrent/README.md) |
| 共享存储和中断 | [双主目标](shared/README.md)、[处理器提交](cpu/README.md)、[物理落地及固定优先漏检](arbiter/README.md) |
| 硬件、工程切换与容量 | [四种输出](hardware/README.md)、[常驻会话](edits/README.md)、[仲裁矩阵](edits/CAPACITY.md) |

整机只集成单笔引擎。对齐和分块范围由工程决定。并发版用独立的多笔目标，不能据此宣称已在 1 KiB 整机验证跨 ID 传输或跨页拆分。

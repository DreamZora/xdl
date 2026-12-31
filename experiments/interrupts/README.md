# R6a.2　机器中断与中断驱动固件

沿用 [R6a.1](../machine/README.md#验收合同) 仅 M 模式、单 hart、直接向量、同步复位的实验平台。依据 [RISC-V 20260120 机器态 1.13](https://docs.riscv.org/reference/isa/v20260120/priv/machine.html) 的机器中断寄存器和机器定时器规则。外部控制器的 ID、寄存器和服务规则由本项目定义，未实现标准 PLIC 或完整特权架构。

## 中断合同

- `mie` 地址 `0x304`，复位为零，可写掩码 `0x888`。`mip` 地址 `0x344`，位 11、3、7 反映外部、软件和定时器挂起，写入合法但忽略。每次生效需全局 MIE、对应使能和挂起同时有效。按 MEI、MSI、MTI 顺序选择。`mcause` 最高位置一，低位分别为 11、3、7，`mtval` 为零。
- 首次进入取指边界时判断。采纳时 `trap` 和 `interrupt` 同时置位，无新请求或提交，`mepc` 保存尚未执行的 PC。已经给出的取指请求即使被反压也必须保持，等本条指令成功提交或同步异常完成。同步异常优先。MRET 和 CSR 写回后立即重判，未清的源可以在返回 PC 执行前再次触发。所有判断以采样沿为准，复位优先。
- 统一单时钟，外部 GPIO 信号在测试平台按系统钟提供。中断输入来自设备实际输出。无 CDC、嵌套抢占或设备时序的验收结论。

## 地址和副作用

沿用 [R4c 七外设](../mcu/README.md#寄存器细节)。基址 `0x1000`，迁移至 `0x2000`。新增槽在 APB 侧均为对齐全字，读选通为 0、写选通为 15。非法偏移、选通和完成号返回 SLVERR，错误访问本身无副作用。

| 相对字节偏移 | 行为 |
| --- | --- |
| 0x70 / 0x74 | 读写低 N 位外部使能，复位为零。只读原始挂起，不受使能和服务中状态过滤 |
| 0x78 | 读认领最高优先级的可服务 ID。忙或空返回零。写回当前非零 ID 完成服务 |
| 0x7c | 只读当前服务 ID，空闲为零 |
| 0x80 / 0x84 | 64 位 mtime 低字和高字，复位零，每拍加一。写入任一半时保持另一半，当拍不自增 |
| 0x88 / 0x8c | 64 位 mtimecmp 低字和高字，复位全一。mtime 大于或等于比较值产生 MTIP。RV32 软件先写低字全一，再写高字，最后写目标低字 |
| 0x90 | 位 0 读写 MSIP，其他位读零，复位零 |

外部控制器支持 1～32 路，ID 从 1 开始，对应位号减一，较小 ID 优先。整机前四路依次为 UART 电平、GPIO 输入位 0 上升沿、SPI 和 I²C 完成电平。电平未清时完成后重新可见。边沿在屏蔽与服务期间都能挂起，多个事件合并为一位，认领同拍新边沿优先。控制器同一时刻只允许一个在服务的源，复位清除使能、服务状态和边沿记录。

AXI4-Lite 的读通道没有访问宽度。CPU 桥对 UART 接收和认领这两个有副作用的字，在发出请求前拒绝窄读。其他普通寄存器的窄读由桥取整字，再由核选字节。外设页未作为指令存储器使用，未验证执行权限保护。整机运行中第二主机空闲。

## 如何对照固件

[devices.S](devices.S) 在 [link.ld](link.ld) 固定的入口运行。[检查器](firmware.py)独立组装预期字节，核对 ELF、符号和镜像。两版均先让三个中断类同时挂起，再分流。轮询版在全局中断关闭时读 `mip` 选择下一项，中断版仅打开 MIE，让硬件选择。事件由实际设备动作触发，串口发出 `0x41` 后送入 `0x5a`，第二次 GPIO 上升沿安排在第一个 GPIO 服务期内。

[独立整机模型](system.py)提供逐拍预期。[总线检查器](bus.py)分别解码五个 AXI 端口、APB 和 RAM，检查认领、完成、清源及日志顺序。[架构检查器](audit.py)再查中断入口、MRET 和恢复首条指令。完整运行中，两台 Xumi 引擎还按各自实际输出驱动存储和外部引脚，检查末态 1 KiB RAM。RTL 与综合网表按相同向量重放。

## 从仓库根复测

Python 3.10+ 和默认 release 可做核、控制器和定时器短测。整机还需要支持 RV32I 的 Clang、`ld.lld-21` 或 `ld.lld`、`llvm-readelf`、`llvm-nm` 和 `llvm-objcopy`。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/interrupts -t .
python3 -m experiments.interrupts --compiler target/release/xumi --quick --only local
python3 -m experiments.interrupts --compiler target/release/xumi --quick
```

`--only` 可选 `local`、`mtime`、`msip`、`irq1`、`irq4`、`irq32`，或以下四个整机配置。`irq` 和 `poll` 用原地址，`moved` 和 `poll_moved` 迁移外设。短测默认只跑 `irq`。在空目录生成含硬件源码、`project.json` 和 `addresses.h` 的工程，固件由上述回归命令构建。

```sh
work=$(mktemp -d)
python3 -m experiments.interrupts.generate irq "$work"
(
    set --
    for source in "$work"/*.xum; do
        if [ "$source" != "$work/Mcu.xum" ]; then
            set -- "$@" --lib "$source"
        fi
    done
    target/release/xumi "$work/Mcu.xum" "$@" --emit sv > "$work/Mcu.sv"
)
```

双引擎与完整回归另需 Linux x86-64、LLVM 21、Icarus 和 Yosys。省略 `--orc` 只用解释器执行 Xumi。`restore` 在单一解释器会话切换九次配置快照，逐次核对失效集合、映射、双 RTL、IR、时钟绑定和重放。规模验收见[独立集中器](../irq_scale/README.md#从仓库根复测)。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/r4a-orc
python3 -m experiments.interrupts --compiler target/release/xumi --orc target/r4a-orc/release/xumi --json target/rv32-r6a2.json
python3 -m experiments.interrupts.restore --compiler target/release/xumi --json target/rv32-r6a2-restore.json
```

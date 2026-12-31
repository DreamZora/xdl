# R6a.1　RV32I 机器态与同步陷阱

在 [R4c 单钟 MCU](../mcu/README.md) 上增设实验配置。R3 的 `Core32`、`CoreAxi` 及本地停止码 1～7 继续服务于原有配置。新配置用 `MachineCore32` 和 `MachineCsr`，共享译码、立即数、ALU、字节通道、寄存器堆和外部总线。单发射、单笔在途、无投机，沿用上升沿和高有效同步复位。

## 验收合同

以 RISC-V ISA 20260120 的 [Machine-Level ISA 1.13](https://docs.riscv.org/reference/isa/v20260120/priv/machine.html)、[CSR 编址](https://docs.riscv.org/reference/isa/v20260120/priv/priv-csrs.html)和 [Zicsr 2.0](https://docs.riscv.org/reference/isa/v20260120/unpriv/zicsr.html) 为依据。仅覆盖 RV32、单 hart、M 模式、IALIGN=32 子集。无中断、用户态、地址转换、计数器、PMP、双陷阱扩展或调试模式。未列出的 CSR 按实验平台规则报非法指令。此配置没有完整特权架构合规性结论。

| CSR | 地址 | 复位值 | 读写规则 |
| --- | --- | --- | --- |
| mstatus | 0x300 | 0x1800 | MPP 固定为 3。MIE 和 MPIE 分别在位 3、7，其他位读零并忽略写入 |
| mtvec | 0x305 | 0x80000000 | 只用直接模式，写入后低两位固定为零 |
| mscratch | 0x340 | 0 | 全字读写 |
| mepc | 0x341 | 0 | 低两位固定为零。陷入时记错误指令的 PC |
| mcause | 0x342 | 0 | 本实验允许软件全字写回。硬件陷入仅写同步原因 |
| mtval | 0x343 | 0 | 软件全字读写。硬件陷入按下表覆盖 |
| mhartid | 0xf14 | 0 | 只读零，有写意图即报非法指令 |

CSRRW、CSRRS、CSRRC 和三种立即数形式返回修改前的值。交换指令目标为 x0 时抑制读，仍写入。置位和清位只在源字段为零时抑制写，源寄存器内容恰好为零仍有写意图。非法指令没有显式 CSR 读写、整数寄存器写回或成功提交。引脚 `csr_read`、`csr_write` 在提交周期标记显式访问。上述 CSR 没有额外读副作用。

| mcause | 条件 | mtval |
| ---: | --- | --- |
| 0 | 已采取的分支或跳转目标未对齐 | 目标地址，JALR 已清最低位 |
| 1 | 取指访问错误 | 取指地址 |
| 2 | 非法指令、未知 CSR、写只读 CSR | 指令字 |
| 3 | EBREAK | 当前 PC |
| 4 / 6 | 加载 / 存储地址未对齐 | 原始有效地址 |
| 5 / 7 | 加载 / 存储访问错误 | 原始有效地址，保留字内偏移 |
| 11 | M 模式 ECALL | 0 |

先检查指令合法性和对齐，再发起数据请求。总线错误以实际响应为准。读清零寄存器的窄读由源桥拒绝。指令取回失败时 `insn` 记零。正常程序中的 MRET 也是成功提交，返回目标取旧 `mepc`。

优先级为同步复位、陷入、MRET、普通提交。错误检测后进入一拍陷入状态，沿前 `trap=1` 并显示错误 PC、指令和原 CSR。该拍无成功提交、无新请求。沿后保存 `mepc/mcause/mtval`，MPIE 取旧 MIE，MIE 清零，下一次取指从原 `mtvec` 开始。MRET 恢复 MIE 并置 MPIE。外部观察者在复位沿忽略事务，片内同步复位优先于所有更新。原有 `fault` 在机器态配置中保持零。

## 从仓库根复测

Python 3.10+ 和默认 Xumi 二进制可跑单测、CSR 和本地核短测。未指定 `--only` 时，`--quick` 执行原地址的陷阱固件，需要面向 RV32I 的 Clang、`ld.lld-21` 或 `ld.lld`，以及 `llvm-objcopy`、`llvm-readelf`、`llvm-nm`。`rv32i` 和完整验收还用 `llvm-objdump`。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/machine -t .
python3 -m experiments.machine --compiler target/release/xumi --quick --only csr
python3 -m experiments.machine --compiler target/release/xumi --quick --only local
python3 -m experiments.machine --compiler target/release/xumi --quick
```

`--only rv32i` 在新核复用 R3 本地存储和等待序列。`--only traps` 和 `--only moved` 将 [traps.S](traps.S) 链接到相同入口，分别使用 `0x1000` 和 `0x2000` 外设页。`--only poll` 用机器态核运行未修改的 [R4c 扩充版固件](../mcu/poll.S)。单项和短测均只覆盖所选路径。短测跳过 RTL、综合网表、全地址扫描、硬件故障注入与交互闭环。

要检查可综合的多文件工程，在空目录生成 `traps`、`moved` 或 `poll`。`project.json` 列明源文件、地址和固件配置，`addresses.h` 列出地址常量。`Mcu.xum` 为顶层，ROM、RAM 和串行对端由回归入口驱动。`--emit` 也可选 `v`、`map` 或 `ir`。

```sh
work=$(mktemp -d)
python3 -m experiments.machine.generate traps "$work"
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

完整验收在 Linux x86-64 上使用 LLVM 21.1.8、Icarus 12.0 和 Yosys 0.52。显式 ORC 采用[独立构建目录](../stage7d/README.md#7d3-进程内-orc)，去掉 `--orc` 后 Xumi 仿真只运行解释器。`restore` 使用常驻解释器，每次切换都重放完整轨迹。只有在相同工具及二进制下才将 JSON 逐字节对照[阶段归档](../../docs/stage-r6a1.md)。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/r4a-orc
python3 -m experiments.machine --compiler target/release/xumi --orc target/r4a-orc/release/xumi --json target/rv32-r6a1.json
python3 -m experiments.machine.restore --compiler target/release/xumi --json target/rv32-r6a1-restore.json
cmp docs/measurements/rv32-r6a1.json target/rv32-r6a1.json
cmp docs/measurements/rv32-r6a1-restore.json target/rv32-r6a1-restore.json
```

复测旧核的外部停止行为用下列命令。`--local` 跳过 Sail 和 PicoRV32。另见 [R3 复测说明](../rv32/isa/README.md)和 [R4c 完整回归](../mcu/README.md#从仓库根复测)。

```sh
python3 -m experiments.rv32.isa --compiler target/release/xumi --local --orc target/r4a-orc/release/xumi --json target/r6a1-r3.json
```

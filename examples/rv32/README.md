# RV32I：从字节读写到中断与预取

在本目录运行。默认工程执行五条指令，`--matrix` 另测三种控制器和七个独立部件。

```sh
xumi project xumi.toml
xumi project xumi.toml --matrix
xumi project xumi.toml --config pipe --emit sv > PipeCore32.sv
```

[默认用例](byte.jsonl)从 `0x80000000` 取指，依次执行：

```asm
lui  x1, 0x80000
addi x2, x0, -3
srai x3, x2, 1
sb   x3, 67(x1)
lb   x4, 67(x1)
```

算术右移得到 −2。第 21 拍前，写请求指向 `0x80000043`，只选最高字节（`strb=8`）。第 29 拍后，访存记录保留原通道 `mem_data=0xfe000000`，寄存器写回值为 `rd_data=0xfffffffe`。

每行激励推进一个上升沿：`inputs` 提供总线握手与应答，`before` 核对沿前交付，`expect` 核对沿后引脚。首个同步复位沿前不检查。改程序时，指令字、应答时刻和预期结果都需要对应更新。

| `--config` | 顶层 | 自检重点 |
| --- | --- | --- |
| `core` | [Core32](Core32.xum) | 五条指令，30 拍 |
| `machine` | [MachineCore32](MachineCore32.xum) | 阻塞后读失败，`mcause=5`、`mtval=7`；MRET 后 x5 未被错误改写 |
| `interrupt` | [IrqCore32](IrqCore32.xum) | 三路同时挂起，先接收外部中断，`mcause=0x8000000b` |
| `pipe` | [PipeCore32](PipeCore32.xum) | 第 11、15 拍丢弃错误路径的取指错误；最终只向 `0x1000` 写一次 100 |

单独检查移位、指令分类、立即数、字节选通、同址读写或 CSR 时，选 `alu`、`decode`、`immediate`、`lanes`、`registers`、`csr` 或 `irq_csr`。也可以直接运行 `xumi RegFile.xum --sim registers.jsonl`。

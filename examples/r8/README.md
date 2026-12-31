# R8：看门狗与板级 I/O

[BoardIo](BoardIo.xdl) 可脱离 CPU 运行。上游把 AXI-Lite 的地址和数据配成一次整字写。写 `0x2010` 发送一个字节，`0x2014` 控制 GPIO，`0x2018` 喂狗，`0x201c` 记录固件结果。

```sh
x=target/release/xdl
d=examples/r8
"$x" project "$d/xdl.toml" --events
"$x" "$d/BoardIo.xdl" --emit sv
```

[短测](mmio.jsonl) 把看门狗从默认 64 拍缩至 3 拍，计数器随之从 7 位缩至 2 位。第 23 个事件恰好在到期沿写入 `0xa5`，刷新优先；第 29 个事件写入非法值，`reboot` 拉高一拍。下一上升沿清除 GPIO 与结果位，`cause` 保持至第 34 个事件的无沿外部复位。

## 接入完整 MCU

[R8Top](R8Top.xdl) 用四项异步 FIFO 把系统域的字节送往串行域。串行时钟 12.5 MHz，默认分频比由编译期整除得到，每位 25 拍。引脚和分频器在 [ULX3S 封装](board/board.sv)，两个逻辑时钟在 [board.xdlt](board/board.xdlt)。

整机需另备 [R8 handoff 非调试配置](../../docs/stage-r8.md#复现)的子模块与固件。以下命令使用本目录的两个新版模块；其余模块须采用 R8 的低有效外部复位和系统域暖重启接口，不能混用单钟 R7 源码。

```sh
r8=target/r8/project
set -- "$d/R8Top.xdl" --lib "$d/BoardIo.xdl" --timing "$d/board/board.xdlt" \
    --image "CODE=$r8/code.hex" --image "DATA=$r8/data.hex"
for unit in Alu32 AxiBridge BootRom CacheLine Decode32 DmaControl DmaCopy DmaPlan DmaSoc \
    Fifo2 Imm32 IrqCsr Lane32 PipeCore32 RegFile SharedRam UartTx WordCache; do
    set -- "$@" --lib "$r8/$unit.xdl"
done
"$x" "$@" --emit sv -o target/R8Top.sv
```

固件置位 `done` 时串口尚未发完。应在 `uart_tx` 上收齐 `52 38 0a`（`R8\n`）。

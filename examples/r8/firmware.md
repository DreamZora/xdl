# R8 启动与串口验收

在仓库根运行 `target/release/xumi project examples/r8/system.toml --events`。通过时，`done` 置位、`fault` 始终为零，串口逐位发完 `52 38 0a`（`R8\n`）。固件写入第三个字节后就能报告成功，不能在 `done` 处停止仿真。

## 两份镜像

每份按地址递增保存 256 个小端 32 位字，每行一个十六进制字。

- [code.hex](code.hex) 从 `0x80000000` 启动，与[归档 ROM](../../experiments/r8/firmware/boot.hex)逐字相同。[复制与中断程序](../../experiments/r6c/firmware/copy.S)采用 `RACE=0`、`RETRY=0`；[启动和退出分支](../../experiments/r8/firmware/io.S)负责看门狗重启、GPIO 回读和串口输出。见[汇编与链接步骤](../../experiments/r8/firmware/__init__.py#L44)。
- [data.hex](data.hex) 从 `0x80004000` 开始。按[共享 RAM 布局](../../experiments/r6c/firmware/__init__.py#L32)，保护字为 `0x3cc3a55a`，最后四字清零。偏移 `0x40 + 4i` 的 64 个源字为 `0xc0804000 + i × 0x01010101`，但[首字故意预置](../../experiments/r7/generate.py#L40)为 `0xdeadbeef`。CPU 必须先写回正确首字，再交给 DMA 向偏移 `0x200` 复制 253 字节。末个目的字只有低字节应改变，结果为 `0x3cc3a53f`。

## 从引脚复核 12,485 个时刻

[boot.jsonl](boot.jsonl) 按 [handoff 配置的独立记录](../../experiments/r8/results.json)与 [8N1 引脚规则](../../experiments/r8/hardware/pins.py)给出全部输入和预期。时刻 `t` 从 0 开始，每步 20 ns，对应文件第 `t + 1` 行。仅在 `t = 0` 拉低复位；系统时钟为 `t % 2`，串行时钟为 `((t + 1) // 2) % 2`。外部下拉，`gpio_i` 取上一时刻的 `gpio_o & gpio_oe`，初值为 0。

| 引脚 | 预期 |
| --- | --- |
| `wd_reset` | 仅在 257、258 为高，共一个系统周期 |
| `gpio_o`、`gpio_oe` | 429～460 为高，其余为低 |
| `done` | 从 9577 起保持为高 |
| `uart_tx` | 9385、10385、11385 分别发起一帧；帧外保持高电平 |

每位占 25 个串行周期，即 100 个时刻。每帧从低起始位开始，8 个数据位低位先发，最后一个高停止位。第三帧止于 12384，随后再验 100 个时刻的空闲高电平。将分频改成 24，会在第 9578 行首次读到错误的 `uart_tx`。

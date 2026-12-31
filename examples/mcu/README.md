# AXI4-Lite 转 APB 与七个外设

从仓库根运行。每个配置都是独立顶层；[清单](xumi.toml)列出桥的 `AxiInbox`、UART 的 `UartTx` 和 `Fifo2` 源文件。

```sh
x=target/release/xumi
"$x" project examples/mcu/xumi.toml --matrix
"$x" project examples/mcu/xumi.toml --config bridge --emit sv > target/bridge.sv
```

APB 地址为设备内字节偏移。第 1 拍同步复位；其余各拍的 `before` 检查上升沿前的交付，`expect` 检查更新后的输出。八组共 205 拍。

| 配置 | 从向量看行为 |
| --- | --- |
| [gpio](gpio.jsonl) | 向偏移 0 写入 `0x11223344`，再用字节掩码 5 写 `0xaabbccdd`，结果为 `0x11bb33dd`；写只读输入口报错 |
| [bridge](bridge.jsonl) | 写地址先到，写数据与读地址同到，先读后写。等待期间保持 APB 请求；写失败返回 `SLVERR`，后续读回 `0x66` |
| [pwm](pwm.jsonl) | 占空值 3 对应每周期三拍高、五拍低，越界写 9 报错 |
| [timer](timer.jsonl) | 到期与写 1 清除同拍，仍置中断；关闭后再清除成功 |
| [watchdog](watchdog.jsonl) | 最后一拍写 `0x5a` 续期；错误密钥不能阻止复位脉冲 |
| [uart](uart.jsonl) | 8N1 同时发 `0x41`、收 `0xa5`，非法读不消耗接收字节 |
| [spi](spi.jsonl) | 模式 0，发 `0xa6`、收 `0x3c`，完成优先于同拍清除 |
| [i2c](i2c.jsonl) | SCL 拉伸两拍，地址无应答后发停止条件，状态为 3（完成、NACK） |

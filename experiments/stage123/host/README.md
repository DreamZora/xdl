# 让旧软件访问新寄存器表

[同一份 C 客户端](probe.c)分别按 C11 和 C++17 编译，[Rust 客户端](probe.rs)直接导入生成的 `panel.rs`。先用[原始配置](../panel.toml)，再只改 `gain` 所在的一项，把字节偏移从 0 改为 16、位宽从 12 改为 9。客户端源码保持不变。

从仓库根运行，需 Python 3.11+、GCC、G++、rustc 和默认构建的 `xumi`。本次为 GCC/G++ 15.2、Rust 1.99、Python 3.14.4、开发基线 `90e451d3`。

```sh
python3 -m experiments.stage123.host --compiler target/release/xumi > target/regmap-host.json
cmp experiments/stage123/host/results.json target/regmap-host.json
```

[复测程序](__main__.py)实际编译并运行六份二进制。先将五个对齐字的低八位设为各自字节偏移，高位全部置位。从四次访问器读值确定地址和掩码，从每次写前后的差异确定写地址与写入位型。字数组只用于观察访问器，不实现设备逻辑。

每份程序的地址和数据都送到同版生成的 Xumi。每次主访问测试包含复位、硬件置位、四次读、两次写和四次读，共 12 拍。读数取完成沿前的 `rdata`，同时核对沿后读清状态，再把两组实际读数交回每种语言的访问器。只在本地端口就绪时发起整字访问；总线等待和 byte strobe 的验证见[协议消费者](../bus/)。

| 访问 | 原表 | 修改后 |
| --- | --- | --- |
| `gain` 写入 `0xffffe7a5` 并读回 | 偏移 0，读回 `0x7a5` | 偏移 16，读回 `0x1a5` |
| `version` | `0x91` | `0x91` |
| `pending` 初值 `0xd5b`，清 `0xc33` 时硬件置位 3 | `0x14b` | `0x14b` |
| `errors` 读两次 | `0x56`、0 | `0x56`、0 |

最后分别重跑三个**旧**软件程序，把旧版对 `gain` 的实际写操作送到新 Xumi。三次均在复位后的首次访问得到 `ack=1, err=1`，`q_gain` 保持 `0x123`。各语言[结果](results.json)相同，合并记录每版一组。此处不验证目标处理器的内存屏障或实际物理总线时序。

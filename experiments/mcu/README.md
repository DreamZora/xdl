# R4c　单时钟轮询 MCU

按[外设与固件计划](../../docs/rv32-plan.md#外设与固件)在 [R4b 互连](../interconnect/README.md)继续检验端口组、时钟使能、状态、副作用和错误定位。参考 [Arm IHI 0024E 第 4 章](https://documentation-service.arm.com/static/63fe2c1356ea36189d4e79f3#page=34)的 APB 状态转换。只实现以下 32 位 APB4 子集。所有模块共用上升沿和高有效同步复位，复位沿不计握手。

## 预先固定的合同

- AXI 读写可独立排队，各一笔。主机侧保留 AW 和 W，按完整请求交替选择读写。授权后进入一拍 SETUP，再进入 ACCESS，等待期间保持选择、地址、数据、保护属性和字节选通。只在 PSEL、PENABLE、PREADY 同时有效的沿完成。读选通为零。PSLVERR 转为 SLVERR，错误读数据清零，AXI 响应被阻塞时不得重新发起 APB 访问。复位可以取消未交付的响应，已发生的设备副作用单列。
- CPU 取指从 `0x80000000` 开始，行为 ROM 和 RAM 各 1 KiB。RAM 首字 `0x80000400` 为退出码，次字读写 `0x321`。成功要求提交退出写 1，其他退出值均失败。m1 独立测试主机用于地址错误、端点隔离和看门狗超时。没有外设中断入口，直接观察 IRQ 源。
- 外设基址 `0x1000`，迁移测试改为 `0x2000`。每设备分配 16 字节。以下地址为相对基址的十六进制字节偏移，访问按对齐字译码。未实现的寄存器、非法选通和只读写入报错，不产生该访问的副作用。APB 读选通 0，写默认 15，特殊情形见表。各设备 PREADY 固定为 1，独立桥另测等待。PPROT 只传递，不控制权限。

| 设备 | 地址与行为 | 独立检查 |
| --- | --- | --- |
| UART | 00 发送，04 读并弹出，08 状态，0c 写一清除溢出和帧错误。写选通 1 或 15。CPU 对 04 的窄读须由源桥拒绝 | 8N1，每位 4 拍。外部送 5a，逐位核对只发一次 41。接收满保留首字节，同沿消费后接收新字节，错误置位优先 |
| GPIO | 10 输出锁存器，可按字节掩码写，14 只读引脚 | 依次写 123、改第二字节为 5a，读回外部 35。全零选通保持 |
| PWM | 20 使能，24 占空计数 0～8，28 只读相位 | 周期 8 拍，固件设置高 3 拍，禁用回零 |
| 定时器 | 30 使能，34 周期 1～65535，38 只读计数，3c 到期位写一清零 | 到期置位优先。周期复位为 16，固件设 64，停用后清除 |
| SPI | 40 启动，44 状态，48 只读接收，4c 写一清完成 | 模式 0、单片选、8 位高位先行，发送 a6 接收 3c。另测采样沿反例 |
| I²C | 50 启动，54 状态，5c 写一清完成 | 单主机向七位地址 50 写 a5。外部开漏模型检查起止、ACK、NACK 和时钟拉伸 |
| 看门狗 | 60 周期，0 禁用，64 写 5a 喂狗，68 剩余，6c 原因位写一清除 | 周期 256 喂狗和禁用。独立超时产生一拍请求，板级模型回送共用复位，检查重启和引脚恢复 |

先运行基本版 ELF，再逐项接入扩充外设，完整配置与 S 档共用扩充版 ELF。ROM、RAM、外部串行对端和复位回送不进入综合。时钟跨域、真实双向管脚、厂商原语和器件时序不在本次验收内。

## 寄存器细节

窗口大小 4 KiB。未分配的页内槽位返回 SLVERR，无匹配 AXI 窗口返回 DECERR。写数据只在成功的 ACCESS 完成沿生效。数据、锁存输出、计数、完成位和错误位复位为零，定时器周期复位为 16。UART 线路空闲为高，SPI 片选无效，I²C 两线均释放。各周期和位编号用十进制，下文地址和字节值带 `0x` 前缀。

- UART 状态从位 0 到位 3 依次为可发送、可接收、溢出、帧错误。清除寄存器的位 2 和 3 对应两个错误位。后三个状态任一有效会拉高 IRQ。发送取低 8 位，队列满时写入报错。接收为空时读回 0。CPU 在本地桥拒绝读 `0x04` 所在字的窄访问，避免丢失接收数据。测试主机只发起整字读。
- GPIO 可以读回输出锁存和输入引脚。PWM 和定时器的使能只接受 0、1。定时器位 0 既是到期标志也是 IRQ 源。写 1 清除时若恰好到期，保留新事件。
- SPI 和 I²C 启动写低 8 位，忙时再启动报错。两者状态位 0 都是完成，向各自清除寄存器写 1 清除。SPI 位 1 是忙，I²C 位 1 是 NACK、位 2 是忙，下一次启动清除 NACK。I²C 仅向 `0x50` 写单字节，无读、仲裁和多主机。两线各自只输出拉低使能，由外部对端合成实际电平。
- 看门狗周期为 16 位。已启动时写 `0x5a` 才能喂狗。超时后停用并置原因位 0，写 1 或复位可清除。重启用例在复位前由板级模型记录原因，片内没有跨复位保持的寄存器。

## 从仓库根复测

用 Python 3.10+ 和默认 release 二进制可单测或只测桥。运行固件用例另需能生成 RV32I 的 Clang、`ld.lld-21` 或 `ld.lld`、`llvm-objcopy`、`llvm-readelf`、`llvm-nm` 和 `llvm-objdump`。`--quick` 默认运行基本版固件，可加 `--only full`、`--only moved`、`--only scale`、`--only scale_plus` 或 `--only reboot` 选择系统。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/mcu -t .
python3 -m experiments.mcu --compiler target/release/xumi --quick --only bridge
python3 -m experiments.mcu --compiler target/release/xumi --quick
```

在空目录生成扩充版工程。`project.json` 记录顶层、源摘要、库、地址和固件参数，`addresses.h` 给出地址常量。可将输出格式换成 `v`、`map` 或 `ir`。生成器不写入固件，回归入口会单独编译 [poll.S](poll.S)、检查 ELF 并由行为 ROM 提供指令。

```sh
work=$(mktemp -d)
python3 -m experiments.mcu.generate full "$work"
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

[完整验证](../../docs/stage-r4c.md)使用 Linux x86-64、Icarus 12、Yosys 0.52、GNU time 和 [LLVM 21](../stage7d/README.md#7d3-进程内-orc)。`--orc` 显式要求第二个引擎，去掉此选项仍可单用解释器。功能报告仅在工具和编译器二进制相同时逐字节比较，规模和编辑报告含实测时间。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/r4a-orc
python3 -m experiments.mcu --compiler target/release/xumi --orc target/r4a-orc/release/xumi --json target/mcu-r4c.json
cmp docs/measurements/mcu-r4c.json target/mcu-r4c.json
python3 -m experiments.mcu.measure --compiler target/release/xumi --orc target/r4a-orc/release/xumi --json target/mcu-r4c-scale.json
python3 -m experiments.mcu.edits --compiler target/release/xumi --steps 1000 --json target/mcu-r4c-edits.json
```

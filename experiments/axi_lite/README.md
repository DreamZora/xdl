# R4a 单笔本地总线与 AXI4-Lite

按[总线独立验收](../../docs/rv32-plan.md#总线独立验收)冻结本阶段的可观测行为。协议参照 Arm IHI 0022H 的 [A3.1～A3.3 握手与依赖](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/IHI0022H_amba_axi_protocol_spec.pdf#page=40)和 [B1.1 AXI4-Lite](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/IHI0022H_amba_axi_protocol_spec.pdf#page=120)。只选 32 位、单拍、无 ID 的配置。仲裁、多主机、APB 和真实外设分别交 R4b、R4c。

## 端口和边界

- 同一 `clk` 上升沿。`rst` 是 Xumi 内部高有效同步复位，测试要求两端同时复位。复位沿取消所有未交付项，沿前高电平不计握手，沿后各源 VALID 清零，下一拍可重新发起。CPU 复位后可以发出首个本地取指请求。引出外部低有效 ARESETn 前仍需确定复位同步与释放封装。单边复位及迟到的旧响应不在合同内。
- 每个非复位沿前 VALID 与 READY 均为 1 才传输。等待期间 VALID 及本通道负载保持。AXI 的输入和同一接口输出之间不得有组合通路。接收端可同时等待 AW 与 W 有效。分别记录首次有效与握手的先后。安全性检查不假设最终就绪。每组有限激励明确给出等待拍，完成性按该组结束前无遗留事务判断。
- 19 个 AXI 信号使用小写名称。AW 和 AR 各含 32 位地址与 3 位保护属性，W 有 32 位数据和 4 位字节选通。B、R 各含 2 位响应，R 另有 32 位数据。AXI 输出不用的负载驱动零。OKAY 为 0，SLVERR 为 2，DECERR 为 3。只在故障注入中喂入 1，检查器必须拒绝，桥按错误交付。

## 桥的逐拍合同

| 时点 | 预期 |
| --- | --- |
| 本地接受 | [Core32](../../examples/rv32/Core32.xum) 的 `wdata` 接 `req_data`，`rdata` 取 `rsp_data`。空闲才拉高 `req_ready`，全局一笔在途。握手后保存地址、方向、选通、取指标志和数据，不再读取后续请求的有效载荷 |
| 合法读写 | 接收后下一拍，读拉高 ARVALID，写同时拉高 AWVALID 和 WVALID，不等待 READY。独立记住已完成的通道。地址向下对齐到 4 字节，WSTRB 保留原字节通道。取指 ARPROT 为 4，普通数据访问属性为 0 |
| 字节与副作用 | 本地 `size_code` 为 0、1、2 时分别传输 1、2、4 字节，要求自然对齐且 `strb` 恰好等于对应掩码。取指只准整字读。普通读返回整字，Core32 自行选择字节。AXI4-Lite 没有读选通，读清零字 0x1004 的窄读在本地拒绝。拒绝后下一拍只返回本地错误，不发 AXI |
| 响应 | AR 或 AW 与 W 均握手后，从下一拍起对应 READY 跟随本地 `rsp_ready`。从端有效响应直接传给本地，同沿交付。非零响应置错，错误与写响应数据均为零。不在完成沿接受新请求。写请求收到 B 前不能报告完成 |

## 可独立刺激的从设备

每方向最多一笔。AW 和 W 可独立接收，先到的地址或数据只存一次。接齐沿处理写入，AR 接收沿取得读快照，响应在各自下一拍起有效。受阻时保留快照和错误码，不再接受同向请求，反方向仍可运行。读写同沿时先读旧值，再清零，再按选通写。`image` 和 `effects` 是测试观察口，后者按模 65536 计数。复位清空两者。

| 字节地址 | 访问与副作用 |
| --- | --- |
| `0x1000` | 读回寄存器，写合并 4 条小端字节通道。非零选通每笔计一次。全零选通成功且无副作用 |
| `0x1004` | 读回旧值并清零一次，写返回 SLVERR |
| `0x1008` | 读写均返回 SLVERR |
| 其余 | 返回 DECERR。错误读取数据为零，任何错误均不改变设备 |

## 退出条件

1. 桥和从端分别用独立对端。覆盖五通道暂停、AW 先行、W 先行、同时传输、响应等待、复位取消与恢复。核对两种 RTL 的端口、组合路径与展平后的行为。
2. 端到端运行 Core32。分支跳过的读不能出现在总线上。`lw x0` 仍须读取并触发一次读清，后续读回验证设备状态，错误访问应停止且不提交。R3 取指和数据错误分别为 4 和 5。此核无流水，只验证跳过路径，冲刷交 R6b。
3. 注入等待 READY 才发 VALID、错配、提前响应、重复握手、重复副作用、跳过读取和吞错。记录首错拍、信号，CPU 故障另记指令和 PC。拒绝以最终存储值代替总线比较。

## 从仓库根复测

短测仅需默认版 Xumi。第 3 拍写入 42，第 6 拍读到原值并清零。第 7、8 拍响应受阻，第 9 拍交付。`effects` 在第 6 拍达到 2 后保持不变。

```sh
cargo build --release --locked
target/release/xumi examples/axi_lite/AxiLoop.xum \
  --lib examples/axi_lite/AxiBridge.xum --lib examples/axi_lite/AxiDevice.xum \
  --sim examples/axi_lite/short.jsonl
```

专项回归用 Linux、Python 3.10+、Icarus 和 Yosys。用 `--compiler` 指定本次构建，以下命令跑解释器、两种 RTL 及对应两份综合网表。新源、变异及仿真产物放入临时目录。

```sh
python3 -m unittest discover -s experiments/axi_lite -t .
python3 -m experiments.axi_lite --compiler target/release/xumi --json target/r4a-default.json
```

[完整验收](../../docs/stage-r4a.md)另需 Linux x86-64 的 LLVM 21 共享库和 `llvm-config`。下面用独立目录保留两版编译器。末行适用于相同构建和工具版本，变化时分别核查二进制摘要、工具、输入、首错与单元差异。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/r4a-orc
python3 -m experiments.axi_lite --compiler target/release/xumi \
  --orc target/r4a-orc/release/xumi --json target/r4a.json
cmp docs/measurements/rv32-r4a.json target/r4a.json
```

## 证据从哪里来

- [桥激励](bridge.py)在运行前固定请求、各通道握手机会和复位位置。`CLEAR_WORD` 以正整数的 4 字节字序号指定读清地址，默认 1025。`-P CLEAR_WORD=1024` 只用于独立桥复测，接真实从端时须与其地址表一致。
- [从端激励](device.py)用逐字节模型更新寄存器。设备只按对齐地址译码，忽略 PROT。另用[纯 Xumi 直连](../../examples/axi_lite/AxiLoop.xum)和[手写请求表](loop.py)核对两端同时工作时的返回值与副作用。
- [CPU 调度](cpu.py)由手工指令与提交表和 R0 镜像给出期望。独立计分板用实际握手重组 AW 和 W、记录取指和数据访问，检查完整 4 KiB 存储。[交互模式](live.py)逐拍接收 CPU 的实际请求后决定回复内容。另设等待两个 VALID 后才在下拍接收的从端，八拍窗口用于暴露死锁。
- [协议检查](protocol.py)只根据接口事件检查单槽合同，直接读仿真器输出。组合路径检查以展平后的两份 Yosys 网表为准。只把已识别的同步触发器当作路径边界，未识别单元按组合依赖保守处理。`AxiLoop` 没有外部 AXI 口，分别查桥与设备的独立网表，再核对其 19 个内部接线和直连行为。
- [重放](replay.py)在加载测试台前分别按 `-g2012` 和 `-g2001` 独立解析设计。正常输入对照沿前、沿后，初次复位前状态未知。只在[错误注入](faults.py)时改动临时副本，要求两个引擎和两种 RTL 在指定拍、指定端口看到指定数值。注入点与输出观察点分别记录。

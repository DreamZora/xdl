# 阶段 11　UART 在 iCE40 上的布线复核

[预登记](../experiments/stage11/protocol.md)使用原有 [UartTx](../examples/uart/UartTx.xum) 和 [Fifo2](../examples/fifo2/next.xum)。[工程清单](../examples/stage11/xumi.toml)经 9a 快照解析器锁定器件、原语模型、工具和引脚。DIV=25、单上升沿、同步高复位。主时钟来自 [uart.xumt](../examples/stage11/uart.xumt) 第 1 行，编译器验证层级时钟绑定，外部驱动将频率送给 nextpnr。25 MHz 对应 1 Mbit/s。2 ns 仅用于故意收紧时序。

## 同一目标网表的两次约束

iCE40HX1K、TQ144，种子 41，heap 与 router1。按 [nextpnr 0.9 源码](https://github.com/YosysHQ/nextpnr/blob/nextpnr-0.9/ice40/arch.cc)固定 HX 的 fast_part 速度模型以及 chipdb 摘要。该工具没有按数字速度级另选模型的开关。全局钟占封装脚 21，共 13 个信号按 [PCF](../examples/stage11/uart.pcf) 落到指定位置。两次 SV 相同，改动时钟周期后旧映射报 E_STALE_MAP，新映射分别通过校验。

| 实测层次 | 单元与建立时间 | 互连 | 寄存器间最长时间 | 40 ns 裕量 | 2 ns 裕量 |
| --- | ---: | ---: | ---: | ---: | ---: |
| L2 已布局，未布线，按 SDF 预估 | 2,026 ps | 3,497 ps | 5,523 ps | +34,477 ps | −3,523 ps |
| L3 已布线，SDF 与报告核对 | 2,026 ps | 4,397 ps | 6,423 ps | +33,577 ps | −4,423 ps |

本例新增 900 ps 全来自互连。两档约束下 ASC 和二进制摘要相同，时序判定分别为通过和失败。L3 布线报告给出 155.69 MHz，负例进程退出码为 1。L2 的 `--no-route` 未生成关键路径 JSON，日志给出 185.60 MHz，折算约 5,388 ps，与文件重算相差 135 ps。两者都保留，差异原因未定。即使 500 MHz 在日志中失败，L2 退出码仍为 0。驱动必须核对频率、状态和文件内容。

- Yosys 映射出 43 个 SB_LUT4、5 个 SB_CARRY、36 个触发器。L2 与 L3 都占用 57/1280 个 LC、13/112 个 I/O、2/8 条全局网、0/16 块 RAM、0/1 个 PLL。物理资源按打包后数量计。L3 的路由属性含 483 处开关连接，L2 为 0。
- 从 [UartTx.phase](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/uart/UartTx.xdl#L12) 位 1 起，经第 19 行 queue 实例，到 [Fifo2.front](../examples/fifo2/next.xum#L8) 的 CEN。两处 next 分别在第 26、19 行。SV 第 47、13 行的源位置经 Yosys src、物理单元输出位和 Xumi 映射交叉核对。L2 并列 16 个端点，示例选 front[7]。L3 并列两个，按工具报告选 front[3]。
- [独立复算](../experiments/stage11/delay.py)限定为当前 1 ps 标量 SDF 子集。逐项检查 36 个启动寄存器、149 个已连接建立检查引脚的双边数据变化。102 个可由寄存器到达，另 47 个没有寄存器来源。L3 逐段核对关键路径及整个端点集合。未验证保持、时钟偏斜、多角和板级时序。无例外声明。rst、valid_in、data_in、ready_in、tx 缺外部预算。输入输出路径没有签核裕量。

## 行为验证和重跑

名义档使用 [7c 预约模型](../experiments/stage7c/oracle.py)，在 Xumi、SV、映射单元模型、位流读回网表上分别校验 65,618 拍。常规帧 1,005 拍，突发 64,005 拍完成 256 帧，其中反压 62,996 拍，在途复位 608 拍取消 3 帧并完成 2 帧。读回链为 ASC → icepack → iceunpack → icebox_vlog → Yosys 规范化和 check -assert → Icarus。仿真只查逻辑功能，未烧录或测试板卡。

IceStorm 的额外 `icebox_vlog -D` 检查报五条网缺驱动。驱动程序复核这五个名字均在解包 Verilog 中有 CARRY 赋值，保留告警，其他失败终止。普通解包的 tx 声明和寄存器声明分开，交给 Yosys 规范化。该检查的告警仍待上游确认。

从仓库根目录执行。前两条仅需 Python 3.11+ 标准库，复算归档和输入摘要，不会重新跑外部工具。完整实测独立跑了两次，[摘要](../experiments/stage11/results.json)和[压缩证据](../experiments/stage11/evidence.json.gz)逐字节相同。证据含两档工程映射、SV、SDF、物理网表和工具报告。激励、映射前网表及位流以摘要保留，验证这些产物需重跑。

```sh
python3 -m unittest discover -s experiments/stage11 -t .
python3 -m experiments.stage11 --check
cargo build --locked --release --bin xumi
python3 -m experiments.stage11 --out target/stage11
python3 -m experiments.stage11 --check target/stage11
```

## 本机工具目录

工具使用 Yosys 和 yosys-abc 0.52、nextpnr-ice40 和 chipdb 0.9-3、Icarus 12.0、fpga-icestorm 和 fpga-icestorm-chipdb 20250207。系统安装的 nextpnr 查找 `/usr/share/nextpnr`。本地解包时，bwrap 仅覆盖 nextpnr 子进程看到的共享目录。版本、模型或数据库不符合时停止。

复测示例中的 `. .tools/env.sh` 加载自己准备的本机配置。已配置系统工具时可跳过。下面以主工作树根为当前目录：把 iCE40 工具和数据库解包到 `.tools/ice40-0.9/`，Icarus 解包到 `.tools/iverilog-12.0/`，保留各自的 `usr/` 布局。按需将以下内容存入 `.tools/env.sh`，在进入其他工作树前加载。

```sh
export XUMI_ICE_ROOT="$PWD/.tools/ice40-0.9/usr"
export PATH="$PWD/.tools/iverilog-12.0/usr/bin:$XUMI_ICE_ROOT/bin:$PATH"
export LD_LIBRARY_PATH="$XUMI_ICE_ROOT/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
```

其他实验可另配 [ECP5 工具](stage-r8-board.md)的 `XUMI_ECP_ROOT` 和 [SG13G2 三角库](../experiments/sta_probe/ihp/README.md#复现)的 `XUMI_LIBERTY`。历史记录里的 `target/p38/env.sh` 是当时的本机脚本，不随仓库分发。

# R6c.4　共享 RAM 整机的四种输出

[整机生成器](../generate.py)分别接入多周期核和两级核。两者共用启动 ROM、单个共享 RAM、AXI4-Lite 桥、DMA 控制寄存器和单笔复制引擎。运行[三份固定固件](../firmware/README.md)。每次只比较同一固件、同一种输出下的两种核。

## 从仓库根复测

离线单测和归档复核只需 Python 3.10+。硬件复测需要 Linux、GNU time、Icarus、vvp、Yosys 和 release 编译器。

```sh
python3 -m unittest discover -s experiments/r6c/hardware -t .
python3 -m experiments.r6c.hardware --check
cargo build --release --locked --bin xumi
python3 -m experiments.r6c.hardware --core pipe --profile race --target rtlil
python3 -m experiments.r6c.hardware --jobs 4 --json target/r6c-hw.json --cost target/r6c-cost.json
python3 -m experiments.r6c.hardware --check target/r6c-hw.json --compiler target/release/xumi
```

可选 `--core old|pipe`、`--profile quiet|race|retry` 和 `--target sv|v|rtlil|gates`。部分检查不签收全量。默认单进程遍历 24 项。每个任务有独立临时工程。正式归档以 12 个进程并行。

`--check` 默认检查 [results.json](results.json)，从[独立逐拍模型](../system.py)重新生成六组激励，核对整机提交、物理交付、扫描、轨迹摘要、网表计数和配对差异。加 `--compiler` 要求使用与记录相同的编译器，重导出 24 份产物比较字节数和 SHA-256。两种归档复核均跳过综合与 Icarus。编译器构建不同可先重跑完整硬件测试，再检查新报告。

## 观察范围

- 每个配置有 14 个定义、13 个子实例。顶层 147 个输出共 1,489 位。用[连接检查](structure.py)核对 DMA 五通道全部引脚、控制命令与状态、CPU 请求和响应、外部中断到 CSR 的两级接线、扫描地址和探针。CPU 写回 `rd_data` 与物理读 `mem_rd_data` 必须各自连到对应引脚。曾发现两者同名时探针被覆盖，新增结构反例会拒绝共用观测网。
- SV、V 分别按 SystemVerilog 与 Verilog-2001 解析，Yosys 经 `proc; memory_share; memory_collect` 核对存储。字级与门级 RTLIL 直接读回并转成 Verilog 做行为重放。前三路检查 ROM 1R0W、RAM 1R1W、写时钟和所有初值。门级检查 256 个 ROM 常量和 8,192 个 RAM 使能触发器的逐位接线、地址顺序和初值。两个客户端共用一个 RAM 写口。
- 从原始设计独立运行 `synth -top DmaSoc -flatten -noabc`，拒绝剩余存储对象、组合环与未预期的门。Icarus 在综合前后各用同一份外部输入逐拍查所有输出，跳过首次复位前的未定义状态。其余观察中未知位也算不匹配。
- 固件拍数从复位到退出写退休。之后保持复位，逐字扫描全部 ROM 和 RAM 各 1 KiB。首个扫描沿前仍保留退出时状态。对照[处理器提交](../cpu/README.md)和[双主机物理访问](../arbiter/README.md)，检查 253 字节复制、末字高三字节、源区、保护区、计数器与退出字。

## 固件与时序结果

| 固件 | 程序拍数，旧 → 两级 | 退休指令 | DMA 接受最后写响应的拍号 | 仲裁冲突次数 | 暂存字终值 |
| --- | ---: | ---: | --- | ---: | ---: |
| quiet | 3,989 → 2,762 | 561 → 567 | 432 → 373 | 0 → 0 | 0 → 0 |
| race | 3,997 → 2,775 | 563 → 581 | 439 → 377 | 7 → 4 | 7 → 10 |
| retry | 4,185 → 2,887 | 591 → 597 | 错误 162 → 103，重启后成功 619 → 489 | 0 → 0 | 0 → 0 |

不同吞吐会改变等待循环和抢占点。race 在两级核上完成了更多轮暂存字读改写，最终 RAM 只在暂存字不同。quiet 和 retry 两核最终 RAM 分别逐字相同。retry 在第一段写已落地后收到错误，确认后使用原配置重试，不能由错误应答推断写入已撤回。整机激励有覆盖边界，见[固定优先仲裁故障](../arbiter/README.md)。

六条轨迹共 20,595 拍固件和 1,536 拍扫描。24 份独立导出、48 次回放累计核对 164,760 拍固件和 12,288 拍扫描。首次完整回放使用同时期的解释器轨迹。后续用独立模型重建、比较六份完整 JSONL 字节摘要，并核对全部 24 份产物摘要，结果一致。当前复测直接使用独立模型。另以[整机解释器归档](../results.json)交叉检查程序拍数、提交、DMA 命令、仲裁冲突、初始 ROM 和最终 RAM。两级核 race 的字级路径用独立模型直接重跑，结果逐项相同。

## 资源和组合路径

下表取 race，按同一份实际重放的综合后网表统计。单比特组合门和触发器分开计，排除层次元数据。三个固件的两核差值相同。

| 输出 | 组合门，旧 → 两级 | 触发器 | 最长组合级数 |
| --- | ---: | ---: | ---: |
| SV | 20,973 → 21,242 | 10,425 → 10,393 | 73 → 81 |
| V | 20,975 → 21,246 | 10,425 → 10,393 | 73 → 81 |
| 字级 RTLIL | 20,960 → 21,210 | 10,420 → 10,389 | 73 → 81 |
| 门级 RTLIL | 19,498 → 19,747 | 10,420 → 10,389 | 89 → 91 |

每份网表记录的一条最长路径都从 `cpu.size[1].Q` 到 `bridge.rejected.D`。路径从顶层输入或触发器 Q 开始，到输出或下一触发器的数据与同步控制引脚停止。两级核在这几组程序上减少执行拍数，也增加了组合级数。未计入器件、布线、扇出及具体门延迟，不能据此推算频率、每秒吞吐或面积。

[单次运行记录](cost.json)单列导出、Yosys 读回与综合、Icarus 解析与回放耗时，单位纳秒。导出和 Yosys 另记峰值 RSS，单位 KiB。并行运行、工具版本和主机负载影响这些观测，没有做交错多轮计时。

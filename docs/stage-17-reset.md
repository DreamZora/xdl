# 17　R8 满队列和在途 DMA 重启

[第 12a 阶段 F22](stage-12a.md)的两个空白在本轮由真实整机补测。看门狗重启后，已经交给串口的四个字节全部发完。外部复位则立即拉高串行线，取消未发完的帧和两级队列中的内容。两种复位都保留已写入的 RAM 字节，取消复位沿的候选写。原来的调试统计会多算这四个字节，已修复。

## 工程与判据

[事前约定](../experiments/reset_review/protocol.md)和 [RV32I 固件](../experiments/reset_review/restart.S)在 `d1c879b` 提交，`2bb86d7` 固定触发间距、两个镜像和失败单测。用 [R8 生成器](../experiments/r8/generate.py)产生带扫描口的整机，保持 25 MHz 系统域、12.5 MHz 串行域和每位 25 个串行上升沿。替换 CODE，保留 DATA。增加发送空间、跨域接收和 DMA 握手探针。没有改变 CPU、DMA、缓存、RAM、FIFO 或串口逻辑。该工程用作公开回归。

[独立检查](../experiments/reset_review/check.py)只从程序约定、输入事件和总线时刻计算预期。每个四字块从读地址接受到写响应相隔 17 拍，下一拍启动新块。按此周期确定首笔 253 字节复制被打断时的有效前缀。重启程序另从 RAM 偏移 `0xc0` 向 `0x340` 复制 5 字节。检查尾拍字节掩码为 1、写响应后中断、确认清除和成功状态。每组在断言前、断言后和程序完成后各停钟扫描全部 256 个字，核对保护区和两段复制结果。以下按系统上升沿从零编号。

| 激励 | 复位沿、取消项 | 已写前缀 | 重启后读到发送无空间的次数 | 最终一次外部复位后线上完整字节 |
| --- | --- | ---: | ---: | --- |
| warm-full | 173，暖重启取消第 11 次写 | 40 字节 | 4 | `96 01 5a e3 4b` |
| warm-frame | 173，同上，第一帧已开始 | 40 字节 | 0 | `96 01 5a e3 4b` |
| external-full | 171，外部复位取消第 10 次写 | 36 字节 | 4 | `ad` |
| external-frame | 171，同上，两钟同时上升 | 36 字节 | 0 | `ad` |
| external-first | 171，先在两钟低时单独断言 | 36 字节 | 0 | `ad` |
| warm-response | 241，暖重启取消第二块写响应 | 32 字节 | 0 | `96 01 5a e3 4b` |

**满队停钟。** 两域启动后从第 16 拍停串行钟。`warm-full` 和 `external-full` 都在 35、45、55、65 拍入队，66 拍看到无空间，串行钟到 251 拍才恢复。暖重启保留四项，255 拍取走第一项，258 拍源侧看到空间，268 拍追加 `4b`。固件在 348 拍写成功，最后一帧直到 2257 拍才开始。外部复位清空四项后还要等待串行域独立释放并同步就绪，272 拍才写入新字节 `ad`。检查器按两级同步延迟返还空位，逐个确认跨域交付、8N1 线上起止位和每一位的持续时间。

**帧中重启。** `warm-frame`、`external-frame` 和提前断言对照在 147 拍复串行钟。151、153、155 拍转移三个字节。复位前，`96` 正在发送起始位，`01 5a` 在本地 Fifo2，`e3` 留在异步 FIFO。暖重启保持这四项，外部复位截断起始位、丢弃其余三项。提前断言时立即回到高电平。报告中的 `delivered` 记录跨域接收，`launches` 含被打断的起始位，`bytes_hex` 仅统计最近一次外部复位后的完整帧。

**写入与应答。** 前五组关闭缓存。`warm-full` 的第 172 拍已接受写数据，下一沿 `wr_fire=wd_reset=1`，RAM 写使能被暖重启阻止。地址 `0x80004228` 保留 `0x3cc3a55a`。只统计授权会得到 49 字节，实际为 40 + 5。原单测加一条取消候选会把 253 算成 257。`60f6224` 将[固件审计](../experiments/r8/firmware/audit.py)与[写入历史](../experiments/r8/system.py)统一到相同的复位门控判据。最后一组开启 handoff 缓存，第二个完整块的末字在 240 拍写入，241 拍的 B 应答被取消。重启后没有旧任务的后续写入或中断。预登记表的响应序号手算错误已按原周期公式[勘误](../experiments/reset_review/protocol.md#触发定位)。

## 工具链复测

[结果归档](../experiments/reset_review/results.json)保存六组输入及输出摘要、三次 RAM 扫描摘要、握手时刻、首差和工具版本。基线 XDL 0.6.0 的程序摘要前缀为 `86616c44124b`，候选为 `1aca09c30165`。两版分别执行 28,627 个正常事件，每个事件读回 77 个输出、798 位。两份工程清单、六组输入输出、两次故障的首差以及两种配置各四份产物的 SHA-256 一致。基线经 Icarus 12.0 和 Yosys 0.52 回放双 RTL、字级和门级 RTLIL。每组各查四路综合前后，共 48 次完整硬件回放、229,016 个事件。在下述先稳定输入的调度下，每个事件的全部输出均与经过独立判据核验的轨迹逐位一致。这次候选复用了相同产物的硬件验证结果。[第 18 阶段](stage-18.md)另用最终合并程序重新综合并执行 48 次回放，逐项核对含调度反例的硬件记录。

## 反例与复测

- 在临时工程去掉 `SharedRam` 写口的暖重启门控，重启后首次扫描在 `0x80004228` 读到 `0xca8a4a0a`。另在跨域队列到 UART 的数据线上翻转最低位，第一帧从第 257 拍开始，307 拍首个数据位期望 0、实际 1。两次运行都成功编译，解释器逐项判错。
- [硬件测试台](../experiments/reset_review/hardware.py)遵守 [8c 的采样顺序](../experiments/stage8c/README.md)，同一仿真时刻先驱动复位等输入，再用 `#0` 同时送两钟。另用 `+packed` 把时钟和复位放进同一个阻塞赋值。这个对照会让零延迟的组合写使能与时钟竞争。外部断言提前一个事件后再送两钟，可区分这种竞争与稳定输入下的真实写错误。直接合并驱动的 `external-frame` 在两份原始 RTL 上吻合。两份 RTLIL 经 Yosys 转回 Verilog、以及四路综合后共六条路径都在零起算的第 738 号事件读到 RAM 偏移 `0x224` 为 `0xc9894909`，期望为 `0x3cc3a55a`。提前断言的 `external-first` 八路均吻合。两组额外对照只重放到重启后的全量扫描结束。数字回放没有验证器件的恢复、移除和建立保持时间。
- 原三组 R8 固件、8 次会话编辑及 ORC 拒绝检查按[原归档](stage-r8.md)复测，结果未变。这里未测试脏缓存行持久化、重放被打断的剩余 DMA、单侧异步复位、跨域多位快照或实物引脚。没有引入新的复位语义。

从仓库根运行。短测只需 Python 和默认 Xumi，包含两次故障及八份输出摘要。全测需 Icarus 与 Yosys。`--rebuild` 额外用 Clang、llvm-readelf 与 llvm-objcopy 核验两份冻结镜像。

```sh
python3 -m unittest discover -s experiments/reset_review -t .
python3 -m unittest discover -s experiments/r8 -t .
python3 -m experiments.reset_review --compiler target/release/xumi --quick \
    --compare experiments/reset_review/results.json
python3 -m experiments.reset_review --compiler target/release/xumi --rebuild \
    --jobs 4 --save target/reset-review.json
```

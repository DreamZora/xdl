# 开发版四格式硬件验收

**最终构建的 24 份输出与实际回放的文件逐字节相同。** [发布配置](../experiments/integration/production.json)修订 `61333101` 的程序摘要为 `3aaec237`。此次复核对照了 RC2 实包和下方首次构建的开发版。两次开发版的 Rust 代码、构建脚本、依赖锁均相同，只有 Cargo 发布配置加入 ThinLTO、优化等级 2 和单代码生成单元。

最终构建重新导出三套工程的全部文件，重查源位置、六个故障、组合首错、追踪行变体、会话和输出保护。结果与首次构建一致。[实物对照](../experiments/integration/hardware/production.py)逐字节比较两次开发版的导出文件，并关联实际综合和仿真输入的摘要。两次构建共计 **24 次完整硬件回放**。第二次沿用已确认相同的电路，新增完整回放 0 次，六个故障由最终程序另行执行。

## 首次构建

[源码与静态程序](../experiments/integration/build.json)固定在提交 `2cebb527`，开发版程序 SHA-256 以 `9ffbb5b2` 开头，对照为 RC2 实包 `d3f70c13`。先确认 RC2 重建与解包文件一致，硬件工具使用开发版重新导出的文件。各工程保留原配置、固件和观察点。

## 三工程的实际回放

**开发版 24 次完整回放全部通过。** 每个工程四种格式各跑综合前和 Yosys `synth -flatten -noabc` 后两条。RTLIL 先用 Yosys 读回，数字仿真用 Icarus 12.0。三份硬件报告均记录了本次开发版程序的摘要。下列结果按每条轨迹列出。

| 工程及配置 | 输入 | 观察到的行为 |
| --- | --- | --- |
| [两级核与 DMA](../experiments/r6c/hardware/) `pipe/race` | 2,775 拍固件与 256 拍扫描 | 核对 147 个输出、1,489 位。退休 581 条指令，触发 4 次双主竞争，ROM、RAM 与独立模型一致 |
| [卷积与共享存储](../experiments/n4b/hardware/) `irq` | 7,129 拍固件与 1,024 拍扫描 | 核对 174 个信号、1,694 位，16,305 个沿前沿后观察点，包含中断、DMA、计算阵列和共享存储 |
| [双时钟整机](../experiments/r8/hardware/) `handoff` | 12,000 个系统钟上升沿与 6,000 个串口钟上升沿 | 八条引脚轨迹各 24,001 次观察，样本 9,577 报告完成，继续接收串口完整三字节 `52 38 0a` |

前两套工程仅跳过首次复位前未定义的状态。卷积工程沿用原夹具，先检查单比特图能从分组表示还原，再对门级原图和各综合后图做分组回放。双时钟工程按外部引脚和串口核对。这里验证指定轨迹下的数字行为与结构，未作形式等价、器件布局布线或物理时序分析。

## 从生成物追到源文件

[独立导出](../experiments/integration/hardware/outputs.py)在空目录为两份程序分别准备每套工程。三组共 24 对文件逐字节相同，包含 SystemVerilog、Verilog-2001、字级与门级 RTLIL、map、netmap、硬件 IR 和 Timing IR。两份程序均使用实际文件核验双 RTL 和四种格式。除硬件 IR 和 Timing IR 外的 18 对交付件另与[同一开发版的独立交付记录](../experiments/integration/delivery/results/controls.json.gz)核对。

| 工程 | 定义 / 含顶层实例 | 存储体 / 总字数 | SV / V 源区间 | 字级 / 门级定位 |
| --- | ---: | ---: | ---: | ---: |
| 两级核与 DMA | 14 / 14 | 2 / 512 | 2,293 / 2,498 | 5,246 / 108,845 |
| 卷积与共享存储 | 32 / 65 | 13 / 1,553 | 4,147 / 4,582 | 8,874 / 353,506 |
| 双时钟整机 | 20 / 23 | 3 / 516 | 3,343 / 3,573 | 7,373 / 124,071 |

逐项读取开发版生成文件和原 Xumi，检查声明、驱动、实例端口、寄存器位序和存储字位置。双时钟工程另查同步器与物理复位。共享定义只检查一次，定位数量不能用于推算物理资源。

## 六个故障的首差

在双 RTL 副本按映射把共享 RAM 读数据改接等宽的 CPU 写回信号，先后核对正确前缀与错接后的第一个输出差异。四个副本均在下列位置读到 8,192，预期为 0。

| 源文件与行 | SV / V 行 | 第一个差异 |
| --- | ---: | --- |
| `DmaSoc.xum` 第 331 行 | 2,154 / 2,682 | 第 4 拍沿后 |
| `ConvDmaSoc.xum` 第 387 行 | 4,226 / 5,195 | 第 6 拍沿后 |

双时钟工程使用开发版生成的 Verilog-2001。GPIO 回读固定为低后，第 687 号样本报告故障。屏蔽第二帧后，软件仍能完成，第 11,585 号样本的串口输出首次不同。拍号从 1 开始，外部样本号从 0 开始。

## 核验器的错误保护

[组合首错](stage-88equive.md#独立首错矩阵)在这两份实际程序上重跑 167 组，每组检查改动前、改动时和还原后，共 1,002 次核验。每份程序分别 336 次接受、165 次拒绝，输出、错误文本和退出值完全对应。另查 91 种追踪行写法，原图、键重排、转义和四次还原共 7 项通过，84 种错行或非法输入拒绝。文件、标准输出、两种会话及[14 条输出错误路径](stage-88equivd.md#输出和拒绝)均复验。

## 最终构建的器件与时序复验

另用 `3aaec237` 从两套独立工程的 Xumi 重新导出、映射和回放。两份结果中的程序摘要均与[发布配置](../experiments/integration/production.json)相同。除程序摘要外，结果与各自原件逐项一致。运行前后复核了程序、三份 Liberty、工程和归档等 78 项文件的摘要。这两套工程单独计数，不能据此推断上文三套整机的物理时序。

- [HX1K-TQ144 双时钟采集](stage-82t1.md)的两稿各跑种子 41、42、43。六份位流解包后再打包均逐字节一致。解码电路各跑正常、错接、还原三条引脚轨迹，每条 2,544 个事件。正常和还原逐位相符，交换幅度最低两位均在事件 126 首次读到 98，预期 97。六份常规布局的采样上升沿 50 MHz、记录下降沿 40 MHz 同域建立估计均有裕量。按全局时钟脚间偏斜预算扣除一次 727 ps 后，SDF 最差值分别为 10.554 和 16.159 ns。两稿另设双钟 1 ns，均检出违例。八份布局的 40 个缺弧或错沿反例全部被拒绝。**六份常规布局仍标记覆盖不完整**。下降沿独立器件表、实际偏斜、保持、复位恢复与移除、跨域及外部引脚均缺完整证据。位流回放采用零延迟数字模型，未测实板。
- [SG13G2 配置表](stage-82t2.md)的原版、改版和改版关闭旁路各通过 2,103 次门级观察。两版分别有 827 和 1,071 对结构可达端点。按 10 ns 周期在快、典型、慢三角核对 11,388 项最小与最大延迟，均无缺失或负裕量。慢角最差建立裕量分别为 7.290013 和 6.566053 ns。典型角收紧至 1 ns，分别检出 463 和 705 对建立违例。删除输出预算和误设假路径均使 `rst → wr_ready` 的两项检查消失，后者工具无告警，独立端点核对检出了漏项。使用理想时钟和实验负载，未做布线提取、时钟树或片上变化分析。

从仓库根按上述两份说明准备工具及库，设置 `PATH`、`XUMI_ICE_ROOT` 和 `XUMI_LIBERTY`。实跑目录为 `target/production/{hx1k,sg13g2}`。复测请用新目录，下面两条结果摘要分别对应本次重建的完整 `results.json`。

```sh
set -eu
root=target/production
xumi="$root/B/target/x86_64-unknown-linux-gnu/release/xumi"
work=$(mktemp -d "$root/devices.XXXXXX")
git ls-files -z -- experiments/stage82t1 experiments/stage82t2 experiments/stage82capture \
  experiments/stage82patch experiments/integration/production.json | xargs -0 sha256sum > "$work/inputs.sha256"
sha256sum "$xumi" "$XUMI_LIBERTY"/sg13g2_stdcell_*.lib >> "$work/inputs.sha256"
echo "3aaec2378eb74ce1dd89d719b2536caee6f9f418f1896db9042faa78747a0c09  $xumi" | sha256sum -c -
python3 -m experiments.stage82t1 --compiler "$xumi" --out "$work/hx1k" --compare
python3 -m experiments.stage82t1.global_clocks --routes "$work/hx1k" --compare
python3 -m experiments.stage82t2 --compiler "$xumi" --libs "$XUMI_LIBERTY" --out "$work/sg13g2" --compare
sha256sum --quiet -c "$work/inputs.sha256"
echo "cf8adc9bada6f296a8aaff9f116f5eb302297745cc9875ae6776f26ec6f31d2a  $work/hx1k/results.json" | sha256sum -c -
echo "c4018a2ca3b08b520394e6e7c086d68f7e4f68a945141e699bb6c3a0111514c0  $work/sg13g2/results.json" | sha256sum -c -
```

## 复核

最终配置执行 `python3 -m experiments.integration.hardware.production` 核对[独立归档](../experiments/integration/hardware/production.json.gz)。首次构建从[实际回放命令](../experiments/integration/hardware/README.md#从仓库根复测)重新生成并验证。离线执行 `python3 -m experiments.integration.hardware` 可核对[本次归档](../experiments/integration/hardware/results.json.gz)。单测还检查旧程序通过记录、文件身份漂移和未还原错误不能冒充新结果。硬件夹具中没有配对的用时和内存不用于判定性能。

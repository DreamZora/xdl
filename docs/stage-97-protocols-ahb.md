# 第 97 阶段　AHB-Lite 单返回适配器

在总线上连续送入下个地址时，用[可选库](../experiments/stage97/protocols/ahb_lite/lib/io/ahb_lite.xum)的 `tag` 选择上笔设备，按 `read_fire` 和 `write_fire` 执行副作用。时钟上升沿采样。调用者在成功写沿采样 HWDATA，读数据在成功读沿之前就应稳定，不能等本地消费者接收响应才读清。下面的 [13 拍样例](../experiments/stage97/protocols/ahb_lite/short.jsonl)在第 10 拍读出旧样本并保留同时到达的新样本，第 13 拍主机才接收旧值。

```sh
p=experiments/stage97/protocols/ahb_lite
target/release/xumi "$p/capture_loop.xum" --lib "$p/sampler.xum" --lib examples/ahb/AhbBridge.xum \
  --library-root "$p/lib" --sim "$p/short.jsonl"
```

## 调用边界

模块前写 `import io.ahb_lite`，在时钟域内例化 [`ahb_lite.single_target`](../experiments/stage97/protocols/ahb_lite/lib/io/single_target.xum)。沿用 [R5 单主子集](../experiments/r5/contract.md)，适用一个返回通路、自然对齐的 32 位小端字节、半字和整字传输。仅发 IDLE 与 NONSEQ。工程高有效同步复位优先于完成。调用方、适配器和外设同沿复位。无外部 HRESETn 适配、HSEL 多返回复用、突发、锁定或多主仲裁。

- 地址被接受时保存 `tag_in`、写方向和字节掩码。除 `allow` 外还检查对齐、大小、保护属性和非锁定 SINGLE。地址表、访问策略及副作用由工程决定。
- 每次按 `wait_cycles` 插入普通等待。成功时只在最后一沿触发一次；错误占两拍，HRESP 均高，HREADY 先低后高，两拍无提交。等待时仍保留原来的标签和掩码。没有完成脉冲时不能依据 `tag` 或 `lanes` 修改状态。
- 标签宽 T 和等待计数宽 D 取正整数，显式状态为 T+D+8 位。验证配置 T=1、D=2，等待 0、2、3 拍。只有这个参数点声明已验证。接口支持定长等待，不能直接接入完成时间未知的请求队列。

## 两个工程的观察结果

[判据](../experiments/stage97/protocols/ahb_lite/README.md)先于实现提交在 `8d43c1a2` 和 `356d0c5f`。首版 `29a8c099` 使用独立的活跃、拒绝及错误末拍标志。`c3cff599` 把三位标志压成两位阶段。最终选择 `8e197683`，恢复三位标志。两个项目都在当前根、压缩版根、切回当前根上分别编译，检查实际来源，四种文本切回后逐字节恢复。缺根均在导入行 1:8 拒绝并返回 E_IMPORT。

| 工程 | 参考和实测 | 故障首差，拍号从 1 起 |
| --- | --- | --- |
| [双目标](../experiments/stage97/protocols/ahb_lite/dual.xum) | [字节模型](../experiments/r5/targets/__init__.py)与原工程各验 211 拍。116 个接受地址，113 笔完成含 4 笔错误，复位取消 3 笔。63 个普通等待拍，70 次跨目标重叠 | 5 沿前错目标，8 等待中接收新地址，12 缩短错误，14 错误写入，37 扩大字节掩码。后四处均在沿后检出 |
| [采样外设](../experiments/stage97/protocols/ahb_lite/sampler.xum)与 [AhbBridge 闭环](../experiments/stage97/protocols/ahb_lite/capture_loop.xum) | [独立排期](../experiments/stage97/protocols/ahb_lite/oracle.py) 101 拍。19 笔本地请求，15 笔交付，复位取消 4 笔。4 次完整总线错误，28 个普通等待拍，10 个响应反压拍。在 10、22、87、98 拍消费样本，第 89 拍的本地取消发生在第 87 拍总线消费之后 | 在等待时消费，第 7 拍沿后 pending 从 1 错变为 0。再要求本地同时接收才消费，第 10 拍沿后 consumed 应为 1 却仍是 0 |

7 个源码变异在解释器、四种输出的综合前后均命中同一首差。首轮注错时误把“等待时接收”写成“等待时直接拉高 HREADY”，第 7 拍已经输出错误，早于原判据的第 8 拍。改为在 HREADY 仍低时错误地装载下一地址，保留原判据。

## 综合代价和复测

表内是 Yosys 0.52 `synth -flatten -noabc` 的触发器 / 组合单元 / 最长组合级数，不计作用域元数据。压缩版在双 RTL 路径没有减少触发器，双目标还多出 14 个组合单元和 4 级，因此采用独立标志。[原始数据](measurements/stage-97/protocols/ahb/results.json)同时记录故障、来源和每条路径。没有据此估算器件面积或频率。

| 工程和版本 | SV、Verilog 各自 | 字级 RTLIL | 门级 RTLIL |
| --- | --- | --- | --- |
| 双目标原工程、当前库各自 | 91 / 226 / 12 | 91 / 226 / 12 | 91 / 221 / 12 |
| 双目标压缩版 | 91 / 240 / 16 | 90 / 232 / 13 | 90 / 227 / 12 |
| 采样闭环当前库 | 121 / 593 / 18 | 119 / 565 / 16 | 119 / 572 / 16 |
| 采样闭环压缩版 | 121 / 604 / 18 | 118 / 572 / 17 | 118 / 579 / 17 |

[完整重放](../experiments/stage97/protocols/ahb_lite/__main__.py)需完整 Git 历史、Python 3.10+、Icarus 和 Yosys。短例仅需已构建的 xumi。

```sh
python3 -m experiments.stage97.protocols.ahb_lite > target/ahb-libraries.json
diff -u docs/measurements/stage-97/protocols/ahb/results.json target/ahb-libraries.json
```

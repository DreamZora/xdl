# 第 97 阶段　复用 AXI4-Lite 入站缓冲

一个主机的写地址、写数据和读地址可能分开到达。[可选库](../experiments/stage97/protocols/axi_lite/lib/io/axi_lite.xum)用三个独立槽保存这些通道，让工程只在请求完整且下游空闲时授权。两个现有工程改为显式导入后，默认的交付顺序、延迟和各自四种输出的综合单元数都与原工程相同。

## 在工程中使用

把 `lib` 目录作为一个源码根。先写 `import io.axi_lite`，再按[桥的完整接线](../experiments/stage97/protocols/axi_lite/apb_bridge.xum#L37)例化 `axi_lite.inbox`。直接试跑不需要工程生成器。

```sh
d=experiments/stage97/protocols/axi_lite
target/release/xumi "$d/apb_bridge.xum" --library-root "$d/lib" --sim "$d/short.jsonl"
```

第 2 拍同时接收读写。默认先读，故第 3 拍沿后 APB 先进入读设置阶段。第 10 拍沿后写响应有效，第 11、12 拍受阻时缓冲仍满，第 13 拍响应交付后写槽才重新开放。

- [inbox](../experiments/stage97/protocols/axi_lite/lib/io/inbox.xum) 仅处理单时钟 32 位单拍子集。上升沿同步高复位，双方一起复位，复位沿不计握手。每个实例声明 110 位状态，含两个 32 位地址、两组 3 位保护属性、32 位写数据、4 位选通、三个占用位和一个轮转位。
- AW、W、AR 可以分别到达。读写同时就绪时，`FIRST=1` 复位后先读，`FIRST=2` 先写。每次授权后偏向另一方向。它不仲裁不同主机。复位时没有同时可用的旧请求，首次有资格的若仅一方，就不必等另一方。
- 调用方在空闲且 `pending` 时给出一次 `take`，在这个沿保存 `writing`、地址、保护属性及写入负载。授权后槽仍占用，`pending` 可能仍高，另一方向也可能变成可选。调用方必须按已经锁住的方向完成服务。
- `return_read` 和 `return_write` 分别直接驱动 RVALID 和 BVALID。每次只返回一个方向，调用方用寄存器保持响应及有效负载到握手，不能从上游输入组合回送。缓冲不替工程生成应答，也不负责译码、锁存回复或取消另一时钟域的操作。

## 逐拍、变更与成本

[验收约定](../experiments/stage97/protocols/axi_lite/README.md)在 `cd8acf43` 冻结。[回放脚本](../experiments/stage97/protocols/axi_lite/__main__.py)先运行原工程，再把同一份 `AxiInbox` 更名为小写的无参数版本 v1，随后换入带 `FIRST` 的候选 v2（`cf9a694b`），最后回到 v1。两个版本标签只用于这组源码根。切换时拒绝旧映射，回到原根后恢复映射和行为；缺根、同键双根和 `FIRST=3` 分别报 `E_IMPORT`、`E_LIBRARY` 和 `E_CONSTRAINT`。

| 调用方 | 默认策略的结果 | 先写策略的独立短测 |
| --- | --- | --- |
| [AXI 转 APB](../experiments/mcu/bridge.py) | 349 拍，24 读、23 写在 APB 完成，另外 2 次取消。44 拍等待、2 次错误。16 种掩码，实际写入 21 次，读清 1 次 | 12 拍。先写 42，响应受阻后完成，再读回 42 |
| [双主三目标](../experiments/interconnect/traffic.py) | 310 拍，两个主机各收到 12 个 B、10 个 R。持续竞争段最长等 31 拍，在该激励约定的 40 拍上界内 | 16 拍。主机 0 同时给出读写，先给目标 2 发写请求，排空两笔 |

两个默认场景各注入两次错误。忽略 BREADY 提前清槽，桥和互连分别在第 11、30 拍沿后看到 AWREADY 误高。强制把读错误改为成功，第 56、17 拍分别观测到 RRESP 从 2 变为 0。[原始记录](measurements/stage-97/protocols/axi/results.json)列出实际信号、文件、行列和各端口握手。

原工程、默认候选、先写短测分别在解释器、两种 RTL 及四种输出展平综合后通过。v1 只查解释器及映射。下表是含调用方的通用单元总数和其中触发器数，三种硬件实现组的对应数字相同。Yosys `synth -flatten -noabc` 后，桥的 111 位 AXI 输入至 41 位输出、互连的 345 位输入至 415 位输出均未发现组合通路。

| 工程 | Verilog | SystemVerilog | 字级 RTLIL | 门级 RTLIL |
| --- | ---: | ---: | ---: | ---: |
| 桥 | 454 / 219 | 454 / 219 | 438 / 217 | 438 / 217 |
| 互连 | 1307 / 336 | 1307 / 336 | 1307 / 336 | 1206 / 336 |

这是可选协议子集。未覆盖独立复位、64 位、多笔下发、带 ID 或突发的总线、物理时序。完整复测另需 Python 3.10+、Icarus 与 Yosys。

```sh
python3 -m experiments.stage97.protocols.axi_lite > target/axi97.json
cmp target/axi97.json docs/measurements/stage-97/protocols/axi/results.json
```

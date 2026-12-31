# 7d.2 前置验收

**已达到[进入条件](roadmap.md#实施顺序与依赖)。** Rust 工具链可以在同一块内让数据向前、反压向后传播，真实组合环在编译时定位。双源 UART、RV32 部件与独立端点、同步乘加与相邻两级均已验收。下一步按 7d.2 先测批量传输与输出槽。本次保留默认解释器，未实施热仿真、ORC 选择或整核联调。

## 工程结果

下面各项均用普通 release `596bdeb7…`，从独立预期核对解释器、SystemVerilog、Verilog-2001 和两种 RTL 各自由 Yosys 综合的通用网表。样本量按每条路径计。双 RTL 先按各自语言模式解析，随后用 Icarus 跑测试台。网表经过 RTL 综合，直接输出与器件时序仍在后续阶段。

| 工程和报告 | 正常输入 | 有意制造的错误与检查 |
| --- | --- | --- |
| [Pipe](measurements/pipe-gate.json) | 两种声明顺序各 101 拍。对照手写顶层，收发各 32 字节，阻塞 12 拍，同拍收发 28 次。两队列共 36 位状态，展平后零组合环 | 吞掉反压会在期望 2 时读到 9。纯组合和跨层闭环均报 `E_COMB_LOOP`。保留签名，把叶输出从寄存改为直通再恢复，9 次冷热结果一致 |
| [双源轮询 UART](measurements/round-robin.json) | DIV=3、8 共 15,033 拍。每组 A/B 接收 72/71 个，半帧复位取消 4/3 个，各完成 68 个。每组 128 个持续竞争窗口均交替授权 | 晚到者抢占在第 9 拍暴露，忽略反压在第 6 拍暴露。解释器定位顶层驱动，验收脚本沿 IR 核对已知注入点 `Grant.xum` 第 10、14 行。30 次冷热比较通过 |
| [R1 五个部件](measurements/rv32-r1.json) | 立即数、译码、ALU、字节通道、寄存器堆共 8,847 个样本。另测线性读口 1,187 个。覆盖全部 32 种移位量及 1,024 个读地址对 | 五个独立改错副本均命中首个失配。另查索引和位宽等五项诊断。Lane32 暴露的 SV 取反与尺寸转换歧义已在输出器修复 |
| [R1 本地端点](measurements/local-bus.json) | 3,129 拍，接受 1,033 次，交付 1,031 次，复位取消两次。13 次副作用。响应堵塞时保持，读清零只发生一次 | 数据接错、重复接受、漏清零和漏报错分别在第 3、4、22、33 拍发现。另查错方向、缺字段和宽度冲突 |
| [N1a 乘加](measurements/mac-n1a.json) | 两种写法各穷举 65,536 对 INT8，再各跑单级和两级各 4,096 拍，共 147,456 个样本。沿前读旧权重与相邻级旧值，沿后同时更新 | 错误零扩展、调换激活值与旁路相邻级均在第 2 或第 3 拍发现。Horner 网表首次超过 30 秒，单独将综合网表 vvp 限时设为 120 秒后全量重跑通过 |

[清单](../experiments/project_manifest/README.md)另验 Rig、Pipe、仲裁的 96、101、35 拍短测。八文件 Rig 的完整 769 拍在解释器和双 RTL 通过，10 次时序会话匹配冷构建。R1 的 40 个译码类别仅检查分类。当前端点最多一笔在途。尚未执行 Xumi 处理器程序或 AXI、AHB 协议。N1a 为高有效同步复位，N1b 再做上游低有效异步复位 PE。此次未重跑 R0、N0 上游环境。

## 语言选择和代价

- **连接与诊断。** 采用[块内实例输出可见](syntax.md#rust-跨实例接线)。直接保留两条具名实例调用和 `let` 的词法顺序。显式声明中间线也能表达反馈，但要额外指定驱动并检查漏接与重驱动，当前没有要求引入这套语法的用例。按端口计算组合依赖，寄存器处截断。仿真按节点依赖重排，保留实例状态和更新时机。互斥条件或仅部分位相交时可能保守拒绝。协议层仍须检查反压是否合法。
- **诊断规模。** [共享路径试验](../experiments/hierarchy_probe/README.md#共享组合路径)中，128×128 路依赖共用一条链。按输出记录父指针后，峰值 RSS 中位数从 109,288 降到 6,916 KiB，SV 逐字相同。实际报环时展开需要的路径。此结果只适用于该输入。
- **读口与数组。** [32×32 寄存器堆](../experiments/rv32/parts/README.md)采用两读一写、x0 不存储、同址沿前旧值和沿后新值。两种读口同为 142 行、992 个触发器，平衡版 3,098 单元、最长 6 级，线性版 3,218 单元、35 级。选平衡树。31 条更新和 62 条读选择由生成器产生可独立编译的 Xumi，保留地址范围名。优先评估定长数组和静态重复生成，须定义非二次幂越界与索引到源码的映射。
- **符号与宽度。** 当前用显式位型和拼接。R1 的移位量只取低五位，算术右移以最高位填充。N1a 取 16 位完整乘积，累加后按 32 位回绕。[两级乘加](../experiments/mac/README.md)选平衡树，乘法器 25 行，整条链 1,456 单元、40 级。Horner 为 13 行、1,744 单元、54 级。两者均有 96 个触发器。建议先评估有符号解释、移位、显式扩展和全宽乘积。逻辑级数来自通用单元，不能换算为频率或 DSP 用量。
- **参数、条件与接口。** [仲裁](../experiments/round_robin/README.md)以 DIV 两种特化验证展开，队列共享定义并独立持有状态。R1 和 N1a 固定位宽。两种乘法拓扑复用同一接口，清单择一，暂缓条件生成。等可配置阵列验证分支能否在展开期裁剪、如何保留有效分支源位置。[端点](../experiments/local_bus/README.md)五个请求字段在父子和绑定中各写一次，两个 32 位字段互换仍能通过类型检查。保留具名端口，待桥接工程对照按名、方向和位宽匹配的端口组，并保留字段级定位。

## 复现

从仓库根运行。本页测量所用的生成式寄存器堆为历史输入；[现行回归](../experiments/rv32/parts/README.md)直接读取 Xumi 数组实现。实测 Rust 1.93.1、Python 3.14.4、Icarus 12.0 和 Yosys 0.52。清单需 Python 3.11+。Linux 上的共享路径测量另需 GNU time。

```sh
set -e
cargo build --release --locked
bin=target/release/xumi
for project in experiments/hierarchy_probe/rig experiments/project_manifest/pipe examples/round_robin
do
    python3 -m experiments.project_manifest "$project/xumi.toml" --compiler "$bin"
done
python3 -m experiments.hierarchy_probe.rig --compiler "$bin"
python3 -m experiments.hierarchy_probe.fanout --compiler "$bin"
python3 -m unittest discover -s experiments/rv32/parts -t .
python3 -m experiments.hierarchy_probe.pipe --compiler "$bin" --json target/pipe-gate.json
python3 -m experiments.round_robin --compiler "$bin" --json target/round-robin.json
python3 -m experiments.rv32.parts --compiler "$bin" --json target/rv32-r1.json
python3 -m experiments.local_bus --compiler "$bin" --json target/local-bus.json
python3 -m experiments.mac --compiler "$bin" --json target/mac-n1a.json
```

默认与 `profile-replay` 分别执行 `cargo test --locked --all-targets` 及 Clippy 严格检查，各 139 项测试通过。`cargo fmt --check` 通过。`python3 -m unittest experiments/*/test*.py experiments/rv32/parts/test*.py` 通过 262 项。[仓库指南](../AGENTS.md)中阶段 5、6a、6b、6c、7a、7b、7c 及 5、6b 扩充集均用本次 release 重放通过。

## 优化前基线

[基准命令](../experiments/stage7d/README.md)采用独立的 x86-64 Linux 静态构建 `9a546d7b…`。普通版计内核，另一份插桩版统计求值、采样、提交和分配。每轮轮换引擎顺序，固定逻辑 CPU 13，Verilator 5.032 构建用 10～13。每条完整轨迹均与独立预期核对。Icarus 与 Verilator 使用生成的 SV。Rust CLI 传输 JSONL，RTL 测试台传输定宽位串。短测从源码到前两项，完整耗时包含外部字节核对。下表为七轮中位数，波动带取 `3 × MAD / P50`。目标列是内核耗时降低 20% 的参考值。

[扩充集环境](measurements/pre-7d2/replay.json)、[重放](measurements/pre-7d2/replay.csv)、[构建身份](measurements/pre-7d2/profile.json)和[剖析](measurements/pre-7d2/profile.csv)另存。每轮 Pipe 由 101 拍排空轨迹重复 64 遍，仲裁取 DIV=3，R1 取 Alu32，N1a 取平衡树 Mac2。合计 18,824 个样本，三引擎七轮共 395,304 个。短测四组均由 Rust 最早完成。完整轨迹在 Pipe 和仲裁上为 Icarus 较快，Alu32 的差异落在波动带内，Mac2 的 Rust 约 70 ms，Icarus 约 384 ms。单测预解码内核时 Verilator 四组均最快。数据支持保留既定次序，先定位 Rust 管道与采样开销，再分开测求值。不能据此推断完整 CPU 或阵列的速度。

### 原六组复测

[同版六组](measurements/pre-7d2/base/replay.json)每轮 130,131 项，连同扩充集三引擎七轮共 **3,128,055** 个完整轨迹样本。另验 [3,030 对冷热编辑](measurements/pre-7d2/base/edits.csv)和 [7c UART 故障](measurements/pre-7d2/base/uart-check.json)。热改逻辑与热首诊断的 P95 均未超过 [7d.1 对应值](stage-7d1.md#编辑与首条诊断)。原六组短测均由 Rust 最早完成，整段含构建均为 Icarus 较快。Fifo2 的 Verilator 端到端波动带达 52.2%，不用于推断细小差异。

[第一批内核测量](measurements/pre-7d2/base/profile-first.csv)的 Fifo2、UART、Rig 波动带分别为 22.5%、23.4%、32.7%，超过拟定的 20% 收益。保留所有轮次，用相同二进制完整[重测六组](measurements/pre-7d2/base/profile.csv)，三项降至 6.1%、0.4%、1.7%。另用 `f1590b822245` 和当前普通静态探针做[交错复测](measurements/pre-7d2/base/paired.csv)，每组十对，新旧各先执行五次。按 Counter、Adder65、Fifo2、Pair、UART、Rig 排列，新版与旧版的配对内核耗时变化中位数为 +0.9%、+2.7%、−0.1%、+0.1%、+1.8%、+1.7%。首次大幅变化在配对时未复现，尚不能确定波动来源。下一阶段须同机配对复测。

```sh
python3 -m experiments.stage7d.summary docs/measurements/pre-7d2/base
python3 -m experiments.stage7d.summary --suite extended docs/measurements/pre-7d2
```

## 扩充集逐轮汇总

### 从源码到完整结果

| 负载与路径 | 前两项 ms | 全程 ms（最小–最大） | 波动带 | 运行 ms | 峰值 KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| pipe / rust | 2.389 | 68.246 (65.598–70.319) | 7.2% | 68.222 | 2116 |
| pipe / icarus | 18.116 | 38.741 (38.022–40.152) | 2.6% | 24.874 | 8668 |
| pipe / verilator | 2097.936 | 2101.055 (2065.401–2245.081) | 3.1% | 8.099 | 292040 |
| round_robin / rust | 2.585 | 66.746 (64.838–68.580) | 5.3% | 66.715 | 2372 |
| round_robin / icarus | 19.606 | 40.468 (40.216–41.485) | 1.5% | 25.738 | 8500 |
| round_robin / verilator | 2086.223 | 2088.704 (2036.719–2210.526) | 5.0% | 7.431 | 292024 |
| alu32 / rust | 2.453 | 33.293 (29.289–36.764) | 16.4% | 33.285 | 2116 |
| alu32 / icarus | 18.973 | 33.145 (31.792–40.082) | 11.3% | 18.441 | 8532 |
| alu32 / verilator | 2342.675 | 2349.391 (2116.562–2545.518) | 17.4% | 11.394 | 291620 |
| mac2 / rust | 2.649 | 70.434 (69.825–73.678) | 2.6% | 70.391 | 2372 |
| mac2 / icarus | 21.002 | 384.076 (373.772–410.330) | 2.1% | 367.253 | 8796 |
| mac2 / verilator | 2105.318 | 2113.149 (2096.211–2338.675) | 2.4% | 13.032 | 292024 |

### 预解码内核和 Rust 的提速目标

| 负载 | 样本 | Rust ms（最小–最大） | 波动带 | Icarus ms | Verilator ms | Rust 目标 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| pipe | 6464 | 14.241 (13.687–15.950) | 11.2% | 14.031 | 1.352 | 11.392 |
| round_robin | 4104 | 17.966 (17.632–18.596) | 3.4% | 16.209 | 0.905 | 14.372 |
| alu32 | 4160 | 6.239 (6.111–7.133) | 6.2% | 6.139 | 0.317 | 4.991 |
| mac2 | 4096 | 17.863 (17.674–18.394) | 1.2% | 352.487 | 1.124 | 14.291 |

### Rust 插桩、编解码和输出方式

| 负载 | 图节点 | 求值 | 采样 | 提交 | 余项 | 分配次数/样本 | 解码 ms | 编码 ms | 管道 ms | 文件 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| pipe | 123 | 56.0% | 28.5% | 1.3% | 14.2% | 9.999 | 12.323 | 10.424 | 71.700 | 33.541 |
| round_robin | 295 | 71.7% | 19.9% | 1.1% | 7.5% | 17.998 | 12.293 | 14.648 | 68.482 | 42.190 |
| alu32 | 180 | 79.1% | 14.0% | 0.0% | 7.2% | 3.000 | 3.948 | 1.891 | 31.765 | 14.899 |
| mac2 | 250 | 74.1% | 17.2% | 0.6% | 7.7% | 15.998 | 12.661 | 13.303 | 67.485 | 40.787 |

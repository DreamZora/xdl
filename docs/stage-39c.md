# 39c　采集查询和波表合成中的同址更新

**两套工程的字级 RTLIL 试验均恢复了 1 块硬 RAM。** 采集表使用字节掩码，双 RTL 试验也能恢复硬 RAM。波表整字写入，默认双 RTL 已经使用硬 RAM，且比字级试验节省 35 个触发器。两套工程都在相同沿交付原定结果。建议保留独立开关，在选择目标后按应用复测。

从 `cc77323` 出发，按[事前约定和补充对照](../experiments/stage39c/README.md)实现。两个工程各包含调用者和存储子模块，均为单上升沿、高有效同步复位。RAM 从镜像载入。复位阻止写入、清读口及在途状态，保留 RAM 内容。对外接口在复位有效时不交付。工程均采用 Xumi 现有机制，没有为具体功能增加语言语义。

## 接口和错拍如何判定

- [LatestQuery](../experiments/stage39c/LatestQuery.xum) 在 `query & ready` 成立时接收槽号。[Samples](../experiments/stage39c/Samples.xum) 同沿接受 16 位数据与两个字节使能。回复始终是**查询沿写入生效后**的快照。与 [31 的写前语义](stage-31.md)分开实现。应答阻塞期间仍接收更新，但当前回复必须稳定。下一个 `valid & take` 沿把循环左移一位的校验值与数据、重复两次的标签异或，可同时接替新的查询。
- [SynthVoice](../experiments/stage39c/SynthVoice.xum) 使用 12 位相位累加器。取样沿以更新前相位的高 8 位加偏移，模 256 后查询 [WaveTable](../experiments/stage39c/WaveTable.xum)。步长只在取样时累加。整字在线更新与取样同址时，下一沿 DAC 寄存器接收新值和更新脉冲。衰减位与查询对齐，半幅值为 `floor((x + 128) / 2)`，停送时 DAC 保持上次幅值。

[独立模型](../experiments/stage39c/oracle.py)按接受、交付和复位逐拍更新。在叶模块中只将 `read_new` 改为 `read_old`。修改后仍合法且能映射成硬 RAM。先用原预期检查首差，再用写前模型检查错误轨迹的所有位。拍次从 1 开始，首次复位沿前除外，同时核对沿前和沿后。

| 调用者 | 主轨迹 | 事务 | 真实故障 |
|---|---:|---|---|
| 采集查询 | 2,567 拍，5,133 组观测 | 接受 1,876，交付 1,875，复位取消 1，同拍接替 1,735。停顿 287 拍，其中 42 拍仍向应答槽写入非空掩码 | 第 258 拍沿后，7 号槽低字节更新，回复应为 `18ee`，实为 `186a`。接下来两拍不接收应答，原版仍保持 `18ee`。第 261 拍重新查询后得到 `1234` |
| 波表合成 | 1,801 拍，3,601 组观测 | 接受 1,300，交付 1,299，复位取消 1。同址写入与取样同时发生 262 次，停送更新 496 次，相位回绕 281 次 | 第 258 拍将索引 11 从 22 改为 201 并以半幅取样。第 259 拍沿后 DAC 应为 164，实为 75。此时又把该点改为 63，随后复位期间的覆盖被禁止，重启后仍可读出 63 |

## HX 目标资源和数据路径

[Yosys 实际映射与 Icarus 原语回放](../experiments/stage39c/hardware.py)按输出格式及生成内容去重。每份设计独立运行 `synth_ice40 -device hx`，不在同一进程预先导出观察文件。字级仿真另起 Yosys 转为 Verilog。采集表 9 份、波表 7 份，其中每套工程有 3 份故意读旧值的电路。每份原始及映射后电路均与对应完整预期一致。表中只列正常实现，每栏 SV 和 V 的不同数值按此顺序书写。

| 工程 | 输出 | SB_RAM40_4K | FF | LUT4 | 末段组合级数 |
|---|---|---:|---:|---:|---:|
| 采集查询 | 默认 SV 和 V | 0 | 4,137 | 4,181 / 4,185 | 1 |
| 采集查询 | [36d 试验](stage-36d.md) SV 和 V | 1 | 89 | 93 / 94 | 3 |
| 采集查询 | 默认字级 | 0 | 4,137 | 4,201 | 1 |
| 采集查询 | 试验字级 | 1 | 106 | 120 | 2 |
| 波表合成 | 默认及 36d 的 SV 和 V | 1 | 33 | 49 | 1～2 |
| 波表合成 | 默认字级 | 0 | 2,079 | 2,193 | 0～1 |
| 波表合成 | 试验字级 | 1 | 68 | 82 | 3～4 |

波表各实现另有 18 个 SB_CARRY。[连接核查](../experiments/stage39c/paths.py)从校验和或 DAC 每一位输出追溯驱动触发器，再查其 D 输入经组合单元连接的前级触发器，要求前级 D 输入可以到达写入数据同一位。LUT 根据实际绑定的输入、常数和真值表逐项计算依赖。每位取前级 Q 到消费者 D 的最长连接级数，表中给出各位范围。映射为硬 RAM 时，另在每个消费者 D 的组合输入中找到 RAM 读输出。未测控制弧、上游延时或布局布线，连接级数无法用于判断频率。

[补充激励](../experiments/stage39c/oracle.py)给 16 位和 8 位写入总线逐位构造零与独热两个输入，每次先复位再清目标字，第三拍同址写读，第四拍取消费者结果。采集工程另跑 128 拍，波表另跑 64 拍。正常版本的 24 个通路均只改变消费者同一位，改用旧值后这 24 个差异均消失。该检查针对数据路径，未穷举所有控制状态。

## 编辑和复测

[构建程序](../experiments/stage39c/project.py)对每个编译器、每个工程执行初次、无修改重放、叶模块错误和恢复。常驻会话无修改时复用两份定义和计划，修改与恢复各重建两份。每步分别新建进程核对 IR、SV、V、字级 RTLIL、解释器全部样本与 netmap 来源。旧映射在错误版上触发 `E_STALE_MAP`，恢复后各产物回到初始摘要。实测数据见[归档](../experiments/stage39c/results.json)。本次未重复测试直接门级路径。

仓库根运行，使用 Python 3.11+、Yosys 0.52、同版 ABC 和 iCE40 模型、Icarus Verilog 12。只运行单测时无需外部硬件工具。完整重建保留每份输入和网表于新的 `target/stage39c/run-*` 目录。三份编译器摘要分别列出，其他工具和所有输出仍需相同。

```sh
python3 -m unittest discover -s experiments/stage39c -t .
cargo build --release --locked --bin xumi
cargo build --release --locked --bin xumi --features experimental-ram-forwarding --target-dir target/forward
cargo build --release --locked --bin xumi --features experimental-rtlil-forwarding --target-dir target/word
python3 -m experiments.stage39c --word target/word/release/xumi --jobs 5 --compare
```

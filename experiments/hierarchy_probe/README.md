# 层次互连验收

[原始审查](../../docs/roadmap-review.md#最先暴露的限制)中的双向接线已改为强制验收。运行需要 Python 3.10+、Rust、Icarus 和 Yosys。须在仓库根执行，`--compiler` 指向本次构建。

```sh
cargo build --release --locked
python3 -m unittest experiments.hierarchy_probe.test_pipe
python3 -m experiments.hierarchy_probe.rig --compiler target/release/xumi
python3 -m experiments.hierarchy_probe.pipe --compiler target/release/xumi --json target/pipe-gate.json
```

- [Rig](rig.py) 仍验证八文件五层的前向通路，激励间隔 96 拍，避开阻塞。它不能证明反压接线。
- [Pipe](Pipe.xum) 的两个 FIFO 以两种声明顺序连接。后级把 `ready_in` 组合地传回前级的 `ready_out`，前向有效位和数据来自寄存器。任一种声明顺序编译失败均返回非零。另有[工程清单](../project_manifest/pipe/xumi.toml)可独立检查原顺序的解释器输出。
- [独立模型](../project_manifest/fixtures.py)以两个深度为 2 的队列产生[固定的 101 拍](../project_manifest/pipe/backpressure.jsonl)。每拍沿前使用本拍下游就绪，沿后核对更新结果。第一次同步复位前不采样。解释器、SV、Verilog-2001 和两份 RTL 各自的 Yosys 综合结果都重放相同输入。两种 RTL 分别单独解析。综合前展平后要求组合环为零，两个队列合计 36 位寄存器。
- [在线测试台](tb.sv)根据实际握手推进下一字节，分别检查手写 [Chain](Chain.v) 和两种声明顺序。要求发收各 32 字节、阻塞 12 拍、同拍收发 28 次。另将前级的下游就绪强制为 1，跳过队满断言以观察具体丢失，必须在期望字节 2 时看到 9。
- [环路与恢复](loops.py)要求两个直通实例闭环时返回 `E_COMB_LOOP`，含两边的输入输出及源码位置。三层工程仅把最内层输出从寄存改为直通，再恢复。最内层签名保持不变。每个快照分别比较常驻会话与新进程的 IR、SV 和 Verilog-2001，故障时比较原始诊断并禁止返回旧产物。初始与恢复后的解释器及会话导出的两种 RTL 各核对 17 拍，覆盖中途复位和同步读旧值。

[验收报告](../../docs/measurements/pipe-gate.json)保存二进制和输入摘要、工具版本、各路径结果及实际环路诊断。仅覆盖上述单时钟同步复位与组合电路，未验证多域反馈或总线特有的组合路径限制。

## 共享组合路径

[规模试验](fanout.py)生成 32、64、128 输入的串行异或链，每个输入参与一次，所有输出共用链尾。顶层先读 `u.q0` 再声明 `u`。每个宽度各取七次独立 CLI 的峰值 RSS，再让最后一个输出分别接回首、中、末三个输入，核对 `E_COMB_LOOP` 经过的所有中间信号。另需 Linux 和 GNU time。

```sh
python3 -m experiments.hierarchy_probe.fanout --compiler target/release/xumi
```

加 `--baseline 旧版路径` 可交错测量并逐字比较两份 SV。[原始数据](../../docs/measurements/fanout.json)以 `25ab7e855704` 为修复前版本，均为普通 release，逻辑 CPU 7。128 路时峰值 KiB 中位数由 109,288 降至 6,916。每个输出只保存每个可达引脚的一个父指针，诊断时才还原路径。稠密的输入输出关系仍可能有平方级开销。

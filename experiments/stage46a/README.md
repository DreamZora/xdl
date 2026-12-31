# 46a 单时钟流与队列的验收约定

在实现前固定以下范围。普通 Xumi，显式绑定 `std.queues`，不加语法、预置导入、内建 IR 或专用优化。已有的组合读 FIFO、单槽寄存和双槽切反压、轮询合流各保留原语义。

| 新模块 | 必须区分的行为 | 反例 |
| --- | --- | --- |
| XSyncFifo | 同步读预取，空写后一拍可交付，深度 1/非二次幂，满时同拍换项 | 同址读旧值 |
| XSkid | 空时直通，受阻吸收一项，满时切断 ready，释放下一拍再收 | 停顿丢数 |
| XFork2 | 每个输入向两路各交付一次，允许不同拍，最后交付可同时换项 | 快端重复消费 |
| XJoin2 | 两路各暂存一项，按次序配对，联合交付可同时换项 | 未成对的输入丢失 |
| XDelay | 按使能推进 N 级数据与有效位，空泡推进，停钟使能保持 | 忽略使能 |

同域上升沿、高有效同步复位，复位沿取消所有在途项且不计握手。无效输出数据约定为零。最小宽度与普通宽度分别跑。驱动遵守受阻保持，覆盖复位中断和后续恢复。独立按已接收与已交付的序列推演，核对沿前握手和沿后状态，首个复位沿前不比较。每个模块有能编译但会算错的修改，以及非法参数的受控拒绝。

用现有 UART 发送和 RLE 封包两套工程，仅换队列及对应导入，分别保留原版、多输入和输出受阻、在途复位、独立的线电平与游程判据。检查解释器与四格式硬件，Icarus 回放综合前后，同一 Yosys `synth -flatten -noabc` 流程分报触发器和组合逻辑，保留代价增长。不能从通用逻辑单元数外推时钟频率、存储映射或上板结果。

## 从仓库根复测

已准备默认 release 后，Python 3.10+ 可跑离线复核与解释器短测。完整回放另需 Yosys 0.52 和 Icarus 12.0。完整结果含命令行程序和库文件摘要、输入摘要、每档首差及四种输出综合后的通用资源。

```sh
python3 -m unittest discover -s experiments/stage46a -t .
python3 -m experiments.stage46a --compiler target/release/xumi --quick
python3 -m experiments.stage46a --compiler target/release/xumi --compare
```

可额外传入启用 LLVM 21 ORC 的二进制。归档使用既有的 `target/p45a/release/xumi`，也可另目录构建。此项显式要求实际使用 ORC 或报告预定的 RAM 拒绝。

```sh
LLVM_CONFIG=llvm-config-21 cargo build --locked --release --features llvm-orc --target-dir target/queues-jit
python3 -m experiments.stage46a --compiler target/release/xumi \
  --orc target/queues-jit/release/xumi --jobs 4 --compare
```

`--compare` 不要求重建程序的文件摘要相等，核对其余记录。未给 `--orc` 时仅比较默认引擎和硬件。要保留新结果可把 `--compare` 换成 `--json target/queues.json`。修改库后同步核实独立预期与代价变化，保留原始工程。接口边界、代价表与保留项见[阶段报告](../../docs/stage-46a.md)。

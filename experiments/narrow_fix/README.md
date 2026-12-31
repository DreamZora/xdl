# XNarrow 饱和判断的复查合同

上轮收尾提交 `986f401`。[原始实现](before/XNarrow.xum)保留在此，[13](../stage13/results.json)和 [17](../stage17/results.json)的历史结果不改。先按下列命令复核原报告，旧、新默认编译器分别指工具基线 `f3d6050` 和本轮工具，ORC 使用本轮带 LLVM 的独立构建。

```sh
python3 -m experiments.stage17.compatibility --baseline "$old" --compiler "$new" --historical --fft-cost
```

- 原 FFT 使用两位符号比较。替换为旧版 XNarrow 后，SV、Verilog-2001、字级 RTLIL 三路 Yosys 通用综合各从 1,816 增至 1,864 个单元，门级 RTLIL 从 1,328 增至 1,376 个。SV 仅换扩展仍是 1,816 个，换饱和增加 16 个 AND、16 个 NOT、32 个 OR，减少 16 个 XOR。用实际库重放四种路径，要求消除这 48 个额外组合单元，保持引脚、首差和触发器数。
- 通用规则适用于任意 2 ≤ N < W。只改普通 Xumi。独立整数模型检查 3→2、9→8、10→8、26→8、65→64、超 128 位与非字节对齐，确认非法参数被拒绝。对照 XNarrow 两版的四种导出综合前后、解释器和适用的 ORC。历史截断故障第 129 组必须报告 saturated 127→128。
- 未知值使用未写 RAM 产生 X，逻辑覆盖 0、1 和 X 的组合，逐位核对低位、饱和值和溢出标志。仅在检测到高段既有已知 0 又有已知 1 时确定越界，所有位已知且相同时确定未越界。未定选择用两个候选共同的已知位。拒绝把高段相邻位逐对异或后归约的一般替换，高段 `0 X 1` 是其漏检反例。Xumi 没有独立高阻驱动，外部 Z 另列。
- 在本轮编译器重放 13、17 全部工程和反例。尤其检查 N3 的 26→8 位和 FFT 的 9→8 位，分列面积、生成文件、映射、延迟、未知值以及未测项。用 `synth -flatten -noabc`，通用单元数量不推算真实器件速度。

## 重放修正

从根目录运行。环境与[阶段 13](../stage13/README.md)一致。下列命令需要 Python 3.10+、Icarus、Yosys 和 LLVM 21 的 ORC 构建。旧、新编译器路径请用绝对路径或仓库根相对路径。若只使用离线检查则执行末三条。

```sh
python3 -m experiments.narrow_fix --compiler "$new" --orc "$jit" --json target/narrow.json
python3 -m experiments.stage13 --compiler "$new" --orc "$jit" --json target/new13.json
python3 -m experiments.stage13 --compiler "$new" --orc "$jit" --historical --json target/old13.json
out=$(mktemp -d)
python3 -m experiments.stage17 --compiler "$new" --baseline experiments/stage17/baseline.json --json "$out/new17.json" --jobs 4
python3 -m experiments.stage17.compatibility --compiler "$new" --baseline "$old" --fft-cost
python3 -m unittest discover -s experiments/narrow_fix -t .
python3 -m unittest discover -s experiments/stage13 -t .
python3 -m unittest discover -s experiments/stage17 -t .
```

- [十档记录](results.json)涵盖两版每个参数的二态与四态样本数、激励和预期摘要、引擎、四种映射的状态、组合单元和深度。每个二态样本用[独立整数模型](../stage13/cases.py)求结果，四态样本用[逐位判据](levels.py)求结果。原始输出和综合后网表都运行实际仿真。
- [当前库](current13.json)和[当前迁移工程](current17.json)单独保存，历史档留在 13 和 17 目录。向 17 的完整或轻量命令加 `--historical` 复查旧组件。完整命令使用[原编译器基线](../stage17/baseline.json)比对激励、输出和故障。轻量命令对照对应版本已归档的签名与 60 份硬件导出。
- 结论、未覆盖输入和工具边界见[代价与未知位报告](../../docs/narrow-fix.md)。

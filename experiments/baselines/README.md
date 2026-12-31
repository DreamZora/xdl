# DSP 与变长输出回归

从仓库根运行。回放、计时和[归档复核](summary.py)从 [Git 修订 `612db20c`](../example_history.py) 读取当时的工程，保留注错位置和网表结构。Python 单测和 `summary` 不需要 EDA 工具。`summary` 重新计算向量和统计值，检查首差、重建范围、四种产物摘要和轮数。重新执行硬件请用下面的完整命令。

```sh
python3 -m unittest discover -s experiments/baselines -t .
python3 -m experiments.baselines.summary
python3 -m experiments.baselines.cordic
cargo build --locked --release
python3 -m experiments.baselines fir --compiler target/release/xumi --quick
```

完整回归还要 Linux、GNU time、Icarus、vvp、Yosys 及[共享 LLVM 21](../../docs/stage-7d3.md)。可调低 `--jobs` 限制并行工程数。`--quick` 只跑指定的 Xumi 引擎。缺少 `--orc` 时只用解释器，路径数会相应减少，不能用作十路径报告。

```sh
set -e
cargo build --locked --release --features llvm-orc --bin xumi --target-dir target/orc
mkdir -p target/baselines
for name in fir cordic fixed rle
do
  python3 -m experiments.baselines "$name" --compiler target/release/xumi \
    --orc target/orc/release/xumi --jobs 4 --json "target/baselines/$name.json"
  python3 -m experiments.baselines.measure "$name" --compiler target/release/xumi \
    --json "target/baselines/$name-cost.json"
done
python3 -m experiments.baselines.summary target/baselines
```

[运行器](runner.py)从模型取得输入、沿前与沿后引脚。首拍施加同步复位，跳过首次复位沿前的未定义状态。两引擎逐拍对照。四种输出逐一检查模块、端口、源码映射和综合前状态，Yosys 运行 `synth -flatten -noabc`、结构与组合环检查。双 RTL 用原始源码，两种直出用 Yosys 读回的 Verilog，另用四份综合结果重放。变异只改临时副本，须能编译并在首个不一致处报告预设的拍、阶段、引脚和值。两引擎还核对成功前缀、输入与驱动位置。

[五抽头 FIR](FIR.md)、[旋转 CORDIC](CORDIC.md)、[定点流水线](FIXED.md)和[游程编码](RLE.md)各有独立合同和反例。读数见[汇总](../../docs/stage-baselines.md)，时间窗口及取样规则见[成本测量](COST.md)。

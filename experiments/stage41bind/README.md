# 41b　另一种流水调用者的响应对齐

## 事前约定

从 `bd5a2d6` 的 [FixedPipe](https://github.com/DreamZora/xumi/blob/bd5a2d6f21efbd49c2a754ed5959292ad11db18173d92f9991c1618c71a20003/examples/dsp/FixedPipe.xdl) 和 [Mul8](https://github.com/DreamZora/xumi/blob/bd5a2d6f21efbd49c2a754ed5959292ad11db18173d92f9991c1618c71a20003/examples/mac/Mul8.xdl) 出发。沿用[定点乘加](../baselines/FIXED.md)的饱和、半值取偶、独立停顿和同步高复位。输出有效由交易决定，零也是合法结果。和 [40b 的分派器](../stage40b/README.md) 分开。这里流水级可以停顿，没有固定的总线返回时刻或外置结果队列。

1. 保持顶层接口。比较原样例、乘法器组合输出的三级、在乘法器内寄存乘积的四级。后两者子模块接口相同。只选一次实现，派生父层在途位、加数、序号、可接收条件与根参数及约束，依赖锁固定子包内容。乘积寄存器与父层增加的槽使用同一使能。四级额外增加一个名额，不能当作保持原时延和面积的优化。生成工程显式标注同一个时钟域并用普通同步输入实现清零，以便时序工具覆盖复位。
2. 复用独立定点数学参考。按接收时间和容量建立预期，不从逐级使能推出预期。比较每拍的沿前、沿后和每笔的接受、首次可见、实际交付或复位清除。连续输入时第 n 拍接受，第 n+S−1 拍沿后首次可见，最早第 n+S 拍交付，S 为 3 或 4。满载反压时输入和输出各自保持。同步复位沿优先，旧值可以在沿前可见，该沿不能发生交付。覆盖满载、复位、气泡、长停顿、连续吞吐与排空。两个配置响应速度不同，反压期间须遵守源保持义务。
3. 用已知的非零乘积和相邻不同值抓取错换同端口依赖。根参数错配须展开拒绝。换实现须旧锁拒绝，尝试重锁时独立预期仍须报首差，旧锁不变。另查寄存器停顿误更新、标签错拍和复位泄漏，恢复原工程后重跑。禁止删掉失配样本或放宽期望。
4. 正常实现各用解释器与双 RTL、两种直接网表综合前后核对全部引脚。实际硬件首个复位沿前未初始化，不参与对比，沿后起检查每个事件。核对状态开销，交给独立时序检查复核完整路径。其它参数与更广泛的协议不计作覆盖。仅实验工具和普通 Xumi，不变更语言、库或编译器。

## 复测

在仓库根使用 Python 3.11+ 和含 `bd5a2d6` 的 Git 历史。生成、解释与硬件回放共用该修订的两份原始输入；`--compiler` 指定实际受测程序。验收当前电路用 `xumi project examples/dsp/xumi.toml --config fixed`。第一条仅检查已归档的交易、源文件、锁、状态和逐沿输出。全量硬件回放实测 Icarus 12.0、vvp、Yosys 0.52。每个程序在 `target/stage41bind` 下建立新目录，第一行给出路径。

```sh
set -eu
python3 -m unittest discover -s experiments/stage41bind -t .
cargo build --release --locked --bin xumi
log=$(mktemp)
python3 -m experiments.stage41bind --compiler target/release/xumi --compare > "$log"
cat "$log"
base=$(head -1 "$log")
for name in pipe3 pipe4
do
  python3 -m xumi_tools project "$base/$name/xumi.toml" --events --locked --compiler target/release/xumi
done
python3 -m experiments.stage41bind.hardware --compiler target/release/xumi --compare
```

生成工程的 `transactions.json` 是从实际 Xumi 事件按握手重建的逐笔记录。`events.jsonl` 保存输入与独立期望。需要单独生成时可调用 `experiments.stage41bind.project.verify(directory, stages, compiler)`，目录和编译器都用 `pathlib.Path`，目录须尚不存在。第一个参数使用独立目录，以免覆盖旧项目。级数选择 3 或 4，依赖代码与参数约束由这一次选择生成。脚本只对临时副本注错。

[定点调用者报告](../../docs/stage-41bind.md)给出同组输入下的交付与清空数据、首差和硬件开销。核对时只允许编译器本身摘要变化，其他输入、依赖锁、四种硬件产物及观测必须一致。

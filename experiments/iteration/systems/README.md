# 同一开发版复测三类整机

使用一个固定的默认 release 可执行文件，核对[双核联调](../../stage102/soc/README.md)、[张量阵列](../../stage102/tensor/README.md)和[双源遥测](../../stage102/stream/README.md)。每个入口都从独立预期检查行为，最后再与第 102 阶段的观测逐项对照。

在仓库根运行。按以上说明准备固定修订的 `.worktrees/upstream/verilog-uart-1b867e53`、`.worktrees/upstream/picorv32-ef203c2b` 和 [N5 原始输入](../../n5/README.md#复测)。需要 Linux、Python 3.14.4、Clang/LLVM 21、Icarus 12.0 和 Yosys 0.52。其他版本的工具或 Python 会影响版本字段，须另行记录差异。张量顶层只导入正式库 `std.queues`，其余库均由工程显式传入。

```sh
set -e
cargo build --release --locked --bin xumi
out=$(mktemp -d)
cp target/release/xumi "$out/xumi"
echo "$out"

python3 -m experiments.stage102.soc --compiler "$out/xumi" \
  --uart .worktrees/upstream/verilog-uart-1b867e53 --pico .worktrees/upstream/picorv32-ef203c2b > "$out/soc.json"
python3 -m experiments.reset_review --compiler "$out/xumi" --quick \
  --compare docs/measurements/stage-102/soc/reset.json --save "$out/reset.json"

for suite in small n5 hardware; do
  python3 -m experiments.stage102.tensor --compiler "$out/xumi" --suite "$suite" > "$out/$suite.json"
done

python3 -m experiments.stage102.stream --compiler "$out/xumi" --json "$out/stream.json"
python3 -m experiments.iteration.systems.verify "$out"
```

[复核器](verify.py)对比 SoC 和三份张量报告的原始字节。F22 短测检查工程、六组轨迹、两项故障和八份硬件导出，不要求复验归档中 F22 的外部综合。遥测报告逐字段核对，仅将两档长轨迹的耗时和驻留采样作为当次观测单独输出。不能用这次功能回归比较性能。

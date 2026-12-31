# 48c　按位运算候选的独立保留任务

登记一项尚未用于候选设计的单色点阵行对齐与分组驱动工程。由独立执行者保留输入、逐拍预期和故障位置，待候选实现修订冻结后再公开并迁移。按[四轮验证第三轮](../../docs/circuit-validation.md#四轮验证与收录条件)核对，不能从本项推断独立修改效率。

基线用普通 Xumi 的显式拼接、切片和分层选择。候选覆盖三种移位和位串重复，核对参数边界、停顿与复位、解释器和四格式综合前后、故障定位及硬件成本。不根据本题修改候选实现，不将后续修复计入第一次验收。

按文件名顺序对 contract.md、oracle.py 用 GNU sha256sum 文本格式生成 SHA256SUMS，清单摘要为 `602dfaf519832ca37ba3b390b24c58e184630dbe7eae5a1a1dfda2b2ad23e957`。本次登记仅公开任务、判据及该摘要。

## 首次重放后的补充检查

候选已冻结在 `5f66564`。在初稿、两次复位相关错误和显式事件修复之后，对原有判据另加有界二态对照。用实际导出的字级和门级 RTLIL，显式与候选各自从任意初始状态开始。第一帧只约束复位有效。随后用任意输入检查第 2～4 帧全部输出，覆盖采样、保持和下一次交付。对边界复制误用逻辑右移再运行相同检查，必须找到反例。该补充不替代封存的逐像素判据或改变候选。

## 复跑

[验收记录](../../docs/stage-48hold.md)包括初稿失败、四档资源和实际覆盖范围。以下命令从仓库根执行。离线检查只需 Python 3，编译和显式事件核对另需 Rust 及 LLVM 21。完整测试再加 Yosys 0.52 和 Icarus 12.0。

```sh
set -eu
python3 -m unittest discover -s experiments/stage48hold -t .
mkdir -p target
base=$(mktemp -d target/hold48.XXXXXXXX)
cargo build --release --locked --bin xumi --features experimental-word-ops --target-dir "$base/word"
cargo build --release --locked --bin xumi --features experimental-word-ops,llvm-orc --target-dir "$base/jit"
compiler="$base/word/release/xumi"
jit="$base/jit/release/xumi"
python3 -m experiments.stage48hold --compiler "$compiler" --jit "$jit" --quick --out "$base/quick.json"
python3 -m experiments.stage48hold --compiler "$compiler" --jit "$jit" --jobs 4 --out "$base/full.json"
python3 -m experiments.stage48hold.proof --compiler "$compiler" --out "$base/proof.json"
```

快速复核只跑首次诊断、拒绝条件、解释器和故障首差。完整重测使用指定程序生成所有格式并重新综合，按实际引脚检验。可用 `python3 -c 'from experiments.stage48hold import source; print(source(5, "explicit"), end="")'` 打印 15 位基线。生成基线后，编译时必须显式传入对应的组数，例如 `-P G=5`。原始候选使用一份 [Strip.xum](Strip.xum) 覆盖全部组数。原版程序可用 `cmp "$base/full.json" experiments/stage48hold/results.json` 和 `cmp "$base/proof.json" experiments/stage48hold/proof.json` 核对全表。新构建另查身份差异、资源、观察摘要和反例。

# 48a　定宽移位与重复的硬件验收

**在本次对照内，收益是解除数据和距离的位宽耦合，保持原有组合成本。** 8 档相同接口下，候选和 `std.math.XShift` 的单元数、最长组合级数逐项一致。其余配置中，任意长的编译期距离只决定接线。硬件距离的高位仍须检测，距离越宽，归约网络越大。这里不评定语言收录或整机收益。

[事前判据](../experiments/stage48hw/README.md)见 `b4db9af`。输入和[独立整数模型](../experiments/stage48hw/__init__.py)在 `5b201df`，双引擎与四路硬件在 `d6c4488`，四态对照在 `80a2646`。核完首批 26 档后，追加多位源的 1、5、7、8 份复制和中间量刚好达到上限的成功例，在 `194a9ba` 归档[最终结果](../experiments/stage48hw/results.json)。原 26 档的输入、产物和检查记录未变。

## 二态值与拒绝

数学模型把 W 位输入解释为非负整数及同一位串的补码值。左移用乘法后对 2 的 W 次方取余，右移用向下取整的整数除法。距离超过 W 时把数学指数限定到 W，避免为超大常数分配超大整数。一般复制用定宽二进制字符串连接。

| 候选 | 配置数 | 解释器、四格式综合前后每路样本 | ORC 实际执行样本 |
| --- | ---: | ---: | ---: |
| [静态移位与重复](../experiments/stage48hw/Fixed.xdl) | 10 | 122 | 98 |
| [动态移位](../experiments/stage48hw/Distance.xdl) | 16 | 1180 | 916 |
| [多位复制](../experiments/stage48hw/Copies.xdl) | 4 | 44 | 32 |
| 合计 | 30 | 1346 | 1046 |

- W 为 1～5 时穷举所有字和各档全部距离编码。K 取 `bits(W)`，在 W 为 1、3 时增测更宽一档以表达 W+1。W 为 17、32、64、65、129 时用边界字和固定种子抽样。静态距离包含 0、1、W−1、W、W+1 和 2 的 128 次方加 1。
- ORC 在 24 档通过。W=129 的数据、K=129 或 257 的距离、65 位字复制两份和 17 位字复制八份触发上限，合计 6 档 300 组没有运行 ORC。检查实际错误位置和宽度，不能回退到解释器计作通过。
- 另有 14 个诊断对照。包括位宽乘法溢出、超过机器字的复制次数、动态次数、零次、负距离、bit 类型误用及条件构建关闭。单独检查 `bit_at(repeat(b,N), N-1)`。即使只输出一个 bit，ORC 仍在 128 位通过、129 位拒绝。解释器在 1048576 位通过、1048577 位拒绝。直接门级在后一档也因每个定义的总展开预算拒绝，该预算与单个值的宽度限制分开。
- 三处故障都在双引擎、四格式综合前后命中同一首差。把 65 位距离截成 5 位，第 14 组左移期望 0、实际 1。把算术右移误写成逻辑右移，第 18 组期望 6、实际 2。复制源最低位翻转，第 1 组期望 0、实际 9。

## 组合成本

[库版](../experiments/stage48hw/library/Distance.xdl)经逻辑导入接入两个 `XShift` 实例，分别取补零和补符号结果。8 档 652 组另计。旧版和候选编译库工程的 `netmap` 及各格式摘要一致，两个程序各自执行解释器，候选另验 ORC 与硬件。库的 W=65 按原约束拒绝。

同一顶层同时输出左移、逻辑右移和算术右移。表中为 Yosys 0.52 经过 `synth -flatten -noabc` 后的单比特组合单元数和最长组合级数。双 RTL、字级与门级 RTLIL 的统计一致。直接网表先由 Yosys 回写 Verilog，Icarus 12.0 逐组核对各端口。所有正例零触发器，静态 10 档和纯复制 4 档均零组合单元。

| W | K | 候选单元 / 级 | 库单元 / 级 |
| ---: | ---: | ---: | ---: |
| 1 | 1 | 1 / 1 | 1 / 1 |
| 2 | 2 | 9 / 2 | 9 / 2 |
| 3 | 2 | 14 / 2 | 14 / 2 |
| 4 | 3 | 29 / 3 | 29 / 3 |
| 5 | 3 | 36 / 3 | 36 / 3 |
| 17 | 5 | 208 / 5 | 208 / 5 |
| 32 | 6 | 467 / 6 | 467 / 6 |
| 64 | 7 | 1073 / 7 | 1073 / 7 |
| 65 | 7 | 1088 / 7 | 超出范围 |
| 129 | 8 | 2432 / 8 | 超出范围 |

固定 W=17，把距离扩到 65、129、257 位，候选 IR 都是 118 个节点。综合后分别为 317 / 7、381 / 8、509 / 9。低五位逐级选择，其余高位归约后决定是否全部填充。高位信号有代价，工程若有取模要求，应显式截取所需位。此处没有器件映射、布线和时序数据。

## 逐位未知值

[候选](../experiments/stage48hw/Unknown.xdl)与[手写逐级选择](../experiments/stage48hw/library/Unknown.xdl)各使用一个可写、无镜像的 1 位 RAM。写入前，以已知掩码选择哪些位接到 RAM 读口。穷举 3 位数据与 4 位距离的 2187 种三值组合，再用 8 个事件验证关写、写 1、复位阻写与写 0。

[独立预期](../experiments/stage48hw/unknown.py)把每个 x 独立补成 0 或 1，只有所有补全结果相同的位才标为已知。这样符合此处逐位四态选择的观察方式，未利用多个 x 来自同一物理位的关联。例如数据 `101`、距离 `000x` 时，左移与逻辑右移为 `xxx`，算术右移为 `1xx`。距离为 `1xxx` 时三路依次为 `000`、`000`、`111`。

每个实现核对 2195 个事件、6 个输出，每条完整轨迹有 14192 个未知输出位。解释器以 `--events --known-bits` 检查值和已知掩码。四格式综合前后逐位一致。本组只覆盖该接线和综合流程，不推断其他优化、器件初始化或未测输入的四态行为。ORC 只参加前述二态检查。

## 从仓库根复测

Python 3.10+ 可离线重算期望与检查归档。完整回放另需 Git、Rust、Linux x86-64、共享版 LLVM 21、Icarus 和 Yosys。本次使用旧版默认程序 `d7c506d0`，冻结修订 `5f665641` 的候选程序 `a385123b` 与 ORC 版 `515bf3af`。本机工具环境可由 `. target/p38/env.sh` 载入。以下在临时目录构建，保留现有二进制。

```bash
set -eu
python3 -m unittest discover -s experiments/stage48hw -t .
mkdir -p target
work=$(mktemp -d "$PWD/target/word48.XXXXXXXX")
mkdir "$work/old" "$work/word"
git archive 4e1e630c Cargo.toml Cargo.lock build.rs src examples stdlib | tar -x -C "$work/old"
git archive 5f665641 Cargo.toml Cargo.lock build.rs src examples stdlib | tar -x -C "$work/word"
export LLVM_CONFIG=${LLVM_CONFIG:-llvm-config-21}
export CARGO_TARGET_DIR="$work/build"
cargo build --locked --release --bin xdl --manifest-path "$work/old/Cargo.toml"
cp "$work/build/release/xdl" "$work/base"
cargo build --locked --release --bin xdl --manifest-path "$work/word/Cargo.toml" --features experimental-word-ops
cp "$work/build/release/xdl" "$work/test"
cargo build --locked --release --bin xdl --manifest-path "$work/word/Cargo.toml" --features experimental-word-ops,llvm-orc
python3 -m experiments.stage48hw --baseline "$work/base" --compiler "$work/test" \
  --orc "$work/build/release/xdl" --jobs 4 --compare --json "$work/replayed.json"
```

`--compare` 只忽略编译器二进制摘要的构建差异。加 `--quick` 跳过 Yosys 和 Icarus，保留软件仿真和诊断。归档不含墙钟耗时，不能用于比较编译与仿真速度。

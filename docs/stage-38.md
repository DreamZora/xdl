# 第 38 阶段　时序与器件合并验收

**默认语义、标准库和输出策略不变。** 同步 RAM 掩码旁路作为可选的双 RTL 后端试验交付。优先选择的流水结构留在工程中，调用者显式接受延迟。保留第 37 阶段复现的模型问题。仍为 XDL 0.6.0 本地试用，未发布新版。

## 取舍

| 问题 | 本轮证据 | 决定 |
|---|---|---|
| 固定一拍、周期 2 ns 的宽位优先选择 | [35a](stage-35a.md) 的 36 组均在慢角违例。65 位树形字级典型角从 −0.852367 到 +0.059652 ns，门级仍差 0.004639 ns。门级慢角有 1 对新增违例 | 不以典型角或最差路径改善代替全端点检查 |
| 可延长响应，每拍接收一个请求 | [35b](stage-35b.md) 的八路合并方案在三角通过，32 位两拍、65 位三拍。相对 30c 树形增加 36、139 个触发器，面积分别约增 45%、90% | 保留普通 Xumi 生成器。65 位两拍尚无两种格式同时通过的配置 |
| 带镜像存储 | [HX1K](stage-36a.md) 位流核对 4,096 位，错一位在第 175 拍检出。[ECP5](stage-36b.md) 两张 192 位调色板分别核对，绿色通道故障在事件 12 检出 | 保留 ECP5 显示寄存器首次复位前的差异。分清数组初值与读口复位 |
| 同址读新值 | [36c](stage-36c.md) 的 16 组有 8 组映射成 4,112 个 FF。[36d](stage-36d.md) 掩码双 RTL 用 1 块 RAM、207 LC 通过原失败配置，手写旁路为 193 LC | 以 `experimental-ram-forwarding` 构建启用，默认关闭。[F30](language-feedback.md#f30-同步读口的推断与硬件代价) 保留字级网表与小规模代价 |
| 器件原语库 | [37](stage-37.md) 固定 Icarus，分别加载 Yosys 0.52、0.72 的模型，原库问题均可复现 | 保留有限适配和拒绝条件。未运行 0.72 综合器 |

**为什么还要保留默认双 RTL。** 对两种构建分别执行 [8b.3](../experiments/stage8b/hardware/README.md)。每种构建的四种输出在综合前后各核对 66 组、12,621 拍和 8 个故障，未初始化 RAM 的未知位逐位比较。15 个正常的掩码 `read_new` 配置在通用综合中，宽度 1、8、17 分别增加 3、17、35 个触发器。深度 1、3、5、8、9 均如此，未换来 RAM 块。其他 51 个正常配置、其余 7 个故障和全部直接网表保持一致。单独列出同址故障，避免计入独立工程收益。见[资源对照](../experiments/stage38/storage.json)。

## 合并复查

基线 `97c38cb`。Rust 1.99.0，Python 3.14.4，Linux x86-64。默认 release 摘要前缀 `0ddc223b`，试验版 `66e453e5`。[六份新报告](../experiments/stage38/hardware.json)逐项对比原归档，只允许实际运行的编译器摘要变化。35a、35b、36a、36b、36c 用同一个新默认程序重建，原始报告的程序为 `5315edc0`。36d 的两次独立重建一致，另用归档位流回放。三角和器件结果包含预期失败。

- **Python**　在 `558ae6b` 的独立检出通过 435 个模块、1,838 项。加入本阶段合并检查后，在 `3a6dec3` 的干净检出重新编译，默认二进制逐字节一致。[六组测试](../experiments/stage38/results.json)覆盖 436 个模块、1,842 项，零跳过。含历史归档复核，不代表所有旧实验都重新生成。
- **Rust**　默认、旁路、旁路加 LLVM ORC 的 `--all-targets` 各通过 350、350、369 项。每种构建各有 10 项默认忽略，导出向量后在 release 逐项补跑，三个配置各 10/10 通过。包含层次探针的根目录冒烟，不重新计量吞吐。三种构建的 Clippy 均按警告为错执行。ORC 组合验证构建兼容，含存储的设计仍不由 ORC 执行。
- **实际负载**　第五阶段默认程序 52 项通过，扩充集每种 RTL 36 组、3,746 个向量、190 个嵌套样本，另验 38 个打包位宽样本。[采集工程](stage-31.md) 56 次硬件重放、[R8](stage-31-r8.md) 63,362 个事件及 15 种负例、[多故障](stage-32.md)八组输入均复核。独立重跑器件模型探针，重现原库故障。
- **证据边界**　器件验证仅限已用配置的数字行为。HX1K 的单时钟估计不能证明板级频率，ECP5 调色板止于映射。尚无 Vivado 环境完成 10b 的设计对象核查。无实板步骤，独立真人评审暂不考虑。

## 复测入口

从完整 Git 历史的仓库根执行。沿用 [34 的环境](stage-34.md#合并复测)、[SG13G2 模型](../experiments/sta_probe/ihp/README.md#复现)与 [36a 的 HX1K 工具](stage-36a.md)。LLVM ORC 组合另需 LLVM 21。每次使用新的工作目录。

```sh
set -eu
cargo build --locked --release --bin xumi
cargo build --locked --release --bin xumi --features experimental-ram-forwarding --target-dir target/forward
exe=target/release/xumi
trial=target/forward/release/xumi
work=$(mktemp -d target/merge38.XXXXXXXX)
python3 -m experiments.stage34 --jobs 6 --compiler "$exe"
python3 -m experiments.stage5 --compiler "$exe" --json "$work/st5.json"
python3 -m experiments.stage5.check_extra --compiler "$exe"
python3 -m experiments.stage31 --compiler "$exe" --compare experiments/stage31/results.json --save "$work/hub.json"
python3 -m experiments.stage31r8 --compiler "$exe" --compare --save "$work/r8.json"
python3 -m experiments.stage32 --compiler "$exe" --verify

export XUMI_STORAGE_MCU="$work/mcu.json" XUMI_STORAGE_DIR="$work/storage"
python3 -m experiments.stage8b.mcu --export "$XUMI_STORAGE_MCU"
python3 -m experiments.stage8b.storage --export "$XUMI_STORAGE_DIR"
(
export CARGO_TARGET_DIR="$work/checks"
for features in '' experimental-ram-forwarding llvm-orc,experimental-ram-forwarding
do
  cargo test --locked --all-targets --features "$features"
  cargo clippy --locked --all-targets --features "$features" -- -D warnings
  cargo test --locked --release --features "$features" --test hierarchy_perf --test expansion_limits \
    --test sim_expansion --test timing_preflight --test timing_scale --test storage_mcu \
    --test storage_vectors -- --ignored --test-threads=1
done
)
```

沿用以上变量，完整生成 35 和 36 的数据。默认与试验输出须取自两个独立构建。上述补测另用临时目标目录，以免切换特性时覆盖默认程序。第 37 阶段按[固定输入命令](stage-37.md#重放与证据边界)另行复查。

```sh
python3 -m experiments.stage8b.hardware --compiler "$exe" --jobs 5 --json "$work/a.json"
python3 -m experiments.stage8b.hardware --compiler "$trial" --jobs 5 --json "$work/b.json"
python3 -m experiments.stage38.storage "$work/a.json" "$work/b.json" --compare

python3 -m experiments.stage35a --compiler "$exe" --liberty "$XUMI_LIBERTY" --compare > "$work/35a.log"
python3 -m experiments.stage35b --compiler "$exe" --liberty "$XUMI_LIBERTY" --compare > "$work/35b.log"
a=$(head -1 "$work/35a.log")
b=$(head -1 "$work/35b.log")
python3 -m experiments.stage35a.paths "$a" --compare
python3 -m experiments.stage36a --compiler "$exe" --out "$work/36a"
python3 -m experiments.stage36b --compiler "$exe" --out "$work/36b"
python3 -m experiments.stage36c --compiler "$exe" --jobs 4 > "$work/36c.log"
python3 -m experiments.stage36d --baseline "$exe" --candidate "$trial" --out "$work/36d" --compare
python3 -m experiments.stage38 --compiler "$exe" --candidate "$trial" \
    --stage35a "$a/report.json" --stage35b "$b/report.json" \
    --stage36a "$work/36a/results.json" --stage36b "$work/36b/results.json" \
    --stage36c "$(tail -1 "$work/36c.log")" --stage36d "$work/36d/results.json"
```

下一步见[第 38 阶段之后](roadmap.md#第-38-阶段之后)。
